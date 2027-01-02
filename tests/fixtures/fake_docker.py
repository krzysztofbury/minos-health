"""Stateful stand-in for the docker CLI calls made by scripts/validation_host.py.

State lives in the JSON file named by FAKE_DOCKER_STATE so a test can arrange
containers and images, inject failures and inspect every recorded call.
"""

import contextlib
import hashlib
import json
import os
import sys
import traceback
from pathlib import Path
from typing import cast


def state_path() -> Path:
    # Resolved per call so tests can import service_config without a state file.
    return Path(os.environ["FAKE_DOCKER_STATE"])


def error_log_path(path: Path | None = None) -> Path:
    target = state_path() if path is None else path
    return target.with_name(target.name + ".errors.log")


def load() -> dict[str, object]:
    return cast(dict[str, object], json.loads(state_path().read_text()))


def save(state: dict[str, object]) -> None:
    # Why: a call killed mid-write or racing another PID must not leave unreadable state.
    target = state_path()
    partial = target.with_name(f"{target.name}.{os.getpid()}.partial")
    try:
        _ = partial.write_text(json.dumps(state, indent=2, sort_keys=True))
        os.replace(partial, target)
    except BaseException:
        with contextlib.suppress(OSError):
            partial.unlink(missing_ok=True)
        raise


def image_id(state: dict[str, object], reference: str) -> str:
    for identifier, image in cast(
        dict[str, dict[str, object]], state["images"]
    ).items():
        if reference in cast(list[str], image["references"]) or reference == identifier:
            return identifier
    raise KeyError(reference)


API_SERVICES = ("reference-api", "reference-api-blue", "reference-api-green")
RUNNING = ("none", "starting", "unhealthy", "healthy")
SINGLE = ("watcher", "cloudflared", "uptime-kuma")


def service_config(service: object) -> str:
    """Stand-in for Compose's config hash: unchanged services are not recreated."""
    return hashlib.sha256(json.dumps(service, sort_keys=True).encode()).hexdigest()


def mounted(volumes: object, target: str) -> str | None:
    """SHA-256 of the bind-mounted file a new container reads at start."""
    for volume in cast(list[object], volumes or []):
        if isinstance(volume, dict):
            entry = cast(dict[str, str], volume)
            path = Path(entry["source"])
            if entry.get("target") == target and path.is_file():
                return hashlib.sha256(path.read_bytes()).hexdigest()
    return None


def kuma_database(arguments: list[str]) -> Path:
    """kuma.db in the data directory the selected Compose file mounts."""
    compose = cast(
        dict[str, dict[str, dict[str, list[dict[str, str]]]]],
        json.loads(Path(arguments[arguments.index("--file") + 1]).read_text()),
    )
    volumes = compose["services"]["uptime-kuma"]["volumes"]
    source = next(v["source"] for v in volumes if v["target"] == "/app/data")
    return Path(source) / "kuma.db"


