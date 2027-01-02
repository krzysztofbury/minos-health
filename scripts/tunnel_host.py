"""Tunnel-only cloudflared transitions sharing the validation deployment lock.

Validation releases keep the tunnel container unchanged and the maintenance
playbook never runs over a validation deployment, so a cloudflared security
release needs its own bounded path (#270). Only the ``cloudflared`` image in the
live Compose and the configuration file it mounts change; a changed command or
user is refused (#438). The single-service helpers also serve the Uptime Kuma
release (#274).
"""

import copy
import json
import math
import os
import re
import stat
from pathlib import Path
from typing import NamedTuple, cast

from scripts import validation_host as host

IMAGE = re.compile(r"docker\.io/cloudflare/cloudflared@sha256:[0-9a-f]{64}")
CONTAINER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
VERSION = re.compile(r"20[0-9]{2}\.[0-9]{1,2}\.[0-9]{1,3}")
COMMAND = ["tunnel", "--config", "/etc/cloudflared/config.yml", "run"]
CONFIG_TARGET = "/etc/cloudflared/config.yml"
USER = "65532:65532"
# Exactly one reference API colour runs beside these services (#192); a release
# replaces one of them and preserves the rest.
SERVICES = {"edge", "watcher", "uptime-kuma", "cloudflared"}
PRESERVED = SERVICES - {"cloudflared"}
# A single tunnel instance: the public site is unreachable while it restarts.
WAIT_TIMEOUT_S = 120
METRICS_TIMEOUT_S = 10
MAX_CONFIG_BYTES = 64 * 1024
MAX_METRICS_BYTES = 512 * 1024
MAX_METRICS_LINES = 4096
METRICS_ALLOWLIST: dict[str, frozenset[str]] = {
    "cloudflared_proxy_connect_streams_errors": frozenset(),
    "cloudflared_tunnel_concurrent_requests_per_tunnel": frozenset(),
    "cloudflared_tunnel_ha_connections": frozenset(),
    "cloudflared_tunnel_region_change_restarts_total": frozenset(),
    "cloudflared_tunnel_request_errors": frozenset(),
    "cloudflared_tunnel_response_by_code": frozenset({"status_code"}),
    "cloudflared_tunnel_timer_retries": frozenset(),
    "cloudflared_tunnel_total_requests": frozenset(),
}
_PROM_LINE = re.compile(
    r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(.*)\})?\s+"
    + r"([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?|[+-]?Inf|NaN)(?:\s+\d+)?$"
)
_STATUS_CODE_LABEL = re.compile(r'^\s*status_code="([0-9]{3})"\s*$')
METRICS_FETCH_CODE = (
    "import http.client, signal, sys; "
    + "signal.alarm(8); "
    + "c = http.client.HTTPConnection('127.0.0.1', 2000, timeout=5); "
    + "c.request('GET', '/metrics'); "
    + "r = c.getresponse(); "
    + "sys.exit(3) if r.status != 200 else None; "
    + f"b = r.read({MAX_METRICS_BYTES + 1}); "
    + f"sys.exit(2) if len(b) > {MAX_METRICS_BYTES} else sys.stdout.buffer.write(b)"
)
RUNNING_HEALTH = ("none", "starting", "unhealthy", "healthy")
PREVIOUS_CONFIG = "previous-config.yml"
CANDIDATE_CONFIG = "candidate-config.yml"
CANDIDATE: bytes | None = None


class Planned(NamedTuple):
    image: str
    version: str
    compose: str
    config: str
    live_config: str


def service(document: dict[str, object]) -> dict[str, object]:
    return cast(dict[str, dict[str, object]], document["services"])["cloudflared"]


def planned(params: dict[str, object]) -> Planned:
    image, version = params.get("image"), params.get("version")
    compose = params.get("compose_sha256")
    config, live_config = params.get("config_sha256"), params.get("live_config_sha256")
    for value, name in ((compose, "compose"), (config, "configuration")):
        host.require(
            isinstance(value, str) and host.DIGEST.fullmatch(value) is not None,
            f"{name} digest is invalid",
        )
    host.require(
        isinstance(live_config, str) and host.DIGEST.fullmatch(live_config) is not None,
        "live configuration digest is invalid",
    )
    host.require(
        isinstance(image, str) and IMAGE.fullmatch(image) is not None,
        "cloudflared image must be pinned by digest",
    )
    host.require(
        isinstance(version, str) and VERSION.fullmatch(version) is not None,
        "cloudflared version is invalid",
    )
    return Planned(
        cast(str, image),
        cast(str, version),
        cast(str, compose),
        cast(str, config),
        cast(str, live_config),
    )


