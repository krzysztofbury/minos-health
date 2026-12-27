"""Derive a shadow dataset candidate from a newly archived NFZ monthly JGP report.

The candidate is the live dataset with one report added after its newest month,
or with its newest report replaced (#365). The report passes the same parser as
a reviewed pin, and the policy's limits stand in for the reviewed row counts.
Every ratio compares published totals: stays and points of Table 2, where a
suppressed count adds its minimum of one. Nothing here builds or activates.
"""

import hashlib
import io
import json
import tempfile
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from minos.domain.reference import SourceError
from minos.ingest.archive_source import ArchivedBlob, archive_blob, verified_source
from minos.ingest.icd10_candidate import CandidateRejected
from minos.ingest.jgp_statistics import (
    Count,
    MeasuredReport,
    ReportFigures,
    measure_report,
    month_before,
)
from minos.ingest.jgp_statistics_extract import read_extract, write_extract
from minos.ingest.jgp_statistics_manifest import (
    MAX_GROUP_ROWS,
    MAX_REPORT_BYTES,
    MAX_REPORTS,
    MAX_SECTION_ROWS,
    JgpStatistics,
    MonthlyReport,
    ReportExtract,
    ReportPin,
    report_month,
    reports_release_id,
)
from minos.ingest.manifest_types import SourceText
from minos.ingest.reference_manifest import DatasetManifest

_MAX_POLICY_BYTES = 64 * 1024
_REPLACED_TOTALS = {
    0: "replaced_report_total",
    1: "replaced_restated_month_total",
    12: "replaced_year_earlier_total",
}


class RatioRange(BaseModel):
    """How far a total may move from the one it is compared with."""

    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid", frozen=True, strict=True
    )

    min: Annotated[Decimal, Field(gt=0, le=1)]
    max: Annotated[Decimal, Field(ge=1, le=2)]

    def admits(self, current: int, previous: int) -> bool:
        return previous > 0 and self.min * previous <= current <= self.max * previous


class JgpStatisticsPolicy(BaseModel):
    """The owner's class-level approval for automatic NFZ monthly JGP reports."""

    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid", frozen=True, strict=True
    )

    schema_version: Literal[1]
    source_class: Literal["jgp-statistics"]
    approved_on: date
    approval: SourceText
    dataset: Literal["https://dane.gov.pl/pl/dataset/2581"]
    publisher: Literal["Narodowy Fundusz Zdrowia"]
    license: Literal["CC0 1.0"]
    max_report_bytes: int = Field(ge=1, le=MAX_REPORT_BYTES)
    max_reports: int = Field(ge=MAX_REPORTS, le=MAX_REPORTS)
    group_rows: RatioRange
    section_rows: RatioRange
    month_total: RatioRange
    restated_month_total: RatioRange
    year_earlier_total: RatioRange
    replaced_report_total: RatioRange
    max_unknown_group_code_ratio: Annotated[Decimal, Field(ge=0, le=Decimal("0.2"))]
    max_disappeared_group_stays: int = Field(ge=0, le=10_000)
    max_lost_name_searches: int = Field(ge=0, le=10)

    @classmethod
    def load(cls, path: Path) -> Self:
        with path.open("rb") as source:
            content = source.read(_MAX_POLICY_BYTES + 1)
        if len(content) > _MAX_POLICY_BYTES:
            raise ValueError("automatic activation policy exceeds its byte bound")
        return cls.model_validate_json(content)


@dataclass(frozen=True, slots=True)
class PublishedReport:
    """One archived report as dane.gov.pl lists it."""

    sha256: str
    resource_id: int
    source_url: str
    published_on: date
    fetched_at: datetime


@dataclass(frozen=True, slots=True)
class StatisticsProposal:
    dataset: DatasetManifest
    measures: dict[str, float]


@dataclass(frozen=True, slots=True)
class _Totals:
    stays: int
    points: int


