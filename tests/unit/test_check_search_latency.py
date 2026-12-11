from scripts.check_search_latency import Latency, failures


def latency(system: str, p95: float, slowest: float, failed: int = 0) -> Latency:
    return Latency(system, 40, failed, p95 / 2, p95, slowest)


def test_a_system_misses_by_its_95th_percentile_slowest_request_or_failures() -> None:
    measured = [
        latency("icd9-pl", 150.0, 300.0),
        latency("icd10-pl", 150.1, 160.0),
        latency("icd11-pl", 100.0, 300.1),
        latency("jgp", 10.0, 20.0, failed=1),
    ]
    assert failures(measured, 399.0, 150.0, 400.0) == ["icd10-pl", "icd11-pl", "jgp"]


def test_memory_past_the_ceiling_is_a_failure() -> None:
    assert failures([latency("icd9-pl", 1.0, 2.0)], 400.1, 150.0, 400.0) == ["memory"]
