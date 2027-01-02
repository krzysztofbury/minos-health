import base64
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import cast, override

import pytest

from scripts import deploy_tunnel, tunnel_config, tunnel_host, validation_host
from scripts.deploy_validation import DeployError, parse_host_answer
from tests.fixtures.fake_docker import service_config
from tests.fixtures.host_time import HANG_GUARD_S
from tests.unit.test_validation_deploy import ROOT, docker_state
from tests.unit.test_validation_deploy import site as site

OLD_TUNNEL = "docker.io/cloudflare/cloudflared@sha256:" + "8" * 64
NEW_TUNNEL = "docker.io/cloudflare/cloudflared@sha256:" + "9" * 64
VERSION = "2026.10.4"
LIVE_CONFIG = b"tunnel: live\ningress:\n  - service: http_status:404\n"
NEW_CONFIG = b"tunnel: live\noriginRequest:\n  keepAliveTimeout: 10s\n" + (
    b"ingress:\n  - service: http_status:404\n"
)


def sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def live_config(site: tuple[Path, Path, Path]) -> Path:
    return site[2] / "cloudflared" / "config.yml"


@pytest.fixture
def tunnel(site: tuple[Path, Path, Path]) -> tuple[Path, Path, Path]:
    """The validation host with all five reviewed services healthy."""
    root, _, base = site
    config = live_config(site)
    config.parent.mkdir()
    _ = config.write_bytes(LIVE_CONFIG)
    config.chmod(0o440)
    _, document = validation_host.load_compose(root / "compose.yaml")
    selected = tunnel_host.service(document)
    selected.update(
        image=OLD_TUNNEL,
        command=tunnel_host.COMMAND,
        user=tunnel_host.USER,
        volumes=[
            {
                "type": "bind",
                "source": str(config),
                "target": tunnel_host.CONFIG_TARGET,
                "read_only": True,
            }
        ],
    )
    _ = (root / "compose.yaml").write_bytes(validation_host.canonical(document))
    state = docker_state(site)
    containers = cast(dict[str, dict[str, object]], state["containers"])
    containers["cloudflared-0"] = {
        "service": "cloudflared",
        "image": "old-tunnel",
        "health": "healthy",
        "restarts": 0,
        "config": service_config(selected),
    }
    containers["uptime-kuma-0"] = {
        "service": "uptime-kuma",
        "image": "maintenance",
        "health": "healthy",
        "restarts": 0,
    }
    images = cast(dict[str, dict[str, object]], state["images"])
    images["old-tunnel"] = {"references": [OLD_TUNNEL], "size": 60, "revision": ""}
    cast(dict[str, str], state["registry"]).update({OLD_TUNNEL: "", NEW_TUNNEL: ""})
    state["cloudflared_version"] = VERSION
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    return site


def params(
    site: tuple[Path, Path, Path],
    image: str = NEW_TUNNEL,
    config: bytes = LIVE_CONFIG,
) -> dict[str, object]:
    root = site[0]
    return {
        "image": image,
        "version": VERSION,
        "compose_sha256": sha((root / "compose.yaml").read_bytes()),
        "config_sha256": sha(config),
        "live_config_sha256": sha(live_config(site).read_bytes()),
        "root": str(root),
    }


def call(
    site: tuple[Path, Path, Path],
    command: str,
    values: dict[str, object],
    config: bytes | None = None,
) -> dict[str, object]:
    base = site[2]
    payload = base64.urlsafe_b64encode(json.dumps(values).encode()).decode()
    result = subprocess.run(
        [sys.executable, "-", command, payload],
        input=deploy_tunnel.program(config),
        capture_output=True,
        timeout=HANG_GUARD_S,
        check=False,
        env={
            **os.environ,
            "PATH": f"{base / 'bin'}:{os.environ['PATH']}",
            "FAKE_DOCKER_STATE": str(base / "docker-state.json"),
        },
    )
    return parse_host_answer(result.stdout.decode(), command, result.returncode)


def others(site: tuple[Path, Path, Path]) -> dict[str, dict[str, object]]:
    containers = cast(dict[str, dict[str, object]], docker_state(site)["containers"])
    return {
        key: row for key, row in containers.items() if row["service"] != "cloudflared"
    }


def tunnels(site: tuple[Path, Path, Path]) -> list[dict[str, object]]:
    containers = cast(dict[str, dict[str, object]], docker_state(site)["containers"])
    return [row for row in containers.values() if row["service"] == "cloudflared"]


