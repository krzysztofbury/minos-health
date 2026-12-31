"""Temporary probe for issue 475. It fails on purpose to print what it measured."""

import http.client
import json
import shutil
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import pytest

from tests.unit import test_public_nginx as nginx

_SOCKET = Path("/var/run/docker.sock")


class _UnixConnection(http.client.HTTPConnection):
    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(60)
        self.sock.connect(str(_SOCKET))


def _api(method: str, path: str, body: bytes | None = None) -> tuple[int, bytes]:
    connection = _UnixConnection("localhost")
    try:
        headers = {"Content-Type": "application/json"} if body else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def _start(name: str, padding: int) -> None:
    spec = {
        "Image": nginx._NGINX_IMAGE,
        "HostConfig": {"AutoRemove": True},
        "Healthcheck": {
            "Test": ["CMD-SHELL", ": " + "x" * padding],
            "Interval": 3_600_000_000_000,
        },
    }
    status, body = _api(
        "POST", f"/containers/create?name={name}", json.dumps(spec).encode()
    )
    assert status == 201, (status, body[:300])
    status, body = _api("POST", f"/containers/{name}/start")
    assert status == 204, (status, body[:300])
    time.sleep(0.5)


def _round(padding: int) -> str:
    name = f"minos-probe-475-{uuid4().hex}"
    query = "/containers/json?filters=" + quote(json.dumps({"name": [name]}))
    _start(name, padding)
    status, _body = _api("POST", f"/containers/{name}/stop")
    returned = time.monotonic()
    first = json.loads(_api("GET", query)[1])
    remaining = first
    while remaining:
        time.sleep(0.005)
        remaining = json.loads(_api("GET", query)[1])
    gone_ms = (time.monotonic() - returned) * 1000
    state = first[0]["State"] if first else "-"
    return f"stop={status} first-list={state} gone-after={gone_ms:.0f}ms"


def test_probe_stop_then_list() -> None:
    if shutil.which("docker") is None or not _SOCKET.exists():
        pytest.skip("Docker is required")
    version = subprocess.run(
        ["docker", "version", "--format", "{{.Server.Version}}"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.strip()
    pull = subprocess.run(
        ["docker", "pull", nginx._NGINX_IMAGE],
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert pull.returncode == 0, pull.stderr
    plain = [_round(0) for _ in range(20)]
    padded = [_round(8_000_000) for _ in range(5)]

    name = f"minos-probe-475-{uuid4().hex}"
    _start(name, 8_000_000)
    old_order = subprocess.run(
        [
            "sh",
            "-c",
            'docker stop "$1" >/dev/null && docker ps --filter "name=$1" '
            '--format "{{.State}}"',
            "sh",
            name,
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    ).stdout.strip()
    nginx._wait_until_removed(name)

    helper_name = f"minos-probe-475-{uuid4().hex}"
    with nginx._removed_afterwards(helper_name):
        _start(helper_name, 8_000_000)

    report = [
        f"PROBE server={version}",
        f"PROBE plain config, running at first list: "
        f"{sum('first-list=running' in line for line in plain)}/{len(plain)}",
        *(f"PROBE padded {line}" for line in padded),
        f"PROBE CLI stop then ps printed: {old_order!r}",
        "PROBE new cleanup helper passed on a padded container",
    ]
    pytest.fail("\n".join(report), pytrace=False)
