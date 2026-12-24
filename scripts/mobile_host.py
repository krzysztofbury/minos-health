"""Publication of the Android data package on the host (#522).

Shares the validation deployment lock and refusal protocol, and changes no
container: the edge already mounts the public directory read-only and answers
404 under ``/mobile/v1/`` until ``current`` exists. The package is copied beside
the live one and becomes visible through one atomic rename, so a phone never
sees half a release. ``withdraw`` takes it down again at once.
"""

import json
import os
import re
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import cast

from scripts import validation_host as host

TARGET = "/var/lib/minos/public"
NAME = "mobile"
PACKAGE = "data.zip"
# What the app itself accepts; see Release.kt.
MAX_DESCRIPTOR_BYTES = 64 * 1024
MAX_SIGNATURE_BYTES = 1024
MAX_PACKAGE_BYTES = 1536 * 1024 * 1024
# The processor's floor for free disk, so a package never stops data updates.
MIN_FREE_BYTES = 4 * 1024**3
BUILT_AT = re.compile(r"[0-9]{4}(-[0-9]{2}){2}T[0-9]{2}(:[0-9]{2}){2}(\.[0-9]+)?Z")


def public_root(layout: host.Layout) -> Path:
    _, compose = host.load_compose(layout.compose)
    services = cast(dict[str, dict[str, object]], compose["services"])
    binds = [
        cast(dict[str, object], volume)
        for volume in cast(list[object], services[host.EDGE_SERVICE]["volumes"])
        if isinstance(volume, dict)
        and cast(dict[str, object], volume).get("target") == TARGET
    ]
    host.require(
        len(binds) == 1
        and binds[0].get("type") == "bind"
        and binds[0].get("read_only") is True,
        "edge public bind differs",
    )
    root = Path(cast(str, binds[0]["source"]))
    host.require(root.is_absolute() and root.is_dir(), "public directory is invalid")
    return root


def live_database(layout: host.Layout) -> str:
    _, compose = host.load_compose(layout.compose)
    return host.live_identities(compose)["database_sha256"]


def directory(layout: host.Layout) -> Path:
    path = public_root(layout) / NAME
    if path.is_symlink() or path.exists():
        # Why: the watcher owns the parent, so what it holds is not trusted.
        host.require(
            path.is_dir()
            and not path.is_symlink()
            and path.stat().st_uid == os.geteuid(),
            "mobile directory is not owned by the operator",
        )
    return path


def identity(content: bytes) -> dict[str, str]:
    value = cast(dict[str, object], json.loads(content))
    database = cast(dict[str, dict[str, str]], value["files"])["minos.db"]["sha256"]
    dataset, built_at = cast(str, value["dataset_id"]), cast(str, value["built_at"])
    host.require(
        value.get("format") == 1
        and host.DIGEST.fullmatch(dataset) is not None
        and host.DIGEST.fullmatch(database) is not None
        and BUILT_AT.fullmatch(built_at) is not None,
        "release descriptor is invalid",
    )
    return {"dataset_id": dataset, "database_sha256": database, "built_at": built_at}


