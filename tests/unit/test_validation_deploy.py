import ast
import base64
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import cast

import pytest
from pydantic import ValidationError

from minos.ingest.jgp_statistics_manifest import JgpStatistics
from scripts import deploy_validation, validation_host
from scripts.deploy_validation import (
    DeployError,
    Plan,
    Release,
    bundle_archive,
    parse_host_answer,
)
from scripts.processor_host import MIN_FREE_BYTES, ValidationActivator
from scripts.render_validation_compose import Deployment
from scripts.validation_host import HostError, swap_identities
from tests.fixtures import host_time
from tests.fixtures.fake_docker import error_log_path, service_config
from tests.fixtures.host_time import HANG_GUARD_S, ignore_machine_speed

ROOT = Path(__file__).parents[2]
HOST_PROGRAM = ROOT / "scripts" / "validation_host.py"
FIXTURE_MEMORY_MIB = 16 * 1024
API = "ghcr.io/krzysztofbury/minos-health-reference-api@sha256:"
EDGE = "ghcr.io/krzysztofbury/minos-health-validation-edge@sha256:"
OLD_REVISION, NEW_REVISION = "1" * 40, "2" * 40
OLD_API, OLD_EDGE = API + "a" * 64, EDGE + "b" * 64
NEW_API, NEW_EDGE = API + "c" * 64, EDGE + "d" * 64
OLDER_API, OLDER_EDGE = API + "e" * 64, EDGE + "f" * 64
OLD_DB, OLDER_DB = "3" * 64, "4" * 64
MAINTENANCE = "docker.io/nginxinc/nginx-unprivileged@sha256:" + "5" * 64
WATCHER = "ghcr.io/krzysztofbury/minos-health-watcher@sha256:" + "6" * 64
STALE_WATCHER = "ghcr.io/krzysztofbury/minos-health-watcher@sha256:" + "7" * 64

type Host = Callable[[str, dict[str, object]], dict[str, object]]


def compose(root: Path, api: str, edge: str, database: str) -> dict[str, object]:
    return {
        "name": "minos",
        "services": {
            "watcher": {"image": WATCHER},
            "cloudflared": {"image": "cloudflare/cloudflared@sha256:" + "8" * 64},
            "edge": {
                "image": edge,
                "networks": {"edge": None, "reference": None},
                "depends_on": {
                    "reference-api": {"condition": "service_healthy", "required": True}
                },
                "volumes": [
                    {
                        "type": "bind",
                        "source": "/var/lib/minos/public",
                        "target": "/var/lib/minos/public",
                        "read_only": True,
                    }
                ],
            },
            "reference-api": {
                "image": api,
                "mem_limit": "512m",
                "networks": {"reference": None},
                "healthcheck": {
                    "test": ["CMD", "python", "probe.py"],
                    "interval": "10s",
                    "timeout": "3s",
                    "retries": 3,
                    "start_period": "20s",
                },
                "environment": {"MINOS_REFERENCE_DATABASE_SHA256": database},
                "volumes": [
                    {
                        "type": "bind",
                        "source": str(root / "reference" / database),
                        "target": "/app/data",
                        "read_only": True,
                    }
                ],
            },
        },
        "networks": {
            "edge": {"internal": True, "name": "minos_edge"},
            "reference": {"internal": True, "name": "minos_reference"},
        },
    }


def deployment(database: str) -> dict[str, str]:
    return {
        "api_image": NEW_API,
        "edge_image": NEW_EDGE,
        "source_revision": NEW_REVISION,
        "database_sha256": database,
    }


PREVIOUS = {"api_image": OLD_API, "edge_image": OLD_EDGE, "database_sha256": OLD_DB}


