import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


def test_the_first_test_past_the_memory_ceiling_fails_and_stops_the_run(
    tmp_path: Path,
) -> None:
    _ = (tmp_path / "pytest.ini").write_text("[pytest]\npeak_rss_ceiling_mib = 1\n")
    _ = (tmp_path / "conftest.py").write_text(
        'pytest_plugins = ("tests.memory_guard",)\n'
    )
    _ = (tmp_path / "test_inner.py").write_text(
        "def test_first():\n    pass\n\n\ndef test_second():\n    pass\n"
    )
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("PYTEST")
    }
    environment["PYTHONPATH"] = str(ROOT)
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-p", "no:xdist"],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == pytest.ExitCode.INTERRUPTED, run.stdout
    assert "ERROR at teardown of test_first" in run.stdout
    assert "passed the 1 MiB peak_rss_ceiling_mib" in run.stdout
    assert "Interrupted: peak resident memory" in run.stdout
    assert "1 passed, 1 error" in run.stdout
