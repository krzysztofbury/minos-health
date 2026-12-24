"""Publish the signed Android data package on MinosHealth.pl, or take it down.

    uv run python -m scripts.publish_mobile_package status
    uv run python -m scripts.publish_mobile_package publish \
        --package minos-data.zip --redistribution-cleared
    uv run python -m scripts.publish_mobile_package withdraw

The package comes from `scripts.build_mobile_package` over the bundle the site
serves. Everything a phone checks is checked here first, with the public key the
app carries, so a package the app would refuse never leaves this computer.
`--redistribution-cleared` states that the owner has cleared every source in the
package for download; see docs/v0.0.1/data-and-licensing.md.
"""

import argparse
import hashlib
import json
import subprocess
import tempfile
import urllib.error
import urllib.request
import zipfile
from http.client import HTTPResponse
from pathlib import Path
from typing import Annotated, ClassVar, Literal, cast, final

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from scripts.build_mobile_package import FORMAT, RELEASE_NAME, SIGNATURE_NAME
from scripts.deploy_validation import (
    PUBLIC_BASE,
    ROOT,
    DeployError,
    Digest,
    Host,
    file_sha256,
)
from scripts.mobile_host import (
    MAX_DESCRIPTOR_BYTES,
    MAX_PACKAGE_BYTES,
    MAX_SIGNATURE_BYTES,
)

RELEASE_KEY = ROOT / "apps/mobile/android/app/src/main/assets/release-key.pem"
ROUTE = "/mobile/v1/"
MEMBERS = {"minos.db", "manifest.json", "review.txt", "morphology.db"}


