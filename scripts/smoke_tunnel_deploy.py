"""Exercise tunnel-only activation, recovery and rollback with real Docker (#273).

The unit tests run the same host program against a fake Docker whose Compose
semantics the tests define. This smoke checks those semantics against Docker
Compose: an image change recreates only the tunnel, an unhealthy container on
unchanged configuration is left in place unless rollback forces recreation,
and every other service keeps its container. A configuration-only release
(#438) must reach a new container through the file bind mount, which a running
container never sees replaced. A stand-in image answers the cloudflared
commands, because the real healthcheck needs a connected tunnel; staging's
pull, platform, version and ingress checks stay with the real image.
"""

import argparse
import base64
import copy
import hashlib
import json
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import FrameType
from typing import cast

from scripts import deploy_tunnel, tunnel_host, validation_host
from scripts.deploy_validation import DeployError, parse_host_answer

ROOT = Path(__file__).resolve().parents[1]
STANDIN = ROOT / "tests/fixtures/cloudflared-standin"
VARIANTS = ("old", "new", "broken")
VERSION = "2026.10.4"
LIVE_CONFIG = b"tunnel: smoke\ningress:\n  - service: http_status:404\n"
UNREADY_CONFIG = b"tunnel: smoke\n# standin: unready\n" + LIVE_CONFIG[14:]
NEW_CONFIG = (
    b"tunnel: smoke\noriginRequest:\n  keepAliveTimeout: 10s\n" + LIVE_CONFIG[14:]
)


def terminate(_number: int, _frame: FrameType | None) -> None:
    raise SystemExit("tunnel deployment smoke interrupted")


def service(image: str) -> dict[str, object]:
    return {
        "image": image,
        "init": True,
        "user": tunnel_host.USER,
        "read_only": True,
        "network_mode": "none",
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
        "mem_limit": "96m",
        "pids_limit": 64,
        "command": tunnel_host.COMMAND,
        "tmpfs": ["/tmp:rw,noexec,nosuid,nodev,size=1m,uid=65532,gid=65532,mode=0700"],
        "healthcheck": {
            "test": [
                "CMD",
                "/usr/local/bin/cloudflared",
                *tunnel_host.COMMAND[:3],
                "ready",
            ],
            "interval": "1s",
            "timeout": "3s",
            "retries": 2,
        },
    }


