"""Answer the broadest searches of a bundle under four concurrent requests (#403).

For each searchable dictionary and for JGP, four threads ask the sixteen most
common words of the dictionary's latest release, with and without Polish
diacritics, through the API's own lookup and lease pool (JGP asks the ICD-9
words). Exit 1 when a request fails or never completes, when a system's 95th
percentile passes its target or its slowest request twice the target, or when
anonymous memory after the run passes the ceiling. Reports hold systems, counts, timings and memory,
never queries. Run it on a quiet machine: other load shows up as latency.
"""

import argparse
import gc
import json
import math
import sqlite3
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import cast

from minos.domain.jgp_ruleset import today_in_poland
from minos.domain.search import fold_polish
from minos.http.app import Lookup, lookup
from minos.http.reference import ReferencePool

# Why: the owner accepts about 250 ms for the broadest ICD-11 queries (#403).
TARGETS_MS: dict[str, float] = {
    "icd10-pl": 150.0,
    "icd9-pl": 150.0,
    "icd11-pl": 300.0,
    "jgp": 150.0,
}
MEMORY_MIB = 400.0
WORDS = 16
THREADS = 4
ROUNDS = 5
SYSTEMS = ("icd10-pl", "icd9-pl", "icd11-pl", "jgp")


@dataclass(frozen=True)
class Latency:
    system: str
    expected: int
    requests: int
    failures: int
    p50_ms: float
    p95_ms: float
    max_ms: float


def common_words(connection: sqlite3.Connection, system: str) -> str:
    """The most frequent words of four or more letters in the latest release."""
    rows = cast(
        list[tuple[str]],
        connection.execute(
            """SELECT word FROM search_token
            WHERE language = 'pl' AND length(word) >= 4 AND word NOT GLOB '*[0-9]*'
              AND source_release_id = (
                SELECT id FROM source_release WHERE system = ? ORDER BY id DESC LIMIT 1)
            GROUP BY word ORDER BY count(*) DESC, word LIMIT ?""",
            ("icd9-pl" if system == "jgp" else system, WORDS),
        ).fetchall(),
    )
    return " ".join(word for (word,) in rows)


def _request(system: str, query: str, day: date) -> Lookup:
    body: dict[str, object] = {"system": system, "query": query, "limit": 20}
    if system != "jgp":
        body["service_date"] = day
    return Lookup.model_validate(body)


def _percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    return round(ordered[max(0, int(len(ordered) * share) - 1)], 1)


def measure(pool: ReferencePool, system: str, rounds: int) -> Latency:
    with pool.borrow() as lease:
        words = common_words(lease.connection, system)
    day = today_in_poland()
    requests = [_request(system, query, day) for query in (words, fold_polish(words))]
    for request in requests:
        _ = lookup(pool, request)
    timings: list[float] = []
    failures: list[str] = []
    guard = threading.Lock()

    def ask() -> None:
        for _ in range(rounds):
            for request in requests:
                began = time.perf_counter()
                try:
                    _ = lookup(pool, request)
                except Exception as error:  # noqa: BLE001
                    with guard:
                        failures.append(type(error).__name__)
                with guard:
                    timings.append((time.perf_counter() - began) * 1000)

    workers = [threading.Thread(target=ask) for _ in range(THREADS)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    return Latency(
        system,
        THREADS * rounds * len(requests),
        len(timings),
        len(failures),
        _percentile(timings, 0.5),
        _percentile(timings, 0.95),
        _percentile(timings, 1.0),
    )


def anonymous_mib() -> float:
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("RssAnon:"):
            return int(line.split()[1]) / 1024
    raise RuntimeError("anonymous memory is not reported on this platform")


def failures(
    latencies: list[Latency],
    memory_mib: float,
    targets_ms: Mapping[str, float],
    ceiling_mib: float,
) -> list[str]:
    """Each system or limit that misses its bound, by name."""
    missed = [
        item.system
        for item in latencies
        if item.failures
        or item.requests != item.expected
        or item.p95_ms > targets_ms[item.system]
        or item.max_ms > 2 * targets_ms[item.system]
    ]
    return missed + (["memory"] if memory_mib > ceiling_mib else [])


def target(item: str) -> tuple[str, float]:
    """One SYSTEM=MS replacement: a known system and a positive, finite time."""
    system, _, value = item.partition("=")
    if system not in TARGETS_MS:
        raise argparse.ArgumentTypeError(f"unknown system: {system}")
    try:
        milliseconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a time in ms: {value}") from None
    if not math.isfinite(milliseconds) or milliseconds <= 0:
        raise argparse.ArgumentTypeError(f"not a positive time in ms: {value}")
    return system, milliseconds


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("bundle", type=Path)
    _ = parser.add_argument(
        "--target",
        action="append",
        default=[],
        type=target,
        metavar="SYSTEM=MS",
        help="replace one system's 95th percentile target",
    )
    _ = parser.add_argument("--memory-mib", type=float, default=MEMORY_MIB)
    _ = parser.add_argument("--rounds", type=int, default=ROUNDS)
    return parser.parse_args(argv)


def main() -> None:
    args = parse_args()
    targets = dict(TARGETS_MS)
    targets.update(cast(list[tuple[str, float]], args.target))
    pool = ReferencePool(cast(Path, args.bundle))
    try:
        latencies = [
            measure(pool, system, cast(int, args.rounds)) for system in SYSTEMS
        ]
    finally:
        pool.close()
    _ = gc.collect()
    memory = round(anonymous_mib(), 1)
    missed = failures(latencies, memory, targets, cast(float, args.memory_mib))
    print(
        json.dumps(
            {
                "event": "search_latency_checked",
                "threads": THREADS,
                "targets_ms": targets,
                "latencies": [vars(item) for item in latencies],
                "anonymous_mib_after": memory,
                "failures": missed,
            }
        )
    )
    sys.exit(1 if missed else 0)


if __name__ == "__main__":
    main()