def compose_up(state: dict[str, object], arguments: list[str]) -> int:
    if cast(int, state["fail_up"]) > 0:
        state["fail_up"] = cast(int, state["fail_up"]) - 1
        print(
            "dependency failed to start: container is unhealthy PRIVATE_TOKEN=/private/path",
            file=sys.stderr,
        )
        return 1
    compose = cast(
        dict[str, dict[str, dict[str, str]]],
        json.loads(Path(arguments[arguments.index("--file") + 1]).read_text()),
    )
    containers = cast(dict[str, dict[str, object]], state["containers"])
    selected = tuple(
        argument
        for argument in arguments[arguments.index("up") + 1 :]
        if argument in (*API_SERVICES, "edge", *SINGLE)
    )
    for service in selected:
        image = compose["services"][service]["image"]
        config = service_config(compose["services"][service])
        old = next(
            (key for key, value in containers.items() if value["service"] == service),
            None,
        )
        if old is not None:
            if (
                containers[old].get("config") == config
                and containers[old]["health"] in RUNNING
                and "--force-recreate" not in arguments
            ):
                continue
            del containers[old]
        state["sequence"] = cast(int, state["sequence"]) + 1
        containers[f"{service}-{state['sequence']}"] = {
            "service": service,
            "image": image_id(state, image),
            "restarts": 0,
            "health": "healthy",
            "config": config,
        }
        if service == "cloudflared":
            containers[f"{service}-{state['sequence']}"]["mounted"] = mounted(
                cast(dict[str, object], compose["services"][service]).get("volumes"),
                "/etc/cloudflared/config.yml",
            )
        if service == "uptime-kuma" and state.get("kuma_created_only"):
            # Created but never started: an OCI or mount error.
            state["kuma_created_only"] = False
            containers[f"{service}-{state['sequence']}"]["health"] = "created"
            return 1
        if service == "uptime-kuma":
            # Every start writes to the data directory, as Kuma's SQLite does.
            with kuma_database(arguments).open("a") as database:
                _ = database.write(image + "\n")
        # Fails that many consecutive ups, then succeeds.
        if service in SINGLE and state.get(f"fail_after_{service}"):
            state[f"fail_after_{service}"] = (
                cast(int, state[f"fail_after_{service}"]) - 1
            )
            containers[f"{service}-{state['sequence']}"]["health"] = "unhealthy"
            return 1
        if service in API_SERVICES and state.get("fail_after_api"):
            edge = next(
                value for value in containers.values() if value["service"] == "edge"
            )
            edge["health"] = "created"
            print(
                "dependency failed to start: container is unhealthy PRIVATE_TOKEN=/private/path",
                file=sys.stderr,
            )
            return 1
    if state.get("omit_edge"):
        for identifier, container in tuple(containers.items()):
            if container["service"] == "edge":
                del containers[identifier]
    for container in containers.values():
        if container["service"] == "edge":
            if state.get("unhealthy_edge"):
                container["health"] = "unhealthy"
            if state.get("wrong_edge_image"):
                container["image"] = "stale-api"
    if state.get("restart_watcher_on_up"):
        watcher = next(
            value for value in containers.values() if value["service"] == "watcher"
        )
        watcher["restarts"] = cast(int, watcher["restarts"]) + 1
    if selected == ("watcher",) and state.get("restart_edge_on_up"):
        edge = next(
            value for value in containers.values() if value["service"] == "edge"
        )
        edge["restarts"] = cast(int, edge["restarts"]) + 1
    return 0