def ups(site: tuple[Path, Path, Path]) -> list[list[str]]:
    return [
        args
        for args in cast(list[list[str]], docker_state(site)["calls"])
        if "up" in args
    ]


def test_only_the_tunnel_image_changes_and_rollback_restores_the_bytes(
    tunnel: tuple[Path, Path, Path],
) -> None:
    compose = tunnel[0] / "compose.yaml"
    original = compose.read_bytes()
    before = others(tunnel)
    values = params(tunnel)
    assert call(tunnel, "stage", values, LIVE_CONFIG)["event"] == "tunnel_staged"
    assert call(tunnel, "stage", values, LIVE_CONFIG)["event"] == "tunnel_staged"
    assert compose.read_bytes() == original
    runs = [
        args
        for args in cast(list[list[str]], docker_state(tunnel)["calls"])
        if args[0] == "run"
    ]
    assert runs and all(
        {"--read-only", "--rm"} <= set(args)
        and args[args.index("--network") + 1] == "none"
        and args[args.index("--user") + 1] == tunnel_host.USER
        and NEW_TUNNEL in args
        for args in runs
    )
    activated = call(tunnel, "activate", values)
    assert activated == {
        "event": "tunnel_activated",
        "image": NEW_TUNNEL,
        "version": VERSION,
        "config_sha256": sha(LIVE_CONFIG),
        "preserved": True,
        "healthy": True,
        "image_matches": True,
    }
    assert live_config(tunnel).read_bytes() == LIVE_CONFIG
    expected = cast(dict[str, object], json.loads(original))
    tunnel_host.service(expected)["image"] = NEW_TUNNEL
    assert json.loads(compose.read_bytes()) == expected
    assert others(tunnel) == before
    assert all(
        args[-1] == "cloudflared" and "--no-deps" in args and "--wait" in args
        for args in ups(tunnel)
    )
    assert call(tunnel, "rollback", values)["event"] == "tunnel_rolled_back"
    assert compose.read_bytes() == original
    assert others(tunnel) == before


@pytest.mark.parametrize(
    "change",
    [
        "version",
        "platform",
        "ingress",
        "compose",
        "unhealthy",
        "candidate",
        "missing",
        "live-config",
        "nothing",
    ],
)
def test_staging_refuses_before_any_live_change(
    tunnel: tuple[Path, Path, Path], change: str
) -> None:
    values = params(tunnel, config=NEW_CONFIG)
    candidate: bytes | None = NEW_CONFIG
    state = docker_state(tunnel)
    containers = cast(dict[str, dict[str, object]], state["containers"])
    if change == "version":
        state["cloudflared_version"] = "2026.9.1"
    elif change == "platform":
        state["platform"] = "linux/arm64"
    elif change == "ingress":
        state["invalid_ingress"] = True
    elif change == "compose":
        values["compose_sha256"] = "0" * 64
    elif change == "candidate":
        candidate = LIVE_CONFIG
    elif change == "missing":
        candidate = None
    elif change == "live-config":
        values["live_config_sha256"] = sha(NEW_CONFIG)
    elif change == "nothing":
        values = params(tunnel, image=OLD_TUNNEL)
        candidate = LIVE_CONFIG
    else:
        containers["edge-0"]["health"] = "unhealthy"
    _ = (tunnel[2] / "docker-state.json").write_text(json.dumps(state))
    original = (tunnel[0] / "compose.yaml").read_bytes()
    with pytest.raises(DeployError):
        _ = call(tunnel, "stage", values, candidate)
    assert (tunnel[0] / "compose.yaml").read_bytes() == original
    assert live_config(tunnel).read_bytes() == LIVE_CONFIG
    stage = tunnel_host.directory(
        validation_host.Layout(tunnel[0], "minos"), tunnel_host.planned(values)
    )
    assert not (stage / "prepared.json").exists()
    assert not ups(tunnel)
    with pytest.raises(DeployError):
        _ = call(tunnel, "activate", values)
    assert not ups(tunnel)


def test_failed_activation_restores_the_previous_tunnel(
    tunnel: tuple[Path, Path, Path],
) -> None:
    original = (tunnel[0] / "compose.yaml").read_bytes()
    values = params(tunnel)
    _ = call(tunnel, "stage", values, LIVE_CONFIG)
    state = docker_state(tunnel)
    state["fail_after_cloudflared"] = 1
    _ = (tunnel[2] / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="tunnel activation failed") as failure:
        _ = call(tunnel, "activate", values)
    assert failure.value.details["recovery"] == {
        "preserved": True,
        "healthy": True,
        "image_matches": True,
    }
    assert (tunnel[0] / "compose.yaml").read_bytes() == original


