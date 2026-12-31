import hashlib
import json
import shutil
import subprocess
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import final
from uuid import uuid4

import pytest

from minos.ingest.watchers.publication import (
    ImmutableGenerationPublisher,
    prepare_public_root,
)
from minos.ingest.watchers.publication.status import StatusProjectionWriter

ROOT = Path(__file__).parents[2]
_NGINX_IMAGE = (
    "docker.io/nginxinc/nginx-unprivileged@sha256:"
    "b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e"
)
_REMOVAL_LIMIT_S = 30.0


def test_nginx_exposes_only_the_exact_public_projection_endpoint() -> None:
    configuration = (
        ROOT / "infra" / "ansible" / "files" / "edge-nginx.conf"
    ).read_text()

    assert "location = /api/v1/provenance/rsk {" in configuration
    assert "root /var/lib/minos/public;" in configuration
    assert "try_files /current/api/v1/provenance/rsk.json =404;" in configuration
    assert "location = /api/v1/provenance/baw {" in configuration
    assert "root /var/lib/minos/public/baw;" in configuration
    assert "try_files /current/api/v1/provenance/baw.json =404;" in configuration
    assert "default_type application/json;" in configuration
    assert "add_header Cache-Control $minos_cache_control always;" in configuration
    cache_map = configuration.split("map $request_uri $minos_cache_route {", 1)[1]
    cache_map = cache_map.split("}", 1)[0]
    assert 'default "no-store";' in cache_map
    assert "provenance" not in cache_map
    # The edge never makes an API response cacheable; JGP and grouping-dictionary
    # API entries only pass the application's own header through (an empty
    # value adds nothing).
    api_entries = [line.strip() for line in cache_map.splitlines() if "api" in line]
    assert api_entries == [
        '~^/api/v1/jgp/ "upstream";',
        '~^/api/v1/grouping/dictionaries$ "upstream";',
    ]
    assert "img-src 'self' data:" in configuration
    assert (
        'add_header Cross-Origin-Opener-Policy "same-origin" always;' in configuration
    )
    assert 'add_header X-Content-Type-Options "nosniff" always;' in configuration
    assert "location = /api/v1/provenance/rsk.json" not in configuration


def test_nginx_exposes_the_status_projection_only_on_its_exact_path() -> None:
    configuration = (
        ROOT / "infra" / "ansible" / "files" / "edge-nginx.conf"
    ).read_text()
    block = configuration.split("location = /api/v1/status/sources {", 1)[1]
    block = block.split("\n        }\n", 1)[0]

    assert 'if ($request_uri != "/api/v1/status/sources") {' in block
    assert "root /var/lib/minos/public;" in block
    assert "try_files /status/sources.json =404;" in block
    assert "proxy_pass" not in block
    assert "alias" not in block
    cache_map = configuration.split("map $request_uri $minos_cache_route {", 1)[1]
    assert "status" not in cache_map.split("}", 1)[0]


def test_nginx_artifact_namespace_is_unconditionally_denied() -> None:
    configuration = (
        ROOT / "infra" / "ansible" / "files" / "edge-nginx.conf"
    ).read_text()
    block = configuration.split("location ^~ /api/v1/artifacts/ {", 1)[1].split("}", 1)[
        0
    ]

    assert "return 404;" in block
    assert "try_files" not in block
    assert "proxy_pass" not in block
    assert "alias" not in block
    assert 'if ($request_uri ~ "%") {' in configuration
    assert 'if ($request_uri ~ "//") {' in configuration
    assert 'if ($request_uri ~ "\\.\\.") {' in configuration
    assert 'if ($request_uri ~ "(^|/)\\.(/|$)") {' in configuration
    assert 'if ($request_uri ~* "^/api/v1/artifacts") {' in configuration
    assert 'if ($request_uri != "/api/v1/provenance/rsk") {' in configuration
    assert 'if ($request_uri != "/api/v1/provenance/baw") {' in configuration