def directory(layout: host.Layout, plan: Planned) -> Path:
    # Keyed by the starting Compose and configuration too: a plan against newer
    # live files must not meet stale write-once records.
    key = "\n".join((plan.image, plan.compose, plan.config, plan.live_config))
    return layout.root / "tunnel-stage" / host.sha256_bytes(key.encode())


def config_source(document: dict[str, object]) -> str:
    mounts = [
        cast(dict[str, object], mount)
        for mount in cast(list[object], service(document).get("volumes", []))
        if isinstance(mount, dict)
        and cast(dict[str, object], mount).get("target") == CONFIG_TARGET
    ]
    host.require(
        len(mounts) == 1 and mounts[0].get("read_only") is True,
        "cloudflared configuration mount differs",
    )
    return cast(str, mounts[0]["source"])


def read_config(path: Path) -> bytes:
    host.require(
        path.is_file() and not path.is_symlink(), "cloudflared configuration missing"
    )
    content = path.read_bytes()
    host.require(
        0 < len(content) <= MAX_CONFIG_BYTES, "cloudflared configuration size differs"
    )
    return content


def ownership(path: Path) -> dict[str, int]:
    status = path.lstat()
    return {
        "uid": status.st_uid,
        "gid": status.st_gid,
        "mode": stat.S_IMODE(status.st_mode),
    }