def test_failed_automatic_rollback_leaves_explicit_rollback_possible(
    tunnel: tuple[Path, Path, Path],
) -> None:
    original = (tunnel[0] / "compose.yaml").read_bytes()
    values = params(tunnel)
    _ = call(tunnel, "stage", values, LIVE_CONFIG)
    state = docker_state(tunnel)
    state["fail_after_cloudflared"] = 2
    _ = (tunnel[2] / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="tunnel activation failed") as failure:
        _ = call(tunnel, "activate", values)
    assert failure.value.details["recovery"] == {"restored": False}
    assert (tunnel[0] / "compose.yaml").read_bytes() == original
    assert call(tunnel, "rollback", values)["image_matches"] is True


def test_rollback_is_judged_against_services_as_they_run_now(
    tunnel: tuple[Path, Path, Path],
) -> None:
    original = (tunnel[0] / "compose.yaml").read_bytes()
    values = params(tunnel)
    _ = call(tunnel, "stage", values, LIVE_CONFIG)
    _ = call(tunnel, "activate", values)
    state = docker_state(tunnel)
    cast(dict[str, dict[str, object]], state["containers"])["watcher-0"]["restarts"] = 3
    _ = (tunnel[2] / "docker-state.json").write_text(json.dumps(state))
    assert call(tunnel, "rollback", values)["preserved"] is True
    assert (tunnel[0] / "compose.yaml").read_bytes() == original


def test_activation_refuses_a_changed_preserved_service_before_up(
    tunnel: tuple[Path, Path, Path],
) -> None:
    values = params(tunnel)
    _ = call(tunnel, "stage", values, LIVE_CONFIG)
    state = docker_state(tunnel)
    cast(dict[str, dict[str, object]], state["containers"])["edge-0"]["restarts"] = 1
    _ = (tunnel[2] / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="preserved services changed"):
        _ = call(tunnel, "activate", values)
    assert not ups(tunnel)


def test_a_configuration_only_release_recreates_only_the_tunnel_and_rolls_back(
    tunnel: tuple[Path, Path, Path],
) -> None:
    compose = tunnel[0] / "compose.yaml"
    original = compose.read_bytes()
    config = live_config(tunnel)
    owner = tunnel_host.ownership(config)
    before = others(tunnel)
    values = params(tunnel, image=OLD_TUNNEL, config=NEW_CONFIG)
    staged = call(tunnel, "stage", values, NEW_CONFIG)
    assert staged["config_changes"] is True
    assert docker_state(tunnel)["validated"] == sha(NEW_CONFIG)
    assert config.read_bytes() == LIVE_CONFIG
    activated = call(tunnel, "activate", values)
    assert activated["event"] == "tunnel_activated"
    assert activated["config_sha256"] == sha(NEW_CONFIG)
    assert config.read_bytes() == NEW_CONFIG
    assert tunnel_host.ownership(config) == owner
    assert compose.read_bytes() == original
    assert [row["mounted"] for row in tunnels(tunnel)] == [sha(NEW_CONFIG)]
    assert others(tunnel) == before
    assert ups(tunnel) and all(
        args[-1] == "cloudflared" and "--force-recreate" in args for args in ups(tunnel)
    )
    rolled_back = call(tunnel, "rollback", values)
    assert rolled_back["config_sha256"] == sha(LIVE_CONFIG)
    assert config.read_bytes() == LIVE_CONFIG
    assert tunnel_host.ownership(config) == owner
    assert [row["mounted"] for row in tunnels(tunnel)] == [sha(LIVE_CONFIG)]
    assert others(tunnel) == before