def propose_jgp_statistics(
    base: DatasetManifest,
    archive_root: Path,
    *,
    report: PublishedReport,
    known_codes: AbstractSet[str],
    policy: JgpStatisticsPolicy,
) -> StatisticsProposal:
    """Return the base dataset with the report, or refuse it.

    The canonical extract is written create-once to ``archive_root``, and only
    after the report passed every limit.
    """
    live = base.jgp_statistics
    if live is None:
        raise CandidateRejected("history", "live_bundle_has_no_statistics")
    try:
        blob = ArchivedBlob.at(archive_root, report.sha256)
    except SourceError:
        raise CandidateRejected("bytes", "report_not_archived") from None
    if blob.size_bytes > policy.max_report_bytes:
        raise CandidateRejected("bytes", "report_exceeds_byte_bound")
    month = report_month(report.source_url)
    if month is None:
        raise CandidateRejected("bytes", "report_url_unsupported")
    if any(pin.sha256 == blob.sha256 for pin in live.reports):
        raise CandidateRejected("history", "report_content_unchanged")
    kept, replaced = _kept_reports(live, month, report.published_on)
    measured, pin = _measure(archive_root, blob, month, report)
    checks = _Checks({})
    _check_rows(checks, measured, kept[-1], policy)
    baseline = _check_totals(
        checks, archive_root, measured.figures, month, kept, replaced, policy
    )
    _check_codes(checks, measured.figures, known_codes, policy)
    _check_disappeared(checks, measured.figures, baseline, policy)
    added, extract = _finished_pin(measured, pin)
    _ = archive_blob(archive_root, extract)
    reports = (*kept, added)[-policy.max_reports :]
    return StatisticsProposal(_with_reports(base, live, reports), checks.measures)


def _kept_reports(
    live: JgpStatistics, month: str, published_on: date
) -> tuple[tuple[MonthlyReport, ...], MonthlyReport | None]:
    """The live reports beside the new one, and the one it replaces, if any."""
    newest = live.reports[-1]
    if month < newest.month:
        raise CandidateRejected("history", "report_older_than_newest_month")
    if published_on < newest.published_on:
        raise CandidateRejected("history", "report_published_before_live_report")
    if month > newest.month:
        if month_before(month, 1) != newest.month:
            raise CandidateRejected("history", "report_skips_a_month")
        return live.reports, None
    kept = live.reports[:-1]
    if not kept or kept[-1].month != month_before(month, 1):
        raise CandidateRejected("history", "previous_month_not_live")
    return kept, newest


def _measure(
    archive_root: Path, blob: ArchivedBlob, month: str, report: PublishedReport
) -> tuple[MeasuredReport, ReportPin]:
    try:
        provisional = ReportPin(
            month=month,
            resource_id=report.resource_id,
            source_url=report.source_url,
            published_on=report.published_on,
            sha256=blob.sha256,
            size_bytes=blob.size_bytes,
            fetched_at=report.fetched_at,
            group_rows=MAX_GROUP_ROWS,
            section_rows=MAX_SECTION_ROWS,
        )
    except ValidationError:
        raise CandidateRejected("parse", "candidate_manifest_invalid") from None
    try:
        with tempfile.TemporaryDirectory(prefix=".minos-candidate-") as staging:
            with verified_source(
                archive_root, blob, staging_directory=Path(staging)
            ) as snapshot:
                return measure_report(snapshot, provisional), provisional
    except SourceError:
        raise CandidateRejected("parse", "report_rejected_by_parser") from None


def _finished_pin(
    measured: MeasuredReport, pin: ReportPin
) -> tuple[MonthlyReport, bytes]:
    """The pin and its extract, read back the way every later build reads it."""
    content = write_extract(measured.figures, pin)
    try:
        finished = MonthlyReport.model_validate(
            {
                **dict(pin),
                "group_rows": measured.group_rows,
                "section_rows": measured.section_rows,
                "extract": ReportExtract(
                    sha256=hashlib.sha256(content).hexdigest(),
                    size_bytes=len(content),
                    group_figures=len(measured.figures.groups),
                    section_figures=len(measured.figures.sections),
                ),
            }
        )
        _ = read_extract(io.BytesIO(content), finished)
    except ValidationError, SourceError:
        raise CandidateRejected("parse", "report_extract_invalid") from None
    return finished, content


@dataclass(frozen=True, slots=True)
class _Checks:
    """Each limit checked so far, with the ratio the owner can compare with it."""

    measures: dict[str, float]

    def ratio(
        self, name: str, current: int, previous: int, limit: RatioRange, code: str
    ) -> None:
        if not limit.admits(current, previous):
            raise CandidateRejected("regression", code)
        self.measures[name] = round(current / previous, 4)

    def totals(
        self, name: str, current: _Totals, previous: _Totals, limit: RatioRange
    ) -> None:
        code = f"{name}_outside_bound"
        self.ratio(f"{name}_stays", current.stays, previous.stays, limit, code)
        self.ratio(f"{name}_points", current.points, previous.points, limit, code)