def main(output: Path, tag: str) -> None:
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve()
    control = root / "control"
    # Bind mounts are read inside the container as 65532.
    control.mkdir(mode=0o755)
    control.chmod(0o755)
    images = {variant: f"{tag}:{variant}" for variant in VARIANTS}
    for variant, image in images.items():
        _ = subprocess.run(
            ["docker", "build", "--quiet", "--tag", image, "--build-arg",
             f"STANDIN_VARIANT={variant}", str(STANDIN)],
            check=True, timeout=300, capture_output=True,
        )  # fmt: skip
    mount = {
        "type": "bind",
        "source": str(control),
        "target": "/control",
        "read_only": True,
    }
    config = root / "cloudflared" / "config.yml"
    config.parent.mkdir(mode=0o755)
    _ = config.write_bytes(LIVE_CONFIG)
    config.chmod(0o644)
    config_mount = {
        "type": "bind",
        "source": str(config),
        "target": tunnel_host.CONFIG_TARGET,
        "read_only": True,
    }
    previous: dict[str, object] = {
        "services": {
            name: {**service(images["old"]), "volumes": [mount]}
            # One reference API colour beside the preserved services (#192).
            for name in ("cloudflared", *sorted(tunnel_host.PRESERVED), "reference-api")
        }
    }
    tunnel_host.service(previous)["volumes"] = [mount, config_mount]
    layout = validation_host.Layout(root, "minos-tunnel-smoke-" + uuid.uuid4().hex[:10])
    original = validation_host.canonical(previous)
    validation_host.write_private(layout.compose, original)
    prefix = [
        "docker",
        "compose",
        "--project-name",
        layout.project,
        "--file",
        str(layout.compose),
    ]

    def stage(
        candidate_image: str, marker: str, candidate_config: bytes = LIVE_CONFIG
    ) -> dict[str, object]:
        """Write the records `stage` would write, without pulling a registry image."""
        live_config = config.read_bytes()
        params: dict[str, object] = {
            # Records are keyed by the planned digest; the candidate Compose
            # names the local stand-in that the host actually runs.
            "image": "docker.io/cloudflare/cloudflared@sha256:" + marker * 64,
            "version": VERSION,
            "compose_sha256": hashlib.sha256(layout.compose.read_bytes()).hexdigest(),
            "config_sha256": hashlib.sha256(candidate_config).hexdigest(),
            "live_config_sha256": hashlib.sha256(live_config).hexdigest(),
            "root": str(root),
            "project": layout.project,
        }
        directory = tunnel_host.directory(layout, tunnel_host.planned(params))
        directory.mkdir(parents=True)
        candidate = copy.deepcopy(previous)
        tunnel_host.service(candidate)["image"] = candidate_image
        records = {
            "previous.json": layout.compose.read_bytes(),
            "candidate.json": validation_host.canonical(candidate),
            "baseline.json": validation_host.canonical(tunnel_host.baseline(layout)),
            tunnel_host.PREVIOUS_CONFIG: live_config,
            tunnel_host.CANDIDATE_CONFIG: candidate_config,
            "config-owner.json": validation_host.canonical(
                tunnel_host.ownership(config)
            ),
            "prepared.json": validation_host.canonical(params),
        }
        for name, content in records.items():
            validation_host.write_once(directory / name, content)
        return params

    def running_config() -> bytes:
        """The configuration the tunnel container actually reads."""
        container = subprocess.run(
            [*prefix, "ps", "--quiet", "cloudflared"],
            check=True, timeout=60, capture_output=True, text=True,
        ).stdout.strip()  # fmt: skip
        return subprocess.run(
            ["docker", "exec", container, "cat", tunnel_host.CONFIG_TARGET],
            check=True, timeout=60, capture_output=True,
        ).stdout  # fmt: skip

    def call(command: str, params: dict[str, object]) -> dict[str, object]:
        encoded = base64.urlsafe_b64encode(json.dumps(params).encode()).decode()
        result = subprocess.run(
            [sys.executable, "-", command, encoded],
            input=deploy_tunnel.program(),
            capture_output=True,
            timeout=600,
            check=False,
        )
        return parse_host_answer(result.stdout.decode(), command, result.returncode)

    def failure(command: str, params: dict[str, object]) -> dict[str, object]:
        try:
            answer = call(command, params)
        except DeployError as error:
            return error.details
        raise AssertionError(f"{command} unexpectedly succeeded: {answer}")

    try:
        started = time.monotonic()
        boot = subprocess.run(
            [*prefix, "up", "--detach", "--wait", "--wait-timeout", "60"],
            check=False, timeout=90, capture_output=True,
        )  # fmt: skip
        if boot.returncode:
            raise RuntimeError("stand-in services did not become healthy")
        preserved = tunnel_host.baseline(layout)

        # A broken candidate: Compose recreates the tunnel for the new image,
        # health fails, and the automatic rollback restores the old image.
        details = failure("activate", stage(images["broken"], "a"))
        assert details["recovery"] == {
            "preserved": True,
            "healthy": True,
            "image_matches": True,
        }, details
        assert layout.compose.read_bytes() == original
        assert tunnel_host.baseline(layout) == preserved

        # The automatic rollback fails too: the old image refuses to start ready.
        (control / "refuse-old").touch(mode=0o644)
        params = stage(images["broken"], "b")
        assert failure("activate", params)["recovery"] == {"restored": False}
        assert layout.compose.read_bytes() == original
        (control / "refuse-old").unlink()
        # The premise of rollback's --force-recreate: on unchanged
        # configuration Compose keeps the unhealthy container.
        try:
            tunnel_host.up(layout, root / "plain-up.json")
        except validation_host.HostError:
            pass
        else:
            raise AssertionError("Compose recreated an unchanged unhealthy container")
        rolled_back = call("rollback", params)
        assert rolled_back["event"] == "tunnel_rolled_back", rolled_back
        assert rolled_back["image_matches"] is True, rolled_back
        assert tunnel_host.baseline(layout) == preserved

        params = stage(images["new"], "c")
        activated = call("activate", params)
        assert activated["event"] == "tunnel_activated", activated
        assert activated["image"] == images["new"], activated
        assert tunnel_host.baseline(layout) == preserved
        assert call("rollback", params)["preserved"] is True
        assert layout.compose.read_bytes() == original
        assert tunnel_host.baseline(layout) == preserved

        # Why: a configuration-only release leaves Compose unchanged, so recovery must force it.
        details = failure("activate", stage(images["old"], "d", UNREADY_CONFIG))
        assert details["recovery"] == {
            "preserved": True,
            "healthy": True,
            "image_matches": True,
        }, details
        assert config.read_bytes() == LIVE_CONFIG
        assert running_config() == LIVE_CONFIG
        assert layout.compose.read_bytes() == original
        assert tunnel_host.baseline(layout) == preserved

        (control / "refuse-old").touch(mode=0o644)
        params = stage(images["old"], "e", UNREADY_CONFIG)
        assert failure("activate", params)["recovery"] == {"restored": False}
        assert config.read_bytes() == LIVE_CONFIG
        (control / "refuse-old").unlink()
        rolled_back = call("rollback", params)
        assert rolled_back["config_sha256"] == params["live_config_sha256"], rolled_back
        assert running_config() == LIVE_CONFIG
        assert tunnel_host.baseline(layout) == preserved

        params = stage(images["old"], "f", NEW_CONFIG)
        activated = call("activate", params)
        assert activated["config_sha256"] == params["config_sha256"], activated
        assert config.read_bytes() == NEW_CONFIG
        assert running_config() == NEW_CONFIG
        assert layout.compose.read_bytes() == original
        assert tunnel_host.baseline(layout) == preserved
        assert call("rollback", params)["preserved"] is True
        assert config.read_bytes() == LIVE_CONFIG
        assert running_config() == LIVE_CONFIG
        assert tunnel_host.baseline(layout) == preserved

        helper_base = next(
            line.split()[1]
            for line in (STANDIN / "Dockerfile").read_text().splitlines()
            if line.startswith("FROM ")
        )
        # Why: BuildKit caches FROM layers without populating the local image store that --pull never reads.
        _ = subprocess.run(
            ["docker", "pull", "-q", helper_base],
            check=True,
            timeout=120,
            capture_output=True,
        )
        metrics_compose = copy.deepcopy(previous)
        cast(dict[str, dict[str, object]], metrics_compose["services"])["watcher"][
            "image"
        ] = helper_base
        validation_host.write_private(
            layout.compose, validation_host.canonical(metrics_compose)
        )
        try:
            metrics = call(
                "tunnel-metrics", {"root": str(root), "project": layout.project}
            )
        finally:
            validation_host.write_private(layout.compose, original)
        assert metrics["event"] == "tunnel_metrics", metrics
        assert metrics["metrics"] == {
            "cloudflared_tunnel_ha_connections": 4,
            "cloudflared_tunnel_request_errors": 0,
            "cloudflared_tunnel_response_by_code": {"200": 7},
            "cloudflared_tunnel_total_requests": 7,
        }, metrics
        assert "standin.invalid" not in json.dumps(metrics)
        assert tunnel_host.baseline(layout) == preserved
        print(
            json.dumps(
                {
                    "failed_activation_recovery": "passed",
                    "failed_recovery_then_forced_rollback": "passed",
                    "unchanged_unhealthy_container_kept": "passed",
                    "activation_and_rollback": "passed",
                    "config_failed_activation_recovery": "passed",
                    "config_failed_recovery_then_rollback": "passed",
                    "config_activation_and_rollback": "passed",
                    "tunnel_metrics": "passed",
                    "preserved_containers": len(preserved),
                    "seconds": round(time.monotonic() - started, 2),
                }
            )
        )
    finally:
        _ = subprocess.run(
            [*prefix, "down", "--volumes", "--remove-orphans"],
            check=True, timeout=90, capture_output=True,
        )  # fmt: skip
        _ = subprocess.run(
            ["docker", "image", "rm", *images.values()],
            check=False, timeout=90, capture_output=True,
        )  # fmt: skip


def cli() -> None:
    _ = signal.signal(signal.SIGTERM, terminate)
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("output", type=Path)
    _ = parser.add_argument("--tag", default="minos-tunnel-standin")
    arguments = parser.parse_args()
    main(cast(Path, arguments.output), cast(str, arguments.tag))


if __name__ == "__main__":
    cli()