@pytest.mark.parametrize("failures", [1, 2])
def test_a_failed_configuration_activation_restores_the_previous_bytes(
    tunnel: tuple[Path, Path, Path], failures: int
) -> None:
    config = live_config(tunnel)
    values = params(tunnel, image=OLD_TUNNEL, config=NEW_CONFIG)
    _ = call(tunnel, "stage", values, NEW_CONFIG)
    state = docker_state(tunnel)
    state["fail_after_cloudflared"] = failures
    _ = (tunnel[2] / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="tunnel activation failed") as failure:
        _ = call(tunnel, "activate", values)
    assert config.read_bytes() == LIVE_CONFIG
    if failures == 1:
        assert failure.value.details["recovery"] == {
            "preserved": True,
            "healthy": True,
            "image_matches": True,
        }
    else:
        assert failure.value.details["recovery"] == {"restored": False}
        assert call(tunnel, "rollback", values)["healthy"] is True
    assert [row["mounted"] for row in tunnels(tunnel)] == [sha(LIVE_CONFIG)]


@pytest.mark.parametrize("change", ["content", "mode"])
def test_activation_refuses_a_live_configuration_changed_since_staging(
    tunnel: tuple[Path, Path, Path], change: str
) -> None:
    config = live_config(tunnel)
    values = params(tunnel, image=OLD_TUNNEL, config=NEW_CONFIG)
    _ = call(tunnel, "stage", values, NEW_CONFIG)
    config.chmod(0o640)
    if change == "content":
        _ = config.write_bytes(b"tunnel: edited\n")
    else:
        config.chmod(0o444)
    edited = config.read_bytes()
    with pytest.raises(DeployError, match="since staging|inspect before activation"):
        _ = call(tunnel, "activate", values)
    assert config.read_bytes() == edited
    assert not ups(tunnel)


def test_rollback_refuses_an_unrelated_live_configuration(
    tunnel: tuple[Path, Path, Path],
) -> None:
    config = live_config(tunnel)
    values = params(tunnel, image=OLD_TUNNEL, config=NEW_CONFIG)
    _ = call(tunnel, "stage", values, NEW_CONFIG)
    _ = call(tunnel, "activate", values)
    config.chmod(0o640)
    _ = config.write_bytes(b"tunnel: edited\n")
    with pytest.raises(DeployError, match="rollback refused"):
        _ = call(tunnel, "rollback", values)
    assert config.read_bytes() == b"tunnel: edited\n"


@pytest.mark.parametrize("public_status", [False, True])
def test_the_release_renders_the_reviewed_template_with_the_status_route(
    public_status: bool,
) -> None:
    template = (ROOT / tunnel_config.TEMPLATE).read_text()
    tunnel_id = "11111111-2222-3333-4444-555555555555"
    rendered = tunnel_config.render(template, tunnel_id, public_status).decode()
    assert rendered.startswith(f"tunnel: {tunnel_id}\n")
    assert ("hostname: status.minoshealth.pl\n" in rendered) is public_status
    assert "{" not in rendered and rendered.endswith("http_status:404\n")


@pytest.mark.parametrize(
    "template",
    [
        "tunnel: {{ other }}\n",
        "{% if uptime_kuma_public_status_enabled | bool %}\nx\n",
        "{% endif %}\n",
        "  {% if uptime_kuma_public_status_enabled | bool %}\nx\n{% endif %}\n",
        "{# note #}\n",
    ],
)
def test_the_renderer_refuses_constructs_ansible_would_render_differently(
    template: str,
) -> None:
    with pytest.raises(tunnel_config.TemplateError):
        _ = tunnel_config.render(template, "11111111-2222-3333-4444-555555555555", True)


