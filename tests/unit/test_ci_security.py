from __future__ import annotations

import os
import re
import subprocess
import tomllib
from pathlib import Path
from typing import cast

import yaml

ROOT = Path(__file__).parents[2]
WORKFLOW_DIR = ROOT / ".github" / "workflows"
ACTION_REFERENCE = re.compile(
    r"^\s*(?:-\s+)?uses:\s+(?P<action>[^@\s]+)@(?P<revision>[^\s#]+)",
)
DEPENDABOT_UV_VERSION = "0.13.7"
ALLOWED_TRIGGERS = {
    "pull_request",
    "push",
    "schedule",
    "workflow_call",
    "workflow_dispatch",
}


def workflows() -> list[Path]:
    return sorted([*WORKFLOW_DIR.glob("*.yml"), *WORKFLOW_DIR.glob("*.yaml")])


def load_workflow(workflow: Path) -> dict[str, object]:
    return cast(
        "dict[str, object]", yaml.load(workflow.read_text(), Loader=yaml.BaseLoader)
    )


def test_ci_workflows_exist() -> None:
    assert workflows(), "At least one CI workflow is required"


def test_actions_are_pinned_to_full_commit_shas() -> None:
    for workflow in workflows():
        for line_number, line in enumerate(workflow.read_text().splitlines(), start=1):
            if "uses:" not in line:
                continue

            match = ACTION_REFERENCE.match(line)
            assert match is not None, (
                f"Malformed action reference at {workflow}:{line_number}"
            )
            action = match.group("action")
            if action.startswith("./"):
                continue

            revision = match.group("revision")
            assert re.fullmatch(r"[0-9a-f]{40}", revision), (
                f"Action must use a full commit SHA at {workflow}:{line_number}"
            )


def test_workflows_use_read_only_defaults_and_safe_triggers() -> None:
    for workflow in workflows():
        document = load_workflow(workflow)
        assert document.get("permissions") == {"contents": "read"}

        jobs = cast("dict[str, object]", document.get("jobs"))
        for name, job in jobs.items():
            job_definition = cast("dict[str, object]", job)
            if workflow.name == "publish-watcher.yml" and name == "publish":
                assert job_definition.get("permissions") == {
                    "contents": "read",
                    "packages": "write",
                }
                assert job_definition.get("if") == (
                    "github.ref == 'refs/heads/main' && "
                    "github.repository == 'krzysztofbury/minos-health'"
                )
            elif workflow.name == "reference-validation.yml" and name == "publish":
                assert job_definition.get("permissions") == {
                    "contents": "read",
                    "packages": "write",
                }
                assert job_definition.get("if") == (
                    "github.event_name == 'workflow_dispatch' && "
                    "github.ref == 'refs/heads/main' && "
                    "github.repository == 'krzysztofbury/minos-health'"
                )
                assert job_definition.get("needs") == "verify"
            else:
                assert "permissions" not in job_definition

        triggers = cast("dict[str, object]", document.get("on"))
        assert set(triggers) <= ALLOWED_TRIGGERS
        assert "pull_request_target" not in triggers
        if workflow.name == "publish-watcher.yml":
            assert set(triggers) == {"workflow_dispatch"}
        elif workflow.name == "reference-validation.yml":
            assert set(triggers) == {"pull_request", "workflow_dispatch"}


def test_checkout_does_not_persist_credentials() -> None:
    for workflow in workflows():
        lines = workflow.read_text().splitlines()
        for index, line in enumerate(lines):
            if "uses: actions/checkout@" not in line:
                continue
            checkout_block = "\n".join(lines[index : index + 6])
            assert "persist-credentials: false" in checkout_block
            if workflow.name == "ci.yml":
                assert "fetch-depth: 0" in checkout_block


def test_ci_scans_nonempty_git_history_for_secrets() -> None:
    ci = (WORKFLOW_DIR / "ci.yml").read_text()
    assert "pre-commit run gitleaks-history --hook-stage manual --all-files" in ci

    configuration = cast(
        "dict[str, object]",
        yaml.load(
            (ROOT / ".pre-commit-config.yaml").read_text(), Loader=yaml.BaseLoader
        ),
    )
    repositories = cast("list[dict[str, object]]", configuration["repos"])
    gitleaks_repository = next(
        repository
        for repository in repositories
        if repository["repo"] == "https://github.com/gitleaks/gitleaks"
    )
    hooks = cast("list[dict[str, object]]", gitleaks_repository["hooks"])
    history_hook = next(
        hook for hook in hooks if hook.get("alias") == "gitleaks-history"
    )
    assert history_hook["entry"] == "gitleaks git --redact --verbose"
    assert history_hook["stages"] == ["manual"]


