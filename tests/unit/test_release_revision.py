"""Which commits of ``main`` the release tools accept, against real Git (#539)."""

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, cast, final

import pytest

from scripts import deploy_kuma, deploy_tunnel, deploy_validation, deploy_watcher
from scripts.deploy_validation import DeployError
from tests.unit.test_validation_deploy import (
    NEW_API,
    NEW_EDGE,
    PREVIOUS,
    STALE_WATCHER,
)

_RUN = 123
_GH = """import json, os, sys
from pathlib import Path
arguments, facts = sys.argv[1:], json.loads(Path(os.environ["FAKE_GH"]).read_text())
if arguments[:2] == ["run", "view"]:
    print(json.dumps(facts["publication"]))
elif arguments[:2] == ["run", "list"]:
    named = "--commit" in arguments and arguments[arguments.index("--commit") + 1]
    checks = facts["checks"]
    print(json.dumps(checks.get(named, []) if named else sum(checks.values(), [])))
elif arguments[:2] == ["run", "download"]:
    name = arguments[arguments.index("--name") + 1]
    target = Path(arguments[arguments.index("--dir") + 1]) / (name + ".json")
    target.write_text(json.dumps(facts["artifact"]))
else:
    sys.exit(64)
"""


class _Repository(NamedTuple):
    checkout: Path
    upstream: Path
    main: tuple[str, ...]
    unmerged: str
    side: str
    unknown: str


@final
class _Host:
    """``live`` runs in the service the tool releases, ``other`` in the other one."""

    def __init__(self, live: str | None, *, other: str | None = None) -> None:
        self.live = live
        self.other = other
        self.calls: list[str] = []

    def call(
        self, command: str, _params: dict[str, object], *, program: bytes | None = None
    ) -> dict[str, object]:
        del program
        self.calls.append(command)
        api, watcher = self.live, self.other
        if command == "watcher-inspect":
            api, watcher = watcher, api
        return {
            "compose_sha256": "a" * 64,
            "live": PREVIOUS,
            "live_revision": api,
            "live_watcher_revision": watcher,
            "live_sources": [],
            "live_statistics": None,
            "available_mib": 900,
            "free_bytes": 10 * 1024**3,
            "bundle_installed": True,
        }


