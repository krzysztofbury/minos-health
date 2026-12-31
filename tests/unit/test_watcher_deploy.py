import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from scripts import deploy_watcher, validation_host, watcher_host
from scripts.deploy_validation import HOST_PROGRAM, DeployError, parse_host_answer
from tests.fixtures.host_time import HANG_GUARD_S
from tests.unit.test_validation_deploy import (
    NEW_REVISION,
    STALE_WATCHER,
    WATCHER,
    docker_state,
)
from tests.unit.test_validation_deploy import (
    site as site,
)


@pytest.fixture
def staged(site: tuple[Path, Path, Path]) -> tuple[Path, Path, Path]:
    root, _, base = site
    content, document = validation_host.load_compose(root / "compose.yaml")
    original = watcher_host.service(document)
    original.update(
        command=["watcher", "run"],
        environment={
            "MINOS_WATCHER_SCHEDULER_PAUSED": "false",
            "MINOS_WATCHER_IMAGE_DIGEST": WATCHER.split("@")[1],
            "MINOS_WATCHER_RUNTIME_IMAGE_DIGEST": WATCHER.split("@")[1],
        },
    )
    content = validation_host.canonical(document)
    _ = (root / "compose.yaml").write_bytes(content)
    state = docker_state(site)
    containers = cast(dict[str, dict[str, object]], state["containers"])
    containers["watcher-0"]["restarts"] = 0
    for service in ("cloudflared", "uptime-kuma"):
        containers[service + "-0"] = {
            "service": service,
            "image": "maintenance",
            "health": "healthy",
            "restarts": 0,
        }
    _ = (base / "docker-state.json").write_text(json.dumps(state))
    directory = root / "watcher-stage" / NEW_REVISION
    directory.mkdir(parents=True)
    _ = (directory / "previous.json").write_bytes(content)
    _ = (directory / "candidate.json").write_bytes(
        validation_host.canonical(watcher_host.render(document, STALE_WATCHER))
    )
    expected = sorted(
        [
            [cast(str, row["service"]), identifier, str(row["restarts"])]
            for identifier, row in containers.items()
            if row["service"] != "watcher"
        ]
    )
    _ = (directory / "baseline.json").write_text(json.dumps(expected))
    _ = (directory / "prepared.json").write_text(
        json.dumps({"revision": NEW_REVISION, "root": str(root)})
    )
    return site


