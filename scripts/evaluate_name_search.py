"""Evaluate name-to-points search on the price-list set; emit only query-free evidence.

Run with `uv run python -m scripts.evaluate_name_search --bundle PATH`. Add
`--gate` to exit 1 when a measured floor is not met. The report names cases by
their position in the fixture, never by their text.
"""

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import ClassVar, Literal, cast, final

from pydantic import BaseModel, ConfigDict, Field

from minos.domain.morphology import PolishMorphology
from minos.domain.search import prepare_query
from minos.store.artifact import dataset_identity
from minos.store.bundle_cache import BundleCache
from minos.store.jgp_search import build_group_index
from minos.store.name_search import answer_name, prepare
from minos.store.reference import open_reference_bundle

FIXTURE = (
    Path(__file__).resolve().parents[1] / "tests/evaluation/name-to-points-v1.json"
)
# Why: floors are the CI-composed bundle result rounded down (#403).
GATE_TOP5 = 0.83
GATE_FIRST = 0.54
GATE_HELD_OUT_TOP5 = 0.80
GATE_NON_HOSPITAL_WITH_GROUPS = 6


class Case(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=256)
    specialty: str
    icd9: list[str]
    jgp: list[str]
    jgp_child: list[str]
    confidence: Literal["high", "medium", "low"]
    note: str


class Fixture(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True)
    version: Literal[1]
    description: str
    review_status: str
    service_date: str
    split: str
    non_hospital_specialties: list[str]
    cases: list[Case] = Field(min_length=1, max_length=2000)


@final
class Arguments(argparse.Namespace):
    bundle: Path = Path()
    output: Path | None = None
    gate: bool = False


def _rank(found: list[str], wanted: set[str]) -> int | None:
    return next(
        (position + 1 for position, code in enumerate(found) if code in wanted), None
    )


def _share(rows: list[dict[str, object]], key: str, depth: int) -> dict[str, object]:
    ranked = [row for row in rows if row["expects_group"]]
    hits = sum(
        1 for row in ranked if row[key] is not None and cast(int, row[key]) <= depth
    )
    return {
        "hits": hits,
        "of": len(ranked),
        "share": round(hits / len(ranked), 4) if ranked else None,
    }


def _summary(rows: list[dict[str, object]]) -> dict[str, object]:
    labelled = [row for row in rows if row["confidence"] in ("high", "medium")]
    high = [row for row in rows if row["confidence"] == "high"]
    non_hospital = [row for row in rows if row["non_hospital"]]
    misses = Counter(
        cast(str, row["miss"]) for row in labelled if row["miss"] is not None
    )
    return {
        "high_and_medium": {
            "group_first": _share(labelled, "group_rank", 1),
            "group_top3": _share(labelled, "group_rank", 3),
            "group_top5": _share(labelled, "group_rank", 5),
        },
        "high_only": {
            "group_first": _share(high, "group_rank", 1),
            "group_top3": _share(high, "group_rank", 3),
            "group_top5": _share(high, "group_rank", 5),
        },
        "procedure_top5_high_and_medium": {
            "hits": sum(
                1
                for row in labelled
                if row["procedure_rank"] is not None
                and cast(int, row["procedure_rank"]) <= 5
            ),
            "of": sum(1 for row in labelled if row["expects_procedure"]),
        },
        "non_hospital_names": {
            "of": len(non_hospital),
            "with_groups": sum(1 for row in non_hospital if row["groups_returned"]),
            "high_and_medium_with_groups": sum(
                1
                for row in non_hospital
                if row["groups_returned"] and row["confidence"] != "low"
            ),
        },
        "misses_by_category": dict(sorted(misses.items())),
    }


def _miss(
    group_rank: int | None,
    procedure_rank: int | None,
    expects_procedure: bool,
    withheld: bool,
) -> str | None:
    if group_rank is not None and group_rank <= 5:
        return None
    if withheld:
        return "withheld_as_non_hospital"
    if not expects_procedure:
        return "no_procedure_label"
    if procedure_rank is None:
        return "right_procedure_not_in_candidates"
    if procedure_rank > 5:
        return "right_procedure_ranked_below_5"
    return "right_procedure_found_group_ranked_below_5"