def test_scoped_workflows_keep_reporting_and_manual_publication_serialized() -> None:
    expected_scope_env = {
        "CI_EVENT": "${{ github.event_name }}",
        "CI_BASE": "${{ github.event.pull_request.base.sha || github.event.before || '' }}",
        "CI_HEAD": "${{ github.sha }}",
    }
    for name in ("ci.yml", "reference-validation.yml"):
        document = load_workflow(WORKFLOW_DIR / name)
        triggers = cast("dict[str, object]", document["on"])
        # Event-level path filters leave required checks pending indefinitely.
        assert triggers["pull_request"] == ""
        jobs = cast("dict[str, dict[str, object]]", document["jobs"])
        if name == "ci.yml":
            # Deploy tooling takes a main push success as evidence (#272).
            assert triggers["push"] == {"branches": ["main"]}
            assert document["concurrency"] == {
                "group": "ci-${{ github.workflow }}-${{ github.event_name }}-"
                + "${{ github.event_name == 'pull_request' && github.ref || github.sha }}",
                "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
            }
            assert "if" not in jobs["scope"]
            assert "if" not in jobs["quality"]
            scope_steps = cast("list[dict[str, object]]", jobs["scope"]["steps"])
            scoped = next(step for step in scope_steps if step.get("id") == "scope")
            assert scoped["env"] == expected_scope_env
            quality_steps = cast("list[dict[str, object]]", jobs["quality"]["steps"])
            for step in quality_steps:
                run = str(step.get("run", ""))
                if "docker " in run:
                    assert step.get("if") == "needs.scope.outputs.docs_only != 'true'"
                if "gitleaks-history" in run:
                    assert "if" not in step
            for job_name in ("standalone", "watcher", "tunnel-smoke", "kuma-smoke"):
                assert (
                    jobs[job_name].get("if")
                    == "needs.scope.outputs.docs_only != 'true'"
                )
            verify_job = jobs["verify"]
            assert verify_job.get("name") == "Verify"
            assert verify_job.get("if") == "always()"
            assert set(cast("list[str]", verify_job["needs"])) == set(jobs) - {"verify"}
        else:
            # Publication stays a deliberate dispatch.
            assert "push" not in triggers
            assert "if" not in jobs["verify"]
            steps = cast("list[dict[str, object]]", jobs["verify"]["steps"])
            scoped = next(step for step in steps if step.get("id") == "scope")
            assert scoped["env"] == expected_scope_env
            for step in steps:
                run = str(step.get("run", ""))
                uses = str(step.get("uses", ""))
                if "docker " in run or uses.startswith("docker/"):
                    assert step.get("if") == "steps.scope.outputs.docs_only != 'true'"
                if "gitleaks-history" in run:
                    assert "if" not in step
            assert document["concurrency"] == {
                "group": "reference-validation-${{ github.event_name }}-${{ github.ref }}",
                "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
            }


def test_ci_bootstraps_and_preflights_a_clean_watcher_volume_before_start() -> None:
    document = load_workflow(WORKFLOW_DIR / "ci.yml")
    jobs = cast("dict[str, dict[str, object]]", document["jobs"])
    watcher_steps = cast("list[dict[str, object]]", jobs["watcher"]["steps"])
    build_index = next(
        index
        for index, step in enumerate(watcher_steps)
        if str(step.get("uses", "")).startswith("docker/build-push-action@")
    )
    build_options = cast("dict[str, object]", watcher_steps[build_index]["with"])
    assert build_options["target"] == "watcher"
    assert build_options["platforms"] == "linux/amd64"
    assert build_options["provenance"] == "false"
    assert build_options["push"] == "false"
    assert build_options["load"] == "true"
    assert build_options["tags"] == "minos-health-watcher:local"
    exercise_index, exercise_step = next(
        (index, step)
        for index, step in enumerate(watcher_steps)
        if "watcher-bootstrap-rsk" in str(step.get("run", ""))
    )
    assert build_index < exercise_index
    run = str(exercise_step["run"])
    bootstrap = run.index("watcher-bootstrap-rsk")
    preflight = run.index("watcher-preflight", bootstrap)
    start = run.index("docker compose --file compose.yaml up --detach", preflight)

    assert bootstrap < preflight < start
    assert "--profile bootstrap run --rm --no-deps" in run[:preflight]
    assert "--profile preflight run --rm --no-deps" in run[bootstrap:start]
    assert '"/var/lib/minos/public"' in run[start:]


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def pinned_uv_version() -> str:
    match = re.search(
        r"ghcr\.io/astral-sh/uv:([0-9]+\.[0-9]+\.[0-9]+)@",
        (ROOT / "Dockerfile").read_text(),
    )
    assert match is not None
    return match.group(1)


