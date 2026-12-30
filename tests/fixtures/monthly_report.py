"""Synthetic NFZ monthly JGP reports: whole files the parser reads, small on purpose."""

import hashlib
import io
import json
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from minos.ingest.jgp_statistics import (
    AGES,
    _label,  # pyright: ignore[reportPrivateUsage]
    month_before,
    parse_report,
)
from minos.ingest.jgp_statistics_extract import write_extract
from minos.ingest.jgp_statistics_manifest import ReportPin

CODES = tuple(f"X{number:02d}" for number in range(20))
_SECTION = "X Synthetic section"
_NS = "urn:schemas-microsoft-com:office:spreadsheet"


@dataclass(frozen=True)
class Report:
    """Twenty groups settle ``stays`` and ``points`` each, per reported month.

    ``empty_rows`` are group rows without a figure, so they move the row count
    and no total.
    """

    month: str
    stays: tuple[str, str, str] = ("100", "100", "100")
    points: tuple[str, str, str] = ("1000", "1000", "1000")
    empty_rows: int = 20
    section_rows: int = 10
    section_cells: tuple[str, str, str] = ("3.5", "50", "61.2")
    codes: tuple[str, ...] = CODES
    extra_groups: tuple[tuple[str, str, tuple[str, str, str]], ...] = ()
    # Why: published in the second month after its own, as the 2026 reports were.
    published_day: int = 10
    resource_id: int = 1000

    @property
    def published_on(self) -> str:
        return f"{month_before(self.month, -2)}-{self.published_day:02d}"

    @property
    def source_url(self) -> str:
        year, month = self.month.split("-")
        return (
            "https://api.dane.gov.pl/media/resources/"
            + f"{self.published_on.replace('-', '')}/"
            + f"raport_SZP_i_kardiologia_{year}_{int(month)}.xml"
        )

    @property
    def content(self) -> bytes:
        groups = [
            {2: _SECTION, 3: code, 4: "POZA PSZ", 14: ""}
            | {5 + 2 * at: value for at, value in enumerate(self.stays)}
            | {6 + 2 * at: value for at, value in enumerate(self.points)}
            for code in self.codes
        ]
        groups += [
            {2: _SECTION, 3: code, 4: level, 14: ""}
            | {5 + 2 * at: value for at, value in enumerate(stays) if value != ""}
            for code, level, stays in self.extra_groups
        ]
        groups += [
            {2: _SECTION, 3: f"Y{number:03d}", 4: "POZA PSZ", 14: ""}
            for number in range(self.empty_rows)
        ]
        sections = [
            {
                2: ("Planowy", "Inny niż planowy")[number % 2],
                3: "Zabiegowy",
                4: f"X Synthetic section {number // 2}",
                19: "",
            }
            | {
                column + 3 * at: value
                for at in range(len(AGES))
                for column, value in enumerate(self.section_cells, 5)
            }
            for number in range(self.section_rows)
        ]
        sheets = {
            "Tabela 2": [*self._group_header(), *groups],
            "Tabela 4": [*self._section_header(), *sections],
        }
        body = "".join(
            f'<ss:Worksheet ss:Name="{name}">'
            + f'<ss:Table ss:ExpandedRowCount="{len(rows)}">'
            + "".join(map(_row, rows))
            + "</ss:Table></ss:Worksheet>"
            for name, rows in sheets.items()
        )
        return f'<ss:Workbook xmlns:ss="{_NS}">{body}</ss:Workbook>'.encode()

    def _group_header(self) -> list[dict[int, str]]:
        months = [_label(month_before(self.month, age)) for age in AGES]
        top = {2: "Sekcja", 3: "Kod produktu"}
        top |= {4: "Poziom szpitala w ramach ryczałtu PSZ"}
        top |= {5 + 2 * at: label for at, label in enumerate(months)}
        top |= {11: f"{months[0]} / {months[1]}", 13: f"{months[0]} / {months[2]}"}
        names = {5 + 2 * at: "Hospitalizacje" for at in range(3)}
        names |= {6 + 2 * at: "Wartość" for at in range(3)}
        title = "Tabela 2: Liczba hospitalizacji i liczba punktów"
        return [{}, {2: title}, top, names]

    def _section_header(self) -> list[dict[int, str]]:
        months = [_label(month_before(self.month, age)) for age in AGES]
        top = {2: "Tryb przyjęcia", 3: "Charakter hospitalizacji", 4: "Sekcja JGP"}
        top |= {5 + 3 * at: label for at, label in enumerate(months)}
        top |= {14: f"{months[0]} / {months[1]}", 17: f"{months[0]} / {months[2]}"}
        names = {5 + 3 * at: "Średnia długość hospitalizacji" for at in range(3)}
        names |= {6 + 3 * at: "Liczba hospitalizacji" for at in range(3)}
        names |= {
            7 + 3 * at: "Średni wiek hospitalizowanego pacjenta" for at in range(3)
        }
        return [{}, {}, top, names]


def _row(cells: dict[int, str]) -> str:
    return (
        "<ss:Row>"
        + "".join(
            f'<ss:Cell ss:Index="{column}">'
            + (f"<ss:Data>{escape(text)}</ss:Data>" if text else "")
            + "</ss:Cell>"
            for column, text in sorted(cells.items())
        )
        + "</ss:Row>"
    )


def past_reports(
    count: int, newest: str, codes: tuple[str, ...] = CODES
) -> tuple[Report, ...]:
    """``count`` equal reports in month order, the last one for ``newest``."""
    return tuple(
        Report(month_before(newest, age), codes=codes, resource_id=1000 - age)
        for age in reversed(range(count))
    )


def archive(root: Path, content: bytes) -> str:
    digest = hashlib.sha256(content).hexdigest()
    path = root / "blobs/sha256" / digest
    if not path.exists():
        _ = path.write_bytes(content)
    return digest


def reviewed(root: Path, report: Report) -> dict[str, object]:
    """The reviewed pin and stored extract of a report, as its script writes them."""
    content = report.content
    raw: dict[str, object] = {
        "month": report.month,
        "resource_id": report.resource_id,
        "source_url": report.source_url,
        "published_on": report.published_on,
        "sha256": hashlib.sha256(content).hexdigest(),
        "size_bytes": len(content),
        "fetched_at": "2026-12-20T12:00:00Z",
        "group_rows": len(report.codes) + len(report.extra_groups) + report.empty_rows,
        "section_rows": report.section_rows,
    }
    pin = ReportPin.model_validate_json(json.dumps(raw))
    figures = parse_report(io.BytesIO(content), pin)
    extract = write_extract(figures, pin)
    return {
        **raw,
        "extract": {
            "sha256": archive(root, extract),
            "size_bytes": len(extract),
            "group_figures": len(figures.groups),
            "section_figures": len(figures.sections),
        },
    }


def with_reports(
    root: Path, dataset: dict[str, object], reports: tuple[Report, ...]
) -> dict[str, object]:
    return {
        **dataset,
        "jgp_statistics": {
            "release_id": "jgp-statistics-synthetic",
            "dataset": "https://dane.gov.pl/pl/dataset/2581",
            "publisher": "Narodowy Fundusz Zdrowia",
            "license": "CC0 1.0",
            "notices": ["Synthetic reports."],
            "reports": [reviewed(root, report) for report in reports],
        },
    }