def _check_rows(
    checks: _Checks,
    measured: MeasuredReport,
    previous: MonthlyReport,
    policy: JgpStatisticsPolicy,
) -> None:
    checks.ratio(
        "group_rows",
        measured.group_rows,
        previous.group_rows,
        policy.group_rows,
        "group_rows_outside_bound",
    )
    checks.ratio(
        "section_rows",
        measured.section_rows,
        previous.section_rows,
        policy.section_rows,
        "section_rows_outside_bound",
    )


def _check_totals(
    checks: _Checks,
    archive_root: Path,
    figures: ReportFigures,
    month: str,
    kept: tuple[MonthlyReport, ...],
    replaced: MonthlyReport | None,
    policy: JgpStatisticsPolicy,
) -> ReportFigures:
    current = _totals(figures, 0)
    previous_figures = _read(archive_root, kept[-1])
    previous = _totals(previous_figures, 0)
    checks.totals("month_total", current, previous, policy.month_total)
    checks.totals(
        "restated_month_total",
        _totals(figures, 1),
        previous,
        policy.restated_month_total,
    )
    year_earlier = _year_earlier(archive_root, month, kept)
    if year_earlier is not None:
        checks.totals(
            "year_earlier_total",
            _totals(figures, 12),
            year_earlier,
            policy.year_earlier_total,
        )
    if replaced is not None:
        replaced_figures = _read(archive_root, replaced)
        for age, name in _REPLACED_TOTALS.items():
            checks.totals(
                name,
                _totals(figures, age),
                _totals(replaced_figures, age),
                policy.replaced_report_total,
            )
        return replaced_figures
    return previous_figures


def _year_earlier(
    archive_root: Path, month: str, kept: tuple[MonthlyReport, ...]
) -> _Totals | None:
    """The newest totals held for the same month a year earlier, if any.

    The following month's report restates it and so knows more late settlements
    than the month's own report (owner, 2026-12-25).
    """
    held = {pin.month: pin for pin in kept}
    for age in (1, 0):
        pin = held.get(month_before(month, 12 - age))
        if pin is not None:
            return _totals(_read(archive_root, pin), age)
    return None


def _check_codes(
    checks: _Checks,
    figures: ReportFigures,
    known_codes: AbstractSet[str],
    policy: JgpStatisticsPolicy,
) -> None:
    codes = {item.code for item in figures.groups}
    unknown = len(codes - known_codes)
    if unknown > policy.max_unknown_group_code_ratio * len(codes):
        raise CandidateRejected("regression", "unknown_group_codes_exceed_bound")
    checks.measures["unknown_group_codes"] = round(unknown / len(codes), 4)


def _check_disappeared(
    checks: _Checks,
    figures: ReportFigures,
    previous: ReportFigures,
    policy: JgpStatisticsPolicy,
) -> None:
    stays = _disappeared_group_stays(figures, previous)
    if stays > policy.max_disappeared_group_stays:
        raise CandidateRejected("regression", "disappeared_groups_exceed_bound")
    checks.measures["disappeared_group_stays"] = float(stays)


def _disappeared_group_stays(figures: ReportFigures, previous: ReportFigures) -> int:
    present = {(item.code, item.hospital_level) for item in figures.groups}
    return sum(
        _stays(item.hospitalizations)
        for item in previous.groups
        if item.age_months == 0 and (item.code, item.hospital_level) not in present
    )


def _read(archive_root: Path, pin: MonthlyReport) -> ReportFigures:
    with tempfile.TemporaryDirectory(prefix=".minos-candidate-") as staging:
        with verified_source(
            archive_root, pin.extract, staging_directory=Path(staging)
        ) as snapshot:
            return read_extract(snapshot, pin)


def _stays(count: Count) -> int:
    return 1 if count == "<5" else count or 0


def _totals(figures: ReportFigures, age: int) -> _Totals:
    rows = [item for item in figures.groups if item.age_months == age]
    return _Totals(
        stays=sum(_stays(item.hospitalizations) for item in rows),
        points=sum(item.points_ten_thousandths or 0 for item in rows),
    )


def _with_reports(
    base: DatasetManifest,
    live: JgpStatistics,
    reports: tuple[MonthlyReport, ...],
) -> DatasetManifest:
    statistics = {
        **live.model_dump(mode="json"),
        "release_id": reports_release_id(reports),
        "reports": [report.model_dump(mode="json") for report in reports],
    }
    value = {**base.model_dump(mode="json"), "jgp_statistics": statistics}
    return DatasetManifest.model_validate_json(json.dumps(value))