@pytest.mark.parametrize("changed", ["none", "push", "main", "digest", "ci", "pr"])
def test_plan_binds_the_digest_to_the_pin_on_remote_main(
    monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    template = (ROOT / deploy_tunnel.TEMPLATE).read_text()
    pinned = re.search(
        r"docker\.io/cloudflare/cloudflared@sha256:[0-9a-f]{64}", template
    )
    assert pinned is not None
    head = "a" * 40

    def run(arguments: list[str], **_: object) -> str:
        if arguments[1] == "ls-remote":
            return ("b" * 40 if changed == "main" else head) + "\trefs/heads/main\n"
        if arguments[1] == "show":
            assert arguments[2] == f"{head}:{deploy_tunnel.TEMPLATE}"
            return template
        if arguments[:2] == ["gh", "run"]:
            assert arguments[arguments.index("--commit") + 1] == head
            event = {"push": "push", "pr": "pull_request"}.get(
                changed, "workflow_dispatch"
            )
            failed = {"conclusion": "failure", "event": "workflow_dispatch"}
            passed = {"conclusion": "success", "event": event}
            return json.dumps([failed] if changed == "ci" else [failed, passed])
        return ""

    monkeypatch.setattr(deploy_tunnel, "run", run)
    image = NEW_TUNNEL if changed == "digest" else pinned.group(0)
    if changed in ("none", "push"):
        deploy_tunnel.reviewed(head, f"    image: {image}\n")
    else:
        with pytest.raises(DeployError):
            deploy_tunnel.reviewed(head, f"    image: {image}\n")


# Dependabot updates only the Dockerfile that names each image; these files
# pin the same digest and change in the same PR (#273).
PINNED = (
    deploy_tunnel.TEMPLATE,
    "infra/ansible/site.yml",
    "infra/ansible/uptime-kuma-bootstrap.compose.yml",
    ".github/workflows/ci.yml",
)


def digests(image: str, path: str) -> set[str]:
    pattern = re.escape(image) + r"(?::[\w.-]+)?@sha256:([0-9a-f]{64})"
    found: list[str] = re.findall(pattern, (ROOT / path).read_text())
    return set(found)


@pytest.mark.parametrize(
    ("image", "stub"),
    [
        ("docker.io/cloudflare/cloudflared", "packaging/runtime-pins/Dockerfile"),
        (
            "docker.io/nginxinc/nginx-unprivileged",
            "packaging/validation-edge/Dockerfile",
        ),
        # site.yml also matches the bare name in Docker's RepoDigests.
        ("louislam/uptime-kuma", "packaging/runtime-pins/Dockerfile"),
    ],
)
def test_infrastructure_pins_follow_the_dependabot_stub(image: str, stub: str) -> None:
    source = digests(image, stub)
    assert len(source) == 1
    found = {path: digests(image, path) for path in PINNED}
    assert any(found.values())
    assert {path: pins for path, pins in found.items() if pins - source} == {}


def test_plan_takes_revision_and_image_from_remote_main(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    head = "a" * 40
    pinned = "docker.io/cloudflare/cloudflared@sha256:" + "7" * 64
    tunnel_id = "11111111-2222-3333-4444-555555555555"
    template = "tunnel: {{ cloudflared_tunnel_id }}\n"

    def run(arguments: list[str], **_: object) -> str:
        if arguments[1] == "ls-remote":
            return head + "\trefs/heads/main\n"
        if arguments[1] == "show":
            if arguments[2] == f"{head}:{tunnel_config.TEMPLATE}":
                return template
            assert arguments[2] == f"{head}:{deploy_tunnel.TEMPLATE}"
            return f"  cloudflared:\n    image: {pinned}\n"
        if arguments[:2] == ["gh", "run"]:
            return json.dumps([{"conclusion": "success", "event": "push"}])
        return ""

    class Inspecting:
        def call(
            self, command: str, _params: dict[str, object], *, program: bytes
        ) -> dict[str, object]:
            assert command == "tunnel-inspect" and b"tunnel.CANDIDATE = None" in program
            return {
                "compose_sha256": "c" * 64,
                "live_config_sha256": "d" * 64,
                "image": pinned,
            }

    host_vars = tmp_path / "host_vars.yml"
    _ = host_vars.write_text(f'cloudflared_tunnel_id: "{tunnel_id}"\n')
    monkeypatch.setattr(deploy_tunnel, "HOST_VARS", host_vars)
    monkeypatch.setattr(deploy_tunnel, "run", run)
    monkeypatch.setattr(deploy_tunnel, "Host", Inspecting)
    path = tmp_path / "plan.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["deploy_tunnel", "plan", "--plan", str(path), "--version", VERSION,
         "--public-status"],
    )  # fmt: skip
    deploy_tunnel.main()
    plan = deploy_tunnel.TunnelPlan.model_validate_json(path.read_bytes())
    assert (plan.revision, plan.image) == (head, pinned)
    assert plan.config_sha256 == sha(f"tunnel: {tunnel_id}\n".encode())
    assert (plan.live_config_sha256, plan.public_status) == ("d" * 64, True)
    printed = cast(dict[str, object], json.loads(capsys.readouterr().out))
    assert printed["revision"] == head and printed["image"] == pinned
    assert (printed["config_changes"], printed["image_changes"]) == (True, False)


