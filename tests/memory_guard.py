"""Stop the run when a test process's peak memory passes the configured ceiling."""

import resource
import sys
from collections.abc import Iterator
from typing import cast

import pytest

CEILING_OPTION = "peak_rss_ceiling_mib"


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addini(
        CEILING_OPTION,
        "peak resident memory of one test process, in MiB, that fails the suite",
        default="1536",
    )


def peak_rss_mib() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # Why: macOS reports ru_maxrss in bytes, Linux in KiB.
    return peak / 2**20 if sys.platform == "darwin" else peak / 2**10


@pytest.fixture(autouse=True)
def peak_memory_stays_under_ceiling(request: pytest.FixtureRequest) -> Iterator[None]:
    yield
    ceiling = float(cast(str, request.config.getini(CEILING_OPTION)))
    peak = peak_rss_mib()
    if peak > ceiling:
        message = (
            f"peak resident memory {peak:.0f} MiB passed the {ceiling:.0f} MiB "
            + f"{CEILING_OPTION}: memory builds up across tests "
            + "(see CONTRIBUTING.md, Test memory)"
        )
        # Why: a leak that keeps running exhausts the machine, so the run stops here.
        request.session.shouldstop = message
        pytest.fail(message)