def _git(directory: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=directory, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(directory: Path, name: str, content: str) -> str:
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(content)
    _ = _git(directory, "add", name)
    _ = _git(directory, "commit", "--quiet", "--message", f"{name}: {content}")
    return _git(directory, "rev-parse", "HEAD")


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Repository:
    """A checkout of the second of four commits, fetched before the last two."""
    for name in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{name}_NAME", "Fixture")
        monkeypatch.setenv(f"GIT_{name}_EMAIL", "fixture@example.invalid")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    upstream, checkout = tmp_path / "upstream", tmp_path / "checkout"
    upstream.mkdir()
    _ = _git(upstream, "init", "--quiet", "--initial-branch", "main")
    first = _commit(upstream, "scripts/host.py", "one")
    second = _commit(upstream, "scripts/host.py", "two")
    _ = _git(tmp_path, "clone", "--quiet", str(upstream), str(checkout))
    _ = _git(upstream, "switch", "--quiet", "--create", "side")
    side = _commit(upstream, "docs/side.md", "side")
    _ = _git(upstream, "switch", "--quiet", "main")
    _ = _git(upstream, "merge", "--quiet", "--no-ff", "--no-edit", "side")
    third = _git(upstream, "rev-parse", "HEAD")
    fourth = _commit(upstream, "docs/guide.md", "four")
    _ = _git(checkout, "switch", "--quiet", "--create", "local")
    unmerged = _commit(checkout, "docs/branch.md", "branch")
    monkeypatch.setattr(deploy_validation, "ROOT", checkout)
    main = (first, second, third, fourth)
    return _Repository(checkout, upstream, main, unmerged, side, "0" * 40)


@pytest.fixture
def github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    program, facts = tmp_path / "gh.py", tmp_path / "gh.json"
    _ = program.write_text(_GH)
    executable = tmp_path / "bin" / "gh"
    executable.parent.mkdir()
    _ = executable.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{program}" "$@"\n')
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", f"{executable.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH", str(facts))

    def publish(
        workflow: str,
        artifact: dict[str, object],
        *,
        published: str,
        checked: str,
    ) -> None:
        _ = facts.write_text(
            json.dumps(
                {
                    "publication": {
                        "headSha": published,
                        "conclusion": "success",
                        "workflowName": workflow,
                        "headBranch": "main",
                        "event": "workflow_dispatch",
                    },
                    "checks": {checked: [{"conclusion": "success", "event": "push"}]},
                    "artifact": artifact,
                }
            )
        )

    return publish


type Tool = Callable[..., None]


def _public_request(_url: str) -> tuple[int, bytes]:
    raise DeployError("public checks started")


@pytest.fixture
def validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    github: Callable[..., None],
) -> Tool:
    """Run one command of the real tool; only the bundle and the host are stand-ins."""

    def answer(result: object) -> Callable[..., object]:
        return lambda *_arguments, **_options: result

    def archived(_bundle: Path, _output: Path) -> str:
        return "e" * 64

    monkeypatch.setattr(deploy_validation, "WORK_ROOT", tmp_path / "work")
    for name, result in (
        ("verify_bundle", ("9" * 64, "8" * 64, None)),
        ("require_live_sources", None),
        ("require_live_reports", None),
        ("jgp_sample", None),
        ("conditions_sample", None),
        ("free_after_release", 10 * 1024**3),
    ):
        monkeypatch.setattr(deploy_validation, name, answer(result))
    monkeypatch.setattr(deploy_validation, "bundle_archive", archived)
    monkeypatch.setattr(deploy_validation, "get", _public_request)

    def tool(
        command: str, revision: str, host: _Host, *, published: str | None = None
    ) -> None:
        monkeypatch.setattr(deploy_validation, "Host", lambda: host)
        github(
            deploy_validation.PUBLISH_WORKFLOW,
            {
                "source_revision": revision,
                "run_id": _RUN,
                "run_attempt": 1,
                "api_image": NEW_API,
                "edge_image": NEW_EDGE,
            },
            published=published or revision,
            checked=revision,
        )
        planning = ("--run-id", str(_RUN), "--bundle", str(tmp_path))
        deploy_validation.main(
            deploy_validation.parser().parse_args(
                [command, "--revision", revision, *(planning * (command == "plan"))],
                namespace=deploy_validation.Arguments(),
            )
        )

    return tool


@pytest.fixture
def watcher(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    github: Callable[..., None],
) -> Tool:
    def tool(
        command: str,
        revision: str,
        host: _Host,
        *,
        published: str | None = None,
        checked: str | None = None,
    ) -> None:
        monkeypatch.setattr(deploy_watcher, "Host", lambda: host)
        github(
            "Publish watcher image",
            {
                "revision": revision,
                "image": STALE_WATCHER,
                "publish_run": _RUN,
                "run_attempt": 1,
            },
            published=published or revision,
            checked=checked or revision,
        )
        path = tmp_path / "watcher" / "plan.json"
        planning = (
            *("--revision", revision, "--image", STALE_WATCHER),
            *("--publish-run", str(_RUN)),
        )
        arguments = [command, "--plan", str(path), *(planning * (command == "plan"))]
        monkeypatch.setattr(sys, "argv", ["deploy_watcher", *arguments])
        try:
            deploy_watcher.main()
        except SystemExit:
            answer = cast(
                dict[str, str], json.loads(capsys.readouterr().out.splitlines()[-1])
            )
            raise DeployError(answer["error"]) from None

    return tool


@pytest.fixture(params=["validation", "watcher"])
def tool(request: pytest.FixtureRequest) -> Tool:
    return cast(Tool, request.getfixturevalue(cast(str, request.param)))


def _plans(tmp_path: Path) -> list[Path]:
    return list(tmp_path.glob("w*/**/plan.json"))


@pytest.mark.parametrize(("index", "behind"), [(3, 0), (2, 1), (1, 2)])
def test_a_commit_of_main_is_released_after_main_has_moved_on(
    repository: _Repository,
    tool: Tool,
    capsys: pytest.CaptureFixture[str],
    index: int,
    behind: int,
) -> None:
    revision, host = repository.main[index], _Host(repository.main[0])
    _ = _git(repository.checkout, "fetch", "--quiet", "origin")
    _ = _git(repository.checkout, "switch", "--quiet", "--detach", revision)

    tool("plan", revision, host)
    planned = cast(
        dict[str, object], json.loads(capsys.readouterr().out.splitlines()[0])
    )
    tool("stage", revision, host)
    tool("activate", revision, host)

    assert planned["commits_behind_main"] == behind
    assert host.calls[-2:] == ["stage", "activate"]


@pytest.mark.parametrize("name", ["unmerged", "side", "unknown"])
def test_a_commit_that_no_merge_to_main_produced_is_refused(
    repository: _Repository, tool: Tool, tmp_path: Path, name: str
) -> None:
    host = _Host(repository.main[0])

    with pytest.raises(DeployError, match="is not on remote main"):
        tool("plan", cast(str, getattr(repository, name)), host)

    assert host.calls == []
    assert _plans(tmp_path) == []


def test_a_local_main_with_an_unpushed_commit_does_not_vouch_for_it(
    repository: _Repository, tool: Tool
) -> None:
    _ = _git(repository.checkout, "switch", "--quiet", "main")
    unpushed = _commit(repository.checkout, "docs/local.md", "local")
    _ = _git(repository.checkout, "update-ref", "refs/remotes/origin/main", unpushed)

    with pytest.raises(DeployError, match="is not on remote main"):
        tool("plan", unpushed, _Host(repository.main[0]))


def test_an_unreadable_remote_main_stops_the_release(
    repository: _Repository, tool: Tool
) -> None:
    _ = _git(repository.upstream, "branch", "--move", "main", "renamed")

    with pytest.raises(DeployError, match="remote main is not readable"):
        tool("plan", repository.main[1], _Host(repository.main[0]))


_DECOY = "a/refs/heads/main"
# Why: Python's whitespace splitting reads a line `<commit> refs/heads/main` in this name.
_FORGED_LINE = "a\u2028{}\u00a0refs/heads/main\u2028b/refs/heads/main"


def _decoy_main(repository: _Repository, commit: str, branch: str = _DECOY) -> None:
    """A branch that ``git ls-remote origin refs/heads/main`` lists before ``main``."""
    _ = _git(repository.checkout, "fetch", "--quiet", "origin")
    ref = f"refs/heads/{branch}"
    _ = _git(repository.checkout, "push", "--quiet", "origin", f"{commit}:{ref}")
    listed = _git(repository.checkout, "ls-remote", "origin", "refs/heads/main")
    assert listed.split("\n")[0] == f"{commit}\t{ref}"


@pytest.mark.parametrize("branch", [_DECOY, _FORGED_LINE], ids=["suffix", "forged"])
def test_a_branch_named_like_main_does_not_put_its_commit_on_main(
    repository: _Repository, tool: Tool, tmp_path: Path, branch: str
) -> None:
    unmerged = repository.unmerged
    _decoy_main(repository, unmerged, branch.format(unmerged))
    host = _Host(repository.main[0])

    with pytest.raises(DeployError, match="is not on remote main"):
        tool("plan", repository.unmerged, host)

    assert host.calls == []
    assert _plans(tmp_path) == []


def test_a_branch_named_like_main_does_not_allow_a_revision_older_than_live(
    repository: _Repository, tool: Tool, tmp_path: Path
) -> None:
    revision, live = repository.main[1], repository.main[2]
    _decoy_main(repository, revision)

    with pytest.raises(DeployError, match="older than the live one; use rollback"):
        tool("plan", revision, _Host(live))

    assert _plans(tmp_path) == []


def test_a_branch_named_like_main_does_not_stand_in_for_a_missing_main(
    repository: _Repository, tool: Tool, tmp_path: Path
) -> None:
    revision = repository.main[1]
    _decoy_main(repository, revision)
    _ = _git(repository.upstream, "branch", "--move", "main", "renamed")

    with pytest.raises(DeployError, match="remote main is not readable"):
        tool("plan", revision, _Host(repository.main[0]))

    assert _plans(tmp_path) == []


@pytest.mark.parametrize(
    ("live", "message"),
    [
        (2, "older than the live one; use rollback"),
        (None, "live revision is not known"),
        ("unmerged", "live revision is not known"),
    ],
)
def test_a_revision_not_provably_newer_than_the_live_one_is_refused(
    repository: _Repository,
    tool: Tool,
    tmp_path: Path,
    live: int | str | None,
    message: str,
) -> None:
    running = (
        repository.main[live] if isinstance(live, int) else live and repository.unmerged
    )

    with pytest.raises(DeployError, match=message):
        tool("plan", repository.main[1], _Host(running))

    assert _plans(tmp_path) == []


def test_only_the_live_revision_of_the_released_service_is_compared(
    repository: _Repository, tool: Tool, tmp_path: Path
) -> None:
    older, revision, newer, _ = repository.main

    with pytest.raises(DeployError, match="older than the live one"):
        tool("plan", revision, _Host(newer, other=older))
    assert _plans(tmp_path) == []

    tool("plan", revision, _Host(older, other=newer))
    assert len(_plans(tmp_path)) == 1


@pytest.mark.parametrize("live", [None, "unmerged", "same"])
def test_the_newest_commit_of_main_needs_no_known_live_revision(
    repository: _Repository, tool: Tool, tmp_path: Path, live: str | None
) -> None:
    newest = repository.main[3]
    running = {"unmerged": repository.unmerged, "same": newest}.get(live or "")
    _ = _git(repository.checkout, "fetch", "--quiet", "origin")
    _ = _git(repository.checkout, "switch", "--quiet", "--detach", newest)

    tool("plan", newest, _Host(running))

    assert len(_plans(tmp_path)) == 1


def test_the_live_revision_can_be_released_again_after_main_has_moved_on(
    repository: _Repository, tool: Tool, tmp_path: Path
) -> None:
    tool("plan", repository.main[1], _Host(repository.main[1]))

    assert len(_plans(tmp_path)) == 1


@pytest.mark.parametrize("command", ["plan", "stage", "activate"])
@pytest.mark.parametrize("change", ["edited", "staged", "newer"])
def test_host_scripts_from_another_revision_are_never_sent(
    repository: _Repository, tool: Tool, command: str, change: str
) -> None:
    revision, host = repository.main[1], _Host(repository.main[0])
    if command != "plan":
        tool("plan", revision, host)
    host.calls.clear()
    if change == "newer":
        _ = _commit(repository.checkout, "scripts/host.py", "three")
    else:
        _ = (repository.checkout / "scripts/host.py").write_text("edited")
    if change == "staged":
        _ = _git(repository.checkout, "add", "scripts/host.py")

    with pytest.raises(DeployError, match=r"from a checkout of .*: scripts/host\.py$"):
        tool(command, revision, host)

    assert host.calls == []


@pytest.mark.parametrize(
    "name",
    [
        "src/minos/store/bundle.py",
        "database/reference/sqlite/schema.sql",
        "tests/browser/check.py",
        "pyproject.toml",
        "uv.lock",
    ],
)
def test_every_file_the_release_reads_or_runs_is_the_revisions_own(
    repository: _Repository, tool: Tool, name: str
) -> None:
    host = _Host(repository.main[0])
    _ = _commit(repository.checkout, name, "other")

    with pytest.raises(DeployError, match=f"from a checkout of .*: {re.escape(name)}$"):
        tool("plan", repository.main[1], host)

    assert host.calls == []


@pytest.mark.parametrize("same", [True, False])
def test_verify_needs_the_checkout_of_its_release(
    repository: _Repository, validation: Tool, same: bool
) -> None:
    revision, host = repository.main[1], _Host(repository.main[0])
    validation("plan", revision, host)
    host.calls.clear()
    if not same:
        _ = _commit(repository.checkout, "scripts/host.py", "three")

    expected = "public checks started" if same else "from a checkout of"
    with pytest.raises(DeployError, match=expected):
        validation("verify", revision, host)

    assert host.calls == []


def test_a_checkout_that_differs_only_in_documents_can_release(
    repository: _Repository, tool: Tool, tmp_path: Path
) -> None:
    assert _git(repository.checkout, "rev-parse", "HEAD") == repository.unmerged

    tool("plan", repository.main[1], _Host(repository.main[0]))

    assert len(_plans(tmp_path)) == 1


def test_a_publish_run_of_another_commit_of_main_is_refused(
    repository: _Repository, tool: Tool, tmp_path: Path
) -> None:
    with pytest.raises(DeployError, match="publish run does|watcher publication is"):
        tool(
            "plan",
            repository.main[1],
            _Host(repository.main[0]),
            published=repository.main[3],
        )

    assert _plans(tmp_path) == []


def test_a_ci_run_of_another_commit_of_main_does_not_release_the_watcher(
    repository: _Repository, watcher: Tool, tmp_path: Path
) -> None:
    with pytest.raises(DeployError, match="watcher main CI has not passed"):
        watcher(
            "plan",
            repository.main[1],
            _Host(repository.main[0]),
            checked=repository.main[3],
        )

    assert _plans(tmp_path) == []


@pytest.mark.parametrize("command", ["stage", "activate"])
@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("main", "revision is not on remote main"),
        ("published", "watcher publication is not a successful reviewed main build"),
        ("checked", "watcher main CI has not passed"),
    ],
)
def test_a_planned_watcher_release_is_proven_again_before_the_host_changes(
    repository: _Repository,
    watcher: Tool,
    command: str,
    change: str,
    message: str,
) -> None:
    revision, host = repository.main[1], _Host(repository.main[0])
    watcher("plan", revision, host)
    host.calls.clear()
    other: dict[str, str] = {}
    if change == "main":
        _ = _git(
            repository.upstream, "update-ref", "refs/heads/main", repository.main[0]
        )
    else:
        other[change] = repository.main[3]

    with pytest.raises(DeployError, match=message):
        watcher(command, revision, host, **other)

    assert host.calls == []