def main(arguments: list[str]) -> int:
    state = load()
    cast(list[list[str]], state["calls"]).append(arguments)
    containers = cast(dict[str, dict[str, object]], state["containers"])
    images = cast(dict[str, dict[str, object]], state["images"])
    output: list[str] = []
    status = 0
    match arguments:
        case [
            "ps",
            "--all",
            "--no-trunc",
            "--filter",
            _,
            "--filter",
            service,
            "--format",
            "{{.ID}}",
        ]:
            output = [
                key
                for key, value in containers.items()
                if value["service"] == service.rsplit("=", 1)[1]
            ]
        case ["ps", "--all", "--no-trunc", "--filter", _, "--format", _]:
            output = [f"{key} {value['service']}" for key, value in containers.items()]
        case ["ps", "-aq", "--no-trunc"]:
            output = list(containers)
        case ["inspect", "--format", "{{.Image}}", *identifiers]:
            output = [cast(str, containers[key]["image"]) for key in identifiers]
        case ["inspect", "--format", "{{.Config.Image}}", identifier]:
            output = [
                cast(
                    list[str],
                    images[cast(str, containers[identifier]["image"])]["references"],
                )[0]
            ]
        case ["inspect", "--format", template, identifier] if "OOMKilled" in template:
            container = containers[identifier]
            health = cast(str, container["health"])
            running = health in ("none", "starting", "unhealthy", "healthy")
            output = [
                f"{identifier} {container['restarts']} {str(running).lower()} {str(container.get('oom_killed', False)).lower()} {health if running else 'none'}"
            ]
        case ["inspect", "--format", _, *identifiers]:
            output = [
                f"{key} {containers[key]['restarts']} {containers[key]['health']}"
                for key in identifiers
            ]
        case ["pull", "-q", reference]:
            status = 0 if reference in cast(dict[str, str], state["registry"]) else 1
            if status == 0 and not any(
                reference in cast(list[str], image["references"])
                for image in images.values()
            ):
                images["pulled-" + reference[-12:]] = {
                    "references": [reference],
                    "size": 1,
                    "revision": cast(dict[str, str], state["registry"])[reference],
                }
        case ["image", "inspect", "--format", "{{.Os}}/{{.Architecture}}", _]:
            output = [cast(str, state.get("platform", "linux/amd64"))]
        case [
            "image",
            "inspect",
            "--format",
            "{{.Os}}/{{.Architecture}} {{.Config.User}}",
            _,
        ]:
            platform = cast(str, state.get("platform", "linux/amd64"))
            output = [f"{platform} {state.get('kuma_user', 'node')}"]
        case ["image", "inspect", "--format", template, reference] if (
            template.startswith("{{index .Config.Labels")
        ):
            output = [cast(str, images[image_id(state, reference)]["revision"])]
        case ["image", "inspect", "--format", _, reference]:
            output = [f"linux/amd64 {images[image_id(state, reference)]['revision']}"]
        case ["image", "ls", "-q", "--no-trunc"]:
            output = list(images)
        case ["image", "inspect", *identifiers]:
            output = [
                json.dumps(
                    [
                        {
                            "Id": key,
                            "RepoDigests": images[key]["references"],
                            "Size": images[key]["size"],
                        }
                        for key in identifiers
                    ]
                )
            ]
        case ["system", "df", "-v", "--format", "{{json .Images}}"]:
            output = [
                json.dumps(
                    [
                        {"ID": key, "UniqueSize": value.get("unique", "0B")}
                        for key, value in images.items()
                    ]
                )
            ]
        case ["image", "rm", *references]:
            identifier = image_id(state, references[0])
            if any(value["image"] == identifier for value in containers.values()):
                status = 1
            else:
                del images[identifier]
        case ["stop", "--time", _, identifier]:
            containers[identifier]["health"] = "exited"
            if state.get("fail_stop"):
                state["fail_stop"] = False
                status = 1
        case ["rm", identifier]:
            del containers[identifier]
        case ["run", "--rm", *rest] if rest[-1] == "--version":
            output = [
                f"cloudflared version {state['cloudflared_version']} (built fixture)"
            ]
        case ["run", "--rm", *rest] if rest[-2:] == ["ingress", "validate"]:
            status = 1 if state.get("invalid_ingress") else 0
            source = rest[rest.index("--volume") + 1].split(":")[0]
            state["validated"] = hashlib.sha256(Path(source).read_bytes()).hexdigest()
        case ["run", "--rm", *rest] if rest[-2:-1] == ["-p"]:
            output = [cast(str, state["kuma_version"])]
        case ["compose", *rest] if rest[-2:] == ["stop", "uptime-kuma"]:
            if state.get("fail_kuma_stop"):
                state["fail_kuma_stop"] = False
                status = 1
            for container in containers.values():
                # Like Docker, stop leaves a created container created.
                if (
                    container["service"] == "uptime-kuma"
                    and container["health"] in RUNNING
                    and status == 0
                ):
                    container["health"] = "exited"
                    # A clean shutdown checkpoints the SQLite WAL into kuma.db.
                    with kuma_database(rest).open("a") as database:
                        _ = database.write("checkpoint\n")
        case ["compose", *rest] if "up" in rest:
            status = compose_up(state, rest)
        case _:
            status = 64
    save(state)
    print("\n".join(output))
    return status


def _record_crash(arguments: list[str]) -> None:
    try:
        target = state_path()
        try:
            size = target.stat().st_size
        except OSError:
            size = -1
        entry = (
            f"pid={os.getpid()} args={arguments!r} state_bytes={size}\n"
            + traceback.format_exc()
            + "\n"
        )
        with error_log_path(target).open("a", encoding="utf-8") as log:
            _ = log.write(entry)
    except KeyError, OSError:
        return


def run_cli(arguments: list[str]) -> int:
    try:
        return main(arguments)
    except Exception:
        # Why: validation_host discards docker stderr, so a sidecar log keeps the crash trace.
        _record_crash(arguments)
        raise


if __name__ == "__main__":
    sys.exit(run_cli(sys.argv[1:]))
