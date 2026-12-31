"""Drop the variables that point Git at the repository whose hook runs the tests."""

import os
import subprocess


def pytest_configure() -> None:
    names = subprocess.run(
        ["git", "rev-parse", "--local-env-vars"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.split()
    for name in names:
        _ = os.environ.pop(name, None)
