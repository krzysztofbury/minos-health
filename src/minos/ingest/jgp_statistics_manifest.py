"""Reviewed NFZ monthly JGP hospitalization reports (dane.gov.pl dataset 2581, #283).

Each report covers one reporting month and repeats two earlier months: the
previous month and the same month a year earlier. NFZ revises recent months as
late settlements arrive, so a figure is only as final as its age at the report.
"""

import re
from collections.abc import Sequence
from datetime import date
from typing import Annotated, ClassVar, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from minos.domain.jgp_ruleset import polish_date
from minos.ingest.manifest_types import Digest, Identifier, SourceText

type Month = Annotated[str, Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")]
_URL = re.compile(
    r"^https://api\.dane\.gov\.pl/media/resources/20[0-9]{6}/"
    + r"raport_SZP_i_kardiologia_(20[0-9]{2})_([1-9]|1[0-2])\.xml$"
)


def report_month(url: str) -> str | None:
    """The month a dane.gov.pl report URL names, or None for any other URL."""
    match = _URL.fullmatch(url)
    return None if match is None else f"{match.group(1)}-{int(match.group(2)):02d}"


MAX_REPORTS = 36
MAX_REPORT_BYTES = 128 * 1024 * 1024
MAX_GROUP_ROWS = 20_000
MAX_SECTION_ROWS = 1_000


class ReportExtract(BaseModel):
    """The canonical parsed figures of one report; what builds read."""

    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid", frozen=True, strict=True
    )

    sha256: Digest
    size_bytes: int = Field(ge=1, le=16 * 1024 * 1024)
    group_figures: int = Field(ge=1, le=60_000)
    section_figures: int = Field(ge=1, le=3_000)


class ReportPin(BaseModel):
    """The raw report as published: provenance and the parser's input."""

    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid", frozen=True, strict=True
    )

    month: Month
    resource_id: int = Field(ge=1, le=100_000_000)
    source_url: Annotated[str, Field(max_length=256)]
    # dane.gov.pl data date: a report published months later is more complete.
    published_on: date
    sha256: Digest
    size_bytes: int = Field(ge=1, le=MAX_REPORT_BYTES)
    fetched_at: AwareDatetime
    # Reviewed data-row counts; any drift fails the parse.
    group_rows: int = Field(ge=1, le=MAX_GROUP_ROWS)
    section_rows: int = Field(ge=1, le=MAX_SECTION_ROWS)

    @model_validator(mode="after")
    def validate_identity(self) -> Self:
        month = report_month(self.source_url)
        if month is None:
            raise ValueError("monthly report URL is not a dane.gov.pl report")
        if month != self.month:
            raise ValueError("monthly report URL names another month")
        if self.published_on.isoformat()[:7] <= self.month:
            raise ValueError("monthly report must be published after its month")
        if self.published_on > polish_date(self.fetched_at):
            raise ValueError("monthly report must be published before its capture")
        return self


class MonthlyReport(ReportPin):
    # The raw report is provenance; builds read this extract (#283).
    extract: ReportExtract


def reports_release_id(reports: Sequence[MonthlyReport]) -> str:
    """The release name of a set of reports; a replaced newest file changes it."""
    first, newest = reports[0], reports[-1]
    return f"jgp-statistics-2581-{first.month}-{newest.month}-{newest.sha256[:12]}"


class JgpStatistics(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid", frozen=True, strict=True
    )

    release_id: Identifier
    dataset: Literal["https://dane.gov.pl/pl/dataset/2581"]
    publisher: Literal["Narodowy Fundusz Zdrowia"]
    license: Literal["CC0 1.0"]
    notices: Annotated[tuple[SourceText, ...], Field(min_length=1, max_length=16)]
    reports: Annotated[
        tuple[MonthlyReport, ...], Field(min_length=1, max_length=MAX_REPORTS)
    ]

    @model_validator(mode="after")
    def validate_reports(self) -> Self:
        months = [report.month for report in self.reports]
        if months != sorted(set(months)):
            raise ValueError("monthly reports must be unique and in month order")
        published = [report.published_on for report in self.reports]
        if published != sorted(published):
            raise ValueError("monthly reports must be published in month order")
        return self
