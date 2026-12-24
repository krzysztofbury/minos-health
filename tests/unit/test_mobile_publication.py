"""The site's side of the app's updates (#522)."""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest

from scripts import mobile_host, publish_mobile_package
from scripts.build_validation_edge import build
from scripts.deploy_validation import DeployError, parse_host_answer
from scripts.publish_mobile_package import Arguments, check, program, publish
from tests.unit.test_public_nginx import (
    _NGINX_IMAGE,  # pyright: ignore[reportPrivateUsage]
)
from tests.unit.test_validation_deploy import OLD_API, OLD_DB, OLD_EDGE, compose

ROOT = Path(__file__).parents[2]
READER = ROOT / "apps/mobile/android/app/src/main/java/pl/minoshealth/app/data"


@pytest.fixture(scope="module")
def keys(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    directory = tmp_path_factory.mktemp("keys")
    key, public = directory / "key.pem", directory / "public.pem"
    for command in (
        ["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(key)],
        ["ec", "-in", str(key), "-pubout", "-out", str(public)],
    ):
        _ = subprocess.run(["openssl", *command], check=True, capture_output=True)
    return key, public


def package(
    path: Path,
    key: Path | None,
    database: bytes = b"database",
    built_at: str = "2026-12-24T10:00:00Z",
    changed: dict[str, bytes] | None = None,
) -> Path:
    files = {
        "minos.db": database,
        "manifest.json": b"{}",
        "review.txt": b"review",
        "morphology.db": b"words",
    }
    descriptor = json.dumps(
        {
            "format": 1,
            "dataset_id": "a" * 64,
            "schema_version": 14,
            "built_at": built_at,
            "files": {
                name: {
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "size_bytes": len(content),
                }
                for name, content in files.items()
            },
        }
    ).encode()
    with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED) as target:
        target.writestr("release.json", descriptor)
        if key is not None:
            signed = subprocess.run(
                ["openssl", "dgst", "-sha256", "-sign", str(key)],
                input=descriptor,
                check=True,
                capture_output=True,
            ).stdout
            target.writestr("release.sig", signed)
        for name, content in {**files, **(changed or {})}.items():
            target.writestr(name, content)
    return path


@pytest.fixture
def site(tmp_path: Path) -> tuple[Path, Path]:
    """A host root whose live database is the one `package` packs."""
    root, public = tmp_path / "opt-minos", tmp_path / "public"
    root.mkdir()
    public.mkdir()
    serve(root, public, b"database")
    return root, public


def serve(root: Path, public: Path, database: bytes) -> None:
    live = compose(root, OLD_API, OLD_EDGE, hashlib.sha256(database).hexdigest())
    edge = cast(dict[str, dict[str, object]], live["services"])["edge"]
    cast(list[dict[str, object]], edge["volumes"])[0]["source"] = str(public)
    _ = (root / "compose.yaml").write_text(json.dumps(live))


def call(
    root: Path, command: str, values: dict[str, object] | None = None
) -> dict[str, object]:
    payload = base64.urlsafe_b64encode(
        json.dumps({**(values or {}), "root": str(root)}).encode()
    ).decode()
    # Why: the free disk of the machine running the tests is not under test.
    source = program().replace(
        b"sys.exit(common", b"mobile.MIN_FREE_BYTES = 0\nsys.exit(common"
    )
    result = subprocess.run(
        [sys.executable, "-", command, payload],
        input=source,
        capture_output=True,
        timeout=30,
        check=False,
    )
    return parse_host_answer(result.stdout.decode(), command, result.returncode)


def parameters(path: Path, database: bytes = b"database") -> dict[str, object]:
    return {
        "package_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "size_bytes": path.stat().st_size,
        "database_sha256": hashlib.sha256(database).hexdigest(),
    }


def release(root: Path, path: Path, database: bytes = b"database") -> dict[str, object]:
    values = parameters(path, database)
    prepared = call(root, "prepare", values)
    _ = shutil.copyfile(path, cast(str, prepared["archive"]))
    return call(root, "publish", values)


def test_a_release_is_published_replaced_and_withdrawn(
    site: tuple[Path, Path], keys: tuple[Path, Path], tmp_path: Path
) -> None:
    root, public = site
    current = public / "mobile/current"
    assert call(root, "status")["published"] is None
    first = package(tmp_path / "first.zip", keys[0])
    assert release(root, first)["event"] == "mobile_published"
    assert (current / "data.zip").read_bytes() == first.read_bytes()
    assert call(root, "status")["matches_site"] is True
    with zipfile.ZipFile(first) as source:
        for name in ("release.json", "release.sig"):
            assert (current / name).read_bytes() == source.read(name)
    # Why: the edge runs as another user and only reads.
    for path in (public / "mobile", public / "mobile/generations", current):
        assert path.stat().st_mode & 0o777 == 0o755
    assert (current / "data.zip").stat().st_mode & 0o777 == 0o444
    assert release(root, first)["event"] == "mobile_published"

    serve(root, public, b"newer")
    assert call(root, "status")["matches_site"] is False
    second = package(tmp_path / "second.zip", keys[0], b"newer", "2026-12-25T10:00:00Z")
    _ = release(root, second, b"newer")
    assert (current / "data.zip").read_bytes() == second.read_bytes()
    assert len(list((public / "mobile/generations").iterdir())) == 1
    assert not list((root / "mobile-stage").iterdir())

    _ = call(root, "withdraw")
    assert not current.exists() and not (public / "mobile/generations").exists()
    assert call(root, "withdraw")["withdrawn_package"] is None


def test_a_damaged_release_can_still_be_withdrawn(
    site: tuple[Path, Path], keys: tuple[Path, Path], tmp_path: Path
) -> None:
    root, public = site
    _ = release(root, package(tmp_path / "data.zip", keys[0]))
    descriptor = public / "mobile/current/release.json"
    descriptor.chmod(0o644)
    _ = descriptor.write_bytes(b"not json")
    _ = call(root, "withdraw")
    assert not (public / "mobile/current").is_symlink()


def test_the_host_refuses_what_phones_must_not_get(
    site: tuple[Path, Path], keys: tuple[Path, Path], tmp_path: Path
) -> None:
    root, public = site
    path = package(tmp_path / "data.zip", keys[0])
    values = parameters(path)
    with pytest.raises(DeployError, match="database the site serves"):
        _ = call(root, "prepare", {**values, "database_sha256": OLD_DB})
    with pytest.raises(DeployError, match="not uploaded"):
        _ = call(root, "publish", values)
    archive = Path(cast(str, call(root, "prepare", values)["archive"]))
    _ = archive.write_bytes(b"cut short")
    with pytest.raises(DeployError, match="checksum differs"):
        _ = call(root, "publish", values)
    _ = release(root, path)
    older = package(tmp_path / "old.zip", keys[0], built_at="2026-12-23T10:00:00Z")
    with pytest.raises(DeployError, match="not newer"):
        _ = release(root, older)
    unsigned = package(tmp_path / "bare.zip", None, built_at="2026-12-25T10:00:00Z")
    with pytest.raises(DeployError, match="KeyError"):
        _ = release(root, unsigned)
    assert (public / "mobile/current/data.zip").read_bytes() == path.read_bytes()


def test_the_host_does_not_follow_a_planted_directory(
    site: tuple[Path, Path], keys: tuple[Path, Path], tmp_path: Path
) -> None:
    root, public = site
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (public / "mobile").symlink_to(elsewhere)
    with pytest.raises(DeployError, match="not owned by the operator"):
        _ = release(root, package(tmp_path / "data.zip", keys[0]))
    assert not list(elsewhere.iterdir())


def test_a_package_the_app_would_refuse_never_leaves(
    keys: tuple[Path, Path], tmp_path: Path
) -> None:
    key, public = keys
    good = package(tmp_path / "good.zip", key)
    descriptor, content = check(good, public)
    assert json.loads(content)["dataset_id"] == descriptor.dataset_id
    altered = package(tmp_path / "altered.zip", key, changed={"review.txt": b"REVIEW"})
    with pytest.raises(DeployError, match=r"review\.txt differs"):
        _ = check(altered, public)
    late = tmp_path / "late.zip"
    with zipfile.ZipFile(good) as source, zipfile.ZipFile(late, "x") as target:
        for name in sorted(source.namelist(), key="release.sig".__eq__):
            target.writestr(name, source.read(name))
    with pytest.raises(DeployError, match="layout differs"):
        _ = check(late, public)
    with pytest.raises(DeployError, match="not signed"):
        _ = check(package(tmp_path / "bare.zip", None), public)
    other = tmp_path / "other.pem"
    _ = subprocess.run(
        ["openssl", "ecparam", "-name", "prime256v1", "-genkey", "-noout"]
        + ["-out", str(other)],
        check=True,
        capture_output=True,
    )
    with pytest.raises(DeployError, match="app's release key"):
        _ = check(package(tmp_path / "foreign.zip", other), public)
    with pytest.raises(DeployError, match="no release key"):
        _ = check(good, tmp_path / "missing.pem")


def test_publishing_needs_the_owners_clearance(
    keys: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse() -> object:
        raise AssertionError("the host must not be reached")

    monkeypatch.setattr(publish_mobile_package, "Host", refuse)
    arguments = Arguments()
    arguments.package = package(tmp_path / "data.zip", keys[0])
    arguments.key = keys[1]
    with pytest.raises(DeployError, match="--redistribution-cleared"):
        _ = publish(arguments)


def test_the_site_and_the_app_agree_on_paths_and_bounds() -> None:
    updater = (READER / "Updater.kt").read_text()
    reader = (READER / "Release.kt").read_text()
    assert f'"$site{publish_mobile_package.ROUTE}$name"' in updater
    assert set(re.findall(r'(?:small|open)\("([a-z.]+)"', updater)) == {
        "release.json",
        "release.sig",
        "data.zip",
    }
    assert "MAX_DESCRIPTOR_BYTES = 64 * 1024" in reader
    assert mobile_host.MAX_DESCRIPTOR_BYTES == 64 * 1024
    assert "MAX_DATASET_BYTES = 1536L * 1024 * 1024" in reader
    assert mobile_host.MAX_PACKAGE_BYTES == 1536 * 1024 * 1024


def _ask(port: int, path: str, *options: str) -> tuple[str, bytes]:
    completed = subprocess.run(
        ["curl", "--path-as-is", "--silent", "--include"]
        + ["--header", "Host: minoshealth.pl", *options]
        + [f"http://127.0.0.1:{port}{path}"],
        check=True,
        capture_output=True,
        timeout=10,
    )
    head, _, body = completed.stdout.partition(b"\r\n\r\n")
    return head.decode().lower(), body


def test_pinned_nginx_serves_updates_only_after_publication(
    site: tuple[Path, Path], keys: tuple[Path, Path], tmp_path: Path
) -> None:
    if shutil.which("docker") is None or shutil.which("curl") is None:
        pytest.skip("Docker and curl are required for real Nginx route validation")
    if subprocess.run(["docker", "info"], check=False, capture_output=True).returncode:
        pytest.skip("Docker is not running")
    root, public = site
    public.chmod(0o755)
    build(tmp_path / "edge")
    container = f"minos-mobile-nginx-test-{uuid4().hex}"
    _ = subprocess.run(
        ["docker", "run", "--detach", "--rm", "--name", container]
        + ["--publish", "127.0.0.1::8080", "--add-host", "reference-api:127.0.0.1"]
        + ["--volume", f"{tmp_path / 'edge/nginx.conf'}:/etc/nginx/nginx.conf:ro"]
        + ["--volume", f"{tmp_path / 'edge'}:/usr/share/nginx/html:ro"]
        + ["--volume", f"{public}:/var/lib/minos/public:ro", _NGINX_IMAGE],
        check=True,
        capture_output=True,
        timeout=60,
    )
    try:
        shown = subprocess.run(
            ["docker", "port", container, "8080/tcp"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
        exercise_routes(int(shown.strip().rsplit(":", 1)[1]), root, keys, tmp_path)
    finally:
        _ = subprocess.run(
            ["docker", "stop", container], check=False, capture_output=True, timeout=30
        )


def exercise_routes(
    port: int, root: Path, keys: tuple[Path, Path], tmp_path: Path
) -> None:
    for _attempt in range(50):
        probe = subprocess.run(
            ["curl", "--silent", "--output", os.devnull, f"http://127.0.0.1:{port}/"],
            check=False,
        )
        if probe.returncode == 0:
            break
        time.sleep(0.1)
    names = ("release.json", "release.sig", "data.zip")
    for name in names:
        assert " 404 " in _ask(port, f"/mobile/v1/{name}")[0].splitlines()[0]
    path = package(tmp_path / "served.zip", keys[0], os.urandom(200_000))
    with zipfile.ZipFile(path) as source:
        database = source.read("minos.db")
        descriptor, signature = source.read("release.json"), source.read("release.sig")
    serve(root, tmp_path / "public", database)
    _ = release(root, path, database)
    for name, content, media in (
        ("release.json", descriptor, "application/json"),
        ("release.sig", signature, "application/octet-stream"),
        ("data.zip", path.read_bytes(), "application/zip"),
    ):
        head, body = _ask(port, f"/mobile/v1/{name}")
        assert " 200 " in head.splitlines()[0]
        assert body == content
        assert f"content-type: {media}" in head
        # Why: a withdrawn release must not live on in a shared cache.
        assert "cache-control: no-store" in head
    head, body = _ask(port, "/mobile/v1/data.zip", "--range", "150000-")
    assert " 206 " in head.splitlines()[0]
    assert body == path.read_bytes()[150_000:]
    for refused in (
        "/mobile/v1/data.zip?x=1",
        "/mobile/v1/",
        "/mobile/current/data.zip",
        "/mobile/v1/../current/data.zip",
        "/mobile/v1/manifest.json",
    ):
        assert " 404 " in _ask(port, refused)[0].splitlines()[0], refused
    posted, _ = _ask(port, "/mobile/v1/release.json", "--data", "x")
    assert " 405 " in posted.splitlines()[0]
    _ = call(root, "withdraw")
    for name in names:
        assert " 404 " in _ask(port, f"/mobile/v1/{name}")[0].splitlines()[0]
