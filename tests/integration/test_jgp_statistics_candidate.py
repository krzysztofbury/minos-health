"""One NFZ monthly report may reach the site on its own only within the limits (#365)."""

import io
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, redirect_stdout
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import NamedTuple, cast

import pytest
from pydantic import ValidationError

from minos.cli.main import main
from minos.domain.reference import QueryLimitError, SourceError
from minos.http import app
from minos.http.reference import CapacityError, ReferencePool
from minos.ingest import (
    acceptance,
    candidate_evaluation,
    candidate_history,
    jgp_statistics_evaluation,
)
from minos.ingest.archive_source import archive_blob
from minos.ingest.candidate_evaluation import LostSearch, NameSearchesLost
from minos.ingest.candidate_history import (
    ReportChange,
    require_only_one_report_changed,
)
from minos.ingest.icd10_candidate import CandidateRejected
from minos.ingest.jgp_statistics_candidate import (
    JgpStatisticsPolicy,
    PublishedReport,
    StatisticsProposal,
    propose_jgp_statistics,
)
from minos.ingest.jgp_statistics_evaluation import evaluate_statistics_candidate
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.artifact import DATABASE_NAME, ArtifactManifest
from minos.store.reference import read_artifact_manifest
from tests.fixtures.monthly_report import (
    CODES,
    Report,
    archive,
    past_reports,
    reviewed,
    with_reports,
)
from tests.integration import test_candidate_history as history
from tests.integration.test_icd11_reference import icd11_bundle

type Json = dict[str, object]

_ROOT = Path(__file__).parents[2]
_POLICY = _ROOT / "manifests/policy/jgp-statistics-automatic.json"
_FETCHED = datetime(2026, 12, 20, 12, tzinfo=UTC)
NEXT = Report("2026-08", resource_id=1001)
AGAIN = Report("2026-07", stays=("101", "100", "100"), resource_id=1001)


@pytest.fixture(scope="module")
def dataset(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Json]:
    root = tmp_path_factory.mktemp("dataset")
    base = read_artifact_manifest(icd11_bundle(root)).dataset
    return root, base.model_dump(mode="json")


def _propose(
    dataset: tuple[Path, Json],
    root: Path,
    report: Report,
    *,
    live: int = 2,
    policy: JgpStatisticsPolicy | None = None,
    known: tuple[str, ...] = CODES,
    published_on: str | None = None,
) -> StatisticsProposal:
    """Propose ``report`` beside ``live`` equal reports up to July 2026."""
    (root / "blobs/sha256").mkdir(parents=True, exist_ok=True)
    base = with_reports(root, dataset[1], past_reports(live, "2026-07"))
    return propose_jgp_statistics(
        DatasetManifest.model_validate_json(json.dumps(base)),
        root,
        report=_published(root, report, published_on),
        known_codes=frozenset(known),
        policy=policy or JgpStatisticsPolicy.load(_POLICY),
    )


def _published(
    root: Path, report: Report, published_on: str | None = None
) -> PublishedReport:
    return PublishedReport(
        sha256=archive(root, report.content),
        resource_id=report.resource_id,
        source_url=report.source_url,
        published_on=date.fromisoformat(published_on or report.published_on),
        fetched_at=_FETCHED,
    )


def _months(proposal: StatisticsProposal) -> list[str]:
    statistics = proposal.dataset.jgp_statistics
    assert statistics is not None
    return [report.month for report in statistics.reports]