@pytest.fixture
def site(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A host root with a live release, its rollback and a new local bundle."""
    root = tmp_path / "opt-minos"
    for database in (OLD_DB, OLDER_DB):
        (root / "reference" / database).mkdir(parents=True)
    live = compose(root, OLD_API, OLD_EDGE, OLD_DB)
    _ = (root / "compose.yaml").write_text(json.dumps(live, indent=2) + "\n")
    stage = root / "validation-stage" / OLD_REVISION
    stage.mkdir(parents=True)
    _ = (stage / "deployment.json").write_text(
        json.dumps({"api_image": OLD_API, "edge_image": OLD_EDGE,
                    "source_revision": OLD_REVISION, "database_sha256": OLD_DB})
    )  # fmt: skip
    _ = (stage / "bundle.tar.gz").write_bytes(b"stale staged archive")
    rollback = root / "validation-rollback" / OLD_REVISION / "compose.yaml"
    rollback.parent.mkdir(parents=True)
    _ = rollback.write_text(json.dumps(compose(root, OLDER_API, OLDER_EDGE, OLDER_DB)))
    (root / "rollback").mkdir()
    _ = (root / "rollback" / "compose.yaml").write_text(
        json.dumps({"image": MAINTENANCE})
    )
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    for name, content in (
        ("manifest.json", b"{}"),
        ("minos.db", b"new database"),
        ("review.txt", b"review"),
    ):
        _ = (bundle / name).write_bytes(content)
    images: dict[str, dict[str, object]] = {
        "live-api": {"references": [OLD_API], "size": 300, "revision": OLD_REVISION},
        "live-edge": {"references": [OLD_EDGE], "size": 80, "revision": OLD_REVISION},
        "older-api": {"references": [OLDER_API], "size": 300, "revision": "9" * 40},
        "older-edge": {"references": [OLDER_EDGE], "size": 80, "revision": "9" * 40},
        "stale-api": {
            "references": [API + "0" * 64],
            "size": 300,
            "revision": "0" * 40,
        },
        "watcher": {"references": [WATCHER], "size": 139, "revision": ""},
        "stale-watcher": {"references": [STALE_WATCHER], "size": 139, "revision": ""},
        "maintenance": {"references": [MAINTENANCE], "size": 90, "revision": ""},
        "local-build": {"references": [], "size": 5, "revision": ""},
    }
    services = cast(dict[str, dict[str, object]], live["services"])
    state: dict[str, object] = {
        "calls": [],
        "fail_up": 0,
        "sequence": 0,
        "registry": {NEW_API: NEW_REVISION, NEW_EDGE: NEW_REVISION},
        "images": images,
        "containers": {
            "api-0": {"service": "reference-api", "image": "live-api", "restarts": 0,
                      "health": "healthy",
                      "config": service_config(services["reference-api"])},
            "edge-0": {"service": "edge", "image": "live-edge", "restarts": 0,
                       "health": "healthy", "config": service_config(services["edge"])},
            "watcher-0": {"service": "watcher", "image": "watcher", "restarts": 2,
                          "health": "healthy"},
        },
    }  # fmt: skip
    _ = (tmp_path / "docker-state.json").write_text(json.dumps(state))
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    docker = bin_directory / "docker"
    _ = docker.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{ROOT / "tests/fixtures/fake_docker.py"}" "$@"\n'
    )
    docker.chmod(0o755)
    return root, bundle, tmp_path


def host_for(site: tuple[Path, Path, Path], startup_wait_s: float = 5) -> Host:
    root, _, base = site

    def call(command: str, params: dict[str, object]) -> dict[str, object]:
        encoded = base64.urlsafe_b64encode(
            json.dumps({**params, "root": str(root)}).encode()
        ).decode()
        completed = subprocess.run(
            [sys.executable, "-", command, encoded],
            input=(
                "import sys, types\n"
                + "from tests.fixtures.host_time import ignore_machine_speed\n"
                + "module = types.ModuleType('host_fixture')\n"
                + f"exec({HOST_PROGRAM.read_text()!r}, module.__dict__)\n"
                # Keep real subprocess/CLI/receipt coverage without polling
                # deliberately unhealthy synthetic containers 150 times.
                + f"module.UP_WAIT_TIMEOUT_S = {startup_wait_s}\n"
                + "ignore_machine_speed(module)\n"
                # The runner's free memory is not under test (#218); the
                # headroom refusal asks for more than this fixed host has.
                + f"module.memory_available_mib = lambda: {FIXTURE_MEMORY_MIB}\n"
                + "sys.exit(module.main(sys.argv))\n"
            ).encode(),
            capture_output=True,
            timeout=HANG_GUARD_S,
            check=False,
            cwd=ROOT,
            env={
                **os.environ,
                "PATH": f"{base / 'bin'}:{os.environ['PATH']}",
                "FAKE_DOCKER_STATE": str(base / "docker-state.json"),
            },
        )
        try:
            return parse_host_answer(completed.stdout.decode(), command)
        except DeployError as error:
            log = error_log_path(base / "docker-state.json")
            if log.is_file():
                content = log.read_text(encoding="utf-8", errors="replace")
                if content:
                    # Why: pytest prints notes on failure without altering regex assertions on str(error).
                    error.add_note("fake_docker sidecar log:\n" + content)
            raise

    return call


def fixed_machine(activator: object, monkeypatch: pytest.MonkeyPatch) -> object:
    """Pin the in-process host's free memory and speed; the runner's are not under test."""
    module = cast(object, getattr(activator, "_host"))  # noqa: B009 - private host module
    monkeypatch.setattr(module, "memory_available_mib", lambda: FIXTURE_MEMORY_MIB)
    ignore_machine_speed(module)
    return module


def docker_state(site: tuple[Path, Path, Path]) -> dict[str, object]:
    return cast(
        dict[str, object], json.loads((site[2] / "docker-state.json").read_text())
    )


def staged(
    site: tuple[Path, Path, Path], host: Host, previous: dict[str, str] = PREVIOUS
) -> dict[str, object]:
    root, bundle, base = site
    plan = host("inspect", {})
    database = hashlib.sha256((bundle / "minos.db").read_bytes()).hexdigest()
    params: dict[str, object] = {
        "deployment": deployment(database),
        "previous": previous,
        "compose_sha256": plan["compose_sha256"],
    }
    prepared = host("prepare", params)
    archive_sha256 = bundle_archive(bundle, base / "upload.tar.gz")
    _ = Path(cast(str, prepared["archive"])).write_bytes(
        (base / "upload.tar.gz").read_bytes()
    )
    _ = host("stage", {**params, "archive_sha256": archive_sha256})
    assert root.is_dir()
    return params


@pytest.mark.parametrize("start_period", ["20s", "120s"])
def test_update_changes_only_validation_services_and_is_resumable(
    site: tuple[Path, Path, Path],
    start_period: str,
) -> None:
    root, _, _ = site
    live = cast(dict[str, object], json.loads((root / "compose.yaml").read_bytes()))
    services = cast(dict[str, dict[str, object]], live["services"])
    cast(dict[str, object], services["reference-api"]["healthcheck"])[
        "start_period"
    ] = start_period
    _ = (root / "compose.yaml").write_text(json.dumps(live))
    host = host_for(site)
    before = (root / "compose.yaml").read_bytes()
    params = staged(site, host)
    database = cast(dict[str, str], params["deployment"])["database_sha256"]
    installed = root / "reference" / database
    assert stat.S_IMODE(installed.stat().st_mode) == 0o755
    assert {stat.S_IMODE(path.stat().st_mode) for path in installed.iterdir()} == {
        0o444
    }
    stage = root / "validation-stage" / NEW_REVISION
    assert not (stage / "bundle.tar.gz").exists()
    assert (
        root / "validation-rollback" / NEW_REVISION / "compose.yaml"
    ).read_bytes() == before
    rendered = cast(dict[str, object], json.loads((stage / "compose.json").read_text()))
    expected = cast(dict[str, object], json.loads(before))
    services = cast(dict[str, dict[str, object]], expected["services"])
    api = services.pop("reference-api")
    api["image"] = NEW_API
    services["edge"]["image"] = NEW_EDGE
    cast(dict[str, object], api["healthcheck"])["start_period"] = "120s"
    cast(dict[str, str], api["environment"])["MINOS_REFERENCE_DATABASE_SHA256"] = (
        database
    )
    cast(list[dict[str, object]], api["volumes"])[0]["source"] = str(installed)
    cast(list[dict[str, object]], api["volumes"]).append(
        {
            "type": "bind",
            "source": "/var/lib/minos/public",
            "target": "/var/lib/minos/public",
            "read_only": True,
        }
    )
    usage = root / "usage"
    cast(list[dict[str, object]], api["volumes"]).append(
        {
            "type": "bind",
            "source": str(usage),
            "target": "/var/lib/minos/usage",
            "bind": {"create_host_path": False},
        }
    )
    api["networks"] = {"reference-blue": {"aliases": ["reference-api"]}}
    services["reference-api-blue"] = api
    services["edge"]["networks"] = {"edge": None, "reference-blue": None}
    services["edge"]["depends_on"] = {
        "reference-api-blue": {"condition": "service_healthy", "required": True}
    }
    cast(dict[str, object], expected["networks"])["reference-blue"] = {"internal": True}
    assert rendered == expected
    assert (root / "compose.yaml").read_bytes() == before

    assert host("prepare", params)["bundle_installed"] is True
    _ = host("stage", {**params, "archive_sha256": "0" * 64})  # resumed: bundle exists
    assert not usage.exists()
    activated = host("activate", params)
    assert activated["status"] == "activated"
    assert stat.S_IMODE(usage.stat().st_mode) == 0o700
    # Returned to the workstation (#332); this host's 5 s deadline leaves no room.
    assert activated["search_warm"] == "no_time"
    assert (root / "compose.yaml").read_bytes() == (stage / "compose.json").read_bytes()
    containers = cast(dict[str, dict[str, object]], docker_state(site)["containers"])
    assert sorted(str(value["service"]) for value in containers.values()) == [
        "edge",
        "reference-api-blue",
        "watcher",
    ]
    calls = cast(list[list[str]], docker_state(site)["calls"])
    started = [call[-1] for call in calls if call[0] == "compose" and "up" in call]
    assert started == ["reference-api-blue", "edge"]
    # Why: the live API serves through the old edge until the new edge is healthy.
    assert calls.index(["stop", "--time", "10", "api-0"]) > max(
        index for index, call in enumerate(calls) if call[0] == "compose"
    )
    assert (stage / "ob").read_bytes() == (stage / "oa").read_bytes()
    assert host("activate", params)["status"] == "already_active"
    stored = host("receipt", {"deployment": params["deployment"], "receipt": {"x": 1}})
    content = cast(dict[str, object], stored["content"])
    assert content["activated_at"] == (stage / "activated-at.txt").read_text().strip()
    inspected = host("inspect", {})
    assert inspected["live_revision"] == NEW_REVISION
    assert inspected["operational"] == [["watcher", "watcher-0", "2"]]


def test_failed_activation_restores_previous_compose(
    site: tuple[Path, Path, Path],
) -> None:
    root, _, base = site
    host = host_for(site)
    before = (root / "compose.yaml").read_bytes()
    params = staged(site, host)
    state = docker_state(site)
    state["fail_up"] = 1
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="previous release was restored"):
        _ = host("activate", params)
    assert (root / "compose.yaml").read_bytes() == before
    assert not (root / "validation-stage" / NEW_REVISION / "activated-at.txt").exists()
    # The untouched live API and edge kept serving: restoration reused both.
    containers = cast(dict[str, dict[str, object]], docker_state(site)["containers"])
    assert sorted(containers) == ["api-0", "edge-0", "watcher-0"]


def test_operational_restart_during_activation_fails(
    site: tuple[Path, Path, Path],
) -> None:
    _, _, base = site
    host = host_for(site)
    params = staged(site, host)
    state = docker_state(site)
    state["restart_watcher_on_up"] = True
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="rollback incomplete") as failed:
        _ = host("activate", params)
    assert (
        cast(dict[str, object], failed.value.details["rollback"])["operational"]
        == "changed"
    )


def test_changed_live_compose_and_wrong_image_build_are_refused(
    site: tuple[Path, Path, Path],
) -> None:
    root, bundle, base = site
    host = host_for(site)
    plan = host("inspect", {})
    database = hashlib.sha256((bundle / "minos.db").read_bytes()).hexdigest()
    params: dict[str, object] = {
        "deployment": deployment(database),
        "previous": PREVIOUS,
        "compose_sha256": plan["compose_sha256"],
    }
    _ = (root / "compose.yaml").write_text((root / "compose.yaml").read_text() + " ")
    with pytest.raises(DeployError, match="changed since plan"):
        _ = host("prepare", params)
    _ = (root / "compose.yaml").write_text((root / "compose.yaml").read_text()[:-1])
    state = docker_state(site)
    cast(dict[str, str], state["registry"])[NEW_API] = "9" * 40
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    prepared = host("prepare", params)
    archive_sha256 = bundle_archive(bundle, base / "upload.tar.gz")
    _ = Path(cast(str, prepared["archive"])).write_bytes(
        (base / "upload.tar.gz").read_bytes()
    )
    with pytest.raises(DeployError, match="not the reviewed build"):
        _ = host("stage", {**params, "archive_sha256": archive_sha256})
    with pytest.raises(DeployError, match="not exact"):
        _ = host("prepare", {**params, "deployment": {**deployment(database),
                                                      "api_image": API[:-8] + ":latest"}})  # fmt: skip


@pytest.mark.parametrize(
    "watcher_record",
    [
        None,
        f"watcher-stage/{NEW_REVISION}/previous.json",
        f"watcher-stage/{NEW_REVISION}/candidate.json",
        # A tunnel rollback needs the previous cloudflared image (#270).
        f"tunnel-stage/{'9' * 64}/previous.json",
        f"tunnel-stage/{'9' * 64}/candidate.json",
        # So does an Uptime Kuma rollback (#274).
        f"kuma-stage/{'9' * 64}/previous.json",
        f"kuma-stage/{'9' * 64}/candidate.json",
    ],
)
def test_prune_keeps_live_rollback_chain_and_foreign_images(
    site: tuple[Path, Path, Path],
    watcher_record: str | None,
) -> None:
    root, _, _ = site
    if watcher_record is not None:
        record = root / watcher_record
        record.parent.mkdir(parents=True)
        _ = record.write_text(
            json.dumps({"services": {"watcher": {"image": STALE_WATCHER}}})
        )
    host = host_for(site)
    dry = host("prune", {"keep": 1})
    assert dry["images"] == [API + "0" * 64] + (
        [] if watcher_record else [STALE_WATCHER]
    )
    assert dry["bundles"] == []  # live and its rollback target only
    assert dry["archives"] == [f"validation-stage/{OLD_REVISION}/bundle.tar.gz"]
    assert dry["applied"] is False
    assert "stale-api" in cast(dict[str, object], docker_state(site)["images"])
    applied = host("prune", {"keep": 1, "apply": True})
    assert applied["applied"] is True
    remaining = set(cast(dict[str, object], docker_state(site)["images"]))
    assert remaining == {"live-api", "live-edge", "older-api", "older-edge", "watcher",
                         "maintenance", "local-build"} | ({"stale-watcher"} if watcher_record else set())  # fmt: skip
    assert host("prune", {"keep": 1})["images"] == []
    assert (root / "reference" / OLDER_DB).is_dir()
    with pytest.raises(DeployError, match="keep must be"):
        _ = host("prune", {"keep": True})


def test_prune_drops_bundles_outside_the_retained_chain(
    site: tuple[Path, Path, Path],
) -> None:
    root, _, _ = site
    stale = "9" * 64
    (root / "reference" / stale).mkdir()
    (root / "reference" / f".{stale}.partial").mkdir()
    dry = host_for(site)("prune", {"keep": 1})
    assert dry["bundles"] == [f".{stale}.partial", stale]


@pytest.mark.parametrize("record", ["candidate/compose.yaml", "edge.compose.yml"])
def test_prune_keeps_what_only_a_maintenance_compose_file_names(
    site: tuple[Path, Path, Path], record: str
) -> None:
    root, _, _ = site
    named, stale = "9" * 64, "7" * 64
    for database in (named, stale):
        (root / "reference" / database).mkdir()
    path = root / record
    path.parent.mkdir(exist_ok=True)
    _ = path.write_text(json.dumps(compose(root, API + "0" * 64, OLD_EDGE, named)))

    dry = host_for(site)("prune", {"keep": 1})

    assert dry["images"] == [STALE_WATCHER]
    assert dry["bundles"] == [stale]


def test_prune_keeps_an_image_only_a_container_uses(
    site: tuple[Path, Path, Path],
) -> None:
    state = docker_state(site)
    cast(dict[str, dict[str, object]], state["containers"])["unmanaged-0"] = {
        "service": "unmanaged",
        "image": "stale-api",
        "restarts": 0,
        "health": "exited",
    }
    _ = (site[2] / "docker-state.json").write_text(json.dumps(state))

    dry = host_for(site)("prune", {"keep": 1})

    assert dry["images"] == [STALE_WATCHER]


STAGE_RECORDS = ("previous.json", "candidate.json", "prepared.json")


def _add_images(
    site: tuple[Path, Path, Path], images: dict[str, dict[str, object]]
) -> None:
    state = docker_state(site)
    cast(dict[str, dict[str, object]], state["images"]).update(images)
    _ = (site[2] / "docker-state.json").write_text(json.dumps(state))


def _service_stage(
    site: tuple[Path, Path, Path],
    stage: str,
    digit: str,
    staged_at: int,
    names: tuple[str, ...] = STAGE_RECORDS,
) -> dict[str, str]:
    """One service stage naming its own API, edge, service images and bundle.

    As in a real stage, only `previous.json` names the image a rollback returns to.
    """
    root, _, _ = site
    images = {
        "api": API + digit * 63 + "0",
        "edge": EDGE + digit * 63 + "1",
        "service": "docker.io/example/service@sha256:" + digit * 63 + "2",
    }
    if "previous.json" in names:
        images["previous"] = "docker.io/example/service@sha256:" + digit * 63 + "4"
    database = digit * 63 + "3"
    (root / "reference" / database).mkdir()
    _add_images(
        site,
        {
            f"{name}-{digit}": {"references": [image], "size": 1, "revision": ""}
            for name, image in images.items()
        },
    )
    document = compose(root, images["api"], images["edge"], database)
    services = cast(dict[str, dict[str, object]], document["services"])
    for name in names:
        services["watcher"]["image"] = images[
            "previous" if name == "previous.json" else "service"
        ]
        path = root / stage / name
        path.parent.mkdir(parents=True, exist_ok=True)
        _ = path.write_text("{}" if name == "prepared.json" else json.dumps(document))
        os.utime(path, (staged_at, staged_at))
    # Why: only the records date a stage, so the directory times run backwards.
    os.utime(root / stage, (10_000 - staged_at, 10_000 - staged_at))
    return {**images, "bundle": database}


@pytest.mark.parametrize(
    ("group", "names"),
    [
        ("watcher-stage", STAGE_RECORDS),
        ("tunnel-stage", STAGE_RECORDS),
        ("kuma-stage", STAGE_RECORDS),
        ("catalog-deploy", ("run/compose.yaml",)),
    ],
)
def test_prune_keeps_only_the_service_images_of_an_older_stage(
    site: tuple[Path, Path, Path], group: str, names: tuple[str, ...]
) -> None:
    root, _, _ = site
    older = _service_stage(site, f"{group}/z", "a", 1_000, names)
    newest = _service_stage(site, f"{group}/a", "b", 2_000, names)

    applied = host_for(site)("prune", {"keep": 1, "apply": True})

    stale = {API + "0" * 64, STALE_WATCHER}
    assert set(cast(list[str], applied["images"])) - stale == {
        older["api"],
        older["edge"],
    }
    assert applied["bundles"] == [older["bundle"]]
    assert applied["older_stages"] == [f"{group}/z"]
    assert {path.name for path in (root / "reference").iterdir()} == {
        OLD_DB,
        OLDER_DB,
        newest["bundle"],
    }


def test_prune_judges_the_newest_stage_of_each_service_separately(
    site: tuple[Path, Path, Path],
) -> None:
    kept = [
        _service_stage(site, f"{group}/only", digit, staged_at)
        for group, digit, staged_at in (
            ("watcher-stage", "a", 1_000),
            ("tunnel-stage", "b", 2_000),
            ("kuma-stage", "9", 3_000),
        )
    ]

    dry = host_for(site)("prune", {"keep": 1})

    assert (dry["bundles"], dry["older_stages"]) == ([], [])
    images = cast(list[str], dry["images"])
    assert not {value for record in kept for value in record.values()} & set(images)


def test_prune_prefers_a_complete_stage_over_a_newer_interrupted_one(
    site: tuple[Path, Path, Path],
) -> None:
    complete = _service_stage(site, "watcher-stage/complete", "a", 1_000)
    interrupted = _service_stage(
        site, "watcher-stage/interrupted", "b", 2_000, STAGE_RECORDS[:2]
    )

    dry = host_for(site)("prune", {"keep": 1})

    assert dry["bundles"] == [interrupted["bundle"]]
    assert complete["api"] not in cast(list[str], dry["images"])


def test_prune_keeps_live_and_chain_identities_an_older_stage_also_names(
    site: tuple[Path, Path, Path],
) -> None:
    root, _, _ = site
    older = root / "watcher-stage" / "z"
    older.mkdir(parents=True)
    for name, source in (
        ("previous.json", root / "validation-rollback" / OLD_REVISION / "compose.yaml"),
        ("candidate.json", root / "compose.yaml"),
        ("prepared.json", root / "compose.yaml"),
    ):
        _ = (older / name).write_bytes(source.read_bytes())
        os.utime(older / name, (1_000, 1_000))
    _ = _service_stage(site, "watcher-stage/a", "b", 2_000)

    dry = host_for(site)("prune", {"keep": 1})

    assert dry["older_stages"] == ["watcher-stage/z"]
    assert dry["bundles"] == []
    assert set(cast(list[str], dry["images"])) == {API + "0" * 64, STALE_WATCHER}


def test_prune_dry_run_bounds_what_it_frees(site: tuple[Path, Path, Path]) -> None:
    root, _, _ = site
    stale = root / "reference" / ("9" * 64)
    stale.mkdir()
    _ = (stale / "minos.db").write_bytes(b"x" * 1000)
    _ = (stale / "manifest.json").write_bytes(b"x" * 24)
    unpacked = root / "validation-stage" / OLDER_DB / "bundle"
    unpacked.mkdir(parents=True)
    _ = (unpacked / "minos.db").write_bytes(b"x" * 50)
    archive = len(b"stale staged archive")
    _add_images(
        site,
        {
            "stale-api": {"references": [API + "0" * 64], "size": 5_000_000,
                          "unique": "1.5MB", "revision": ""},
            "stale-watcher": {"references": [STALE_WATCHER], "size": 4_000,
                              "unique": "N/A", "revision": ""},
            "live-api": {"references": [OLD_API], "size": 300, "unique": "7GB",
                         "revision": OLD_REVISION},
            **{f"stale-{index}": {"references": [API + f"{index:064}"], "size": size,
                                  "unique": unique, "revision": ""}
               for index, (size, unique) in enumerate(
                   ((20, "12B"), (3_000, "2.5kB"), (2 * 10**9, "1.25GB"),
                    (3 * 10**12, "2TB")), start=1)},
        },
    )  # fmt: skip

    dry = host_for(site)("prune", {"keep": 1})

    files = 1024 + 50 + archive
    assert (dry["bundle_bytes"], dry["archive_bytes"]) == (1024, 50 + archive)
    unique = 1_500_000 + 12 + 2_500 + 1_250_000_000 + 2_000_000_000_000
    assert dry["freed_bytes_min"] == unique + files
    sizes = 5_004_000 + 20 + 3_000 + 2_000_000_000 + 3_000_000_000_000
    assert dry["freed_bytes_max"] == sizes + files


def test_prune_measures_free_disk_around_every_removal(
    site: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _, base = site
    stale = root / "reference" / ("9" * 64)
    stale.mkdir()
    _ = (stale / "minos.db").write_bytes(b"x" * 1000)
    unpacked = root / "validation-stage" / OLDER_DB / "bundle"
    unpacked.mkdir(parents=True)
    _ = (unpacked / "minos.db").write_bytes(b"x" * 50)
    capacity = 10**9

    def free_bytes() -> int:
        images = cast(dict[str, dict[str, int]], docker_state(site)["images"])
        files = sum(
            path.stat().st_size
            for directory in ("reference", "validation-stage")
            for path in (root / directory).rglob("*")
            if path.is_file()
        )
        used = files + sum(image["size"] for image in images.values())
        return capacity - used

    def disk_usage(_path: Path) -> SimpleNamespace:
        return SimpleNamespace(free=free_bytes())

    monkeypatch.setenv("PATH", f"{base / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(base / "docker-state.json"))
    monkeypatch.setattr(shutil, "disk_usage", disk_usage)
    before = free_bytes()

    applied = validation_host.prune(
        validation_host.Layout(root, "minos"), {"keep": 1, "apply": True}
    )

    freed = (300 + 139) + 1000 + (50 + len(b"stale staged archive"))
    assert applied["free_bytes_before"] == before
    assert applied["free_bytes_after"] == before + freed


@pytest.mark.parametrize(
    ("new_bundle", "spare", "warned"),
    [(True, 0, False), (True, -1, True), (False, 0, False), (False, -1, True)],
)
def test_plan_warns_when_the_release_would_stop_the_processor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    new_bundle: bool,
    spare: int,
    warned: bool,
) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    for name in ("manifest.json", "minos.db", "review.txt"):
        _ = (bundle / name).write_bytes(b"x" * 100)
    needed = deploy_validation.RELEASE_IMAGE_BYTES + (300 if new_bundle else 0)
    free = MIN_FREE_BYTES + needed + spare
    live = {**PREVIOUS, "database_sha256": OLDER_DB if new_bundle else OLD_DB}
    release = Release(
        api_image=NEW_API,
        edge_image=NEW_EDGE,
        source_revision=NEW_REVISION,
        run_id=1,
        run_attempt=1,
    )
    state: dict[str, object] = {"live": live, "live_revision": OLD_REVISION, "live_sources": [],
             "live_statistics": None,
             "compose_sha256": "0" * 64, "available_mib": 900,
             "free_bytes": free}  # fmt: skip

    def answer(result: object) -> Callable[..., object]:
        return lambda *_arguments: result

    monkeypatch.setattr(deploy_validation, "WORK_ROOT", tmp_path / "work")
    monkeypatch.setattr(deploy_validation, "reviewed_source", answer([NEW_REVISION]))
    monkeypatch.setattr(deploy_validation, "resolve_release", answer(release))
    monkeypatch.setattr(
        deploy_validation, "verify_bundle", answer((OLD_DB, "0" * 64, None))
    )
    monkeypatch.setattr(deploy_validation, "require_live_sources", answer(None))
    monkeypatch.setattr(deploy_validation, "require_live_reports", answer(None))
    monkeypatch.setattr(deploy_validation, "jgp_sample", answer(None))
    monkeypatch.setattr(deploy_validation, "conditions_sample", answer(None))
    monkeypatch.setattr(deploy_validation.Host, "__init__", answer(None))
    monkeypatch.setattr(deploy_validation.Host, "call", answer(state))
    arguments = deploy_validation.Arguments()
    arguments.revision, arguments.run_id, arguments.bundle = NEW_REVISION, 1, bundle

    _ = deploy_validation.plan(arguments)

    events = [
        cast(dict[str, object], json.loads(line))
        for line in capsys.readouterr().out.splitlines()
    ]
    assert events[0]["event"] == "planned"
    assert events[0]["free_bytes_after_release"] == MIN_FREE_BYTES + spare
    warnings = [event for event in events if event["event"] == "disk_warning"]
    assert len(warnings) == warned
    if warned:
        assert warnings[0]["processor_min_free_bytes"] == MIN_FREE_BYTES


def test_mutating_commands_are_exclusive(site: tuple[Path, Path, Path]) -> None:
    root, _, _ = site
    with (root / ".validation-deploy.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(DeployError, match="another validation deployment"):
            _ = host_for(site)("prune", {"keep": 1})


def test_rollback_restores_retained_compose(site: tuple[Path, Path, Path]) -> None:
    root, _, _ = site
    host = host_for(site)
    params = staged(site, host)
    before = (root / "validation-rollback" / NEW_REVISION / "compose.yaml").read_bytes()
    _ = host("activate", params)
    result = host("rollback", {"revision": NEW_REVISION})
    assert result["status"] == "restored"
    assert result["validation_health"] == {
        "reference-api": "healthy",
        "edge": "healthy",
    }
    assert result["public_ingress"] == "not_checked"
    assert (root / "compose.yaml").read_bytes() == before


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("api_image", API + "9" * 64, "live API image"),
        ("edge_image", EDGE + "9" * 64, "live edge image"),
        ("database_sha256", "9" * 64, "live database digest"),
    ],
)
def test_identity_swap_refuses_unplanned_live_state(
    tmp_path: Path, field: str, value: str, message: str
) -> None:
    live = compose(tmp_path, OLD_API, OLD_EDGE, OLD_DB)
    with pytest.raises(HostError, match=message):
        _ = swap_identities(
            live, {**PREVIOUS, field: value}, deployment("2" * 64), tmp_path
        )


def _writable(volumes: list[dict[str, object]]) -> None:
    volumes[0]["read_only"] = False


def _duplicated(volumes: list[dict[str, object]]) -> None:
    volumes.append(deepcopy(volumes[0]))


def _moved(volumes: list[dict[str, object]]) -> None:
    volumes[0]["source"] = "/elsewhere"


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (_writable, "read-only"),
        (_duplicated, "exactly one data bind"),
        (_moved, "bundle bind"),
    ],
)
def test_identity_swap_requires_one_read_only_planned_bind(
    tmp_path: Path,
    mutate: Callable[[list[dict[str, object]]], None],
    message: str,
) -> None:
    live = compose(tmp_path, OLD_API, OLD_EDGE, OLD_DB)
    services = cast(dict[str, dict[str, object]], live["services"])
    mutate(cast(list[dict[str, object]], services["reference-api"]["volumes"]))
    with pytest.raises(HostError, match=message):
        _ = swap_identities(live, PREVIOUS, deployment("2" * 64), tmp_path)


def test_identity_swap_refuses_unknown_startup_policy(tmp_path: Path) -> None:
    live = compose(tmp_path, OLD_API, OLD_EDGE, OLD_DB)
    services = cast(dict[str, dict[str, object]], live["services"])
    cast(dict[str, object], services["reference-api"]["healthcheck"])[
        "start_period"
    ] = "5m"
    with pytest.raises(HostError, match="startup grace is unexpected"):
        _ = swap_identities(
            live, PREVIOUS, deployment("2" * 64), tmp_path / "reference"
        )


@pytest.mark.parametrize("mutation", ["writable", "private", "missing", "api_conflict"])
def test_source_pages_mount_only_the_exact_public_metadata_boundary(
    tmp_path: Path, mutation: str
) -> None:
    live = compose(tmp_path, OLD_API, OLD_EDGE, OLD_DB)
    services = cast(dict[str, dict[str, object]], live["services"])
    public = cast(list[dict[str, object]], services["edge"]["volumes"])
    if mutation == "writable":
        public[0]["read_only"] = False
    elif mutation == "private":
        public[0]["source"] = "/var/lib/minos/control"
    elif mutation == "missing":
        public.clear()
    else:
        cast(list[dict[str, object]], services["reference-api"]["volumes"]).append(
            {**public[0], "source": "/var/lib/minos/archive"}
        )
    with pytest.raises(HostError, match="public metadata bind differs"):
        _ = swap_identities(
            live, PREVIOUS, deployment("2" * 64), tmp_path / "reference"
        )


def test_every_colour_mounts_the_same_usage_directory_once(tmp_path: Path) -> None:
    reference = tmp_path / "reference"
    blue = swap_identities(
        compose(tmp_path, OLD_API, OLD_EDGE, OLD_DB),
        PREVIOUS,
        deployment(OLDER_DB),
        reference,
    )
    live = {"api_image": NEW_API, "edge_image": NEW_EDGE, "database_sha256": OLDER_DB}
    green = swap_identities(blue, live, deployment(OLD_DB), reference)

    def mounts(rendered: dict[str, object], service: str) -> list[dict[str, object]]:
        services = cast(dict[str, dict[str, object]], rendered["services"])
        return [
            volume
            for volume in cast(list[dict[str, object]], services[service]["volumes"])
            if volume["target"] == "/var/lib/minos/usage"
        ]

    first = mounts(blue, "reference-api-blue")
    assert [mount["source"] for mount in first] == [str(tmp_path / "usage")]
    assert mounts(green, "reference-api-green") == first

    first[0]["source"] = "/var/lib/minos/watcher/control"
    with pytest.raises(HostError, match="usage bind differs"):
        _ = swap_identities(blue, live, deployment(OLD_DB), reference)


def test_activation_keeps_recorded_usage_and_refuses_a_redirected_path(
    site: tuple[Path, Path, Path],
) -> None:
    root, _, base = site
    host = host_for(site)
    params = staged(site, host)
    before = (root / "compose.yaml").read_bytes()
    usage = root / "usage"
    usage.symlink_to(base, target_is_directory=True)
    with pytest.raises(DeployError, match="usage path is not a directory"):
        _ = host("activate", params)
    assert (root / "compose.yaml").read_bytes() == before

    usage.unlink()
    usage.mkdir()
    _ = (usage / "mcp-usage.sqlite3").write_bytes(b"counts")
    assert host("activate", params)["status"] == "activated"
    assert (usage / "mcp-usage.sqlite3").read_bytes() == b"counts"


def test_a_retry_repairs_usage_ownership_after_a_failed_activation(
    site: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _, base = site
    params = staged(site, host_for(site))
    before = (root / "compose.yaml").read_bytes()
    monkeypatch.setenv("PATH", f"{base / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(base / "docker-state.json"))
    module = cast(ModuleType, fixed_machine(ValidationActivator(root), monkeypatch))
    new_layout = cast(Callable[[Path, str], object], vars(module)["Layout"])
    activate = cast(
        Callable[[object, dict[str, object]], dict[str, object]],
        vars(module)["activate"],
    )
    owners: list[tuple[Path, int, int]] = []

    def chown(path: Path, uid: int, gid: int) -> None:
        owners.append((path, uid, gid))
        if len(owners) == 1:
            raise PermissionError("chown refused")

    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "chown", chown)
    layout = new_layout(root, "minos")
    usage = root / "usage"

    with pytest.raises(PermissionError, match="chown refused"):
        _ = activate(layout, params)
    assert (root / "compose.yaml").read_bytes() == before

    usage.chmod(0o755)
    assert activate(layout, params)["status"] == "activated"
    assert owners == [(usage, 10004, 10004)] * 2
    assert stat.S_IMODE(usage.stat().st_mode) == 0o700


def test_bundle_archive_is_byte_reproducible(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    for name in ("manifest.json", "minos.db", "review.txt"):
        _ = (bundle / name).write_bytes(name.encode())
    first = bundle_archive(bundle, tmp_path / "first.tar.gz")
    os.utime(bundle / "minos.db", (1, 1))
    assert bundle_archive(bundle, tmp_path / "second.tar.gz") == first


def test_release_and_plan_accept_only_exact_identities() -> None:
    release = {
        "source_revision": NEW_REVISION,
        "run_id": 7,
        "run_attempt": 1,
        "api_image": NEW_API,
        "edge_image": NEW_EDGE,
    }
    _ = Release.model_validate_json(json.dumps(release))
    for field, value in (
        ("api_image", API[:-8] + ":latest"),
        ("edge_image", "ghcr.io/other/edge@sha256:" + "d" * 64),
        ("source_revision", "main"),
    ):
        with pytest.raises(ValidationError):
            _ = Release.model_validate_json(json.dumps({**release, field: value}))
    plan = {
        "deployment": deployment("2" * 64),
        "previous": {**PREVIOUS, "source_revision": None},
        "compose_sha256": "0" * 64,
        "run_id": 7,
        "dataset_id": "1" * 64,
        "bundle": "/tmp/bundle",
        "rank_sample": ["89.02", 4],
        "planned_at": "2026-10-02T00:00:00Z",
    }
    assert Plan.model_validate_json(json.dumps(plan)).rank_sample == ("89.02", 4)


def test_host_refusal_and_empty_answers_surface_as_errors() -> None:
    with pytest.raises(DeployError, match="refused: HostError: nope"):
        _ = parse_host_answer('{"ok": false, "error": "HostError: nope"}\n', "stage")
    with pytest.raises(DeployError, match="returned nothing"):
        _ = parse_host_answer("\n", "stage")


def host_python_programs() -> set[str]:
    configured = cast(
        dict[str, str],
        tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["ruff"][
            "per-file-target-version"
        ],
    )
    return {path for path, target in configured.items() if target == "py312"}


def test_every_shipped_host_program_targets_host_python() -> None:
    # Ruff formats to the target it is given; a host program missing from the
    # py312 list is rewritten with 3.14-only syntax (#272).
    sources = [
        *(ROOT / "scripts").glob("*.py"),
        *(ROOT / "infra/ansible").glob("*.yml"),
    ]
    shipped: set[str] = set()
    for source in sources:
        if source.name.startswith(("smoke_", "test_")):
            continue
        names: list[str] = re.findall(
            r"scripts[\"/ ]+(\w+_host\.py)", source.read_text()
        )
        shipped.update("scripts/" + name for name in names if name != source.name)
    assert shipped == host_python_programs()
    for program in shipped:
        # The production host runs Ubuntu 24.04's Python 3.12.
        _ = ast.parse((ROOT / program).read_text(), feature_version=(3, 12))


@pytest.mark.parametrize("change_operational", [False, True])
def test_partial_rollback_retains_diagnostics_and_original_recovery_baseline(
    site: tuple[Path, Path, Path],
    change_operational: bool,
) -> None:
    root, _, base = site
    host = host_for(site)
    params = staged(site, host)
    _ = host("activate", params)
    state = docker_state(site)
    state["fail_after_api"] = True
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="rollback incomplete") as failed:
        _ = host("rollback", {"revision": NEW_REVISION})
    assert failed.value.details["validation_health"] == {
        "edge": "created",
        "reference-api": "healthy",
        "reference-api-blue": "healthy",
    }
    assert failed.value.details["operational"] == "unchanged"
    assert failed.value.details["recovery"] == "rollback --revision " + NEW_REVISION
    assert (root / "compose.yaml").read_bytes() == (
        root / "validation-rollback" / NEW_REVISION / "compose.yaml"
    ).read_bytes()
    stage = root / "validation-stage" / NEW_REVISION
    record = cast(
        dict[str, object], json.loads((stage / "rollback-operations.log").read_bytes())
    )
    assert record["status"] == "command_failed" and record["exit_code"] == 1
    assert record["failure_classes"] == ["unhealthy"]
    assert cast(int, record["output_bytes"]) > 0
    assert stat.S_IMODE((stage / "rollback-operations.log").stat().st_mode) == 0o600
    assert (
        "PRIVATE_TOKEN"
        not in str(failed.value)
        + json.dumps(failed.value.details)
        + (stage / "rollback-operations.log").read_text()
    )
    baseline = (stage / "rollback-ob.json").read_bytes()
    state = docker_state(site)
    state["fail_after_api"] = False
    if change_operational:
        cast(dict[str, dict[str, object]], state["containers"])["watcher-0"][
            "restarts"
        ] = 3
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    if change_operational:
        with pytest.raises(DeployError, match="rollback incomplete") as retry:
            _ = host("rollback", {"revision": NEW_REVISION})
        assert retry.value.details["operational"] == "changed"
    else:
        result = host("rollback", {"revision": NEW_REVISION})
        assert result["status"] == "restored" and result["identities_match"] is True
        assert result["validation_health"] == {
            "reference-api": "healthy",
            "edge": "healthy",
        }
    assert (stage / "rollback-ob.json").read_bytes() == baseline
    assert (
        json.loads((stage / "rollback-operations.previous.log").read_bytes()) == record
    )


@pytest.mark.parametrize("failure", ["omit_edge", "unhealthy_edge", "wrong_edge_image"])
def test_successful_compose_exit_does_not_override_runtime_state(
    site: tuple[Path, Path, Path],
    failure: str,
) -> None:
    root, _, base = site
    host = host_for(site)
    params = staged(site, host)
    _ = host("activate", params)
    state = docker_state(site)
    state[failure] = True
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="rollback incomplete") as failed:
        _ = host("rollback", {"revision": NEW_REVISION})
    expected_health = {
        "omit_edge": "missing",
        "unhealthy_edge": "unhealthy",
        "wrong_edge_image": "healthy",
    }[failure]
    retained = (
        {} if failure == "wrong_edge_image" else {"reference-api-blue": "healthy"}
    )
    assert failed.value.details["validation_health"] == {
        "edge": expected_health,
        "reference-api": "healthy",
        **retained,
    }
    # A retained superseded colour or a stale edge image is never a match.
    assert failed.value.details["identities_match"] is False
    assert (
        json.loads(
            (
                root / "validation-stage" / NEW_REVISION / "rollback-result.json"
            ).read_bytes()
        )["status"]
        == "incomplete"
    )


def test_rollback_refuses_unrelated_live_compose(site: tuple[Path, Path, Path]) -> None:
    root, _, _ = site
    host = host_for(site)
    _ = staged(site, host)
    current = (root / "compose.yaml").read_bytes() + b" "
    _ = (root / "compose.yaml").write_bytes(current)
    with pytest.raises(DeployError, match="neither the selected candidate"):
        _ = host("rollback", {"revision": NEW_REVISION})
    assert (root / "compose.yaml").read_bytes() == current


def test_remote_nonzero_exit_preserves_host_failure_envelope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    variables = tmp_path / "host.yml"
    _ = variables.write_text(
        "ansible_host: localhost\nansible_port: 22\nansible_user: root\n"
    )
    monkeypatch.setattr(deploy_validation, "HOST_VARS", variables)
    details = {"validation_health": {"reference-api": "healthy", "edge": "created"}}

    def refused(
        *_args: object, **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(
            [],
            2,
            json.dumps(
                {"ok": False, "error": "rollback incomplete", "details": details}
            ).encode(),
            b"PRIVATE_SSH_PATH",
        )

    monkeypatch.setattr(subprocess, "run", refused)
    with pytest.raises(DeployError, match="rollback incomplete") as failed:
        _ = deploy_validation.Host().call("rollback", {"revision": NEW_REVISION})
    assert failed.value.details == details
    assert "PRIVATE_SSH_PATH" not in str(failed.value)


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ('{"ok":true,"result":{}}', 2),
        ('{"ok":true}', 0),
        ('["PRIVATE_PAYLOAD"]', 2),
        ("bad PRIVATE_PAYLOAD", 2),
    ],
)
def test_invalid_or_conflicting_host_answers_never_report_success(
    body: str, code: int
) -> None:
    with pytest.raises(DeployError) as failed:
        _ = parse_host_answer(body, "rollback", code)
    assert "PRIVATE_PAYLOAD" not in str(failed.value)


@pytest.mark.parametrize("mode", ["timeout", "output_limit"])
def test_operational_command_capture_is_bounded_and_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    docker = tmp_path / "docker"
    code = (
        'import time; print("PRIVATE_PAYLOAD", flush=True); time.sleep(60)'
        if mode == "timeout"
        else 'import sys; sys.stderr.write("PRIVATE_PAYLOAD" * 25000)'
    )
    _ = docker.write_text(f"#!{sys.executable}\n{code}\n")
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    # Why: a slow machine would reach a short limit before the output limit.
    limit = 0.2 if mode == "timeout" else HANG_GUARD_S
    monkeypatch.setattr(validation_host, "COMPOSE_TIMEOUT_S", limit)
    record = validation_host.bounded_command(["docker", "compose", "up"])
    assert record["status"] == mode
    assert (
        cast(int, record["output_bytes"]) <= validation_host.MAX_COMMAND_OUTPUT + 4096
    )
    encoded = json.dumps(record)
    assert len(encoded) < 1024 and "PRIVATE_PAYLOAD" not in encoded


@pytest.mark.parametrize("healthy", [False, True])
def test_rollback_success_event_requires_public_ingress(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], healthy: bool
) -> None:
    def restored_call(
        _self: deploy_validation.Host, _command: str, _params: dict[str, object]
    ) -> dict[str, object]:
        return {"status": "restored", "public_ingress": "not_checked"}

    monkeypatch.setattr(deploy_validation.Host, "call", restored_call)

    def initialize(_self: deploy_validation.Host) -> None:
        pass

    def get(_url: str) -> tuple[int, bytes]:
        return (200, b'{"status":"ready"}') if healthy else (503, b"")

    monkeypatch.setattr(deploy_validation.Host, "__init__", initialize)
    monkeypatch.setattr(
        deploy_validation,
        "get",
        get,
    )
    arguments = deploy_validation.Arguments()
    arguments.command, arguments.revision = "rollback", NEW_REVISION
    if healthy:
        deploy_validation.main(arguments)
        event = cast(dict[str, object], json.loads(capsys.readouterr().out))
        assert event["event"] == "rolled_back" and event["public_ingress"] == "healthy"
    else:
        with pytest.raises(DeployError, match="public ingress"):
            deploy_validation.main(arguments)
        assert "rolled_back" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (200, b"<html><a href='mailto:kontakt@minoshealth.pl'>", None),
        (
            200,
            b'<script src="/cdn-cgi/scripts/x/cloudflare-static/email-decode.min.js">',
            "rewritten by the edge proxy",
        ),
        (503, b"", "not served"),
    ],
)
def test_verify_home_refuses_a_proxy_rewritten_homepage(
    monkeypatch: pytest.MonkeyPatch, status: int, body: bytes, error: str | None
) -> None:
    def get(_url: str) -> tuple[int, bytes]:
        return status, body

    monkeypatch.setattr(deploy_validation, "get", get)
    if error is None:
        assert deploy_validation.verify_home("https://example.test") == (
            "served without edge rewriting"
        )
    else:
        with pytest.raises(DeployError, match=error):
            _ = deploy_validation.verify_home("https://example.test")


def test_identity_swap_alternates_blue_and_green(tmp_path: Path) -> None:
    blue = swap_identities(
        compose(tmp_path, OLD_API, OLD_EDGE, OLD_DB),
        PREVIOUS,
        deployment(OLDER_DB),
        tmp_path / "reference",
    )
    following = {**PREVIOUS, "api_image": NEW_API, "edge_image": NEW_EDGE,
                 "database_sha256": OLDER_DB}  # fmt: skip
    reference = tmp_path / "reference"
    green = swap_identities(blue, following, deployment(OLD_DB), reference)
    following = {**following, "database_sha256": OLD_DB}
    back = swap_identities(green, following, deployment(OLDER_DB), reference)
    for rendered, colour in ((green, "green"), (back, "blue")):
        services = cast(dict[str, dict[str, object]], rendered["services"])
        assert [name for name in services if name.startswith("reference-api")] == [
            f"reference-api-{colour}"
        ]
        assert services[f"reference-api-{colour}"]["networks"] == {
            f"reference-{colour}": {"aliases": ["reference-api"]}
        }
        assert services["edge"]["networks"] == {
            "edge": None,
            f"reference-{colour}": None,
        }
        assert list(cast(dict[str, object], services["edge"]["depends_on"])) == [
            f"reference-api-{colour}"
        ]
    networks = cast(dict[str, dict[str, object]], back["networks"])
    assert {name for name in networks if name.startswith("reference-")} == {
        "reference-blue",
        "reference-green",
    }
    assert all(networks[name]["internal"] is True for name in networks)


def _extra_edge_network(live: dict[str, object]) -> None:
    services = cast(dict[str, dict[str, object]], live["services"])
    services["edge"]["networks"] = {"edge": None, "reference": None, "monitoring": None}


def _shared_api_network(live: dict[str, object]) -> None:
    services = cast(dict[str, dict[str, object]], live["services"])
    services["reference-api"]["networks"] = {"reference": None, "edge": None}


def _public_target_network(live: dict[str, object]) -> None:
    cast(dict[str, object], live["networks"])["reference-blue"] = {}


def _second_api(live: dict[str, object]) -> None:
    services = cast(dict[str, dict[str, object]], live["services"])
    services["reference-api-green"] = deepcopy(services["reference-api"])


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (_extra_edge_network, "edge network differs"),
        (_shared_api_network, "API network differs"),
        (_public_target_network, "target API network is not internal"),
        (_second_api, "exactly one reference API"),
    ],
)
def test_identity_swap_refuses_unreviewed_colour_topology(
    tmp_path: Path, mutate: Callable[[dict[str, object]], None], message: str
) -> None:
    live = compose(tmp_path, OLD_API, OLD_EDGE, OLD_DB)
    mutate(live)
    with pytest.raises(HostError, match=message):
        _ = swap_identities(
            live, PREVIOUS, deployment("2" * 64), tmp_path / "reference"
        )


def test_activation_requires_room_for_two_apis(site: tuple[Path, Path, Path]) -> None:
    root, _, _ = site
    live = cast(dict[str, object], json.loads((root / "compose.yaml").read_bytes()))
    services = cast(dict[str, dict[str, object]], live["services"])
    services["reference-api"]["mem_limit"] = "1024g"
    _ = (root / "compose.yaml").write_text(json.dumps(live))
    host = host_for(site)
    params = staged(site, host)
    before = (root / "compose.yaml").read_bytes()
    with pytest.raises(DeployError, match="memory headroom"):
        _ = host("activate", params)
    assert (root / "compose.yaml").read_bytes() == before
    assert not any(
        call[0] == "compose"
        for call in cast(list[list[str]], docker_state(site)["calls"])
    )


def test_rollback_without_room_for_two_apis_retires_first(
    site: tuple[Path, Path, Path],
) -> None:
    root, _, _ = site
    host = host_for(site)
    params = staged(site, host)
    _ = host("activate", params)
    source = root / "validation-rollback" / NEW_REVISION / "compose.yaml"
    prior = cast(dict[str, object], json.loads(source.read_bytes()))
    services = cast(dict[str, dict[str, object]], prior["services"])
    services["reference-api"]["mem_limit"] = "1024g"
    _ = source.write_text(json.dumps(prior))
    offset = len(cast(list[object], docker_state(site)["calls"]))
    result = host("rollback", {"revision": NEW_REVISION})
    assert result["status"] == "restored"
    calls = cast(list[list[str]], docker_state(site)["calls"])[offset:]
    actions = [
        call[0] if call[0] in ("stop", "rm") else call[-1]
        for call in calls
        if call[0] in ("stop", "rm") or (call[0] == "compose" and "up" in call)
    ]
    # Without room for two APIs, recovery accepts downtime over refusal.
    assert actions == ["stop", "rm", "reference-api", "edge"]
    record = root / "validation-stage" / NEW_REVISION / "rollback-operations.log"
    log = cast(dict[str, object], json.loads(record.read_bytes()))
    assert log["overlap"] is False and log["retired"] == ["reference-api-blue"]


def test_failed_retirement_restores_the_previous_release(
    site: tuple[Path, Path, Path],
) -> None:
    root, _, base = site
    host = host_for(site)
    before = (root / "compose.yaml").read_bytes()
    params = staged(site, host)
    state = docker_state(site)
    state["fail_stop"] = True
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="previous release was restored") as failed:
        _ = host("activate", params)
    activation = cast(dict[str, object], failed.value.details["activation_failure"])
    assert activation["phase"] == "retire"
    assert (root / "compose.yaml").read_bytes() == before
    containers = cast(dict[str, dict[str, object]], docker_state(site)["containers"])
    assert sorted(str(value["service"]) for value in containers.values()) == [
        "edge",
        "reference-api",
        "watcher",
    ]


def _stage_data(
    site: tuple[Path, Path, Path], host: Host, bundle: Path | None = None
) -> dict[str, object]:
    _, default, _ = site
    source = bundle or default
    return host(
        "stage-data",
        {
            "bundle": str(source),
            "database_sha256": hashlib.sha256(
                (source / "minos.db").read_bytes()
            ).hexdigest(),
            "compose_sha256": host("inspect", {})["compose_sha256"],
        },
    )


def test_data_activation_keeps_the_live_images_and_rolls_back_by_stage(
    site: tuple[Path, Path, Path],
) -> None:
    root, bundle, _ = site
    host = host_for(site)
    before = (root / "compose.yaml").read_bytes()

    staged_data = _stage_data(site, host)
    activated = host(
        "activate",
        {
            "deployment": staged_data["deployment"],
            "compose_sha256": hashlib.sha256(before).hexdigest(),
            "stage_key": staged_data["stage_key"],
        },
    )
    inspected = host("inspect", {})
    restored = host("rollback", {"revision": staged_data["stage_key"]})

    database = hashlib.sha256((bundle / "minos.db").read_bytes()).hexdigest()
    assert staged_data["stage_key"] == "data-" + database
    assert staged_data["deployment"] == {
        "api_image": OLD_API,
        "edge_image": OLD_EDGE,
        "source_revision": OLD_REVISION,
        "database_sha256": database,
    }
    assert activated["status"] == "activated"
    # The workstation tools keep seeing the code revision.
    assert (inspected["live_revision"], inspected["live_stage"]) == (
        OLD_REVISION,
        "data-" + database,
    )
    assert cast(dict[str, str], inspected["live"])["api_image"] == OLD_API
    calls = cast(list[list[str]], docker_state(site)["calls"])
    assert not any(call[0] == "pull" for call in calls)
    assert restored["status"] == "restored"
    assert (root / "compose.yaml").read_bytes() == before


def test_fake_docker_crash_records_sidecar_log_and_attaches_note(
    site: tuple[Path, Path, Path],
) -> None:
    _, _, base = site
    state_file = base / "docker-state.json"
    _ = state_file.write_text("{truncated")
    host = host_for(site)

    with pytest.raises(DeployError, match="host inspect refused") as refused:
        _ = host("inspect", {})

    assert "fake_docker sidecar log" not in str(refused.value)
    assert "JSONDecodeError" not in str(refused.value)
    log = error_log_path(state_file)
    assert log.is_file()
    logged = log.read_text(encoding="utf-8")
    assert "pid=" in logged
    assert "args=['ps'," in logged
    assert "state_bytes=10" in logged
    assert "JSONDecodeError" in logged
    notes = cast(list[str], getattr(refused.value, "__notes__", []))
    assert any(
        "fake_docker sidecar log:" in note and "JSONDecodeError" in note
        for note in notes
    )


def test_fake_docker_save_uses_pid_temp_file_and_cleans_up_on_replace_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.fixtures import fake_docker

    target = tmp_path / "docker-state.json"
    sibling = tmp_path / "docker-state.json.999999.partial"
    _ = sibling.write_text("other-process")
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(target))
    seen: list[Path] = []

    def fail_replace(src: Path, dst: Path) -> None:
        del dst
        seen.append(Path(src))
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", fail_replace)

    with pytest.raises(OSError, match="replace failed"):
        fake_docker.save({"calls": []})

    expected = target.with_name(f"{target.name}.{os.getpid()}.partial")
    assert seen == [expected]
    assert not expected.exists()
    assert sibling.read_text() == "other-process"


def test_fake_docker_run_cli_does_not_mask_original_error_when_log_unwritable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.fixtures import fake_docker

    monkeypatch.setenv("FAKE_DOCKER_STATE", str(tmp_path / "missing" / "state.json"))

    with pytest.raises(FileNotFoundError) as refused:
        _ = fake_docker.run_cli(["ps"])

    assert refused.value.__context__ is None


@pytest.mark.parametrize("damage", ["extra_file", "symlink", "live_database"])
def test_data_stage_refuses_an_unreviewed_bundle(
    site: tuple[Path, Path, Path], damage: str
) -> None:
    root, bundle, base = site
    host = host_for(site)
    source = bundle
    if damage == "extra_file":
        _ = (bundle / "notes.txt").write_bytes(b"x")
    elif damage == "symlink":
        (bundle / "review.txt").unlink()
        (bundle / "review.txt").symlink_to(base / "docker-state.json")
    else:
        source = base / "live-copy"
        source.mkdir()
        for name in ("manifest.json", "review.txt"):
            _ = (source / name).write_bytes(b"{}")
        live = root / "reference" / OLD_DB / "minos.db"
        _ = live.write_bytes(b"live")
        _ = (source / "minos.db").write_bytes(b"live")

    with pytest.raises(DeployError):
        if damage == "live_database":
            _ = host(
                "stage-data",
                {
                    "bundle": str(source),
                    "database_sha256": OLD_DB,
                    "compose_sha256": host("inspect", {})["compose_sha256"],
                },
            )
        else:
            _ = _stage_data(site, host, source)

    assert not any(
        path.name.startswith("data-") for path in (root / "validation-stage").iterdir()
    )


def test_plan_refuses_a_bundle_that_drops_a_live_release(tmp_path: Path) -> None:
    from minos.ingest.reference_artifact import build_reference_artifact
    from tests.integration.test_reference_artifact import stage_source

    dataset = stage_source(tmp_path)
    bundle = tmp_path / "bundle"
    _ = build_reference_artifact(dataset, tmp_path, bundle)
    release = dataset.sources[0].release_id

    deploy_validation.require_live_sources(bundle, [release])
    with pytest.raises(DeployError, match="icd10-rsk-014-activated"):
        deploy_validation.require_live_sources(
            bundle, [release, "icd10-rsk-014-activated"]
        )
    with pytest.raises(DeployError, match="unreadable"):
        deploy_validation.require_live_sources(bundle, None)


def _full_statistics() -> dict[str, object]:
    """The committed pins, repeated up to the 36 reports a bundle may hold."""
    path = ROOT / "manifests/sources/jgp-statistics.json"
    pinned = cast(dict[str, object], json.loads(path.read_text()))
    reports = cast(list[dict[str, object]], pinned["reports"])
    return {**pinned, "reports": (reports * 3)[:36]}


@pytest.mark.parametrize(
    ("manifest", "sources", "statistics"),
    [
        (None, None, None),
        (b"not json", None, None),
        (b"[]", None, None),
        (b'{"dataset": []}', None, None),
        ({"sources": [{"release_id": "b"}, {"release_id": "a"}]}, ["a", "b"], None),
        ({"jgp_statistics": {"reports": []}}, None, {"reports": []}),
        (
            {"sources": [], "jgp_statistics": _full_statistics()},
            [],
            _full_statistics(),
        ),
    ],
)
def test_inspect_reports_the_live_reports_within_the_answer_bound(
    site: tuple[Path, Path, Path],
    manifest: bytes | dict[str, object] | None,
    sources: list[str] | None,
    statistics: dict[str, object] | None,
) -> None:
    root, _, _ = site
    if manifest is not None:
        content = (
            json.dumps({"dataset": manifest}).encode()
            if isinstance(manifest, dict)
            else manifest
        )
        _ = (root / "reference" / OLD_DB / "manifest.json").write_bytes(content)

    state = host_for(site)("inspect", {})

    assert state["live_sources"] == sources
    assert state["live_statistics"] == statistics


def test_plan_stops_before_it_writes_when_a_live_report_would_be_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = Release(
        api_image=NEW_API,
        edge_image=NEW_EDGE,
        source_revision=NEW_REVISION,
        run_id=1,
        run_attempt=1,
    )
    pinned = cast(
        dict[str, object],
        json.loads((ROOT / "manifests/sources/jgp-statistics.json").read_text()),
    )
    state: dict[str, object] = {
        "live": PREVIOUS,
        "live_revision": OLD_REVISION,
        "live_sources": [],
        "live_statistics": pinned,
    }

    def answer(result: object) -> Callable[..., object]:
        return lambda *_arguments: result

    asked: list[object] = []

    def refuse(_bundle: Path, live: object, replaced: object) -> None:
        asked.extend((live, replaced))
        raise DeployError("lost report")

    monkeypatch.setattr(deploy_validation, "WORK_ROOT", tmp_path / "work")
    monkeypatch.setattr(deploy_validation, "reviewed_source", answer([NEW_REVISION]))
    monkeypatch.setattr(deploy_validation, "resolve_release", answer(release))
    monkeypatch.setattr(
        deploy_validation, "verify_bundle", answer((OLDER_DB, "0" * 64, None))
    )
    monkeypatch.setattr(deploy_validation, "require_live_sources", answer(None))
    monkeypatch.setattr(deploy_validation, "require_live_reports", refuse)
    monkeypatch.setattr(deploy_validation.Host, "__init__", answer(None))
    monkeypatch.setattr(deploy_validation.Host, "call", answer(state))
    arguments = deploy_validation.parser().parse_args(
        ["plan", "--revision", NEW_REVISION, "--run-id", "1", "--bundle", str(tmp_path),
         "--replace-month", "2026-09", "--replace-month", "2026-10"],
        namespace=deploy_validation.Arguments(),
    )  # fmt: skip

    with pytest.raises(DeployError, match="lost report"):
        _ = deploy_validation.plan(arguments)

    assert asked == [
        JgpStatistics.model_validate_json(json.dumps(pinned)),
        ["2026-09", "2026-10"],
    ]
    assert not (tmp_path / "work").exists()


def test_processor_activator_drives_the_host_transition_in_process(
    site: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import processor_host

    root, bundle, base = site
    monkeypatch.setenv("PATH", f"{base / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(base / "docker-state.json"))
    before = (root / "compose.yaml").read_bytes()
    activator = processor_host.ValidationActivator(root)
    _ = fixed_machine(activator, monkeypatch)
    database = hashlib.sha256((bundle / "minos.db").read_bytes()).hexdigest()

    staged_data = activator.stage(bundle, database)
    activated = activator.activate(staged_data)
    activator.finish(staged_data, {"operator": "minos-processor"})
    receipt = root / "validation-stage" / f"data-{database}" / "activation-receipt.json"
    restored = activator.rollback(cast(str, staged_data["stage_key"]))

    assert activated["status"] == "activated"
    assert json.loads(receipt.read_text())["operator"] == "minos-processor"
    assert restored["status"] == "restored"
    assert (root / "compose.yaml").read_bytes() == before
    with pytest.raises(processor_host.HostError, match="already live"):
        _ = activator.stage(root / "reference" / OLD_DB, OLD_DB)


def test_processor_activator_retries_after_a_restored_failed_start(
    site: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from scripts import processor_host

    root, bundle, base = site
    monkeypatch.setenv("PATH", f"{base / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(base / "docker-state.json"))
    state = docker_state(site)
    state["fail_up"] = 1
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    before = (root / "compose.yaml").read_bytes()
    activator = processor_host.ValidationActivator(root)
    _ = fixed_machine(activator, monkeypatch)
    database = hashlib.sha256((bundle / "minos.db").read_bytes()).hexdigest()

    first = activator.stage(bundle, database)
    with pytest.raises(processor_host.HostError, match="previous release was restored"):
        _ = activator.activate(first)
    restored = (root / "compose.yaml").read_bytes()
    second = activator.stage(bundle, database)
    activated = activator.activate(second)

    assert restored == before
    assert second == first
    assert activated["status"] == "activated"


def _activator(
    site: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> ValidationActivator:
    root, _, base = site
    monkeypatch.setenv("PATH", f"{base / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(base / "docker-state.json"))
    activator = ValidationActivator(root)
    _ = fixed_machine(activator, monkeypatch)
    return activator


def _activate_data(activator: ValidationActivator, base: Path, number: int) -> str:
    """One unattended data update, through the runner's own cleanup."""
    bundle = base / f"update-{number}"
    bundle.mkdir()
    for name in ("manifest.json", "minos.db", "review.txt"):
        _ = (bundle / name).write_bytes(f"{name} {number}".encode())
    database = hashlib.sha256((bundle / "minos.db").read_bytes()).hexdigest()
    staged_data = activator.stage(bundle, database)
    _ = activator.activate(staged_data)
    activator.finish(staged_data, {"operator": "minos-processor"})
    return cast(str, staged_data["stage_key"])


def test_a_slow_machine_does_not_fail_a_healthy_data_update(
    site: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _, base = site
    before = (root / "compose.yaml").read_bytes()
    activator = ValidationActivator(root)
    monkeypatch.setenv("PATH", f"{base / 'bin'}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(base / "docker-state.json"))
    module = fixed_machine(activator, monkeypatch)
    for limit in ("UP_WAIT_TIMEOUT_S", "RETIRE_TIMEOUT_S", "DOCKER_TIMEOUT_S"):
        monkeypatch.setattr(module, limit, 0.001)

    stage = _activate_data(activator, base, 0)

    assert activator.rollback(stage)["status"] == "restored"
    assert (root / "compose.yaml").read_bytes() == before


def test_a_slow_machine_does_not_fail_a_healthy_release(
    site: tuple[Path, Path, Path],
) -> None:
    host = host_for(site, startup_wait_s=0.001)

    assert host("activate", staged(site, host))["status"] == "activated"


def test_a_slow_exit_after_the_last_output_is_not_a_failed_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = fixed_machine(ValidationActivator(tmp_path), monkeypatch)
    command = cast(Callable[..., dict[str, object]], vars(module)["bounded_command"])

    record = command(
        ["sh", "-c", "exec >&- 2>&-; sleep 0.3"],
        timeout_s=0.01,
    )

    assert record["status"] == "completed"


@pytest.mark.parametrize("late_start_s", [0.0, 0.3])
def test_a_hung_command_still_ends_in_the_in_process_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, late_start_s: float
) -> None:
    monkeypatch.setattr(host_time, "HANG_GUARD_S", 0.1)
    module = fixed_machine(ValidationActivator(tmp_path), monkeypatch)
    command = cast(Callable[..., dict[str, object]], vars(module)["bounded_command"])
    clock = cast(host_time.HostClock, vars(module)["time"])
    read, delays = clock.monotonic, iter([late_start_s])

    def read_late() -> float:
        # Why: a loaded machine can start the command after the first jump.
        time.sleep(next(delays, 0))
        return read()

    monkeypatch.setattr(clock, "monotonic", read_late)

    record = command(["sleep", "30"])

    assert record["status"] == "timeout"


def test_a_failed_save_leaves_the_docker_stand_in_state_whole(
    site: tuple[Path, Path, Path],
) -> None:
    _, _, base = site
    before = docker_state(site)

    # Why: a call killed by a timeout stops in the same place, but not every time.
    refused = subprocess.run(
        ["sh", "-c", 'ulimit -f 0; exec "$0" ps -aq --no-trunc', base / "bin/docker"],
        capture_output=True,
        timeout=HANG_GUARD_S,
        check=False,
        env={**os.environ, "FAKE_DOCKER_STATE": str(base / "docker-state.json")},
    )

    assert b"File too large" in refused.stderr
    assert b"_record_crash" not in refused.stderr
    assert list(base.glob("*.partial")) == []
    assert docker_state(site) == before


@pytest.mark.parametrize("updates", [1, 2, 3])
def test_data_updates_never_cost_the_way_back_to_the_release_before_the_code(
    site: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch, updates: int
) -> None:
    root, _, base = site
    before_code = (
        root / "validation-rollback" / OLD_REVISION / "compose.yaml"
    ).read_bytes()
    staged_release = root / "validation-stage" / OLD_REVISION / "compose.json"
    _ = staged_release.write_bytes((root / "compose.yaml").read_bytes())
    activator = _activator(site, monkeypatch)

    stages = [_activate_data(activator, base, number) for number in range(updates)]

    remaining = set(cast(dict[str, object], docker_state(site)["images"]))
    assert {"older-api", "older-edge"} <= remaining
    assert not {"stale-api", "stale-watcher"} & remaining
    # Why: walking back needs every bundle on the way, not only the last one.
    for stage in (*reversed(stages), OLD_REVISION):
        assert activator.rollback(stage)["status"] == "restored"
    assert (root / "compose.yaml").read_bytes() == before_code


def test_prune_counts_code_releases_not_the_data_updates_between_them(
    site: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    update = _activate_data(_activator(site, monkeypatch), site[2], 0)
    host = host_for(site)
    live = cast(dict[str, str], host("inspect", {})["live"])
    _ = host("activate", staged(site, host, live))

    kept = {
        keep: cast(list[str], host("prune", {"keep": keep})["retained_compose"])
        for keep in (1, 2)
    }

    newest = f"validation-rollback/{NEW_REVISION}/compose.yaml"
    assert newest in kept[1]
    assert f"validation-rollback/{update}/compose.yaml" not in kept[1]
    assert [path for path in kept[2] if path.startswith("validation-rollback/")] == [
        newest,
        f"validation-rollback/{update}/compose.yaml",
        f"validation-rollback/{OLD_REVISION}/compose.yaml",
    ]


def test_prune_ends_the_chain_at_a_release_without_a_stage_record(
    site: tuple[Path, Path, Path],
) -> None:
    dry = host_for(site)("prune", {"keep": 5})

    assert [
        path
        for path in cast(list[str], dry["retained_compose"])
        if path.startswith("validation-rollback/")
    ] == [f"validation-rollback/{OLD_REVISION}/compose.yaml"]


def test_prune_on_a_first_release_has_no_way_back_to_keep(
    site: tuple[Path, Path, Path],
) -> None:
    root, _, _ = site
    (root / "validation-rollback" / OLD_REVISION / "compose.yaml").unlink()

    dry = host_for(site)("prune", {"keep": 1})

    assert not [
        path
        for path in cast(list[str], dry["retained_compose"])
        if path.startswith("validation-rollback/")
    ]
    assert dry["bundles"] == [OLDER_DB]


def test_prune_stops_on_rollback_files_that_name_each_other(
    site: tuple[Path, Path, Path],
) -> None:
    root, _, _ = site
    first, second = "data-" + "7" * 64, "data-" + "8" * 64
    for stage, target in ((first, "8" * 64), (second, "7" * 64)):
        directory = root / "validation-stage" / stage
        directory.mkdir()
        _ = (directory / "deployment.json").write_text(
            json.dumps(
                {
                    "api_image": OLD_API,
                    "edge_image": OLD_EDGE,
                    "source_revision": OLD_REVISION,
                    "database_sha256": stage.removeprefix("data-"),
                }
            )
        )
        source = root / "validation-rollback" / stage / "compose.yaml"
        source.parent.mkdir(parents=True)
        _ = source.write_text(json.dumps(compose(root, OLD_API, OLD_EDGE, target)))
    _ = (root / "compose.yaml").write_text(
        json.dumps(compose(root, OLD_API, OLD_EDGE, "7" * 64))
    )

    retained = host_for(site)("prune", {"keep": 1})["retained_compose"]

    assert [
        path
        for path in cast(list[str], retained)
        if path.startswith("validation-rollback/")
    ] == [f"validation-rollback/{stage}/compose.yaml" for stage in (first, second)]


@pytest.mark.parametrize(
    ("tools", "search_error", "icd10", "icd9", "jgp", "accepted"),
    [
        (12, False, "ok", "no_results", "ok", True),
        (12, False, "ok", "no_results", "not_covered", True),
        (11, False, "ok", "no_results", "ok", False),
        (12, True, "ok", "no_results", "ok", False),
        (12, False, "LIMIT", "no_results", "ok", False),
        (12, False, "ok", "LIMIT", "ok", False),
        (12, False, "no_results", "ok", "ok", False),
        (12, False, "ok", "not_covered", "ok", False),
        (12, False, "ok", "ok", "BUSY", False),
    ],
    ids=[
        "complete",
        "bundle_without_a_catalog",
        "missing_tool",
        "failing_search",
        "icd10_over_budget",
        "icd9_over_budget",
        "icd10_finds_nothing",
        "not_covered_is_only_for_jgp",
        "jgp_busy",
    ],
)
def test_verify_mcp_requires_the_catalog_and_a_real_search(
    monkeypatch: pytest.MonkeyPatch,
    tools: int,
    search_error: bool,
    icd10: str,
    icd9: str,
    jgp: str,
    accepted: bool,
) -> None:
    # The shape is the real tools/call result, read from production for #294.
    def system(name: str, status: str) -> dict[str, object]:
        hits = [{"code": "J18.9"}] if status == "ok" else []
        return {"system": name, "status": status, "results": hits}

    def answer(_base: str, method: str, params: dict[str, object]) -> dict[str, object]:
        if method == "tools/list":
            return {"tools": [{"name": f"tool-{index}"} for index in range(tools)]}
        assert cast(dict[str, object], params["arguments"])["limit"] == 20
        return {
            "isError": search_error,
            "structuredContent": {
                "systems": [
                    system("icd10-pl", icd10),
                    system("icd9-pl", icd9),
                    system("jgp", jgp),
                ]
            },
        }

    monkeypatch.setattr(deploy_validation, "_mcp", answer)

    if accepted:
        assert deploy_validation.verify_mcp("https://example.test").startswith(
            "12 tools"
        )
    else:
        with pytest.raises(DeployError, match="public MCP"):
            _ = deploy_validation.verify_mcp("https://example.test")


@pytest.mark.parametrize(
    ("answer", "accepted"),
    [
        ({"isError": False, "structuredContent": {"title": "x"}}, True),
        (
            {"isError": True, "structuredContent": {"error": {"code": "NOT_FOUND"}}},
            True,
        ),
        ({"isError": True, "structuredContent": {"error": {"code": "LIMIT"}}}, False),
        ({"isError": True, "structuredContent": {"error": {"code": "BUSY"}}}, False),
    ],
    ids=["served", "bundle_without_icd11", "over_budget", "busy"],
)
def test_verify_code_read_refuses_a_failing_icd11_read(
    monkeypatch: pytest.MonkeyPatch, answer: dict[str, object], accepted: bool
) -> None:
    # Pages are cached at the edge, so this must be a call that reaches the API.
    def call(_base: str, method: str, params: dict[str, object]) -> dict[str, object]:
        assert (method, params["name"]) == ("tools/call", "get_code")
        return answer

    monkeypatch.setattr(deploy_validation, "_mcp", call)
    if accepted:
        assert "ICD-11" in deploy_validation.verify_code_read("https://example.test")
    else:
        with pytest.raises(DeployError, match="ICD-11 code read"):
            _ = deploy_validation.verify_code_read("https://example.test")


def test_long_events_print_a_summary_and_keep_every_event_in_the_log(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    # Operators piped deploy output through tail and lost events (#272).
    log = tmp_path / "events.jsonl"
    monkeypatch.setattr(deploy_validation, "event_log", log)
    removed = [f"sha256:{index:064x}" for index in range(100)]
    deploy_validation.report("pruned", {"removed": removed, "apply": True})
    deploy_validation.report("inspected", {"live_sources": removed})
    deploy_validation.report("failed", {"error": "nope", "details": {"r": removed}})
    printed = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert printed[0] == {
        "event": "pruned",
        "apply": True,
        "log": str(log),
        "omitted": ["removed"],
    }
    assert printed[1] == {"event": "inspected", "live_sources": removed}
    assert printed[2]["details"] == {"r": removed}
    logged = [
        cast(dict[str, object], json.loads(line))
        for line in log.read_text().splitlines()
    ]
    assert [event["event"] for event in logged] == ["pruned", "inspected", "failed"]
    assert logged[0]["removed"] == removed


def test_plan_samples_the_rank_on_todays_icd9_page_and_verify_needs_it_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from minos.http.app import create_app
    from minos.ingest.reference_artifact import build_reference_artifact
    from tests.integration.test_komunikat_reference import (
        BOUNDARY_DAY,
        later_release_manifest,
    )

    bundles: dict[bool, Path] = {}
    for ranked in (False, True):
        root = tmp_path / ("ranked" if ranked else "unranked")
        bundles[ranked] = root / "bundle"
        _ = build_reference_artifact(
            later_release_manifest(root, ranked=ranked), root, bundles[ranked]
        )
    eve = BOUNDARY_DAY - timedelta(days=1)
    for bundle in bundles.values():
        assert deploy_validation.verify_bundle(bundle, eve)[2] == ("00.00001", 0)
    assert deploy_validation.verify_bundle(bundles[True], BOUNDARY_DAY)[2] == (
        "00.00001",
        0,
    )
    with pytest.raises(DeployError, match="in force on 2026-01-01 has no SZP rank"):
        _ = deploy_validation.verify_bundle(bundles[False], BOUNDARY_DAY)

    def stubbed(_base: str) -> str:
        return "stubbed"

    for name in (
        *("verify_home", "verify_mcp", "verify_code_read"),
        "require_same_checkout",
    ):
        monkeypatch.setattr(deploy_validation, name, stubbed)
    for ranked, bundle in bundles.items():
        plan = Plan.model_construct(
            deployment=Deployment.model_construct(source_revision=NEW_REVISION),
            dataset_id=deploy_validation.verify_bundle(bundle, eve)[1],
            rank_sample=("00.00001", 0),
            jgp_sample=None,
            conditions_sample=None,
        )
        with TestClient(create_app(bundle)) as client:

            def get(url: str) -> tuple[int, bytes]:
                response = client.get(url.removeprefix("https://example.test"))
                return response.status_code, response.content

            monkeypatch.setattr(deploy_validation, "get", get)
            if ranked:
                checks = deploy_validation.verify(plan, None, "https://example.test")
                assert checks["rank_page"] == "00.00001 shows Ranga 0"
            else:
                with pytest.raises(DeployError, match="rank page for 00.00001"):
                    _ = deploy_validation.verify(plan, None, "https://example.test")
