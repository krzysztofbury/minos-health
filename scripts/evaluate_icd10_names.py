"""Evaluate ICD-10 search on everyday diagnosis names; emit only query-free evidence.

Run with `uv run python -m scripts.evaluate_icd10_names --bundle PATH`. Add
`--gate` to exit 1 when a measured floor is not met. The report names cases by
their position in the fixture, never by their text. A returned code is right
when the case lists it, or when the case lists its category.
"""

import argparse
import json
import sqlite3
import statistics
import sys
import time
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import ClassVar, Literal, cast, final

from pydantic import BaseModel, ConfigDict, Field

from minos.domain.morphology import PolishMorphology
from minos.domain.search import SearchRequest, prepare_query
from minos.store.artifact import dataset_identity
from minos.store.bundle_cache import BundleCache
from minos.store.reference import open_reference_bundle
from minos.store.search import search_reference

FIXTURE = (
    Path(__file__).resolve().parents[1] / "tests/evaluation/icd10-lay-names-v1.json"
)
DEPTH = 10
# Why: floors are the CI-composed bundle result rounded down (#403).
GATE_TOP5 = 0.73
GATE_FIRST = 0.49
GATE_HELD_OUT_TOP5 = 0.74


class Case(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=256)
    icd10: list[str] = Field(min_length=1)
    specialty: str
    confidence: Literal["high", "medium", "low"]
    note: str


class Fixture(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True)
    version: Literal[1]
    description: str
    review_status: str
    service_date: str
    split: str
    cases: list[Case] = Field(min_length=1, max_length=2000)


@final
class Arguments(argparse.Namespace):
    bundle: Path = Path()
    output: Path | None = None
    gate: bool = False


def right(code: str, labels: list[str]) -> bool:
    """The case lists the code, or lists the category the code belongs to."""
    return code in labels or any(
        "." not in label and code.startswith(label + ".") for label in labels
    )


def latest_release(connection: sqlite3.Connection) -> str:
    """The ICD-10 release in force last; the fixture labels the 2008 edition."""
    row = cast(
        tuple[str] | None,
        connection.execute(
            """SELECT id FROM source_release WHERE system='icd10-pl'
            ORDER BY coalesce(valid_from, '') DESC, id DESC LIMIT 1"""
        ).fetchone(),
    )
    if row is None:
        raise SystemExit("the bundle has no ICD-10 release")
    return row[0]


def rank(found: Sequence[str | None], labels: list[str]) -> int | None:
    return next(
        (
            position + 1
            for position, code in enumerate(found)
            if code is not None and right(code, labels)
        ),
        None,
    )


def _share(rows: list[dict[str, object]], depth: int) -> dict[str, object]:
    hits = sum(
        1 for row in rows if row["rank"] is not None and cast(int, row["rank"]) <= depth
    )
    return {
        "hits": hits,
        "of": len(rows),
        "share": round(hits / len(rows), 4) if rows else None,
    }


def summary(rows: list[dict[str, object]]) -> dict[str, object]:
    labelled = [row for row in rows if row["confidence"] in ("high", "medium")]
    high = [row for row in rows if row["confidence"] == "high"]
    return {
        name: {
            "first": _share(group, 1),
            "top5": _share(group, 5),
            "top10": _share(group, DEPTH),
            "no_results": sum(1 for row in group if not row["returned"]),
        }
        for name, group in (("high_and_medium", labelled), ("high_only", high))
    }


def _share_of(report: dict[str, object], key: str) -> float:
    groups = cast(dict[str, dict[str, dict[str, object]]], report)
    share = groups["high_and_medium"][key]["share"]
    return 0.0 if share is None else cast(float, share)


def gate_failures(overall: dict[str, object], held_out: dict[str, object]) -> list[str]:
    """Each measured floor the report falls below, by name."""
    return [
        name
        for name, failed in (
            ("top5", _share_of(overall, "top5") < GATE_TOP5),
            ("first", _share_of(overall, "first") < GATE_FIRST),
            ("held_out_top5", _share_of(held_out, "top5") < GATE_HELD_OUT_TOP5),
        )
        if failed
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--bundle", type=Path, required=True)
    _ = parser.add_argument("--output", type=Path)
    _ = parser.add_argument("--gate", action="store_true")
    args = Arguments()
    _ = parser.parse_args(namespace=args)
    fixture = Fixture.model_validate_json(FIXTURE.read_bytes())
    day = date.fromisoformat(fixture.service_date)
    rows: list[dict[str, object]] = []
    with open_reference_bundle(args.bundle) as (connection, manifest):
        analyzer = PolishMorphology()
        cache = BundleCache()
        release = latest_release(connection)
        for position, case in enumerate(fixture.cases):
            start = time.perf_counter()
            result = search_reference(
                connection,
                SearchRequest(
                    "icd10-pl",
                    prepare_query(case.name),
                    release,
                    limit=DEPTH,
                    service_date=day,
                ),
                analyzer=analyzer,
                cache=cache,
            )
            milliseconds = (time.perf_counter() - start) * 1000
            found = [hit.code for hit in result.hits]
            found_rank = rank(found, case.icd10)
            rows.append(
                {
                    "id": position,
                    "half": "development" if position % 2 == 0 else "held_out",
                    "specialty": case.specialty,
                    "confidence": case.confidence,
                    "rank": found_rank,
                    "match_type": (
                        result.hits[found_rank - 1].match_type
                        if found_rank is not None
                        else None
                    ),
                    "returned": bool(found),
                    "milliseconds": round(milliseconds, 3),
                }
            )
        timings = sorted(cast(float, row["milliseconds"]) for row in rows)
        report: dict[str, object] = {
            "dataset_id": dataset_identity(manifest.dataset),
            "database_sha256": manifest.database_sha256,
            "fixture_version": fixture.version,
            "service_date": day.isoformat(),
            "icd10_release": release,
            "query_ms": {
                "median": round(statistics.median(timings), 3),
                "p95": round(timings[int(len(timings) * 0.95) - 1], 3),
                "max": round(timings[-1], 3),
            },
            "overall": summary(rows),
            "development_half": summary(
                [row for row in rows if row["half"] == "development"]
            ),
            "held_out_half": summary(
                [row for row in rows if row["half"] == "held_out"]
            ),
            "cases": rows,
        }
    failures = gate_failures(
        cast(dict[str, object], report["overall"]),
        cast(dict[str, object], report["held_out_half"]),
    )
    report["gate"] = {
        "enforced": args.gate,
        "floors": {
            "top5": GATE_TOP5,
            "first": GATE_FIRST,
            "held_out_top5": GATE_HELD_OUT_TOP5,
        },
        "failures": failures,
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.output is None:
        _ = sys.stdout.write(text)
    else:
        _ = args.output.write_text(text)
    if args.gate and failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