def test_a_new_month_joins_with_the_pin_and_extract_a_review_would_write(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    proposal = _propose(dataset, tmp_path, NEXT)

    statistics = proposal.dataset.jgp_statistics
    assert statistics is not None
    expected = reviewed(tmp_path, NEXT)
    assert statistics.reports[-1].model_dump(mode="json") == expected
    assert _months(proposal) == ["2026-06", "2026-07", "2026-08"]
    assert statistics.release_id == (
        f"jgp-statistics-2581-2026-06-2026-08-{cast(str, expected['sha256'])[:12]}"
    )
    extract = cast(dict[str, str], expected["extract"])["sha256"]
    assert (tmp_path / "blobs/sha256" / extract).stat().st_mode & 0o777 == 0o444
    without = proposal.dataset.model_dump(mode="json", exclude={"jgp_statistics"})
    assert without == {k: v for k, v in dataset[1].items() if k != "jgp_statistics"}


_LIMITS: list[tuple[str, Report, Report]] = [
    (
        "group_rows_outside_bound",
        replace(NEXT, empty_rows=16),
        replace(NEXT, empty_rows=15),
    ),
    (
        "group_rows_outside_bound",
        replace(NEXT, empty_rows=30),
        replace(NEXT, empty_rows=31),
    ),
    (
        "section_rows_outside_bound",
        replace(NEXT, section_rows=9),
        replace(NEXT, section_rows=8),
    ),
    (
        "section_rows_outside_bound",
        replace(NEXT, section_rows=11),
        replace(NEXT, section_rows=12),
    ),
    (
        "month_total_outside_bound",
        replace(NEXT, stays=("70", "100", "100")),
        replace(NEXT, stays=("69", "100", "100")),
    ),
    (
        "month_total_outside_bound",
        replace(NEXT, stays=("140", "100", "100")),
        replace(NEXT, stays=("141", "100", "100")),
    ),
    (
        "month_total_outside_bound",
        replace(NEXT, points=("700", "1000", "1000")),
        replace(NEXT, points=("699.9999", "1000", "1000")),
    ),
    (
        "month_total_outside_bound",
        replace(NEXT, points=("1400", "1000", "1000")),
        replace(NEXT, points=("1400.0001", "1000", "1000")),
    ),
    (
        "restated_month_total_outside_bound",
        replace(NEXT, stays=("100", "95", "100")),
        replace(NEXT, stays=("100", "94", "100")),
    ),
    (
        "restated_month_total_outside_bound",
        replace(NEXT, points=("1000", "1250", "1000")),
        replace(NEXT, points=("1000", "1250.0001", "1000")),
    ),
]


@pytest.mark.parametrize(("code", "last", "beyond"), _LIMITS)
def test_each_limit_admits_its_edge_and_refuses_the_next_value(
    dataset: tuple[Path, Json], tmp_path: Path, code: str, last: Report, beyond: Report
) -> None:
    assert _months(_propose(dataset, tmp_path, last))[-1] == "2026-08"
    with pytest.raises(CandidateRejected, match=f"^regression: {code}$"):
        _ = _propose(dataset, tmp_path, beyond)


@pytest.mark.parametrize(
    ("last", "beyond"),
    [
        (
            replace(NEXT, stays=("100", "100", "97")),
            replace(NEXT, stays=("100", "100", "96")),
        ),
        (
            replace(NEXT, points=("1000", "1000", "1100")),
            replace(NEXT, points=("1000", "1000", "1100.0001")),
        ),
    ],
)
def test_the_same_month_a_year_earlier_is_checked_once_its_report_is_held(
    dataset: tuple[Path, Json], tmp_path: Path, last: Report, beyond: Report
) -> None:
    # Why: twelve live reports reach back to August 2025, the month a year before.
    admitted = _propose(dataset, tmp_path, last, live=12)
    assert "year_earlier_total_stays" in admitted.measures
    with pytest.raises(CandidateRejected, match="year_earlier_total_outside_bound"):
        _ = _propose(dataset, tmp_path, beyond, live=12)
    # Why: eleven reach back to September 2025, whose report also restates August.
    with pytest.raises(CandidateRejected, match="year_earlier_total_outside_bound"):
        _ = _propose(dataset, tmp_path, beyond, live=11)
    unheld = _propose(dataset, tmp_path, beyond, live=10)
    assert "year_earlier_total_stays" not in unheld.measures


@pytest.mark.parametrize(
    ("held", "last", "beyond"),
    [
        (("2025-08", "2025-09"), "132", "133"),
        (("2025-09",), "132", "133"),
        (("2025-08",), "110", "111"),
    ],
    ids=["both", "only the following month", "only its own"],
)
def test_a_year_earlier_is_compared_with_the_newest_figure_held_for_it(
    dataset: tuple[Path, Json],
    tmp_path: Path,
    held: tuple[str, ...],
    last: str,
    beyond: str,
) -> None:
    # Why: September 2025's report raised August from 100 to 120 of the same scale.
    (tmp_path / "blobs/sha256").mkdir(parents=True)
    reports = tuple(
        replace(report, stays=("100", "120", "100"))
        if report.month == "2025-09"
        else report
        for report in past_reports(12, "2026-07")
        if report.month in (*held, "2026-06", "2026-07")
    )
    base = DatasetManifest.model_validate_json(
        json.dumps(with_reports(tmp_path, dataset[1], reports))
    )

    def propose(stays: str) -> StatisticsProposal:
        report = replace(NEXT, stays=("100", "100", stays))
        return propose_jgp_statistics(
            base,
            tmp_path,
            report=_published(tmp_path, report),
            known_codes=frozenset(CODES),
            policy=JgpStatisticsPolicy.load(_POLICY),
        )

    assert propose(last).measures["year_earlier_total_stays"] == 1.1
    with pytest.raises(CandidateRejected, match="year_earlier_total_outside_bound"):
        _ = propose(beyond)


def test_at_most_one_code_in_twenty_may_be_missing_from_the_live_catalogs(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    admitted = _propose(dataset, tmp_path, NEXT, known=CODES[1:])
    assert admitted.measures["unknown_group_codes"] == 0.05
    with pytest.raises(CandidateRejected, match="unknown_group_codes_exceed_bound"):
        _ = _propose(dataset, tmp_path, NEXT, known=CODES[2:])


def test_disappeared_groups_are_bounded_at_fifty_stays_with_suppressed_as_one(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    (tmp_path / "blobs/sha256").mkdir(parents=True)

    def judge(
        stays_a: str, next_extra: tuple[tuple[str, str, tuple[str, str, str]], ...]
    ) -> StatisticsProposal:
        prev = Report(
            "2026-07",
            resource_id=1000,
            extra_groups=(
                ("X20", "POZA PSZ", (stays_a, "0", "0")),
                ("X21", "POZA PSZ", ("<5", "0", "0")),
            ),
        )
        reports = (*past_reports(1, "2026-06"), prev)
        base = DatasetManifest.model_validate_json(
            json.dumps(with_reports(tmp_path, dataset[1], reports))
        )
        candidate = replace(NEXT, extra_groups=next_extra)
        return propose_jgp_statistics(
            base,
            tmp_path,
            report=_published(tmp_path, candidate),
            known_codes=frozenset((*CODES, "X20", "X21")),
            policy=JgpStatisticsPolicy.load(_POLICY),
        )

    admitted = judge("49", ())
    assert admitted.measures["disappeared_group_stays"] == 50.0
    with pytest.raises(
        CandidateRejected, match="^regression: disappeared_groups_exceed_bound$"
    ):
        _ = judge("50", ())
    with pytest.raises(
        CandidateRejected, match="^regression: disappeared_groups_exceed_bound$"
    ):
        _ = judge("50", (("X20", "SZPITAL I STOPNIA", ("50", "0", "0")),))
    restated_only = judge(
        "50",
        (
            ("X20", "POZA PSZ", ("", "50", "")),
            ("X21", "POZA PSZ", ("", "<5", "")),
        ),
    )
    assert restated_only.measures["disappeared_group_stays"] == 0.0


def test_a_group_without_newest_month_stays_may_disappear(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    (tmp_path / "blobs/sha256").mkdir(parents=True)
    prev = Report(
        "2026-07",
        resource_id=1000,
        extra_groups=(("X20", "POZA PSZ", ("", "90", "90")),),
    )
    reports = (*past_reports(1, "2026-06"), prev)
    base = DatasetManifest.model_validate_json(
        json.dumps(with_reports(tmp_path, dataset[1], reports))
    )
    proposal = propose_jgp_statistics(
        base,
        tmp_path,
        report=_published(tmp_path, NEXT),
        known_codes=frozenset((*CODES, "X20")),
        policy=JgpStatisticsPolicy.load(_POLICY),
    )
    assert proposal.measures["disappeared_group_stays"] == 0.0


def test_a_replaced_report_checks_disappeared_groups_against_the_replaced_file(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    def replace_with(stays: str) -> StatisticsProposal:
        live = replace(
            AGAIN,
            resource_id=1000,
            extra_groups=(("X20", "POZA PSZ", (stays, "0", "0")),),
        )
        candidate = replace(AGAIN, resource_id=1001, extra_groups=())
        (tmp_path / "blobs/sha256").mkdir(parents=True, exist_ok=True)
        reports = (*past_reports(2, "2026-06"), live)
        base = DatasetManifest.model_validate_json(
            json.dumps(with_reports(tmp_path, dataset[1], reports))
        )
        return propose_jgp_statistics(
            base,
            tmp_path,
            report=_published(tmp_path, candidate),
            known_codes=frozenset((*CODES, "X20")),
            policy=JgpStatisticsPolicy.load(_POLICY),
        )

    assert replace_with("50").measures["disappeared_group_stays"] == 50.0
    with pytest.raises(
        CandidateRejected, match="^regression: disappeared_groups_exceed_bound$"
    ):
        _ = replace_with("51")


def test_a_suppressed_count_adds_its_minimum(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    with pytest.raises(CandidateRejected, match="month_total_outside_bound"):
        _ = _propose(dataset, tmp_path, replace(NEXT, stays=("<5", "100", "100")))
    loose = cast(Json, json.loads(_POLICY.read_text()))
    loose["month_total"] = {"min": 0.01, "max": 1.4}
    policy = JgpStatisticsPolicy.model_validate_json(json.dumps(loose))
    hidden = replace(NEXT, stays=("<5", "100", "100"))
    admitted = _propose(dataset, tmp_path, hidden, policy=policy)
    assert admitted.measures["month_total_stays"] == 0.01


def _replace_newest(
    dataset: tuple[Path, Json], root: Path, live: Report, report: Report
) -> StatisticsProposal:
    """Propose ``report`` for July 2026, whose live file is ``live``."""
    (root / "blobs/sha256").mkdir(parents=True, exist_ok=True)
    reports = (*past_reports(2, "2026-06"), live)
    return propose_jgp_statistics(
        DatasetManifest.model_validate_json(
            json.dumps(with_reports(root, dataset[1], reports))
        ),
        root,
        report=_published(root, report),
        known_codes=frozenset(CODES),
        policy=JgpStatisticsPolicy.load(_POLICY),
    )


# Why: the live year-earlier column differs, so a check of the wrong month shows.
_UNEQUAL = replace(AGAIN, stays=("100", "100", "120"), points=("1000", "1000", "1200"))


@pytest.mark.parametrize(
    ("last", "beyond", "refusal"),
    [
        (
            replace(_UNEQUAL, stays=("90", "100", "120")),
            replace(_UNEQUAL, stays=("89", "100", "120")),
            "replaced_report_total_outside_bound",
        ),
        (
            replace(_UNEQUAL, points=("1250", "1000", "1200")),
            replace(_UNEQUAL, points=("1250.0001", "1000", "1200")),
            "replaced_report_total_outside_bound",
        ),
        (
            replace(_UNEQUAL, stays=("100", "100", "108")),
            replace(_UNEQUAL, stays=("100", "100", "107")),
            "replaced_year_earlier_total_outside_bound",
        ),
        (
            replace(_UNEQUAL, points=("1000", "1000", "1080")),
            replace(_UNEQUAL, points=("1000", "1000", "1079.9999")),
            "replaced_year_earlier_total_outside_bound",
        ),
        (
            replace(_UNEQUAL, points=("1000", "1000", "1500")),
            replace(_UNEQUAL, points=("1000", "1000", "1500.0001")),
            "replaced_year_earlier_total_outside_bound",
        ),
    ],
)
def test_a_replaced_newest_month_stays_near_the_report_it_replaces(
    dataset: tuple[Path, Json],
    tmp_path: Path,
    last: Report,
    beyond: Report,
    refusal: str,
) -> None:
    live = replace(_UNEQUAL, resource_id=1000)
    replaced = _replace_newest(dataset, tmp_path, live, last)
    assert _months(replaced) == ["2026-05", "2026-06", "2026-07"]
    statistics = replaced.dataset.jgp_statistics
    assert statistics is not None
    assert statistics.reports[-1].resource_id == AGAIN.resource_id
    with pytest.raises(CandidateRejected, match=f"^regression: {refusal}$"):
        _ = _replace_newest(dataset, tmp_path, live, beyond)


@pytest.mark.parametrize(
    "beyond",
    [
        replace(AGAIN, stays=("100", "107", "100"), points=("1000", "1080", "1000")),
        replace(
            AGAIN, stays=("100", "108", "100"), points=("1000", "1079.9999", "1000")
        ),
    ],
)
def test_the_month_before_stays_near_what_the_replaced_file_said(
    dataset: tuple[Path, Json], tmp_path: Path, beyond: Report
) -> None:
    # Why: the live file raised June to 1.2 of June's own report, whose limit admits both.
    live = replace(
        AGAIN,
        stays=("100", "120", "100"),
        points=("1000", "1200", "1000"),
        resource_id=1000,
    )
    last = replace(AGAIN, stays=("100", "108", "100"), points=("1000", "1080", "1000"))
    assert _months(_replace_newest(dataset, tmp_path, live, last)) == [
        "2026-05",
        "2026-06",
        "2026-07",
    ]
    with pytest.raises(
        CandidateRejected, match="replaced_restated_month_total_outside_bound"
    ):
        _ = _replace_newest(dataset, tmp_path, live, beyond)


def test_a_replaced_month_keeps_the_limits_of_a_new_one(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    grown = replace(AGAIN, empty_rows=31)
    with pytest.raises(CandidateRejected, match="group_rows_outside_bound"):
        _ = _propose(dataset, tmp_path, grown, live=3)


_LIVE_NEWEST = past_reports(1, "2026-07")[0]


@pytest.mark.parametrize(
    ("report", "live", "published_on", "refusal"),
    [
        (Report("2026-09"), 2, None, "history: report_skips_a_month"),
        (
            replace(AGAIN, month="2026-06"),
            2,
            None,
            "history: report_older_than_newest_month",
        ),
        (
            replace(_LIVE_NEWEST, resource_id=1001),
            2,
            "2026-09-20",
            "history: report_content_unchanged",
        ),
        (
            AGAIN,
            2,
            "2026-09-09",
            "history: report_published_before_live_report",
        ),
        (NEXT, 2, "2026-09-09", "history: report_published_before_live_report"),
        (NEXT, 2, "2026-08-31", "history: report_published_before_live_report"),
        (AGAIN, 1, None, "history: previous_month_not_live"),
    ],
)
def test_only_the_next_month_or_a_newer_file_for_the_newest_is_taken(
    dataset: tuple[Path, Json],
    tmp_path: Path,
    report: Report,
    live: int,
    published_on: str | None,
    refusal: str,
) -> None:
    with pytest.raises(CandidateRejected, match=f"^{refusal}$"):
        _ = _propose(dataset, tmp_path, report, live=live, published_on=published_on)


def test_a_replaced_month_needs_the_month_before_it_live(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    (tmp_path / "blobs/sha256").mkdir(parents=True)
    may, _, july = past_reports(3, "2026-07")
    base = with_reports(tmp_path, dataset[1], (may, july))
    with pytest.raises(CandidateRejected, match="previous_month_not_live"):
        _ = propose_jgp_statistics(
            DatasetManifest.model_validate_json(json.dumps(base)),
            tmp_path,
            report=_published(tmp_path, AGAIN),
            known_codes=frozenset(CODES),
            policy=JgpStatisticsPolicy.load(_POLICY),
        )


def test_a_new_month_published_the_same_day_is_taken(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    proposal = _propose(dataset, tmp_path, NEXT, published_on="2026-09-10")
    assert _months(proposal)[-1] == "2026-08"


_ABSENT = PublishedReport("0" * 64, 1001, NEXT.source_url, date(2026, 10, 10), _FETCHED)


@pytest.mark.parametrize(
    ("described", "refusal"),
    [
        (_ABSENT, "bytes: report_not_archived"),
        (replace(_ABSENT, sha256="../escape"), "bytes: report_not_archived"),
        (
            replace(_ABSENT, sha256="", source_url="https://example.invalid/r.xml"),
            "bytes: report_url_unsupported",
        ),
        (
            replace(_ABSENT, sha256="", resource_id=0),
            "parse: candidate_manifest_invalid",
        ),
        (
            replace(_ABSENT, sha256="", published_on=date(2026, 12, 21)),
            "parse: candidate_manifest_invalid",
        ),
    ],
)
def test_a_report_the_listing_describes_wrongly_is_refused(
    dataset: tuple[Path, Json],
    tmp_path: Path,
    described: PublishedReport,
    refusal: str,
) -> None:
    (tmp_path / "blobs/sha256").mkdir(parents=True)
    base = with_reports(tmp_path, dataset[1], past_reports(2, "2026-07"))
    published = _published(tmp_path, NEXT)
    report = replace(described, sha256=described.sha256 or published.sha256)
    with pytest.raises(CandidateRejected, match=f"^{refusal}$"):
        _ = propose_jgp_statistics(
            DatasetManifest.model_validate_json(json.dumps(base)),
            tmp_path,
            report=report,
            known_codes=frozenset(CODES),
            policy=JgpStatisticsPolicy.load(_POLICY),
        )


def test_a_file_the_parser_refuses_or_past_the_byte_bound_is_refused(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    # Why: July's content under August's address makes every month label wrong.
    (tmp_path / "blobs/sha256").mkdir(parents=True)
    base = DatasetManifest.model_validate_json(
        json.dumps(with_reports(tmp_path, dataset[1], past_reports(2, "2026-07")))
    )
    wrong = PublishedReport(
        sha256=archive(tmp_path, AGAIN.content),
        resource_id=1001,
        source_url=NEXT.source_url,
        published_on=date(2026, 10, 10),
        fetched_at=_FETCHED,
    )
    policy = JgpStatisticsPolicy.load(_POLICY)
    known = frozenset(CODES)
    with pytest.raises(CandidateRejected, match="^parse: report_rejected_by_parser$"):
        _ = propose_jgp_statistics(
            base, tmp_path, report=wrong, known_codes=known, policy=policy
        )
    size = len(NEXT.content)
    fits = policy.model_copy(update={"max_report_bytes": size})
    assert _propose(dataset, tmp_path, NEXT, policy=fits)
    small = policy.model_copy(update={"max_report_bytes": size - 1})
    with pytest.raises(CandidateRejected, match="^bytes: report_exceeds_byte_bound$"):
        _ = _propose(dataset, tmp_path, NEXT, policy=small)


def test_a_live_bundle_without_statistics_takes_no_report(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    (tmp_path / "blobs/sha256").mkdir(parents=True)
    with pytest.raises(CandidateRejected, match="live_bundle_has_no_statistics"):
        _ = propose_jgp_statistics(
            DatasetManifest.model_validate_json(json.dumps(dataset[1])),
            tmp_path,
            report=_published(tmp_path, NEXT),
            known_codes=frozenset(CODES),
            policy=JgpStatisticsPolicy.load(_POLICY),
        )


def test_the_37th_report_drops_only_the_oldest(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    full = _months(_propose(dataset, tmp_path, NEXT, live=35))
    assert (len(full), full[0]) == (36, "2023-09")
    rolled = _months(_propose(dataset, tmp_path, NEXT, live=36))
    assert (len(rolled), rolled[0], rolled[-1]) == (36, "2023-09", "2026-08")


def test_a_refused_report_leaves_no_extract(
    dataset: tuple[Path, Json], tmp_path: Path
) -> None:
    refused = replace(NEXT, stays=("69", "100", "100"))
    with pytest.raises(CandidateRejected):
        _ = _propose(dataset, tmp_path, refused)
    extract = cast(dict[str, str], reviewed(dataset[0], refused)["extract"])["sha256"]
    assert not (tmp_path / "blobs/sha256" / extract).exists()


@pytest.mark.parametrize(
    "unreadable",
    [
        replace(NEXT, section_cells=("", "", "")),
        replace(NEXT, codes=(*CODES, "x00")),
    ],
    ids=["table_4_without_a_figure", "lowercase_code"],
)
def test_figures_no_build_could_read_back_are_refused_and_not_archived(
    dataset: tuple[Path, Json], tmp_path: Path, unreadable: Report
) -> None:
    raw = archive(dataset[0], unreadable.content)
    _ = _propose(dataset, tmp_path, NEXT)
    before = {path.name for path in (tmp_path / "blobs/sha256").iterdir()}
    with pytest.raises(CandidateRejected, match="^parse: report_extract_invalid$"):
        _ = _propose(dataset, tmp_path, unreadable)
    after = {path.name for path in (tmp_path / "blobs/sha256").iterdir()}
    assert after - before == {raw}


def test_a_stored_extract_is_never_overwritten(tmp_path: Path) -> None:
    (tmp_path / "blobs/sha256").mkdir(parents=True)
    digest = archive_blob(tmp_path, b"extract")
    assert archive_blob(tmp_path, b"extract") == digest
    stored = tmp_path / "blobs/sha256" / digest
    stored.chmod(0o644)
    _ = stored.write_bytes(b"damaged")
    with pytest.raises(SourceError, match="differs from its digest"):
        _ = archive_blob(tmp_path, b"extract")
    assert stored.read_bytes() == b"damaged"
    assert [path.name for path in stored.parent.iterdir()] == [digest]


@pytest.mark.parametrize(
    "change",
    [
        {"max_report_bytes": 128 * 1024 * 1024 + 1},
        {"max_reports": 35},
        {"max_reports": 37},
        {"group_rows": {"min": 1.01, "max": 1.25}},
        {"month_total": {"min": 0.7, "max": 0.99}},
        {"license": "CC BY 4.0"},
        {"max_disappeared_group_stays": -1},
        {"max_disappeared_group_stays": 10_001},
        {"unreviewed": True},
    ],
)
def test_the_policy_refuses_limits_outside_the_class(
    tmp_path: Path, change: Json
) -> None:
    path = tmp_path / "policy.json"
    _ = path.write_text(
        json.dumps(cast(Json, json.loads(_POLICY.read_text())) | change)
    )
    with pytest.raises(ValidationError):
        _ = JgpStatisticsPolicy.load(path)


def test_an_empty_total_is_never_within_a_limit() -> None:
    limit = JgpStatisticsPolicy.load(_POLICY).month_total
    assert limit.admits(1, 1)
    assert not limit.admits(0, 0)


class Pair(NamedTuple):
    root: Path
    live: Path
    candidate: Path
    change: ReportChange


_CASES = {
    "added": (3, NEXT, ReportChange("2026-08", None)),
    "replaced": (3, AGAIN, ReportChange("2026-07", "2026-07")),
    "dropped": (36, NEXT, ReportChange("2026-08", "2023-08")),
}


@pytest.fixture(scope="module", params=list(_CASES))
def pair(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Pair:
    """Rows in every table of the live bundle, and the candidate beside it."""
    count, report, change = _CASES[cast(str, request.param)]
    root = tmp_path_factory.mktemp("pair")
    base = read_artifact_manifest(history._live(root)).dataset  # pyright: ignore[reportPrivateUsage]
    reports = past_reports(count, "2026-07")
    value = with_reports(root, base.model_dump(mode="json"), reports)
    dataset = DatasetManifest.model_validate_json(json.dumps(value))
    live = root / "live"
    _ = build_reference_artifact(dataset, root, live)
    proposal = propose_jgp_statistics(
        dataset,
        root,
        report=_published(root, report),
        known_codes=frozenset(CODES),
        policy=JgpStatisticsPolicy.load(_POLICY),
    )
    work = root / "work"
    work.mkdir()
    _ = evaluate_statistics_candidate(
        proposal.dataset, live=dataset, live_bundle=live, archive_root=root, work=work
    )
    return Pair(root, live, work / "first", change)


def _refusal(
    built: sqlite3.Connection, served: sqlite3.Connection, change: ReportChange
) -> str | None:
    try:
        require_only_one_report_changed(built, served, change)
    except CandidateRejected as refused:
        assert refused.criterion == "history"
        return refused.code
    return None


@pytest.fixture
def opened(pair: Pair) -> Iterator[tuple[sqlite3.Connection, sqlite3.Connection]]:
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        for connection in (built, live):
            _ = connection.execute("BEGIN")
        yield built, live


def test_one_change_outside_the_new_report_is_refused_in_every_table(
    pair: Pair,
    opened: tuple[sqlite3.Connection, sqlite3.Connection],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(candidate_history, "_BATCH_ROWS", 1)
    built, live = opened
    assert _refusal(built, live, pair.change) is None

    refusals: dict[tuple[str, str], str | None] = {}
    for table, column, _ in history._changes(live):  # pyright: ignore[reportPrivateUsage]
        code = _refusal(built, live, pair.change)
        refusals[table, column] = refusals.get((table, column)) or code

    unnoticed = {table for (table, _), code in refusals.items() if code is None}
    # Why: the full check of the finished file binds its release row to the manifest.
    assert unnoticed <= {
        "build_metadata",
        "jgp_statistics_release",
        "jgp_statistics_report",
    }
    assert [
        column
        for (table, column), code in refusals.items()
        if table == "jgp_statistics_report" and code is None
    ] == ["release_id"]
    figures = {table for table, _ in refusals if table.startswith("jgp_group_stat")}
    figures |= {table for table, _ in refusals if table.startswith("jgp_section_stat")}
    figures |= {"jgp_statistics_report", "jgp_statistics_section"}
    figures |= {"jgp_statistics_level"}
    for (table, _), code in refusals.items():
        if code is not None:
            assert code == (
                "live_report_rows_changed"
                if table in figures
                else "non_statistics_rows_changed"
            )


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE jgp_group_statistic_record SET hospitalizations = hospitalizations + 1 WHERE report_id = {kept} AND code = 'X07' AND age_months = 1",
        "DELETE FROM jgp_section_statistic_record WHERE report_id = {kept} AND age_months = 12 AND admission = 'other'",
        "INSERT INTO jgp_statistics_report VALUES (99, (SELECT id FROM jgp_statistics_release), '2030-01', '2030-03-01', printf('%064d', 0))",
    ],
)
def test_a_changed_or_extra_figure_beside_the_new_report_is_refused(
    pair: Pair,
    opened: tuple[sqlite3.Connection, sqlite3.Connection],
    statement: str,
) -> None:
    built, live = opened
    kept = "(SELECT id FROM jgp_statistics_report WHERE report_month = '2026-06')"
    assert built.execute(statement.format(kept=kept)).rowcount > 0
    assert _refusal(built, live, pair.change) == "live_report_rows_changed"


def test_a_statistics_column_added_later_is_refused_until_it_is_compared(
    pair: Pair, opened: tuple[sqlite3.Connection, sqlite3.Connection]
) -> None:
    for connection in opened:
        _ = connection.execute(
            "ALTER TABLE jgp_group_statistic_record ADD COLUMN later TEXT"
        )
    assert _refusal(*opened, pair.change) == "shared_column_not_compared"
    _ = opened[1].execute("CREATE TABLE later (id INTEGER PRIMARY KEY) STRICT")
    assert _refusal(*opened, pair.change) == "bundle_layout_changed"


def test_another_supporting_source_is_refused(
    pair: Pair, opened: tuple[sqlite3.Connection, sqlite3.Connection]
) -> None:
    _ = opened[0].execute(
        """INSERT OR REPLACE INTO build_metadata
        VALUES ('supporting_sources', '{"another":"release"}')"""
    )
    assert _refusal(*opened, pair.change) == "non_statistics_rows_changed"


def _live_dataset(root: Path, dataset: tuple[Path, Json], count: int) -> Json:
    return with_reports(root, dataset[1], past_reports(count, "2026-07"))


@pytest.mark.parametrize(
    "case",
    [
        "other_data",
        "notices",
        "two_new",
        "kept_changed",
        "early_drop",
        "same",
        "full_and_kept_changed",
        "replaced_and_kept_changed",
        "older_month_back",
    ],
)
def test_a_candidate_that_changes_more_than_one_report_is_never_built(
    dataset: tuple[Path, Json], tmp_path: Path, case: str
) -> None:
    (tmp_path / "blobs/sha256").mkdir(parents=True)
    value = _live_dataset(tmp_path, dataset, 36 if "full" in case else 3)
    june = cast(dict[str, list[Json]], value["jgp_statistics"])["reports"][1]
    if case == "older_month_back":
        del cast(dict[str, list[Json]], value["jgp_statistics"])["reports"][1]
    live = DatasetManifest.model_validate_json(json.dumps(value))
    candidate = cast(Json, json.loads(json.dumps(value)))
    statistics = cast(Json, candidate["jgp_statistics"])
    reports = cast(list[Json], statistics["reports"])
    if case == "older_month_back":
        reports[-1] = june
    elif case == "replaced_and_kept_changed":
        reports[-1] = reviewed(tmp_path, AGAIN)
    elif case != "same":
        reports.append(reviewed(tmp_path, NEXT))
    if case == "full_and_kept_changed":
        del reports[0]
    if case == "other_data":
        candidate["transform_version"] = "another"
    elif case == "notices":
        statistics["notices"] = ["Another notice."]
    elif case == "two_new":
        later = Report("2026-09", resource_id=1002)
        reports.append(reviewed(tmp_path, later))
    elif case.endswith("kept_changed"):
        reports[1]["resource_id"] = 7
    elif case == "early_drop":
        del reports[0]
    with pytest.raises(CandidateRejected, match="candidate_is_not_one_new_report"):
        _ = evaluate_statistics_candidate(
            DatasetManifest.model_validate_json(json.dumps(candidate)),
            live=live,
            live_bundle=tmp_path / "absent",
            archive_root=tmp_path,
            work=tmp_path / "absent-work",
        )


def test_two_builds_that_differ_are_refused(
    pair: Pair, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    built = read_artifact_manifest(pair.candidate)

    def build(_dataset: object, _archive: Path, output: Path) -> ArtifactManifest:
        output.mkdir()
        digest = {"first": "0" * 64, "second": "1" * 64}[output.name]
        return built.model_copy(update={"database_sha256": digest})

    monkeypatch.setattr(candidate_evaluation, "build_reference_artifact", build)
    with pytest.raises(CandidateRejected, match="build_is_not_deterministic"):
        _ = evaluate_statistics_candidate(
            built.dataset,
            live=read_artifact_manifest(pair.live).dataset,
            live_bundle=pair.live,
            archive_root=pair.root,
            work=tmp_path,
        )


_CATALOG_CODES = ("A01", "AU35C", "H21", "J01AJ", "PZD02", "SU52")
_NAMES: list[Json] = [
    {"name": "synthetic numeric procedure", "jgp": ["A01"], "jgp_child": []},
    {"name": "no group expected", "jgp": [], "jgp_child": []},
]


class Command(NamedTuple):
    root: Path
    arguments: list[str]


@pytest.fixture(scope="module")
def command(tmp_path_factory: pytest.TempPathFactory) -> Command:
    """The command for August 2026 beside a live bundle with three reports."""
    root = tmp_path_factory.mktemp("command")
    base = read_artifact_manifest(history._live(root)).dataset  # pyright: ignore[reportPrivateUsage]
    reports = past_reports(3, "2026-07", _CATALOG_CODES)
    value = with_reports(root, base.model_dump(mode="json"), reports)
    _ = build_reference_artifact(
        DatasetManifest.model_validate_json(json.dumps(value)), root, root / "live"
    )
    cases = root / "acceptance"
    cases.mkdir()
    _ = (cases / "name-to-points-v1.json").write_text(json.dumps({"cases": _NAMES}))
    shipped = cast(
        dict[str, list[Json]],
        json.loads((_ROOT / "tests/golden/grouping-cases.json").read_text()),
    )
    real = [case for case in shipped["cases"] if case["bundle"] == "real"][:1]
    _ = (cases / "grouping-cases.json").write_text(json.dumps({"cases": real}))
    report = replace(NEXT, codes=_CATALOG_CODES)
    options = {
        "--live-bundle": root / "live",
        "--archive-root": root,
        "--report-sha256": archive(root, report.content),
        "--source-url": report.source_url,
        "--resource-id": report.resource_id,
        "--published-on": report.published_on,
        "--fetched-at": "2026-12-20T12:00:00Z",
        "--policy": _POLICY,
        "--acceptance-directory": cases,
    }
    flat = [str(part) for option in options.items() for part in option]
    return Command(root, ["data", "candidate-jgp-statistics", *flat])


def _run(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    try:
        main(arguments)
        code = 0
    except SystemExit as stopped:
        code = cast(int, stopped.code)
    return code, capsys.readouterr().out


def test_the_command_judges_a_report_and_names_what_it_would_activate(
    command: Command, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    work = tmp_path / "work"

    code, printed = _run([*command.arguments, "--work", str(work)], capsys)

    report = cast(Json, json.loads(printed))
    expected = reviewed(command.root, replace(NEXT, codes=_CATALOG_CODES))
    built = read_artifact_manifest(work / "first")
    assert (code, report["decision"]) == (0, "would_activate")
    assert "removed_month" not in report
    assert report["lost_searches"] == []
    assert report["pin"] == expected
    assert report["previous_release_id"] == "jgp-statistics-synthetic"
    assert report["database_sha256"] == built.database_sha256
    assert built.row_counts["jgp_statistics_report"] == 4
    assert str(command.root) not in printed and str(tmp_path) not in printed
    assert [path.name for path in work.iterdir()] == ["first"]


def test_the_command_names_the_month_a_newer_file_replaces(
    command: Command, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    again = replace(AGAIN, codes=_CATALOG_CODES)
    changes = {
        "--report-sha256": archive(command.root, again.content),
        "--source-url": again.source_url,
        "--published-on": again.published_on,
        "--work": str(tmp_path / "work"),
    }
    flat = [part for option in changes.items() for part in option]

    code, printed = _run([*command.arguments, *flat], capsys)

    report = cast(Json, json.loads(printed))
    assert (code, report["removed_month"]) == (0, "2026-07")
    built = read_artifact_manifest(tmp_path / "work/first")
    assert built.row_counts["jgp_statistics_report"] == 3


@pytest.mark.parametrize(("limit", "exit_code"), [(1, 0), (0, 9)])
def test_the_command_names_each_lost_search_whether_it_accepts_or_refuses(
    command: Command,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    limit: int,
    exit_code: int,
) -> None:
    answered = acceptance._answers_in_child  # pyright: ignore[reportPrivateUsage]

    def lose(bundle: Path, system: str, day: date, cases: Path) -> Json:
        answers = answered(bundle, system, day, cases)
        if bundle.name == "live":
            assert answers["name-0"] is True
            return answers
        return answers | {"name-0": False}

    monkeypatch.setattr(acceptance, "_answers_in_child", lose)
    policy = tmp_path / "policy.json"
    shipped = cast(Json, json.loads(_POLICY.read_text()))
    _ = policy.write_text(json.dumps(shipped | {"max_lost_name_searches": limit}))
    changes = ["--policy", str(policy), "--work", str(tmp_path / "work")]

    code, printed = _run([*command.arguments, *changes], capsys)

    report = cast(Json, json.loads(printed))
    assert code == exit_code
    assert report["lost_searches"] == [
        {"name": "synthetic numeric procedure", "groups": ["A01"]}
    ]
    assert report.get("code") == (None if limit else "name_search_groups_lost")


def test_a_refusal_exits_9_with_its_criterion_and_builds_nothing(
    command: Command, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    unknown = replace(NEXT, codes=(*_CATALOG_CODES[1:], "X99"))
    digest = archive(command.root, unknown.content)
    work = tmp_path / "work"

    code, printed = _run(
        [*command.arguments, "--report-sha256", digest, "--work", str(work)], capsys
    )

    assert code == 9
    assert json.loads(printed) == {
        "version": 1,
        "decision": "rejected",
        "criterion": "regression",
        "code": "unknown_group_codes_exceed_bound",
    }
    assert list(work.iterdir()) == []


def _failing_searches(
    monkeypatch: pytest.MonkeyPatch,
    query: str,
    error: Exception,
    *,
    failing: tuple[str, ...],
    times: int | None = None,
) -> None:
    """Answer in this process; ``query`` raises ``error`` on the ``failing`` bundles."""
    search = app.lookup

    def child(bundle: Path, system: str, day: date, cases: Path) -> Json:
        left = [bundle.name in failing and (times or -1)]

        def lookup(pool: ReferencePool, payload: app.Lookup) -> Json:
            if payload.query == query and left[0]:
                left[0] -= 1
                raise error
            return search(pool, payload)

        monkeypatch.setattr(app, "lookup", lookup)
        printed = io.StringIO()
        with redirect_stdout(printed):
            arguments = [str(bundle), system, day.isoformat(), str(cases)]
            assert acceptance._child(arguments) == 0  # pyright: ignore[reportPrivateUsage]
        return cast(Json, json.loads(printed.getvalue()))

    monkeypatch.setattr(acceptance, "_answers_in_child", child)
    monkeypatch.setattr(acceptance, "_RETRY_DELAY_S", 0)


@pytest.mark.parametrize(
    ("failing", "refusal"),
    [
        (("history-live",), "name_search_failed"),
        (("live", "history-live"), "name_search_failed"),
        (("live",), "name_searches_find_nothing"),
    ],
)
def test_a_name_search_that_errors_is_refused_not_counted_as_lost(
    command: Command,
    monkeypatch: pytest.MonkeyPatch,
    failing: tuple[str, ...],
    refusal: str,
) -> None:
    query = "synthetic numeric procedure"
    _failing_searches(monkeypatch, query, QueryLimitError("bound"), failing=failing)
    with pytest.raises(CandidateRejected, match=f"^regression: {refusal}$"):
        _ = acceptance.accept_statistics(
            command.root / "live",
            command.root / "history-live",
            cases=command.root / "acceptance",
            max_lost_names=2,
        )


def test_a_name_search_that_is_only_busy_is_asked_again(
    command: Command, monkeypatch: pytest.MonkeyPatch
) -> None:
    query = "synthetic numeric procedure"
    live, candidate = command.root / "live", command.root / "history-live"
    cases = command.root / "acceptance"
    busy = CapacityError("busy")
    with monkeypatch.context() as once:
        _failing_searches(once, query, busy, failing=(candidate.name,), times=2)
        lost = acceptance.accept_statistics(
            live, candidate, cases=cases, max_lost_names=0
        )
    assert lost == ()
    _failing_searches(monkeypatch, query, busy, failing=(candidate.name,))
    with pytest.raises(acceptance.AcceptanceUnavailable):
        _ = acceptance.accept_statistics(live, candidate, cases=cases, max_lost_names=2)


def test_a_gold_search_that_errors_on_an_icd_candidate_is_still_lost(
    command: Command, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    query = "badanie moczu"
    gold = {"id": "moczu", "system": "icd9-pl", "query": query, "codes": ["A01"]}
    _ = (tmp_path / "search-gold-v1.json").write_text(json.dumps({"cases": [gold]}))
    grouping = (command.root / "acceptance/grouping-cases.json").read_bytes()
    _ = (tmp_path / "grouping-cases.json").write_bytes(grouping)

    def accept(*failing: str) -> None:
        with monkeypatch.context() as patched:
            error = QueryLimitError("bound")
            _failing_searches(patched, query, error, failing=failing)
            acceptance.accept_candidate(
                command.root / "live",
                command.root / "history-live",
                system="icd9-pl",
                effective=date(2026, 10, 1),
                cases=tmp_path,
            )

    accept()
    with pytest.raises(CandidateRejected, match="search_gold_case_lost"):
        accept("history-live")
    # Why: as before, a search the live bundle cannot answer proves no loss.
    accept("live", "history-live")


def test_unusable_input_or_answers_are_an_error_not_a_verdict(
    command: Command,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad_day = [*command.arguments, "--published-on", "soon"]
    assert _run([*bad_day, "--work", str(tmp_path / "day")], capsys)[0] == 3

    def unavailable(*_arguments: object, **_options: object) -> None:
        raise acceptance.AcceptanceUnavailable("busy")

    monkeypatch.setattr(jgp_statistics_evaluation, "accept_statistics", unavailable)
    busy = [*command.arguments, "--work", str(tmp_path / "busy")]
    assert _run(busy, capsys)[0] == 3


def test_a_name_is_asked_when_any_group_is_expected(tmp_path: Path) -> None:
    child: Json = {"name": "child", "jgp": [], "jgp_child": ["PZD02"]}
    _ = (tmp_path / "name-to-points-v1.json").write_text(
        json.dumps({"cases": [*_NAMES, child]})
    )
    asked = acceptance._name_searches(tmp_path)  # pyright: ignore[reportPrivateUsage]
    assert [(case.id, case.codes) for case in asked] == [
        ("name-0", ("A01",)),
        ("name-2", ("PZD02",)),
    ]


def _judge_answers(
    monkeypatch: pytest.MonkeyPatch,
    cases: Path,
    *,
    lost: int = 0,
    found: int | None = None,
    moved: Json | None = None,
) -> tuple[LostSearch, ...]:
    """Judge with ``lost`` of the ``found`` names gone, under the shipped limit."""
    names = [case.id for case in acceptance._name_searches(cases)]  # pyright: ignore[reportPrivateUsage]
    golden = cast(
        dict[str, list[Json]], json.loads((cases / "grouping-cases.json").read_text())
    )
    groups = [
        cast(str, case["id"]) for case in golden["cases"] if case["bundle"] == "real"
    ]
    held = names[:found]
    live: Json = {name: name in held for name in names}
    live |= dict.fromkeys(groups, "A")
    candidate = live | dict.fromkeys(held[:lost], False) | (moved or {})

    def answers(bundle: Path, *_arguments: object) -> Json:
        return live if bundle.name == "live" else candidate

    monkeypatch.setattr(acceptance, "_answers_in_child", answers)
    limit = JgpStatisticsPolicy.load(_POLICY).max_lost_name_searches
    return acceptance.accept_statistics(
        Path("live"), Path("candidate"), cases=cases, max_lost_names=limit
    )


def _reviewed_names(cases: Path, count: int) -> tuple[LostSearch, ...]:
    """The first ``count`` reviewed names that expect a group, as the file has them."""
    value = cast(
        dict[str, list[Json]],
        json.loads((cases / "name-to-points-v1.json").read_text()),
    )
    named = [
        LostSearch(
            name=cast(str, case["name"]),
            groups=(
                *cast(list[str], case["jgp"]),
                *cast(list[str], case["jgp_child"]),
            ),
        )
        for case in value["cases"]
        if case["jgp"] or case["jgp_child"]
    ]
    return tuple(named[:count])


def test_acceptance_bounds_lost_names_and_lets_no_grouping_answer_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("evaluation/name-to-points-v1.json", "golden/grouping-cases.json"):
        source = _ROOT / "tests" / name
        _ = (tmp_path / source.name).write_bytes(source.read_bytes())

    assert _judge_answers(monkeypatch, tmp_path) == ()
    two = _judge_answers(monkeypatch, tmp_path, lost=2)
    assert two == _reviewed_names(tmp_path, 2)
    # Why: a name the live bundle already misses is not a loss of this update.
    assert _judge_answers(monkeypatch, tmp_path, found=10, lost=2) == two
    with pytest.raises(NameSearchesLost, match="name_search_groups_lost") as refused:
        _ = _judge_answers(monkeypatch, tmp_path, lost=3)
    assert refused.value.lost_searches == _reviewed_names(tmp_path, 3)
    with pytest.raises(CandidateRejected, match="name_search_failed"):
        _ = _judge_answers(monkeypatch, tmp_path, moved={"name-0": "http 422"})
    with pytest.raises(CandidateRejected, match="name_searches_find_nothing"):
        _ = _judge_answers(monkeypatch, tmp_path, found=0)
    with pytest.raises(CandidateRejected, match="grouping_golden_case_changed"):
        _ = _judge_answers(monkeypatch, tmp_path, moved={"real-hernia-f72": "B"})
    with pytest.raises(acceptance.AcceptanceUnavailable, match="incomplete"):
        _ = _judge_answers(monkeypatch, tmp_path, moved={"unasked": True})
    (tmp_path / "name-to-points-v1.json").unlink()
    with pytest.raises(CandidateRejected, match="acceptance_cases_unreadable"):
        _ = acceptance.accept_statistics(
            Path("live"), Path("candidate"), cases=tmp_path, max_lost_names=2
        )