def test_pinned_nginx_serves_only_canonical_public_route(tmp_path: Path) -> None:
    if shutil.which("docker") is None or shutil.which("curl") is None:
        pytest.skip("Docker and curl are required for real Nginx route validation")
    public_root = tmp_path / "public"
    prepare_public_root(public_root)
    projection = b'{"status":"ok"}'
    digest = hashlib.sha256(projection).hexdigest()
    manifest = json.dumps(
        {
            "projection_path": "api/v1/provenance/rsk.json",
            "projection_sha256": digest,
            "projection_size_bytes": len(projection),
            "redistribution": {"artifacts": [], "schema_version": 1},
            "schema_version": 1,
            "source": "RSK",
            "state_revision": 1,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    _ = ImmutableGenerationPublisher(public_root).publish(
        1,
        digest,
        {
            "manifest.json": manifest,
            "api/v1/provenance/rsk.json": projection,
        },
    )
    baw_root = public_root / "baw"
    prepare_public_root(baw_root)
    baw_projection = b'{"source":"BAW"}'
    baw_digest = hashlib.sha256(baw_projection).hexdigest()
    baw_manifest = json.dumps(
        {
            "projection_path": "api/v1/provenance/baw.json",
            "projection_sha256": baw_digest,
            "projection_size_bytes": len(baw_projection),
            "redistribution": {"artifacts": [], "schema_version": 1},
            "schema_version": 1,
            "source": "BAW",
            "state_revision": 2,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    _ = ImmutableGenerationPublisher(baw_root, source="BAW").publish(
        2,
        baw_digest,
        {"manifest.json": baw_manifest, "api/v1/provenance/baw.json": baw_projection},
    )
    status = b'{"format_version":1,"generated_at":"2026-12-15T04:00:31.000Z"}'
    StatusProjectionWriter(public_root).write(status)
    container = f"minos-public-nginx-test-{uuid4().hex}"
    with _removed_afterwards(container):
        started = subprocess.run(
            [
                "docker",
                "run",
                "--detach",
                "--rm",
                "--name",
                container,
                "--publish",
                "127.0.0.1::8080",
                "--volume",
                f"{ROOT / 'infra/ansible/files/edge-nginx.conf'}:/etc/nginx/nginx.conf:ro",
                "--volume",
                f"{public_root}:/var/lib/minos/public:ro",
                _NGINX_IMAGE,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert started.returncode == 0, started.stderr
        port_result = subprocess.run(
            ["docker", "port", container, "8080/tcp"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
        port = int(port_result.stdout.strip().rsplit(":", 1)[1])
        _wait_for_nginx(port)

        canonical = _curl(port, "/api/v1/provenance/rsk", "minoshealth.pl")
        assert canonical.endswith('{"status":"ok"}\nSTATUS:200')
        lowered = canonical.lower()
        assert "content-type: application/json" in lowered
        assert "cache-control: no-store" in lowered
        assert "cross-origin-opener-policy: same-origin" in lowered
        assert "x-content-type-options: nosniff" in lowered
        icon = _curl(port, "/favicon.svg", "minoshealth.pl")
        assert icon.endswith("</svg>\nSTATUS:200")
        assert "content-type: image/svg+xml" in icon.lower()
        favicon_fallback = _curl(port, "/favicon.ico", "minoshealth.pl")
        assert favicon_fallback.endswith("STATUS:308")
        assert (
            "location: https://minoshealth.pl/favicon.svg" in favicon_fallback.lower()
        )
        assert _curl(port, "/api/v1/provenance/baw", "minoshealth.pl").endswith(
            '{"source":"BAW"}\nSTATUS:200'
        )

        status_response = _curl(port, "/api/v1/status/sources", "minoshealth.pl")
        assert status_response.endswith(status.decode() + "\nSTATUS:200")
        assert "content-type: application/json" in status_response.lower()
        assert "cache-control: no-store" in status_response.lower()
        assert "x-content-type-options: nosniff" in status_response.lower()

        rejected = (
            "/api/v1/status/sources?x=1",
            "/api/v1/status/sources?",
            "/api/v1/status/sources.json",
            "/api/v1/status/sources/",
            "/api/v1/status/source",
            "/api/v1/status/sourcesx",
            "/api/v1/status",
            "/api/v1/status/",
            "/api/v1/status/./sources",
            "/api/v1/status/%73ources",
            "/status/sources.json",
            "/api/v1/provenance/rsk.json",
            "/api/v1/provenance/baw.json",
            "/api/v1/provenance/baw?alias=1",
            "/favicon.svg?alias=1",
            "/favicon.ico?alias=1",
            "/api/v1/./provenance/rsk",
            "/api/v1/provenance/./rsk",
            "/api/v1/provenance/rsk/.",
            "/api/v1/%2e/provenance/rsk",
            "/api/v1%2fprovenance/rsk",
            "/api//v1/provenance/rsk",
            "/api/v1/provenance/rsk?alias=1",
            "/api/v1/artifacts",
            "/api/v1/artifacts/not-a-digest",
            "/API/V1/ARTIFACTS/" + "A" * 64,
            "/api/v1/artifacts/../provenance/rsk",
            "/api/v1/artifacts/%2e%2e/provenance/rsk",
            "/api/v1/artif%61cts/../../",
        )
        for path in rejected:
            assert _curl(port, path, "minoshealth.pl").endswith("STATUS:404")
        # JGP routes pass the application's header through; the edge's own
        # refusals there have no upstream header and must still be no-store.
        for path in (
            "/jgp/2026-07-10?x=1",
            "/jgp/2026-07-10/A01/extra",
            "/jgp?x=1",
            "/api/v1/jgp/x",
        ):
            refused = _curl(port, path, "minoshealth.pl").lower()
            assert refused.endswith("status:404"), path
            assert refused.count("cache-control: no-store") == 1, path
        assert _curl(port, "/api/v1/provenance/rsk", "untrusted.invalid").endswith(
            "STATUS:404"
        )
        assert _curl(port, "/api/v1/provenance/rsk", "minoshealth.com").endswith(
            "STATUS:404"
        )


def _wait_for_nginx(port: int) -> None:
    for _attempt in range(50):
        response = _curl(port, "/healthz", "minoshealth.pl", timeout=2)
        if response.endswith("STATUS:200"):
            return
        time.sleep(0.1)
    raise AssertionError("pinned Nginx container did not become ready")


def _curl(port: int, path: str, host: str, *, timeout: int = 5) -> str:
    completed = subprocess.run(
        [
            "curl",
            "--path-as-is",
            "--silent",
            "--show-error",
            "--dump-header",
            "-",
            "--header",
            f"Host: {host}",
            "--write-out",
            "\nSTATUS:%{http_code}",
            f"http://127.0.0.1:{port}{path}",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return completed.stdout


@contextmanager
def _removed_afterwards(container: str) -> Generator[None]:
    try:
        yield
    except BaseException as error:
        try:
            stopped = _stop(container)
        except subprocess.TimeoutExpired as hung:
            error.add_note(f"docker stop also failed: {hung}")
        else:
            if stopped.returncode != 0:
                error.add_note(f"docker stop also failed: {stopped.stderr.strip()}")
        raise
    stopped = _stop(container)
    assert stopped.returncode == 0, f"docker stop failed: {stopped.stderr.strip()}"
    _wait_until_removed(container)


def _stop(container: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "stop", container],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _wait_until_removed(container: str) -> None:
    # Why: Docker before 28.3 can answer a stop before ps sees it (moby#50133).
    deadline = time.monotonic() + _REMOVAL_LIMIT_S
    while True:
        listed = subprocess.run(
            [
                "docker",
                "ps",
                "--all",
                "--filter",
                f"name={container}",
                "--format",
                "{{.Names}} {{.State}}",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
        if not listed:
            return
        assert time.monotonic() < deadline, (
            f"container left behind {_REMOVAL_LIMIT_S:g} s after docker stop: {listed}"
        )
        time.sleep(0.1)


@final
class _FakeDocker:
    """A container that `docker ps` goes on listing for some seconds after stop."""

    def __init__(
        self,
        *,
        listed_s: float,
        state: str = "running",
        stop_error: str = "",
        stop_hangs: bool = False,
        ps_error: str = "",
    ) -> None:
        self.listed_s = listed_s
        self.state = state
        self.stop_error = stop_error
        self.stop_hangs = stop_hangs
        self.ps_error = ps_error
        self.now = 0.0
        self.stopped: list[list[str]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(subprocess, "run", self.run)
        monkeypatch.setattr(time, "monotonic", lambda: self.now)
        monkeypatch.setattr(time, "sleep", self.sleep)

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def run(
        self, command: list[str], *, check: bool, **_options: object
    ) -> subprocess.CompletedProcess[str]:
        if command[1] == "stop":
            self.stopped.append(command[2:])
            if self.stop_hangs:
                raise subprocess.TimeoutExpired(command, 30)
            code = 1 if self.stop_error else 0
            return subprocess.CompletedProcess(command, code, "", self.stop_error)
        if self.ps_error:
            if check:
                raise subprocess.CalledProcessError(1, command, "", self.ps_error)
            return subprocess.CompletedProcess(command, 1, "", self.ps_error)
        visible = (
            self.now < self.listed_s
            and command[command.index("--filter") + 1] == "name=edge"
            and (self.state == "running" or "--all" in command)
        )
        listing = f"edge {self.state}\n"
        return subprocess.CompletedProcess(command, 0, listing if visible else "", "")


@pytest.mark.parametrize(
    ("state", "listed_s"), [("running", 0.0), ("running", 2.0), ("dead", 29.0)]
)
def test_a_container_that_takes_a_moment_to_disappear_passes(
    monkeypatch: pytest.MonkeyPatch, state: str, listed_s: float
) -> None:
    docker = _FakeDocker(listed_s=listed_s, state=state)
    docker.install(monkeypatch)

    with _removed_afterwards("edge"):
        pass

    assert docker.stopped == [["edge"]]
    assert listed_s <= docker.now < listed_s + 0.2


@pytest.mark.parametrize("state", ["running", "exited"])
def test_a_container_left_behind_fails_within_the_limit(
    monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    docker = _FakeDocker(listed_s=float("inf"), state=state)
    docker.install(monkeypatch)

    with (
        pytest.raises(AssertionError, match=f"left behind 30 s.*edge {state}"),
        _removed_afterwards("edge"),
    ):
        pass

    assert 30.0 <= docker.now < 30.2


def test_a_failed_docker_stop_is_reported_with_its_own_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docker = _FakeDocker(listed_s=float("inf"), stop_error="permission denied\n")
    docker.install(monkeypatch)

    with (
        pytest.raises(AssertionError, match="docker stop failed: permission denied"),
        _removed_afterwards("edge"),
    ):
        pass


def test_a_failed_docker_ps_does_not_pass_as_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    docker = _FakeDocker(listed_s=float("inf"), ps_error="daemon not reachable\n")
    docker.install(monkeypatch)

    with (
        pytest.raises(subprocess.CalledProcessError),
        _removed_afterwards("edge"),
    ):
        pass


@pytest.mark.parametrize(
    ("stop_error", "stop_hangs", "notes"),
    [
        ("", False, []),
        ("no such container\n", False, ["no such container"]),
        (
            "",
            True,
            ["Command '['docker', 'stop', 'edge']' timed out after 30 seconds"],
        ),
    ],
)
def test_a_failed_check_stays_the_error_and_still_stops_the_container(
    monkeypatch: pytest.MonkeyPatch,
    stop_error: str,
    stop_hangs: bool,
    notes: list[str],
) -> None:
    docker = _FakeDocker(
        listed_s=float("inf"), stop_error=stop_error, stop_hangs=stop_hangs
    )
    docker.install(monkeypatch)

    with (
        pytest.raises(AssertionError, match="edge served the wrong page") as raised,
        _removed_afterwards("edge"),
    ):
        raise AssertionError("edge served the wrong page")

    assert docker.stopped == [["edge"]]
    assert getattr(raised.value, "__notes__", []) == [
        f"docker stop also failed: {note}" for note in notes
    ]


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, pytest.fail.Exception])
def test_an_interrupted_check_still_stops_the_container(
    monkeypatch: pytest.MonkeyPatch, interruption: type[BaseException]
) -> None:
    docker = _FakeDocker(listed_s=float("inf"))
    docker.install(monkeypatch)

    with pytest.raises(interruption), _removed_afterwards("edge"):
        raise interruption

    assert docker.stopped == [["edge"]]