def test_running_uv_is_the_pinned_version() -> None:
    output = subprocess.run(
        [os.environ.get("UV", "uv"), "--version"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout
    running = output.split()[1]
    expected = pinned_uv_version()
    assert running == expected, (
        f"uv {running} is running, but this repository pins {expected}; "
        "see 'Updating uv' in CONTRIBUTING.md"
    )


def test_uv_version_is_pinned_consistently_across_project_workflows_and_dockerfiles() -> (
    None
):
    root_pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    standalone_pyproject = tomllib.loads(
        (ROOT / "packaging/standalone/pyproject.toml").read_text()
    )
    required = cast("dict[str, object]", root_pyproject["tool"])["uv"]
    required_version = cast(
        "str", cast("dict[str, object]", required)["required-version"]
    )
    match = re.fullmatch(r">=([0-9]+\.[0-9]+\.[0-9]+)", required_version)
    assert match is not None, "required-version must be a floor Dependabot can meet"
    floor = version_key(match.group(1))
    assert floor <= version_key(DEPENDABOT_UV_VERSION), (
        "Dependabot's uv is older than this floor, so Python updates would stop; "
        "see 'Updating uv' in CONTRIBUTING.md"
    )
    expected_version = pinned_uv_version()
    assert floor <= version_key(expected_version)
    standalone_uv = cast(
        "dict[str, object]",
        cast("dict[str, object]", standalone_pyproject["tool"])["uv"],
    )
    assert standalone_uv["required-version"] == required_version

    workflow_checksums: set[str] = set()
    setup_uv_steps = 0
    for workflow in workflows():
        document = load_workflow(workflow)
        jobs = cast("dict[str, dict[str, object]]", document["jobs"])
        for job in jobs.values():
            for step in cast("list[dict[str, object]]", job.get("steps", [])):
                if not str(step.get("uses", "")).startswith("astral-sh/setup-uv@"):
                    continue
                setup_uv_steps += 1
                options = cast("dict[str, object]", step["with"])
                assert options["version"] == expected_version
                checksum = str(options["checksum"])
                assert re.fullmatch(r"[0-9a-f]{64}", checksum)
                workflow_checksums.add(checksum)
                assert options["enable-cache"] == "true"
                assert options["cache-dependency-glob"] == "uv.lock"
    assert setup_uv_steps >= 6
    assert len(workflow_checksums) == 1

    uv_image_pattern = re.compile(
        r"ghcr\.io/astral-sh/uv:([0-9]+\.[0-9]+\.[0-9]+)@(sha256:[0-9a-f]{64})"
    )
    docker_digests: set[str] = set()
    for dockerfile in (
        ROOT / "Dockerfile",
        ROOT / "packaging/api/Dockerfile",
        ROOT / "packaging/standalone/Dockerfile",
    ):
        found = list(uv_image_pattern.finditer(dockerfile.read_text()))
        assert len(found) == 1, f"Expected one uv image pin in {dockerfile}"
        assert found[0].group(1) == expected_version
        docker_digests.add(found[0].group(2))
    assert len(docker_digests) == 1


def test_trivy_and_build_cache_guards_stay_isolated_and_safe() -> None:
    trivy_steps = 0
    build_push_steps = 0
    for workflow in workflows():
        document = load_workflow(workflow)
        jobs = cast("dict[str, dict[str, object]]", document["jobs"])
        for job in jobs.values():
            for step in cast("list[dict[str, object]]", job.get("steps", [])):
                uses = str(step.get("uses", ""))
                options = cast("dict[str, object]", step.get("with", {}))
                if uses.startswith("aquasecurity/trivy-action@"):
                    trivy_steps += 1
                    assert options.get("cache-dir") == "${{ runner.temp }}/trivy-cache"
                if uses.startswith("docker/build-push-action@"):
                    build_push_steps += 1
                    assert options.get("push") == "false"
                    cache_to = str(options.get("cache-to", ""))
                    assert "ignore-error=true" in cache_to
                    if workflow.name == "ci.yml":
                        assert "github.event_name == 'push'" in cache_to
                    else:
                        assert "github.event_name == 'workflow_dispatch'" in cache_to
                        assert "github.ref == 'refs/heads/main'" in cache_to
    assert trivy_steps == 4
    assert build_push_steps == 4


def test_validation_promotion_uses_only_its_verified_immutable_artifact() -> None:
    workflow = load_workflow(WORKFLOW_DIR / "reference-validation.yml")
    jobs = cast("dict[str, dict[str, object]]", workflow["jobs"])
    verification = jobs["verify"]
    publication = jobs["publish"]
    steps = cast("list[dict[str, object]]", verification["steps"])
    transfer = next(step for step in steps if step.get("id") == "tested-images")
    export = next(
        step for step in steps if "validation_images export" in str(step.get("run"))
    )
    assert transfer["if"] == export["if"] == publication["if"]
    assert verification["outputs"] == {
        "image_artifact_id": "${{ steps.tested-images.outputs.artifact-id }}"
    }
    options = cast("dict[str, object]", transfer["with"])
    assert options["retention-days"] == "1"
    assert options["if-no-files-found"] == "error"
    scan_indices = [
        index
        for index, step in enumerate(steps)
        if str(step.get("uses", "")).startswith("aquasecurity/trivy-action@")
    ]
    assert len(scan_indices) == 2
    assert max(scan_indices) < steps.index(export) < steps.index(transfer)
    publication_steps = cast("list[dict[str, object]]", publication["steps"])
    download = next(
        step
        for step in publication_steps
        if str(step.get("uses", "")).startswith("actions/download-artifact@")
    )
    assert download["with"] == {
        "artifact-ids": "${{ needs.verify.outputs.image_artifact_id }}",
        "path": "${{ runner.temp }}/tested-images",
        "digest-mismatch": "error",
    }