def test_tunnel_inspect_reports_the_live_hashes_and_image_and_changes_nothing(
    tunnel: tuple[Path, Path, Path],
) -> None:
    root = tunnel[0]
    files = sorted(path for path in root.rglob("*") if path.is_file())
    compose = (root / "compose.yaml").read_bytes()
    assert sha(compose) != sha(LIVE_CONFIG)

    facts = call(tunnel, "tunnel-inspect", {"root": str(root)})

    assert facts["live_config_sha256"] == sha(LIVE_CONFIG)
    assert facts["compose_sha256"] == sha(compose)
    assert facts["image"] == OLD_TUNNEL
    assert sorted(path for path in root.rglob("*") if path.is_file()) == files
    assert not (root / "tunnel-stage").exists()
    assert (root / "compose.yaml").read_bytes() == compose
    assert live_config(tunnel).read_bytes() == LIVE_CONFIG
    assert ups(tunnel) == []


def test_plan_refuses_without_a_public_status_choice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Untouched:
        def call(self, *_: object, **_kwargs: object) -> dict[str, object]:
            raise AssertionError("the host must not be asked")

    path = tmp_path / "plan.json"
    monkeypatch.setattr(deploy_tunnel, "Host", Untouched)
    monkeypatch.setattr(deploy_tunnel, "remote_main", lambda: "a" * 40)
    monkeypatch.setattr(
        sys, "argv", ["deploy_tunnel", "plan", "--plan", str(path), "--version", VERSION]
    )  # fmt: skip
    with pytest.raises(SystemExit):
        deploy_tunnel.main()
    assert "--public-status" in capsys.readouterr().out
    assert not path.exists()


