import argparse
from typing import cast

import pytest

from scripts.check_search_latency import (
    TARGETS_MS,
    Latency,
    failures,
    parse_args,
    target,
)


def latency(
    system: str, p95: float, slowest: float, failed: int = 0, requests: int = 40
) -> Latency:
    return Latency(system, 40, requests, failed, p95 / 2, p95, slowest)


def test_a_system_misses_by_its_95th_percentile_slowest_request_or_failures() -> None:
    measured = [
        latency("icd9-pl", 150.0, 300.0),
        latency("icd10-pl", 150.1, 160.0),
        latency("icd11-pl", 100.0, 600.1),
        latency("jgp", 10.0, 20.0, failed=1),
    ]
    assert failures(measured, 399.0, TARGETS_MS, 400.0) == [
        "icd10-pl",
        "icd11-pl",
        "jgp",
    ]


def test_each_system_is_held_to_its_own_target() -> None:
    measured = [latency("icd11-pl", 300.0, 600.0), latency("icd9-pl", 150.1, 160.0)]
    assert failures(measured, 1.0, TARGETS_MS, 400.0) == ["icd9-pl"]


def test_a_request_that_never_completed_is_a_failure() -> None:
    measured = [latency("jgp", 10.0, 20.0, requests=39)]
    assert failures(measured, 1.0, TARGETS_MS, 400.0) == ["jgp"]


def test_memory_past_the_ceiling_is_a_failure() -> None:
    assert failures([latency("icd9-pl", 1.0, 2.0)], 400.1, TARGETS_MS, 400.0) == [
        "memory"
    ]


def test_a_target_replaces_one_known_system() -> None:
    assert target("icd11-pl=250") == ("icd11-pl", 250.0)


@pytest.mark.parametrize(
    "item",
    [
        "icd11-pl=nan",
        "icd11-pl=inf",
        "icd11-pl=0",
        "icd11-pl=-5",
        "icd11-pl=",
        "icd12=100",
    ],
)
def test_a_target_that_could_never_fail_or_names_no_system_is_refused(
    item: str,
) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        _ = target(item)


def test_the_command_line_reads_each_target_through_the_target_check() -> None:
    args = parse_args(["bundle", "--target", "icd11-pl=250"])
    assert cast(list[tuple[str, float]], args.target) == [("icd11-pl", 250.0)]
    with pytest.raises(SystemExit):
        _ = parse_args(["bundle", "--target", "icd11-pl=0"])
