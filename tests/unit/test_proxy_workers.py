import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


@pytest.mark.parametrize("worker", ["dane-gov-proxy", "rsk-proxy"])
def test_proxy_worker_suite(worker: str) -> None:
    """Run each Worker's own suite (#349, #510) the way the Sources suite runs."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the proxy Worker suites")

    completed = subprocess.run(
        [node, "--test", f"tests/js/{worker}.test.mjs"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