def install(path: Path, content: bytes, owner: dict[str, int]) -> None:
    """Atomically replace a file with the given owner, group and mode."""
    temporary = path.with_name("." + path.name + ".partial")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as target:
        _ = target.write(content)
        target.flush()
        os.fchown(target.fileno(), owner["uid"], owner["gid"])
        os.fchmod(target.fileno(), owner["mode"])
        os.fsync(target.fileno())
    os.replace(temporary, path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def inspect(layout: host.Layout, _: dict[str, object]) -> dict[str, object]:
    """Read-only facts a tunnel plan binds to; hashes only, never contents."""
    content, current = host.load_compose(layout.compose)
    config = read_config(Path(config_source(current)))
    return {
        "compose_sha256": host.sha256_bytes(content),
        "live_config_sha256": host.sha256_bytes(config),
        "image": service(current)["image"],
    }


def _metric_number(raw: str) -> int | float:
    parsed = float(raw)
    host.require(math.isfinite(parsed), "cloudflared metric value is not finite")
    return int(parsed) if parsed.is_integer() else parsed


def parse_metrics(raw: str) -> dict[str, object]:
    """Parse Prometheus text format and return only allowlisted cloudflared counters."""
    host.require(
        len(raw.encode("utf-8", errors="replace")) <= MAX_METRICS_BYTES,
        "cloudflared metrics output exceeds size limit",
    )
    lines = raw.replace("\r\n", "\n").split("\n")
    host.require(
        len(lines) <= MAX_METRICS_LINES,
        "cloudflared metrics output exceeds line limit",
    )
    seen = False
    scalars: dict[str, int | float] = {}
    by_code: dict[str, int | float] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        matched = _PROM_LINE.fullmatch(stripped)
        host.require(matched is not None, "cloudflared metrics response is invalid")
        assert matched is not None
        seen = True
        name, labels, raw_value = matched.groups()
        allowed_labels = METRICS_ALLOWLIST.get(name)
        if allowed_labels is None:
            continue
        number = _metric_number(raw_value)
        if not allowed_labels:
            host.require(
                labels is None or not labels.strip(),
                f"unexpected labels on {name}",
            )
            host.require(name not in scalars, f"duplicate sample for {name}")
            scalars[name] = number
            continue
        label_match = (
            _STATUS_CODE_LABEL.fullmatch(labels) if labels is not None else None
        )
        host.require(label_match is not None, f"unexpected labels on {name}")
        assert label_match is not None
        code = label_match.group(1)
        host.require(code not in by_code, f"duplicate sample for {name}")
        by_code[code] = number
    host.require(seen, "cloudflared metrics response is empty")
    result: dict[str, object] = {key: scalars[key] for key in sorted(scalars)}
    if by_code:
        result["cloudflared_tunnel_response_by_code"] = {
            code: by_code[code] for code in sorted(by_code)
        }
    return result


def metrics(layout: host.Layout, _params: dict[str, object]) -> dict[str, object]:
    """Read allowlisted counters from cloudflared's loopback /metrics endpoint."""
    del _params
    _, current = host.load_compose(layout.compose)
    services = cast(dict[str, dict[str, object]], current["services"])
    watcher = services.get("watcher")
    helper_image = watcher.get("image") if isinstance(watcher, dict) else None
    host.require(
        isinstance(helper_image, str)
        and host.IMAGE_REFERENCE.fullmatch(helper_image) is not None,
        "watcher helper image must be pinned by digest",
    )
    tunnels = [row for row in host.containers(layout) if row[0] == "cloudflared"]
    host.require(len(tunnels) == 1, "cloudflared container is missing or duplicated")
    _, container_id, restarts, health = tunnels[0]
    host.require(
        CONTAINER_ID.fullmatch(container_id) is not None,
        "cloudflared container identity is invalid",
    )
    host.require(health in RUNNING_HEALTH, "cloudflared container is not running")
    # Why: cloudflared is distroless and listens only on its own loopback, so a short-lived unprivileged helper shares only its network namespace.
    raw = host.run(
        [
            "docker",
            "run",
            "--rm",
            "--pull",
            "never",
            "--network",
            f"container:{container_id}",
            "--read-only",
            "--user",
            USER,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--memory",
            "32m",
            "--pids-limit",
            "16",
            "--entrypoint",
            "/usr/local/bin/python",
            cast(str, helper_image),
            "-c",
            METRICS_FETCH_CODE,
        ],
        METRICS_TIMEOUT_S,
    )
    return {
        "event": "tunnel_metrics",
        "container_id": container_id,
        "restarts": int(restarts),
        "health": health,
        "metrics": parse_metrics(raw),
    }


def render(document: dict[str, object], image: str) -> dict[str, object]:
    host.require(IMAGE.fullmatch(image) is not None, "cloudflared image must be pinned")
    result = copy.deepcopy(document)
    selected = service(result)
    host.require(selected.get("command") == COMMAND, "cloudflared command differs")
    host.require(selected.get("user") == USER, "cloudflared user differs")
    selected["image"] = image
    return result


def baseline(layout: host.Layout, name: str = "cloudflared") -> list[list[str]]:
    records = host.containers(layout)
    services = {row[0] for row in records}
    apis = services & set(host.API_SERVICES)
    host.require(
        len(apis) == 1 and services - apis == SERVICES,
        "unexpected live services",
    )
    host.require(len(records) == 5, "duplicate live services")
    host.require(
        all(row[3] == "healthy" for row in records), "live services must be healthy"
    )
    return [list(row[:3]) for row in records if row[0] != name]


def state(
    layout: host.Layout,
    expected: list[list[str]],
    image: str,
    name: str,
    *,
    fresh: bool,
) -> dict[str, object]:
    records = host.containers(layout)
    unchanged = [list(row[:3]) for row in records if row[0] != name] == expected
    healthy = len(records) == 5 and all(row[3] == "healthy" for row in records)
    replaced = [row for row in records if row[0] == name]
    matching = False
    if len(replaced) == 1:
        running = host.run(
            ["docker", "inspect", "--format", "{{.Config.Image}}", replaced[0][1]],
            host.DOCKER_TIMEOUT_S,
        ).strip()
        # A replaced container must not have crash-looped; a live one may have
        # restarted long before the release.
        matching = running == image and (replaced[0][2] == "0" or not fresh)
    return {"preserved": unchanged, "healthy": healthy, "image_matches": matching}


def checked(
    layout: host.Layout,
    expected: list[list[str]],
    image: str,
    name: str = "cloudflared",
    *,
    fresh: bool = True,
) -> dict[str, object]:
    result = state(layout, expected, image, name, fresh=fresh)
    if not all(value is True for value in result.values()):
        # Name the failed check; the booleans carry no host paths or output.
        raise host.HostError(
            f"{name} transition did not pass health/isolation checks", result
        )
    return result


def up(
    layout: host.Layout,
    record: Path,
    *,
    force: bool = False,
    name: str = "cloudflared",
    wait_s: int = WAIT_TIMEOUT_S,
) -> None:
    result = host.bounded_command(
        [
            "docker",
            "compose",
            "--project-name",
            layout.project,
            "--file",
            str(layout.compose),
            "up",
            "--detach",
            "--no-deps",
            # An unhealthy container already on the selected Compose is
            # otherwise left as it is; explicit rollback must replace it.
            *(["--force-recreate"] if force else []),
            "--wait",
            "--wait-timeout",
            str(wait_s),
            name,
        ]
    )
    host.write_private(record, host.canonical(result))
    if result["status"] != "completed":
        raise host.HostError(f"{name} command failed", result)


def isolated(
    image: str, options: list[str], command: list[str], user: str = USER
) -> list[str]:
    """A one-shot of the candidate binary with no network and no privileges."""
    return [
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--user",
        user,
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--memory",
        "128m",
        "--pids-limit",
        "64",
        *options,
        image,
        *command,
    ]


def verify(image: str, version: str, config: str, target: Path) -> None:
    pulled = host.bounded_command(["docker", "pull", "-q", image])
    host.write_private(target / "pull.json", host.canonical(pulled))
    host.require(pulled["status"] == "completed", "cloudflared image pull failed")
    platform = host.run(
        ["docker", "image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", image],
        host.DOCKER_TIMEOUT_S,
    ).strip()
    host.require(platform == "linux/amd64", "cloudflared image platform differs")
    reported = host.run(
        isolated(image, [], ["--version"]), host.DOCKER_TIMEOUT_S
    ).strip()
    host.require(
        reported.startswith(f"cloudflared version {version} "),
        "cloudflared image reports another version",
    )
    # The live ingress must parse with the candidate binary before any swap.
    validated = host.bounded_command(
        isolated(
            image,
            ["--volume", f"{config}:{CONFIG_TARGET}:ro"],
            ["tunnel", "--config", CONFIG_TARGET, "ingress", "validate"],
        )
    )
    host.write_private(target / "ingress.json", host.canonical(validated))
    host.require(validated["status"] == "completed", "cloudflared ingress is invalid")


def stage(layout: host.Layout, params: dict[str, object]) -> dict[str, object]:
    plan = planned(params)
    configuration = CANDIDATE
    host.require(
        configuration is not None
        and 0 < len(configuration) <= MAX_CONFIG_BYTES
        and host.sha256_bytes(configuration) == plan.config,
        "candidate configuration differs from tunnel plan",
    )
    candidate_config = cast(bytes, configuration)
    target = directory(layout, plan)
    content, current = host.load_compose(layout.compose)
    host.require(
        host.sha256_bytes(content) == plan.compose,
        "live compose differs from tunnel plan",
    )
    live_path = Path(config_source(current))
    previous_config = read_config(live_path)
    host.require(
        host.sha256_bytes(previous_config) == plan.live_config,
        "live configuration differs from tunnel plan",
    )
    owner = ownership(live_path)
    before = baseline(layout)
    candidate = render(current, plan.image)
    live_image = cast(str, service(current)["image"])
    host.require(
        live_image != plan.image or plan.config != plan.live_config,
        "cloudflared already uses candidate",
    )
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    host.write_once(target / "previous.json", content)
    host.write_once(target / "candidate.json", host.canonical(candidate))
    host.write_once(target / "baseline.json", host.canonical(before))
    host.write_once(target / PREVIOUS_CONFIG, previous_config)
    host.write_once(target / "config-owner.json", host.canonical(owner))
    staged = target / CANDIDATE_CONFIG
    host.write_once(staged, candidate_config)
    os.chown(staged, owner["uid"], owner["gid"])
    os.chmod(staged, owner["mode"])
    verify(plan.image, plan.version, str(staged), target)
    _ = checked(layout, before, live_image)
    host.require(
        layout.compose.read_bytes() == content, "live compose changed during staging"
    )
    host.require(
        read_config(live_path) == previous_config,
        "live configuration changed during staging",
    )
    host.write_once(target / "prepared.json", host.canonical(params))
    return {
        "event": "tunnel_staged",
        "image": plan.image,
        "version": plan.version,
        "config_sha256": plan.config,
        "config_changes": plan.config != plan.live_config,
    }


def switch(
    layout: host.Layout,
    path: Path,
    compose: bytes,
    configuration: bytes,
    owner: dict[str, int],
) -> None:
    install(path, configuration, owner)
    host.write_private(layout.compose, compose)


def transition(
    layout: host.Layout, params: dict[str, object], *, rollback: bool
) -> dict[str, object]:
    """Install the selected Compose and configuration, then recreate the tunnel.

    A configuration-only release leaves the Compose unchanged, so every up
    forces recreation for the new container to read the installed file.
    """
    plan = planned(params)
    target = directory(layout, plan)
    prepared = cast(
        dict[str, object], json.loads((target / "prepared.json").read_bytes())
    )
    host.require(prepared == params, "tunnel plan differs from staged evidence")
    previous = (target / "previous.json").read_bytes()
    candidate = (target / "candidate.json").read_bytes()
    previous_config = (target / PREVIOUS_CONFIG).read_bytes()
    candidate_config = (target / CANDIDATE_CONFIG).read_bytes()
    host.require(
        host.sha256_bytes(previous_config) == plan.live_config
        and host.sha256_bytes(candidate_config) == plan.config,
        "staged configuration differs from tunnel plan",
    )
    owner = cast(
        dict[str, int], json.loads((target / "config-owner.json").read_bytes())
    )
    expected = cast(
        list[list[str]], json.loads((target / "baseline.json").read_bytes())
    )
    current = layout.compose.read_bytes()
    live_path = Path(config_source(cast(dict[str, object], json.loads(previous))))
    current_config = read_config(live_path)
    if rollback:
        host.require(
            current in (previous, candidate)
            and current_config in (previous_config, candidate_config),
            "unrelated live compose or configuration; rollback refused",
        )
        # Judge rollback against the services as they run now, not at staging:
        # a later watcher restart must not turn a good rollback into a failure.
        expected = [
            list(row[:3]) for row in host.containers(layout) if row[0] != "cloudflared"
        ]
        host.write_private(target / "rollback-baseline.json", host.canonical(expected))
        selected, selected_config, label = previous, previous_config, "rollback"
    else:
        host.require(
            current == previous and current_config == previous_config,
            "live compose or configuration changed; inspect before activation retry",
        )
        host.require(
            ownership(live_path) == owner,
            "live configuration ownership changed since staging",
        )
        host.require(
            baseline(layout) == expected, "preserved services changed since staging"
        )
        selected, selected_config, label = candidate, candidate_config, "activate"
    running = cast(str, service(cast(dict[str, object], json.loads(selected)))["image"])
    try:
        switch(layout, live_path, selected, selected_config, owner)
        up(layout, target / f"{label}.json", force=True)
        result = checked(layout, expected, running)
    except (host.HostError, OSError) as error:
        if rollback:
            raise
        try:
            switch(layout, live_path, previous, previous_config, owner)
            up(layout, target / "automatic-rollback.json", force=True)
            restored = checked(
                layout,
                expected,
                cast(
                    str, service(cast(dict[str, object], json.loads(previous)))["image"]
                ),
            )
        except (host.HostError, OSError):
            restored = {"restored": False}
        raise host.HostError(
            "tunnel activation failed",
            {
                "recovery": restored,
                "failure": error.details if isinstance(error, host.HostError) else {},
            },
        ) from None
    receipt = {
        "event": "tunnel_rolled_back" if rollback else "tunnel_activated",
        "image": running,
        "version": None if rollback else plan.version,
        "config_sha256": host.sha256_bytes(selected_config),
        **result,
    }
    host.write_private(target / f"{label}-receipt.json", host.canonical(receipt))
    return receipt


def activate(layout: host.Layout, params: dict[str, object]) -> dict[str, object]:
    return transition(layout, params, rollback=False)


def rollback(layout: host.Layout, params: dict[str, object]) -> dict[str, object]:
    return transition(layout, params, rollback=True)