def test_a_watcher_rollback_needs_no_new_proof(
    repository: _Repository, watcher: Tool
) -> None:
    revision, host = repository.main[1], _Host(repository.main[0])
    watcher("plan", revision, host)
    host.calls.clear()
    _ = _git(repository.upstream, "update-ref", "refs/heads/main", repository.main[0])

    watcher("rollback", revision, host, published=repository.main[3])

    assert host.calls == ["rollback"]


def test_a_watcher_plan_names_its_revision(
    repository: _Repository,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    host = _Host(repository.main[0])
    monkeypatch.setattr(deploy_watcher, "Host", lambda: host)
    monkeypatch.setattr(sys, "argv", ["deploy_watcher", "plan", "--plan", "unused"])

    with pytest.raises(SystemExit):
        deploy_watcher.main()

    assert "plan needs --revision" in capsys.readouterr().out
    assert host.calls == []


@pytest.fixture
def newest_tool(
    repository: _Repository,
    github: Callable[..., None],
    monkeypatch: pytest.MonkeyPatch,
) -> _Repository:
    """For the tunnel and Kuma tools, which run Git where they are started."""
    monkeypatch.chdir(repository.checkout)
    newest = repository.main[-1]
    github("unused", {}, published=newest, checked=newest)
    return repository


@pytest.mark.parametrize("branch", [_DECOY, _FORGED_LINE], ids=["suffix", "forged"])
def test_the_newest_commit_is_read_from_main_and_not_a_branch_named_like_it(
    newest_tool: _Repository, branch: str
) -> None:
    unmerged, newest = newest_tool.unmerged, newest_tool.main[-1]
    _decoy_main(newest_tool, unmerged, branch.format(unmerged))

    assert deploy_tunnel.remote_main() == newest
    with pytest.raises(DeployError, match="not current remote main"):
        deploy_tunnel.reviewed(unmerged, "branch", "docs/branch.md")
    deploy_tunnel.reviewed(newest, "four", "docs/guide.md")


@pytest.mark.parametrize("module", [deploy_tunnel, deploy_kuma], ids=["tunnel", "kuma"])
@pytest.mark.parametrize(
    "decoy", [None, f"refs/heads/{_DECOY}", "refs/tags/x/refs/heads/main"]
)
def test_a_plan_without_a_ref_named_exactly_main_is_refused(
    newest_tool: _Repository,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    module: ModuleType,
    decoy: str | None,
) -> None:
    upstream = newest_tool.upstream
    if decoy:
        _ = _git(upstream, "update-ref", decoy, newest_tool.main[0])
    _ = _git(upstream, "branch", "--move", "main", "renamed")
    host = _Host(newest_tool.main[0])
    monkeypatch.setattr(module, "Host", lambda: host)
    path = tmp_path / "plan.json"
    monkeypatch.setattr(sys, "argv", ["tool", "plan", "--plan", str(path)])

    with pytest.raises(SystemExit):
        cast(Callable[[], None], module.main)()

    answer = cast(dict[str, object], json.loads(capsys.readouterr().out))
    assert answer["error"] == "remote main is not readable"
    assert host.calls == []
    assert not path.exists()


def test_a_tag_named_main_is_not_fetched_in_place_of_the_branch(
    newest_tool: _Repository,
) -> None:
    old, newest = newest_tool.main[0], newest_tool.main[-1]
    _ = _git(newest_tool.upstream, "update-ref", "refs/tags/main", old)

    assert deploy_tunnel.template(newest, "docs/guide.md") == "four"


def test_a_branch_name_that_is_not_utf8_does_not_stop_a_release(
    newest_tool: _Repository, validation: Tool, tmp_path: Path
) -> None:
    try:
        (tmp_path / os.fsdecode(b"\xff")).touch()
    except OSError:
        pytest.skip("the file system refuses a name that is not UTF-8")
    newest = newest_tool.main[-1]
    ref = os.fsdecode(b"refs/heads/\xff/refs/heads/main")
    _ = _git(newest_tool.upstream, "update-ref", ref, newest_tool.main[0])

    assert deploy_tunnel.remote_main() == newest
    host = _Host(newest_tool.main[0])
    validation("plan", newest, host)
    assert host.calls == ["inspect"]