def moment(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def published(layout: host.Layout) -> dict[str, str] | None:
    current = directory(layout) / "current"
    if not current.is_symlink():
        return None
    return {
        **identity((current / "release.json").read_bytes()),
        "package_sha256": Path(os.readlink(current)).name,
    }


def staged(layout: host.Layout, package: str) -> Path:
    host.require(
        host.DIGEST.fullmatch(package) is not None, "package digest is invalid"
    )
    return layout.root / "mobile-stage" / f"{package}.zip"


def status(layout: host.Layout, _: dict[str, object]) -> dict[str, object]:
    release = published(layout)
    live = live_database(layout)
    return {
        "event": "mobile_status",
        "published": release,
        "live_database_sha256": live,
        "matches_site": release is not None and release["database_sha256"] == live,
    }


def prepare(layout: host.Layout, params: dict[str, object]) -> dict[str, object]:
    size = params["size_bytes"]
    host.require(
        isinstance(size, int) and 0 < size <= MAX_PACKAGE_BYTES,
        "package size is out of bounds",
    )
    host.require(
        params["database_sha256"] == live_database(layout),
        "package does not hold the database the site serves",
    )
    target = staged(layout, cast(str, params["package_sha256"]))
    target.parent.mkdir(mode=0o700, exist_ok=True)
    # Why: an interrupted upload leaves its file, and only one can be current.
    for leftover in target.parent.iterdir():
        leftover.unlink()
    # The upload and its published copy exist side by side for a moment.
    host.require(
        shutil.disk_usage(layout.root).free - 2 * cast(int, size) >= MIN_FREE_BYTES,
        "not enough free disk for the package",
    )
    return {"event": "mobile_prepared", "archive": str(target)}


def member(package: zipfile.ZipFile, name: str, limit: int) -> bytes:
    with package.open(name) as source:
        content = source.read(limit + 1)
    host.require(0 < len(content) <= limit, f"{name} size is out of bounds")
    return content


def publish(layout: host.Layout, params: dict[str, object]) -> dict[str, object]:
    digest = cast(str, params["package_sha256"])
    archive = staged(layout, digest)
    host.require(archive.is_file(), "package is not uploaded")
    host.require(host.sha256_file(archive) == digest, "package checksum differs")
    try:
        with zipfile.ZipFile(archive) as package:
            descriptor = member(package, "release.json", MAX_DESCRIPTOR_BYTES)
            signature = member(package, "release.sig", MAX_SIGNATURE_BYTES)
    except zipfile.BadZipFile:
        raise host.HostError("package is not readable") from None
    release = identity(descriptor)
    host.require(
        release["database_sha256"] == live_database(layout),
        "package does not hold the database the site serves",
    )
    before = published(layout)
    if before is not None and before["package_sha256"] != digest:
        # Why: phones refuse anything built earlier than what they hold.
        host.require(
            moment(release["built_at"]) > moment(before["built_at"]),
            "package is not newer than the published one",
        )
    root = directory(layout)
    generations = root / "generations"
    generations.mkdir(mode=0o755, parents=True, exist_ok=True)
    for path in (root, generations):
        path.chmod(0o755)
    target = generations / digest
    if before is None or before["package_sha256"] != digest:
        partial = generations / f".{digest}.partial"
        for stale in (partial, target):
            if stale.exists():
                shutil.rmtree(stale)
        partial.mkdir(mode=0o755)
        partial.chmod(0o755)
        _ = (partial / "release.json").write_bytes(descriptor)
        _ = (partial / "release.sig").write_bytes(signature)
        _ = shutil.copyfile(archive, partial / PACKAGE)
        for path in partial.iterdir():
            path.chmod(0o444)
            with path.open("rb") as source:
                os.fsync(source.fileno())
        host.require(
            host.sha256_file(partial / PACKAGE) == digest, "published copy differs"
        )
        _ = partial.rename(target)
        link = root / ".current.partial"
        link.unlink(missing_ok=True)
        link.symlink_to(f"generations/{digest}")
        _ = link.replace(root / "current")
    # A download in progress keeps its open file; a resumed one starts again.
    for old in generations.iterdir():
        if old != target:
            shutil.rmtree(old)
    archive.unlink()
    return {"event": "mobile_published", **release, "package_sha256": digest}


def withdraw(layout: host.Layout, _: dict[str, object]) -> dict[str, object]:
    # Why: this must also take down a release that no longer reads.
    root = directory(layout)
    current = root / "current"
    before = Path(os.readlink(current)).name if current.is_symlink() else None
    current.unlink(missing_ok=True)
    if (root / "generations").exists():
        shutil.rmtree(root / "generations")
    return {"event": "mobile_withdrawn", "withdrawn_package": before}