def _share_of(summary: dict[str, dict[str, object]], key: str) -> float:
    shares = cast(dict[str, dict[str, object]], summary["high_and_medium"])
    share = shares[key]["share"]
    return 0.0 if share is None else cast(float, share)


def gate_failures(
    overall: dict[str, dict[str, object]], held_out: dict[str, dict[str, object]]
) -> list[str]:
    """Each measured floor the report falls below, by name."""
    leaking = cast(int, overall["non_hospital_names"]["with_groups"])
    return [
        name
        for name, failed in (
            ("group_top5", _share_of(overall, "group_top5") < GATE_TOP5),
            ("group_first", _share_of(overall, "group_first") < GATE_FIRST),
            (
                "held_out_group_top5",
                _share_of(held_out, "group_top5") < GATE_HELD_OUT_TOP5,
            ),
            ("non_hospital_names_with_groups", leaking > GATE_NON_HOSPITAL_WITH_GROUPS),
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
        start = time.perf_counter()
        index = build_group_index(connection, analyzer)
        prepare(connection, cache, analyzer)
        build_ms = (time.perf_counter() - start) * 1000
        for position, case in enumerate(fixture.cases):
            start = time.perf_counter()
            answer = answer_name(
                connection, index, prepare_query(case.name), day, analyzer, cache
            )
            milliseconds = (time.perf_counter() - start) * 1000
            groups = [
                cast(str, item["code"])
                for item in cast(list[dict[str, object]], answer["results"])
            ]
            procedures = [
                cast(str, item["code"])
                for item in cast(
                    list[dict[str, object]],
                    cast(dict[str, object], answer["procedures"]).get("results", []),
                )
            ]
            wanted = set(case.jgp) | set(case.jgp_child)
            group_rank = _rank(groups, wanted)
            procedure_rank = _rank(procedures, set(case.icd9))
            rows.append(
                {
                    "id": position,
                    "half": "development" if position % 2 == 0 else "held_out",
                    "specialty": case.specialty,
                    "confidence": case.confidence,
                    "expects_group": bool(wanted),
                    "expects_procedure": bool(case.icd9),
                    "non_hospital": case.specialty in fixture.non_hospital_specialties,
                    "group_rank": group_rank,
                    "procedure_rank": procedure_rank,
                    "groups_returned": bool(groups),
                    "miss": _miss(
                        group_rank,
                        procedure_rank,
                        bool(case.icd9),
                        answer.get("groups_withheld") is not None,
                    )
                    if wanted
                    else None,
                    "milliseconds": round(milliseconds, 3),
                }
            )
        timings = sorted(cast(float, row["milliseconds"]) for row in rows)
        report = {
            "dataset_id": dataset_identity(manifest.dataset),
            "database_sha256": manifest.database_sha256,
            "fixture_version": fixture.version,
            "service_date": day.isoformat(),
            "index_build_ms": round(build_ms, 3),
            "query_ms": {
                "median": round(statistics.median(timings), 3),
                "p95": round(timings[int(len(timings) * 0.95) - 1], 3),
                "max": round(timings[-1], 3),
            },
            "overall": _summary(rows),
            "development_half": _summary(
                [row for row in rows if row["half"] == "development"]
            ),
            "held_out_half": _summary(
                [row for row in rows if row["half"] == "held_out"]
            ),
            "cases": rows,
        }
    failures = gate_failures(
        cast(dict[str, dict[str, object]], report["overall"]),
        cast(dict[str, dict[str, object]], report["held_out_half"]),
    )
    report["gate"] = {
        "enforced": args.gate,
        "floors": {
            "group_top5": GATE_TOP5,
            "group_first": GATE_FIRST,
            "held_out_group_top5": GATE_HELD_OUT_TOP5,
            "non_hospital_names_with_groups_at_most": GATE_NON_HOSPITAL_WITH_GROUPS,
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