def test_stage_refuses_when_the_rerendered_bytes_differ_from_the_plan(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    class Untouched:
        def call(self, *_: object, **_kwargs: object) -> dict[str, object]:
            raise AssertionError("the host must not be asked")

    plan = deploy_tunnel.TunnelPlan(
        revision="a" * 40,
        image=NEW_TUNNEL,
        version=VERSION,
        compose_sha256="c" * 64,
        public_status=True,
        config_sha256=sha(NEW_CONFIG),
        live_config_sha256=sha(LIVE_CONFIG),
    )
    path = tmp_path / "plan.json"
    _ = path.write_text(plan.model_dump_json())
    monkeypatch.setattr(deploy_tunnel, "Host", Untouched)

    def reviewed(_revision: str, _pin: str) -> None:
        return None

    def configuration(_revision: str, _public_status: bool) -> bytes:
        return LIVE_CONFIG

    monkeypatch.setattr(deploy_tunnel, "reviewed", reviewed)
    monkeypatch.setattr(deploy_tunnel, "configuration", configuration)
    monkeypatch.setattr(sys, "argv", ["deploy_tunnel", "stage", "--plan", str(path)])
    with pytest.raises(SystemExit):
        deploy_tunnel.main()
    assert "differs from the plan" in capsys.readouterr().out


SAMPLE_METRICS = """# HELP cloudflared_tunnel_total_requests Amount of requests proxied through all the tunnels
# TYPE cloudflared_tunnel_total_requests counter
cloudflared_tunnel_total_requests 142
# HELP cloudflared_tunnel_request_errors Count of error proxying to origin
# TYPE cloudflared_tunnel_request_errors counter
cloudflared_tunnel_request_errors 2
# HELP cloudflared_tunnel_response_by_code Count of responses by status code
# TYPE cloudflared_tunnel_response_by_code counter
cloudflared_tunnel_response_by_code{status_code="200"} 135
cloudflared_tunnel_response_by_code{status_code="502"} 5
# HELP cloudflared_tunnel_ha_connections Number of active ha connections
# TYPE cloudflared_tunnel_ha_connections gauge
cloudflared_tunnel_ha_connections 4
# HELP cloudflared_tunnel_concurrent_requests_per_tunnel Concurrent requests proxied through each tunnel
# TYPE cloudflared_tunnel_concurrent_requests_per_tunnel gauge
cloudflared_tunnel_concurrent_requests_per_tunnel 1
# HELP cloudflared_proxy_connect_streams_errors Total count of failure to establish and acknowledge connections
# TYPE cloudflared_proxy_connect_streams_errors counter
cloudflared_proxy_connect_streams_errors 0
# HELP cloudflared_tunnel_region_change_restarts_total Restarts on region change
# TYPE cloudflared_tunnel_region_change_restarts_total counter
cloudflared_tunnel_region_change_restarts_total 0
# HELP cloudflared_tunnel_timer_retries Retries
# TYPE cloudflared_tunnel_timer_retries counter
cloudflared_tunnel_timer_retries 3
cloudflared_tunnel_server_locations{connection_id="0",edge_location="waw01"} 1
build_info{goversion="go1.27.5",hostname="internal.example.invalid"} 1
go_gc_duration_seconds_sum NaN
"""


def test_metrics_returns_only_allowlisted_counters_without_writing_to_host(
    tunnel: tuple[Path, Path, Path],
) -> None:
    root, _, base = tunnel
    before_root = sorted(str(p.relative_to(root)) for p in root.rglob("*"))
    before_compose = (root / "compose.yaml").read_bytes()
    before_config = live_config(tunnel).read_bytes()
    state = docker_state(tunnel)
    state["cloudflared_metrics"] = SAMPLE_METRICS
    _ = (base / "docker-state.json").write_text(json.dumps(state))

    result = call(tunnel, "tunnel-metrics", {"root": str(root)})

    assert result == {
        "event": "tunnel_metrics",
        "container_id": "cloudflared-0",
        "restarts": 0,
        "health": "healthy",
        "metrics": {
            "cloudflared_proxy_connect_streams_errors": 0,
            "cloudflared_tunnel_concurrent_requests_per_tunnel": 1,
            "cloudflared_tunnel_ha_connections": 4,
            "cloudflared_tunnel_region_change_restarts_total": 0,
            "cloudflared_tunnel_request_errors": 2,
            "cloudflared_tunnel_response_by_code": {"200": 135, "502": 5},
            "cloudflared_tunnel_timer_retries": 3,
            "cloudflared_tunnel_total_requests": 142,
        },
    }
    serialized = json.dumps(result)
    assert "internal.example.invalid" not in serialized
    assert "waw01" not in serialized
    assert "build_info" not in serialized
    assert sorted(str(p.relative_to(root)) for p in root.rglob("*")) == before_root
    assert not (root / ".validation-deploy.lock").exists()
    assert (root / "compose.yaml").read_bytes() == before_compose
    assert live_config(tunnel).read_bytes() == before_config

    run_calls = [
        entry
        for entry in cast(list[list[str]], docker_state(tunnel)["calls"])
        if entry[:2] == ["run", "--rm"]
    ]
    assert len(run_calls) == 1
    helper = run_calls[0]
    assert helper[:15] == [
        "run",
        "--rm",
        "--pull",
        "never",
        "--network",
        "container:cloudflared-0",
        "--read-only",
        "--user",
        tunnel_host.USER,
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--memory",
        "32m",
    ]
    assert "--pids-limit" in helper and helper[helper.index("--pids-limit") + 1] == "16"
    assert (
        "--entrypoint" in helper
        and helper[helper.index("--entrypoint") + 1] == "/usr/local/bin/python"
    )
    assert "@sha256:" in helper[-3]
    assert "HTTPConnection('127.0.0.1', 2000" in helper[-1]
    assert "signal.alarm(" in helper[-1]


def test_metrics_refuses_failed_fetch_stopped_tunnel_and_unpinned_helper(
    tunnel: tuple[Path, Path, Path],
) -> None:
    root, _, base = tunnel
    state = docker_state(tunnel)
    state["fail_metrics"] = True
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="docker run failed"):
        _ = call(tunnel, "tunnel-metrics", {"root": str(root)})

    state = docker_state(tunnel)
    state["fail_metrics"] = False
    cast(dict[str, dict[str, object]], state["containers"])["cloudflared-0"][
        "health"
    ] = "exited"
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="not running"):
        _ = call(tunnel, "tunnel-metrics", {"root": str(root)})

    state = docker_state(tunnel)
    cast(dict[str, dict[str, object]], state["containers"])["cloudflared-0"][
        "health"
    ] = "healthy"
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    _, document = validation_host.load_compose(root / "compose.yaml")
    cast(dict[str, dict[str, object]], document["services"])["watcher"]["image"] = (
        "ghcr.io/krzysztofbury/minos-health-watcher:latest"
    )
    _ = (root / "compose.yaml").write_bytes(validation_host.canonical(document))
    with pytest.raises(DeployError, match="pinned by digest"):
        _ = call(tunnel, "tunnel-metrics", {"root": str(root)})