class FileIdentity(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")
    sha256: Digest
    size_bytes: Annotated[int, Field(gt=0, le=MAX_PACKAGE_BYTES)]


class Descriptor(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")
    format: Literal[1]
    dataset_id: Digest
    schema_version: int
    built_at: AwareDatetime
    files: dict[str, FileIdentity]


assert FORMAT == 1


@final
class Arguments(argparse.Namespace):
    command: str = ""
    package: Path | None = None
    key: Path = RELEASE_KEY
    redistribution_cleared: bool = False
    base: str = PUBLIC_BASE


def program() -> bytes:
    # The host has only the standard library: bundle the checked-in modules
    # and keep validation_host's refusal protocol and deployment lock.
    modules = {
        "validation_host": (ROOT / "scripts/validation_host.py").read_text(),
        "mobile_host": (ROOT / "scripts/mobile_host.py").read_text(),
    }
    return f"""import sys, types
package = types.ModuleType('scripts')
sys.modules['scripts'] = package
for name, source in {modules!r}.items():
    module = types.ModuleType('scripts.' + name)
    sys.modules[module.__name__] = module
    setattr(package, name, module)
    exec(compile(source, name + '.py', 'exec'), module.__dict__)
common, mobile = package.validation_host, package.mobile_host
common.READ_ONLY = {{'status': mobile.status}}
common.MUTATING = {{'prepare': mobile.prepare, 'publish': mobile.publish, 'withdraw': mobile.withdraw}}
sys.exit(common.main(sys.argv))
""".encode()


def _signed(descriptor: bytes, signature: bytes, key: Path) -> bool:
    if not key.is_file():
        raise DeployError("the app has no release key; make one first")
    with tempfile.TemporaryDirectory() as directory:
        content, proof = Path(directory) / "content", Path(directory) / "proof"
        _ = content.write_bytes(descriptor)
        _ = proof.write_bytes(signature)
        checked = subprocess.run(  # noqa: S603
            ["openssl", "dgst", "-sha256", "-verify", str(key),  # noqa: S607
             "-signature", str(proof), str(content)],
            check=False,
            capture_output=True,
            timeout=60,
        )  # fmt: skip
    return checked.returncode == 0


def _read(package: zipfile.ZipFile, name: str, limit: int) -> bytes:
    with package.open(name) as source:
        content = source.read(limit + 1)
    if len(content) > limit:
        raise DeployError(f"{name} exceeds its bound")
    return content


def check(path: Path, key: Path) -> tuple[Descriptor, bytes]:
    """Every check the phone makes; returns the release and its exact bytes."""
    if path.stat().st_size > MAX_PACKAGE_BYTES:
        raise DeployError("package exceeds its bound")
    try:
        with zipfile.ZipFile(path) as package:
            names = package.namelist()
            if SIGNATURE_NAME not in names:
                raise DeployError("package is not signed")
            # Why: the phone checks both while it streams, before anything else.
            if names[:2] != [RELEASE_NAME, SIGNATURE_NAME] or len(names) != 6:
                raise DeployError("package layout differs")
            content = _read(package, RELEASE_NAME, MAX_DESCRIPTOR_BYTES)
            signature = _read(package, SIGNATURE_NAME, MAX_SIGNATURE_BYTES)
            if not _signed(content, signature, key):
                raise DeployError("package is not signed with the app's release key")
            release = Descriptor.model_validate_json(content)
            if set(release.files) != MEMBERS or set(names) != MEMBERS | {
                RELEASE_NAME,
                SIGNATURE_NAME,
            }:
                raise DeployError("package layout differs")
            if sum(item.size_bytes for item in release.files.values()) > (
                MAX_PACKAGE_BYTES
            ):
                raise DeployError("dataset exceeds its bound")
            for name, expected in release.files.items():
                if package.getinfo(name).file_size != expected.size_bytes:
                    raise DeployError(f"{name} differs from the release")
                with package.open(name) as source:
                    digest = hashlib.sha256()
                    while block := source.read(1024 * 1024):
                        digest.update(block)
                if digest.hexdigest() != expected.sha256:
                    raise DeployError(f"{name} differs from the release")
    except zipfile.BadZipFile:
        raise DeployError("package is not readable") from None
    return release, content


def _get(url: str, span: str | None = None) -> tuple[int, bytes, str]:
    headers = {"User-Agent": "minos-mobile-publication"}
    if span is not None:
        headers["Range"] = f"bytes={span}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with cast(
            HTTPResponse, urllib.request.urlopen(request, timeout=30)
        ) as response:
            return (
                response.status,
                response.read(MAX_DESCRIPTOR_BYTES + 1),
                response.headers.get("Content-Range", ""),
            )
    except urllib.error.HTTPError as error:
        error.close()
        return error.code, b"", ""


def verify(base: str, content: bytes, size: int) -> dict[str, object]:
    """What a phone will meet: the release, and a download that can resume."""
    status, served, _ = _get(base + ROUTE + RELEASE_NAME)
    if status != 200 or served != content:
        raise DeployError(f"public release differs: {status}")
    status, start, span = _get(f"{base}{ROUTE}data.zip", "0-3")
    if (status, start, span) != (206, b"PK\x03\x04", f"bytes 0-3/{size}"):
        raise DeployError(f"public package cannot be resumed: {status}")
    return {"release": "served", "package": "resumable"}


def publish(arguments: Arguments) -> dict[str, object]:
    path = arguments.package
    if path is None:
        raise DeployError("--package is required")
    if not arguments.redistribution_cleared:
        raise DeployError(
            "a public download needs --redistribution-cleared; "
            + "see docs/v0.0.1/data-and-licensing.md"
        )
    release, content = check(path, arguments.key)
    host, bundled = Host(), program()
    parameters: dict[str, object] = {
        "package_sha256": file_sha256(path),
        "size_bytes": path.stat().st_size,
        "database_sha256": release.files["minos.db"].sha256,
    }
    prepared = host.call("prepare", parameters, program=bundled)
    host.upload(path, cast(str, prepared["archive"]))
    result = host.call("publish", parameters, program=bundled)
    return {**result, "public": verify(arguments.base, content, path.stat().st_size)}


def withdraw(arguments: Arguments) -> dict[str, object]:
    result = Host().call("withdraw", {}, program=program())
    for name in (RELEASE_NAME, SIGNATURE_NAME, "data.zip"):
        status, _, _ = _get(arguments.base + ROUTE + name)
        if status != 404:
            raise DeployError(f"{name} is still public: {status}")
    return {**result, "public": "not found"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("command", choices=("status", "publish", "withdraw"))
    _ = parser.add_argument("--package", type=Path)
    _ = parser.add_argument("--key", type=Path, default=RELEASE_KEY)
    _ = parser.add_argument("--redistribution-cleared", action="store_true")
    _ = parser.add_argument("--base", default=PUBLIC_BASE)
    arguments = Arguments()
    _ = parser.parse_args(namespace=arguments)
    try:
        if arguments.command == "publish":
            result = publish(arguments)
        elif arguments.command == "withdraw":
            result = withdraw(arguments)
        else:
            result = Host().call("status", {}, program=program())
        print(json.dumps(result))
    except (DeployError, ValidationError, OSError) as error:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": str(error)
                    if isinstance(error, DeployError)
                    else type(error).__name__,
                    "details": error.details if isinstance(error, DeployError) else {},
                }
            )
        )
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
