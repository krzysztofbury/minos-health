import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_values_reach_the_browser_checks_unchanged_and_escaped() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the browser helper suite")
    completed = subprocess.run(
        [node, "--test", "tests/browser/js-literal.test.mjs"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