def test_metrics_refuses_timed_out_fetch(
    tunnel: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _, base = tunnel
    state = docker_state(tunnel)
    state["timeout_metrics"] = 2
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    monkeypatch.setenv("PATH", f"{base / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(base / "docker-state.json"))
    monkeypatch.setattr(tunnel_host, "METRICS_TIMEOUT_S", 0.2)

    with pytest.raises(validation_host.HostError, match="timed out"):
        _ = tunnel_host.metrics(validation_host.Layout(root, "minos"), {})


@pytest.mark.parametrize(
    "bad_body",
    [
        "",
        "# only a comment\n",
        "<html><body>502 Bad Gateway</body></html>\n",
        'cloudflared_tunnel_request_errors{host="secret.example"} 1\n',
        'cloudflared_tunnel_response_by_code{status_code="200",host="secret"} 1\n',
        'cloudflared_tunnel_response_by_code{status_code="ok"} 1\n',
        "cloudflared_tunnel_response_by_code 1\n",
        "cloudflared_tunnel_request_errors 1\ncloudflared_tunnel_request_errors 2\n",
        'cloudflared_tunnel_response_by_code{status_code="200"} 1\ncloudflared_tunnel_response_by_code{status_code="200"} 2\n',
        "cloudflared_tunnel_request_errors NaN\n",
        "cloudflared_tunnel_request_errors +Inf\n",
        "cloudflared_tunnel_request_errors -Inf\n",
        "a " + "0" * (tunnel_host.MAX_METRICS_BYTES + 1) + "\n",
        "cloudflared_tunnel_total_requests 1\n" * (tunnel_host.MAX_METRICS_LINES + 1),
    ],
)
def test_parse_metrics_rejects_malformed_or_unexpected_labels(bad_body: str) -> None:
    with pytest.raises(validation_host.HostError):
        _ = tunnel_host.parse_metrics(bad_body)


def test_metrics_fetch_code_enforces_200_no_redirect_and_byte_bound() -> None:
    import http.server
    import threading

    responses: dict[str, tuple[int, bytes, dict[str, str]]] = {
        "ok": (200, b"cloudflared_tunnel_total_requests 9\n", {}),
        "redirect": (302, b"", {"Location": "http://127.0.0.1:9/other"}),
        "error": (500, b"boom", {}),
        "oversized": (200, b"x" * (tunnel_host.MAX_METRICS_BYTES + 10), {}),
    }
    mode = ["ok"]

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status_code, body, headers = responses[mode[0]]
            self.send_response(status_code)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            _ = self.wfile.write(body)

        @override
        def log_message(self, format: str, *args: object) -> None:
            del format, args

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    script = tunnel_host.METRICS_FETCH_CODE.replace("2000", str(port))
    try:
        ok = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            timeout=10,
            check=False,
        )
        assert ok.returncode == 0
        assert ok.stdout == b"cloudflared_tunnel_total_requests 9\n"

        mode[0] = "redirect"
        redirect = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            timeout=10,
            check=False,
        )
        assert redirect.returncode == 3

        mode[0] = "error"
        error = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            timeout=10,
            check=False,
        )
        assert error.returncode == 3

        mode[0] = "oversized"
        oversized = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            timeout=10,
            check=False,
        )
        assert oversized.returncode == 2
    finally:
        server.shutdown()
        server.server_close()


def test_non_metrics_cli_command_requires_plan_before_touching_host(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Untouched:
        def __init__(self) -> None:
            raise AssertionError("Host must not be constructed before --plan check")

    monkeypatch.setattr(deploy_tunnel, "Host", Untouched)
    monkeypatch.setattr(sys, "argv", ["deploy_tunnel", "plan"])
    with pytest.raises(SystemExit) as exited:
        deploy_tunnel.main()
    assert exited.value.code == 2
    assert "plan needs --plan" in capsys.readouterr().out


def test_deploy_tunnel_cli_metrics_runs_without_plan(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen: list[tuple[str, dict[str, object]]] = []

    class StubHost:
        def call(
            self,
            command: str,
            params: dict[str, object],
            *,
            program: bytes | None = None,
        ) -> dict[str, object]:
            assert program is not None and b"tunnel-metrics" in program
            seen.append((command, params))
            return {"event": "tunnel_metrics", "metrics": {}}

    monkeypatch.setattr(deploy_tunnel, "Host", StubHost)
    monkeypatch.setattr(sys, "argv", ["deploy_tunnel", "metrics"])
    deploy_tunnel.main()
    assert seen == [("tunnel-metrics", {})]
    assert json.loads(capsys.readouterr().out) == {
        "event": "tunnel_metrics",
        "metrics": {},
    }