def call(
    site: tuple[Path, Path, Path],
    command: str,
    params: dict[str, object] | None = None,
    program: bytes | None = None,
) -> dict[str, object]:
    root, _, base = site
    payload = base64.urlsafe_b64encode(
        json.dumps(params or {"revision": NEW_REVISION, "root": str(root)}).encode()
    ).decode()
    result = subprocess.run(
        [sys.executable, "-", command, payload],
        input=deploy_watcher.program() if program is None else program,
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


def test_only_watcher_changes_and_explicit_rollback_preserves_original_bytes(
    staged: tuple[Path, Path, Path],
) -> None:
    original = (staged[0] / "compose.yaml").read_bytes()
    before = docker_state(staged)["containers"]
    assert call(staged, "activate")["event"] == "watcher_activated"
    after = cast(dict[str, dict[str, object]], docker_state(staged)["containers"])
    assert "watcher-0" not in after
    assert {key: row for key, row in after.items() if row["service"] != "watcher"} == {
        key: row
        for key, row in cast(dict[str, dict[str, object]], before).items()
        if row["service"] != "watcher"
    }
    assert call(staged, "rollback")["event"] == "watcher_rolled_back"
    assert (staged[0] / "compose.yaml").read_bytes() == original
    calls = cast(list[list[str]], docker_state(staged)["calls"])
    ups = [args for args in calls if "up" in args]
    assert all(args[-1] == "watcher" and "--no-deps" in args for args in ups)


@pytest.mark.parametrize(
    ("label", "revision"), [("5" * 40, "5" * 40), ("", None), ("main", None)]
)
def test_the_live_watcher_revision_is_read_from_its_image(
    staged: tuple[Path, Path, Path], label: str, revision: str | None
) -> None:
    root = staged[0]
    state = docker_state(staged)
    images = cast(dict[str, dict[str, object]], state["images"])
    images["watcher"]["revision"] = label
    images["stale-watcher"]["revision"] = NEW_REVISION
    _ = (staged[2] / "docker-state.json").write_text(json.dumps(state))

    facts = call(staged, "watcher-inspect", {"root": str(root)})

    assert facts["live_watcher_revision"] == revision
    assert facts["compose_sha256"] == validation_host.sha256_bytes(
        (root / "compose.yaml").read_bytes()
    )


@pytest.mark.parametrize("live_is_newer", [False, True])
def test_a_plan_reads_the_live_watcher_with_the_program_it_sends(
    staged: tuple[Path, Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    live_is_newer: bool,
) -> None:
    older, newer = "5" * 40, "6" * 40
    state = docker_state(staged)
    images = cast(dict[str, dict[str, object]], state["images"])
    images["watcher"]["revision"] = newer if live_is_newer else older
    _ = (staged[2] / "docker-state.json").write_text(json.dumps(state))

    class StagedHost:
        def call(
            self,
            command: str,
            params: dict[str, object],
            *,
            program: bytes | None = None,
        ) -> dict[str, object]:
            sent = HOST_PROGRAM.read_bytes() if program is None else program
            return call(staged, command, {**params, "root": str(staged[0])}, sent)

    def on_main(_revision: str) -> list[str]:
        return [newer, NEW_REVISION, older]

    def accepted(_plan: deploy_watcher.WatcherPlan) -> None:
        return None

    plan = tmp_path / "plan.json"
    monkeypatch.setattr(deploy_watcher, "Host", StagedHost)
    monkeypatch.setattr(deploy_watcher, "reviewed_source", on_main)
    monkeypatch.setattr(deploy_watcher, "published", accepted)
    planning = ("--revision", NEW_REVISION, "--image", STALE_WATCHER)
    arguments = ["plan", "--plan", str(plan), *planning, "--publish-run", "1"]
    monkeypatch.setattr(sys, "argv", ["deploy_watcher", *arguments])

    if live_is_newer:
        with pytest.raises(SystemExit):
            deploy_watcher.main()
        assert "older than the live one" in capsys.readouterr().out
        assert not plan.exists()
    else:
        deploy_watcher.main()
        assert plan.exists()


def test_partial_watcher_replacement_restores_prior_image(
    staged: tuple[Path, Path, Path],
) -> None:
    original = (staged[0] / "compose.yaml").read_bytes()
    state = docker_state(staged)
    state["fail_after_watcher"] = 1
    _ = (staged[2] / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError, match="activation failed") as failure:
        _ = call(staged, "activate")
    assert failure.value.details["recovery"] == {
        "preserved": True,
        "healthy": True,
        "watcher_image_matches": True,
    }
    assert (staged[0] / "compose.yaml").read_bytes() == original


@pytest.mark.parametrize("change", ["compose", "preserved"])
def test_activation_refuses_changed_baseline_before_up(
    staged: tuple[Path, Path, Path], change: str
) -> None:
    if change == "compose":
        with (staged[0] / "compose.yaml").open("ab") as target:
            _ = target.write(b" ")
    else:
        state = docker_state(staged)
        cast(dict[str, dict[str, object]], state["containers"])["edge-0"][
            "restarts"
        ] = 1
        _ = (staged[2] / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError):
        _ = call(staged, "activate")
    assert not any(
        "up" in args for args in cast(list[list[str]], docker_state(staged)["calls"])
    )


def test_unrelated_compose_and_changed_preserved_service_cannot_claim_recovery(
    staged: tuple[Path, Path, Path],
) -> None:
    state = docker_state(staged)
    state["restart_edge_on_up"] = True
    _ = (staged[2] / "docker-state.json").write_text(json.dumps(state))
    with pytest.raises(DeployError) as failure:
        _ = call(staged, "activate")
    assert failure.value.details["recovery"] == {"restored": False}
    assert failure.value.details["failure"] == {
        "preserved": False,
        "healthy": True,
        "watcher_image_matches": True,
    }
    with pytest.raises(DeployError):
        _ = call(staged, "rollback")
    with (staged[0] / "compose.yaml").open("ab") as target:
        _ = target.write(b" ")
    with pytest.raises(DeployError, match="unrelated live compose"):
        _ = call(staged, "rollback")


@pytest.mark.parametrize("changed", ["none", "dispatch", "publication", "ci", "digest"])
def test_release_gate_binds_successful_main_build_to_artifact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    plan = deploy_watcher.WatcherPlan(
        revision=NEW_REVISION,
        image=STALE_WATCHER,
        compose_sha256="a" * 64,
        publish_run=123,
    )
    monkeypatch.setenv("TMPDIR", str(tmp_path))

    def run(arguments: list[str]) -> str:
        if arguments[:3] == ["gh", "run", "view"]:
            return json.dumps(
                {
                    "headSha": NEW_REVISION,
                    "conclusion": "failure" if changed == "publication" else "success",
                    "workflowName": "Publish watcher image",
                    "headBranch": "main",
                    "event": "workflow_dispatch",
                }
            )
        if arguments[:3] == ["gh", "run", "list"]:
            return json.dumps(
                [
                    {
                        "conclusion": "failure" if changed == "ci" else "success",
                        # Main CI runs on push again since #272.
                        "event": "workflow_dispatch"
                        if changed == "dispatch"
                        else "push",
                    }
                ]
            )
        assert arguments[:3] == ["gh", "run", "download"]
        _ = (Path(arguments[-1]) / "watcher-release.json").write_text(
            json.dumps(
                {
                    "revision": NEW_REVISION,
                    "image": WATCHER if changed == "digest" else STALE_WATCHER,
                    "publish_run": 123,
                    "run_attempt": 1,
                }
            )
        )
        return ""

    monkeypatch.setattr(deploy_watcher, "run", run)
    if changed in ("none", "dispatch"):
        deploy_watcher.published(plan)
    else:
        with pytest.raises(DeployError):
            deploy_watcher.published(plan)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("apis", "accepted"),
    [
        (["reference-api"], True),
        (["reference-api-green"], True),
        (["reference-api-blue", "reference-api-green"], False),
        ([], False),
    ],
)
def test_watcher_baseline_preserves_exactly_one_api_colour(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    apis: list[str],
    accepted: bool,
) -> None:
    services = [*apis, "edge", "cloudflared", "uptime-kuma", "watcher"]
    records = [(name, name + "-0", "0", "healthy") for name in sorted(services)]

    def containers(_layout: validation_host.Layout) -> list[tuple[str, str, str, str]]:
        return records

    monkeypatch.setattr(validation_host, "containers", containers)
    layout = validation_host.Layout(tmp_path, "minos")
    if accepted:
        assert [row[0] for row in watcher_host.baseline(layout)] == sorted(
            [*apis, "edge", "cloudflared", "uptime-kuma"]
        )
    else:
        with pytest.raises(validation_host.HostError, match="unexpected live"):
            _ = watcher_host.baseline(layout)


_R2_STORAGE = {
    "bucket": "minos-archive",
    "endpoint": "https://0123456789abcdef0123456789abcdef.eu.r2.cloudflarestorage.com",
}
_AWS_KEY = (
    b"[default]\naws_access_key_id = AKIA"
    + b"A" * 16
    + b"\naws_secret_access_key = "
    + b"a" * 40
    + b"\n"
)
_R2_KEY = (
    b"[default]\naws_access_key_id = "
    + b"1" * 32
    + b"\naws_secret_access_key = "
    + b"2" * 64
    + b"\n"
)


def _storage_site(staged: tuple[Path, Path, Path]) -> dict[str, object]:
    """The live AWS layout (#200): S3 environment and a mounted key file."""
    root = staged[0]
    credentials = root / "watcher-aws-credentials"
    _ = credentials.write_bytes(_AWS_KEY)
    credentials.chmod(0o440)
    _, document = validation_host.load_compose(root / "compose.yaml")
    watcher = watcher_host.service(document)
    environment = cast(dict[str, str], watcher["environment"])
    environment.update(
        AWS_DEFAULT_REGION="eu-central-1",
        AWS_REGION="eu-central-1",
        AWS_SHARED_CREDENTIALS_FILE="/run/secrets/aws-credentials",
        MINOS_WATCHER_ARCHIVE_BACKEND="s3",
        MINOS_WATCHER_S3_BUCKET="minos-health-snapshots",
        MINOS_WATCHER_S3_EXPECTED_BUCKET_OWNER="123456789012",
    )
    watcher["volumes"] = [
        {
            "type": "bind",
            "source": str(credentials),
            "target": "/run/secrets/aws-credentials",
            "read_only": True,
        }
    ]
    content = validation_host.canonical(document)
    _ = (root / "compose.yaml").write_bytes(content)
    storage = {
        **_R2_STORAGE,
        "credentials_sha256": validation_host.sha256_bytes(_R2_KEY),
    }
    directory = root / "watcher-stage" / NEW_REVISION
    _ = (directory / "previous.json").write_bytes(content)
    _ = (directory / "candidate.json").write_bytes(
        validation_host.canonical(watcher_host.render(document, STALE_WATCHER, storage))
    )
    _ = (directory / "storage-credentials").write_bytes(_R2_KEY)
    params: dict[str, object] = {
        "revision": NEW_REVISION,
        "root": str(root),
        "storage": storage,
    }
    _ = (directory / "prepared.json").write_text(json.dumps(params))
    return params


def test_storage_render_moves_aws_environment_to_r2_exactly_once(
    staged: tuple[Path, Path, Path],
) -> None:
    params = _storage_site(staged)
    _, document = validation_host.load_compose(staged[0] / "compose.yaml")
    storage = cast(dict[str, str], params["storage"])

    environment = cast(
        dict[str, str],
        watcher_host.service(watcher_host.render(document, STALE_WATCHER, storage))[
            "environment"
        ],
    )

    assert not {"AWS_REGION", "AWS_DEFAULT_REGION"} & set(environment)
    assert "MINOS_WATCHER_S3_EXPECTED_BUCKET_OWNER" not in environment
    assert environment["MINOS_WATCHER_S3_BUCKET"] == "minos-archive"
    assert environment["MINOS_WATCHER_S3_ENDPOINT"] == storage["endpoint"]
    migrated = watcher_host.render(document, STALE_WATCHER, storage)
    with pytest.raises(validation_host.HostError, match="not the AWS S3 layout"):
        _ = watcher_host.render(migrated, STALE_WATCHER, storage)


def test_storage_activation_swaps_key_with_compose_and_rollback_restores_both(
    staged: tuple[Path, Path, Path],
) -> None:
    params = _storage_site(staged)
    credentials = staged[0] / "watcher-aws-credentials"
    original = (staged[0] / "compose.yaml").read_bytes()

    assert call(staged, "activate", params)["event"] == "watcher_activated"
    assert credentials.read_bytes() == _R2_KEY
    assert oct(credentials.stat().st_mode & 0o777) == "0o440"
    live = watcher_host.service(
        validation_host.load_compose(staged[0] / "compose.yaml")[1]
    )
    assert "MINOS_WATCHER_S3_ENDPOINT" in cast(dict[str, str], live["environment"])

    assert call(staged, "rollback", params)["event"] == "watcher_rolled_back"
    assert credentials.read_bytes() == _AWS_KEY
    assert (staged[0] / "compose.yaml").read_bytes() == original


def test_failed_storage_activation_restores_the_previous_key(
    staged: tuple[Path, Path, Path],
) -> None:
    params = _storage_site(staged)
    state = docker_state(staged)
    state["fail_after_watcher"] = 1
    _ = (staged[2] / "docker-state.json").write_text(json.dumps(state))

    with pytest.raises(DeployError, match="activation failed"):
        _ = call(staged, "activate", params)

    assert (staged[0] / "watcher-aws-credentials").read_bytes() == _AWS_KEY


@pytest.mark.parametrize("fault", ["none", "mode", "digest", "schema"])
def test_storage_key_upload_must_be_private_planned_and_r2_shaped(
    staged: tuple[Path, Path, Path], fault: str
) -> None:
    params = _storage_site(staged)
    root = staged[0]
    target = root / "watcher-stage" / NEW_REVISION
    (target / "storage-credentials").unlink()
    _, document = validation_host.load_compose(root / "compose.yaml")
    migration = cast(dict[str, str], params["storage"])
    upload = root / "upload"
    content = _AWS_KEY if fault == "schema" else _R2_KEY
    _ = upload.write_bytes(content)
    upload.chmod(0o644 if fault == "mode" else 0o600)
    if fault == "digest":
        migration = {**migration, "credentials_sha256": "0" * 64}

    if fault == "none":
        staged_key = watcher_host.stage_credentials(upload, target, document, migration)
        assert staged_key.read_bytes() == _R2_KEY
        assert oct(staged_key.stat().st_mode & 0o777) == "0o440"
    else:
        with pytest.raises(validation_host.HostError):
            _ = watcher_host.stage_credentials(upload, target, document, migration)
        assert not (target / "storage-credentials").exists()
    assert not upload.exists()


_WORKER = "https://dane-gov.worker.test"
_PROXY_KEY = b"k" * 43 + b"\n"
_OLD_PROXY_KEY = b"o" * 43 + b"\n"


_ROUTES = pytest.mark.parametrize(
    "route", watcher_host.ROUTES, ids=[route.label for route in watcher_host.ROUTES]
)


def _proxy_site(
    route: watcher_host.Route,
    staged: tuple[Path, Path, Path],
    *,
    installed: bytes | None = None,
) -> dict[str, object]:
    """A live watcher with its R2 key mounted, before the Worker egress (#349)."""
    root = staged[0]
    credentials = root / "etc/watcher/aws/credentials"
    credentials.parent.mkdir(parents=True, mode=0o750)
    _ = credentials.write_bytes(_R2_KEY)
    credentials.chmod(0o440)
    if installed is not None:
        key = root / "etc/watcher" / route.directory / "proxy-key"
        key.parent.mkdir(mode=0o750)
        _ = key.write_bytes(installed)
        key.chmod(0o440)
    _, document = validation_host.load_compose(root / "compose.yaml")
    watcher = watcher_host.service(document)
    watcher["volumes"] = [
        {
            "type": "bind",
            "source": str(credentials),
            "target": "/run/secrets/aws-credentials",
            "read_only": True,
        }
    ]
    if installed is not None:
        watcher_host.proxy_environment(
            route, watcher, {"origin": _WORKER, "key_sha256": "0" * 64}
        )
    content = validation_host.canonical(document)
    _ = (root / "compose.yaml").write_bytes(content)
    egress = {"origin": _WORKER, "key_sha256": validation_host.sha256_bytes(_PROXY_KEY)}
    directory = root / "watcher-stage" / NEW_REVISION
    _ = (directory / "previous.json").write_bytes(content)
    _ = (directory / "candidate.json").write_bytes(
        validation_host.canonical(
            watcher_host.render(document, STALE_WATCHER, None, [(route, egress)])
        )
    )
    _ = (directory / route.secret).write_bytes(_PROXY_KEY)
    params: dict[str, object] = {
        "revision": NEW_REVISION,
        "root": str(root),
        route.plan_field: egress,
    }
    _ = (directory / "prepared.json").write_text(json.dumps(params))
    return params


@pytest.mark.parametrize(
    ("route", "name", "directory"),
    [
        (watcher_host.DANE_GOV, "DANE_GOV", "dane-gov"),
        (watcher_host.RSK, "RSK", "rsk"),
    ],
)
def test_proxy_render_adds_one_read_only_key_mount_and_its_environment(
    route: watcher_host.Route,
    name: str,
    directory: str,
    staged: tuple[Path, Path, Path],
) -> None:
    params = _proxy_site(route, staged)
    _, document = validation_host.load_compose(staged[0] / "compose.yaml")
    egress = cast(dict[str, str], params[route.plan_field])

    rendered = watcher_host.render(document, STALE_WATCHER, None, [(route, egress)])
    # A later key rotation renders the same layout, never a second mount.
    rotated = watcher_host.render(rendered, STALE_WATCHER, None, [(route, egress)])

    for result in (rendered, rotated):
        watcher = watcher_host.service(result)
        environment = cast(dict[str, str], watcher["environment"])
        assert environment[f"MINOS_WATCHER_{name}_PROXY_ORIGIN"] == _WORKER
        assert environment[f"MINOS_WATCHER_{name}_PROXY_KEY_FILE"] == (
            f"/run/secrets/{directory}-proxy-key"
        )
        assert watcher_host.proxy_mount(route, watcher) == {
            "type": "bind",
            "source": str(staged[0] / "etc/watcher" / directory / "proxy-key"),
            "target": f"/run/secrets/{directory}-proxy-key",
            "read_only": True,
        }
    assert _PROXY_KEY.strip() not in validation_host.canonical(rotated)


@_ROUTES
def test_proxy_activation_installs_the_key_and_rollback_removes_it(
    route: watcher_host.Route,
    staged: tuple[Path, Path, Path],
) -> None:
    params = _proxy_site(route, staged)
    key = staged[0] / "etc/watcher" / route.directory / "proxy-key"
    original = (staged[0] / "compose.yaml").read_bytes()

    assert call(staged, "activate", params)["event"] == "watcher_activated"
    assert key.read_bytes() == _PROXY_KEY
    assert oct(key.stat().st_mode & 0o777) == "0o440"
    assert oct(key.parent.stat().st_mode & 0o777) == "0o750"

    assert call(staged, "rollback", params)["event"] == "watcher_rolled_back"
    assert not key.exists()
    assert (staged[0] / "compose.yaml").read_bytes() == original


@_ROUTES
def test_a_rotated_proxy_key_rolls_back_to_the_previous_key(
    route: watcher_host.Route,
    staged: tuple[Path, Path, Path],
) -> None:
    params = _proxy_site(route, staged, installed=_OLD_PROXY_KEY)
    key = staged[0] / "etc/watcher" / route.directory / "proxy-key"

    assert call(staged, "activate", params)["event"] == "watcher_activated"
    assert key.read_bytes() == _PROXY_KEY
    assert call(staged, "rollback", params)["event"] == "watcher_rolled_back"
    assert key.read_bytes() == _OLD_PROXY_KEY


@_ROUTES
def test_failed_proxy_activation_removes_the_new_key(
    route: watcher_host.Route,
    staged: tuple[Path, Path, Path],
) -> None:
    params = _proxy_site(route, staged)
    state = docker_state(staged)
    state["fail_after_watcher"] = 1
    _ = (staged[2] / "docker-state.json").write_text(json.dumps(state))

    with pytest.raises(DeployError, match="activation failed"):
        _ = call(staged, "activate", params)

    assert not (staged[0] / "etc/watcher" / route.directory / "proxy-key").exists()


@_ROUTES
@pytest.mark.parametrize("fault", ["none", "mode", "digest", "schema"])
def test_proxy_key_upload_must_be_private_planned_and_key_shaped(
    route: watcher_host.Route, staged: tuple[Path, Path, Path], fault: str
) -> None:
    params = _proxy_site(route, staged)
    root = staged[0]
    target = root / "watcher-stage" / NEW_REVISION
    (target / route.secret).unlink()
    _, document = validation_host.load_compose(root / "compose.yaml")
    egress = cast(dict[str, str], params[route.plan_field])
    upload = root / "upload"
    _ = upload.write_bytes(b"short\n" if fault == "schema" else _PROXY_KEY)
    upload.chmod(0o644 if fault == "mode" else 0o600)
    if fault == "digest":
        egress = {**egress, "key_sha256": "0" * 64}

    if fault == "none":
        staged_key = watcher_host.stage_proxy_key(
            route, upload, target, document, egress
        )
        assert staged_key.read_bytes() == _PROXY_KEY
        assert oct(staged_key.stat().st_mode & 0o777) == "0o440"
    else:
        with pytest.raises(validation_host.HostError):
            _ = watcher_host.stage_proxy_key(route, upload, target, document, egress)
        assert not (target / route.secret).exists()
    assert not upload.exists()


@_ROUTES
@pytest.mark.parametrize(
    "origin",
    [
        "http://dane-gov.worker.test",
        "https://dane-gov.worker.test/",
        "https://dane-gov.worker.test/x",
        "https://user@dane-gov.worker.test",
        "https://Dane-Gov.worker.test",
    ],
)
def test_a_proxy_plan_names_a_bare_https_origin(
    route: watcher_host.Route, origin: str
) -> None:
    with pytest.raises(validation_host.HostError, match="proxy plan"):
        _ = watcher_host.proxy(
            route, {route.plan_field: {"origin": origin, "key_sha256": "0" * 64}}
        )
    with pytest.raises(ValueError):
        _ = deploy_watcher.WorkerProxy(origin=origin, key_sha256="0" * 64)


def _two_proxy_site(
    staged: tuple[Path, Path, Path],
) -> tuple[dict[str, object], dict[Path, bytes]]:
    root = staged[0]
    directory = root / "watcher-stage" / NEW_REVISION
    params = _proxy_site(watcher_host.DANE_GOV, staged)
    other = b"r" * 43 + b"\n"
    params["rsk_proxy"] = {
        "origin": "https://rsk.worker.test",
        "key_sha256": validation_host.sha256_bytes(other),
    }
    _ = (directory / "rsk-proxy-key").write_bytes(other)
    _ = (directory / "prepared.json").write_text(json.dumps(params))
    keys = {
        root / "etc/watcher/dane-gov/proxy-key": _PROXY_KEY,
        root / "etc/watcher/rsk/proxy-key": other,
    }
    return params, keys


def test_two_proxies_are_installed_and_rolled_back_together(
    staged: tuple[Path, Path, Path],
) -> None:
    params, keys = _two_proxy_site(staged)

    _ = call(staged, "activate", params)
    assert {path: path.read_bytes() for path in keys} == keys

    _ = call(staged, "rollback", params)
    assert not any(path.exists() for path in keys)


def test_failed_activation_with_two_proxies_removes_both_new_keys(
    staged: tuple[Path, Path, Path],
) -> None:
    params, keys = _two_proxy_site(staged)
    state = docker_state(staged)
    state["fail_after_watcher"] = 1
    _ = (staged[2] / "docker-state.json").write_text(json.dumps(state))

    with pytest.raises(DeployError, match="activation failed"):
        _ = call(staged, "activate", params)

    assert not any(path.exists() for path in keys)


def test_stage_preflights_both_proxies_with_their_staged_keys(
    staged: tuple[Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = staged[0]
    params, keys = _two_proxy_site(staged)
    directory = root / "watcher-stage" / NEW_REVISION
    shutil.rmtree(directory)
    params["image"] = STALE_WATCHER
    params["compose_sha256"] = validation_host.sha256_file(root / "compose.yaml")
    uploads: dict[watcher_host.Route, Path] = {}
    for route, content in zip(watcher_host.ROUTES, keys.values(), strict=True):
        uploads[route] = root / f"upload.{route.secret}"
        _ = uploads[route].write_bytes(content)
        uploads[route].chmod(0o600)
    preflights: list[dict[str, object]] = []

    def upload(route: watcher_host.Route, _revision: str) -> Path:
        return uploads[route]

    def preflight(
        _layout: validation_host.Layout,
        candidate: dict[str, object],
        _target: Path,
    ) -> None:
        preflights.append(candidate)

    def healthy(*_arguments: object) -> list[list[str]]:
        return []

    def pulled(_arguments: list[str]) -> dict[str, object]:
        return {"status": "completed"}

    def inspected(_arguments: list[str], _timeout_s: float) -> str:
        return f"linux/amd64 {NEW_REVISION}\n"

    monkeypatch.setattr(watcher_host, "proxy_upload", upload)
    monkeypatch.setattr(watcher_host, "isolated_preflight", preflight)
    monkeypatch.setattr(watcher_host, "baseline", healthy)
    monkeypatch.setattr(watcher_host, "checked", healthy)
    monkeypatch.setattr(validation_host, "bounded_command", pulled)
    monkeypatch.setattr(validation_host, "run", inspected)

    _ = watcher_host.stage(validation_host.Layout(root, "minos"), params)

    [seen] = preflights
    _, candidate = validation_host.load_compose(directory / "candidate.json")
    for route, (live, content) in zip(watcher_host.ROUTES, keys.items(), strict=True):
        mounted = watcher_host.proxy_mount(route, watcher_host.service(seen))
        assert mounted["source"] == str(directory / route.secret)
        assert (directory / route.secret).read_bytes() == content
        released = watcher_host.proxy_mount(route, watcher_host.service(candidate))
        assert released["source"] == str(live)
        assert not live.exists()


class _RecordingHost:
    def __init__(self) -> None:
        self.uploads: list[tuple[Path, str]] = []
        self.calls: list[tuple[str, dict[str, object]]] = []

    def upload(self, source: Path, destination: str) -> None:
        self.uploads.append((source, destination))

    def call(
        self, command: str, params: dict[str, object], program: bytes = b""
    ) -> dict[str, object]:
        del program
        self.calls.append((command, params))
        return {"compose_sha256": "a" * 64, "live_watcher_revision": None}


def _operator(
    monkeypatch: pytest.MonkeyPatch, host: _RecordingHost, *arguments: str
) -> None:
    def accepted(_plan: deploy_watcher.WatcherPlan) -> None:
        return None

    def on_main(revision: str) -> list[str]:
        return [revision]

    monkeypatch.setattr(deploy_watcher, "Host", lambda: host)
    monkeypatch.setattr(deploy_watcher, "reviewed_source", on_main)
    monkeypatch.setattr(deploy_watcher, "published", accepted)
    monkeypatch.setattr(sys, "argv", ["deploy_watcher", *arguments])
    deploy_watcher.main()


@_ROUTES
def test_the_operator_plans_and_uploads_one_proxy_key(
    route: watcher_host.Route, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = _RecordingHost()
    plan = tmp_path / "plan.json"
    key = tmp_path / "key"
    _ = key.write_bytes(_PROXY_KEY)
    key.chmod(0o600)
    origin_flag = (f"--{route.directory}-proxy-origin", _WORKER)
    key_flag = (f"--{route.directory}-proxy-key", str(key))
    planning = (
        *("plan", "--plan", str(plan), "--revision", NEW_REVISION),
        *("--image", STALE_WATCHER, "--publish-run", "1"),
    )
    for half in (origin_flag, key_flag):
        with pytest.raises(SystemExit):
            _operator(monkeypatch, host, *planning, *half)
        assert not plan.exists()

    _operator(monkeypatch, host, *planning, *origin_flag, *key_flag)
    assert _PROXY_KEY.strip().decode() not in plan.read_text()
    with pytest.raises(SystemExit):
        _operator(monkeypatch, host, "stage", "--plan", str(plan))
    _ = key.write_bytes(_OLD_PROXY_KEY)
    with pytest.raises(SystemExit):
        _operator(monkeypatch, host, "stage", "--plan", str(plan), *key_flag)
    _ = key.write_bytes(_PROXY_KEY)
    key.chmod(0o640)
    with pytest.raises(SystemExit):
        _operator(monkeypatch, host, "stage", "--plan", str(plan), *key_flag)
    assert host.uploads == []

    key.chmod(0o600)
    _operator(monkeypatch, host, "stage", "--plan", str(plan), *key_flag)
    assert host.uploads == [
        (key, f"/root/minos-watcher-{NEW_REVISION}.{route.directory}-proxy-key")
    ]
    command, params = host.calls[-1]
    assert command == "stage"
    assert params[route.plan_field] == {
        "origin": _WORKER,
        "key_sha256": validation_host.sha256_bytes(_PROXY_KEY),
    }


def test_a_release_staged_before_the_rsk_proxy_can_still_be_rolled_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    earlier = {
        "revision": NEW_REVISION,
        "image": STALE_WATCHER,
        "compose_sha256": "a" * 64,
        "publish_run": 1,
        "storage": None,
        "dane_gov_proxy": None,
    }
    plan = tmp_path / "plan.json"
    _ = plan.write_text(json.dumps(earlier))
    host = _RecordingHost()

    _operator(monkeypatch, host, "rollback", "--plan", str(plan))

    assert host.calls == [("rollback", earlier)]
