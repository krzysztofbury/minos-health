"""Tests run by a commit hook of a linked worktree leave its repository alone (#549)."""

import os
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
_RELEASE_TEST = "test_a_local_main_with_an_unpushed_commit_does_not_vouch_for_it"
_GIT_TESTS = (
    "tests/unit/test_ci_scope.py",
    f"tests/unit/test_release_revision.py::{_RELEASE_TEST}",
)
_HOOK = """#!/bin/sh
test ! -e {environment} || exit 1
env | grep '^GIT_' > {environment}
exec {pytest} > {output} 2>&1
"""


def _run_git(
    directory: Path, *arguments: str, check: bool = True
) -> subprocess.CompletedProcess[str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GIT_", "PYTEST"))
    }
    environment["GIT_CONFIG_GLOBAL"] = os.devnull
    for role in ("AUTHOR", "COMMITTER"):
        environment[f"GIT_{role}_NAME"] = "Contributor"
        environment[f"GIT_{role}_EMAIL"] = "contributor@example.invalid"
    return subprocess.run(
        ["git", *arguments],
        cwd=directory,
        env=environment,
        check=check,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _git(directory: Path, *arguments: str) -> str:
    return _run_git(directory, *arguments).stdout.strip()


def test_a_commit_hook_test_run_leaves_the_linked_worktree_repository_alone(
    tmp_path: Path,
) -> None:
    main, worktree = tmp_path / "main", tmp_path / "worktree"
    environment, output = tmp_path / "environment", tmp_path / "output"
    main.mkdir()
    _ = _git(main, "init", "--quiet", "--initial-branch", "main")
    _ = _git(main, "commit", "--quiet", "--allow-empty", "--message", "base")
    _ = _git(main, "worktree", "add", "--quiet", "-b", "topic", str(worktree))
    pytest_command = [
        *(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"),
        *("-p", "no:xdist", "--basetemp", str(tmp_path / "inner")),
        *(str(ROOT / name) for name in _GIT_TESTS),
    ]
    hook = main / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    _ = hook.write_text(
        _HOOK.format(
            environment=shlex.quote(str(environment)),
            pytest=shlex.join(pytest_command),
            output=shlex.quote(str(output)),
        )
    )
    hook.chmod(0o755)
    _ = (worktree / "change.txt").write_text("change\n")
    _ = _git(worktree, "add", "change.txt")
    config = (main / ".git" / "config").read_bytes()
    index = _git(worktree, "ls-files", "--stage")

    commit = _run_git(
        worktree,
        *("--work-tree", str(worktree), "commit", "--quiet", "--message", "change"),
        check=False,
    )

    passed_on = {
        line.partition("=")[0] for line in environment.read_text().splitlines()
    }
    assert passed_on >= {"GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE"}
    assert all(name.startswith("GIT_") for name in passed_on)
    report = output.read_text()
    assert (main / ".git" / "config").read_bytes() == config, report
    assert _git(worktree, "ls-files", "--stage") == index, report
    assert commit.returncode == 0, report
    branches = _git(main, "for-each-ref", "--format=%(refname)").splitlines()
    assert branches == ["refs/heads/main", "refs/heads/topic"], report
    assert _git(main, "log", "--format=%s", "main") == "base", report
    assert _git(main, "log", "--format=%s", "topic").split() == ["change", "base"]
    assert _git(worktree, "show", "--format=", "--name-only", "topic") == "change.txt"
