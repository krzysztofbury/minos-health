"""Parse Tables 2 and 4 of one pinned NFZ monthly JGP report (#283).

The report is SpreadsheetML. Only two tables are read: Table 2 (hospitalizations
and settled points per group and hospital level) and Table 4 (count, mean stay
and mean age per JGP section, admission mode and stay character). The others
name providers and stay out of scope. NFZ suppresses counts below five as
``<5``; a suppressed cell is a bound of one to four, and an empty cell means no
figure, so the two are never merged.

The file is read as a stream and only the current row is kept, so what an
unexpected file can take in memory does not grow with its size (#365).
"""

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal, InvalidOperation
from typing import BinaryIO, Literal, final

from defusedxml.ElementTree import XMLParser

from minos.domain.reference import SourceError
from minos.ingest.jgp_statistics_manifest import (
    MAX_GROUP_ROWS,
    MAX_SECTION_ROWS,
    ReportPin,
)

_NS = "{urn:schemas-microsoft-com:office:spreadsheet}"
_WORKSHEET, _TABLE, _ROW, _CELL, _DATA = (
    _NS + name for name in ("Worksheet", "Table", "Row", "Cell", "Data")
)
_MONTHS = (
    "Styczeń",
    "Luty",
    "Marzec",
    "Kwiecień",
    "Maj",
    "Czerwiec",
    "Lipiec",
    "Sierpień",
    "Wrzesień",
    "Październik",
    "Listopad",
    "Grudzień",
)
LEVELS = frozenset(
    {
        "POZA PSZ",
        "SZPITAL I STOPNIA",
        "SZPITAL II STOPNIA",
        "SZPITAL III STOPNIA",
        "SZPITAL OGÓLNOPOLSKI",
        "SZPITAL ONKOLOGICZNY",
        "SZPITAL PEDIATRYCZNY",
        "SZPITAL PULMONOLOGICZNY",
    }
)
_ADMISSIONS = {"Planowy": "planned", "Inny niż planowy": "other"}
_CHARACTERS = {"Zabiegowy": "procedural", "Zachowawczy": "conservative"}
# Ages of the three reported months, in months before the reporting month.
AGES = (0, 1, 12)
_MAX_CELLS = 32
_MAX_TEXT = 512
# Why: the parser keeps every open tag and every distinct name of the whole file.
_MAX_DEPTH = 32
_MAX_NAMES = 256
_CHUNK_BYTES = 16 * 1024
# Why: a tag, attribute or comment is buffered whole until it ends.
_MAX_STALLED_CHUNKS = 4
# Every data row ends at the last column of its table's header, so a missing
# or extra cell cannot shift a value into another month.
_WIDTHS = {"Tabela 2": 14, "Tabela 4": 19}
_TABLE_ROWS = {"Tabela 2": MAX_GROUP_ROWS + 4, "Tabela 4": MAX_SECTION_ROWS + 4}
_ROW_COUNT = re.compile(r"[1-9][0-9]{0,5}")
_INDEX = re.compile(r"[1-9][0-9]?")
_COUNT = re.compile(r"0|[1-9][0-9]{0,8}")
# Report values are binary floats written as text, sometimes in exponent form
# (a mean stay of 9.72E-2 days).
_DECIMAL = re.compile(r"[0-9]{1,13}(?:\.[0-9]{1,20})?(?:E[+-]?[0-9]{1,2})?")
_CONTEXT = Context(prec=50, rounding=ROUND_HALF_EVEN)

type Count = int | Literal["<5"] | None


@dataclass(frozen=True, slots=True)
class GroupFigure:
    section: str
    code: str
    hospital_level: str
    month: str
    age_months: int
    hospitalizations: Count
    # Ten-thousandths of a point, the precision NFZ reports; None when absent.
    points_ten_thousandths: int | None


@dataclass(frozen=True, slots=True)
class SectionFigure:
    section: str
    admission: str
    character: str
    month: str
    age_months: int
    hospitalizations: Count
    mean_stay_hundredths: int | None
    mean_age_tenths: int | None


@dataclass(frozen=True, slots=True)
class ReportFigures:
    groups: tuple[GroupFigure, ...]
    sections: tuple[SectionFigure, ...]


@dataclass(frozen=True, slots=True)
class MeasuredReport:
    """The figures with the data rows they came from; a row may hold no figure."""

    figures: ReportFigures
    group_rows: int
    section_rows: int


def month_before(report: str, age: int) -> str:
    """The month ``age`` months before the reporting month."""
    year, month = (int(part) for part in report.split("-"))
    index = year * 12 + month - 1 - age
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _label(month: str) -> str:
    year, number = month.split("-")
    return f"{_MONTHS[int(number) - 1]} {year}"


@dataclass(slots=True)
class _Cell:
    index: str | None
    merge: str | None
    has_data: bool = False
    text: str = ""


def _cells(row: list[_Cell]) -> tuple[dict[int, str], int]:
    """Column number (1-based, as Excel numbers them) to text, and the last column."""
    cells: dict[int, str] = {}
    column = 0
    for cell in row:
        if cell.index is None:
            column += 1
        elif _INDEX.fullmatch(cell.index) is None or int(cell.index) <= column:
            raise SourceError("monthly report cell index is invalid")
        else:
            column = int(cell.index)
        if column > _MAX_CELLS:
            raise SourceError("monthly report row exceeds its column bound")
        if cell.text:
            cells[column] = cell.text
        if cell.merge is not None:
            if _INDEX.fullmatch(cell.merge) is None:
                raise SourceError("monthly report cell merge is invalid")
            column += int(cell.merge)
    return cells, column


@final
class _RowReader:
    """Parser target that hands over each row of the wanted sheets and forgets it."""

    def __init__(
        self, sheets: frozenset[str], take: Callable[[str, int, list[_Cell]], None]
    ) -> None:
        self._sheets = sheets
        self._take = take
        self._path: list[str] = []
        self._names: set[str] = set()
        self._namespaces: set[tuple[str, str]] = set()
        self._seen_sheets: set[str] = set()
        self._in_sheet = False
        self._in_table = False
        self._sheet: str | None = None
        self._table_rows: int | None = None
        self._number = 0
        self._row: list[_Cell] | None = None
        self._row_depth = 0
        self.events = 0

    def start_ns(self, prefix: str, uri: str) -> None:
        self.events += 1
        self._namespaces.add((prefix, uri))
        if len(self._namespaces) > _MAX_NAMES or len(prefix) + len(uri) > _MAX_TEXT:
            raise SourceError("monthly report declares too many namespaces")

    def start(self, tag: str, attributes: dict[str, str]) -> None:
        self.events += 1
        for name in (tag, *attributes):
            if name not in self._names:
                self._names.add(name)
                if len(self._names) > _MAX_NAMES or len(name) > _MAX_TEXT:
                    raise SourceError("monthly report uses too many names")
        self._path.append(tag)
        if len(self._path) > _MAX_DEPTH:
            raise SourceError("monthly report exceeds its nesting bound")
        if tag in (_WORKSHEET, _ROW) and self._row is not None:
            raise SourceError("monthly report nests a sheet or row in a row")
        if tag == _WORKSHEET:
            if self._in_sheet:
                raise SourceError("monthly report nests a worksheet")
            sheet = attributes.get(_NS + "Name")
            if sheet is not None and sheet in self._sheets:
                if sheet in self._seen_sheets:
                    raise SourceError("monthly report repeats a worksheet")
                self._seen_sheets.add(sheet)
            self._in_sheet, self._in_table = True, False
            self._sheet, self._table_rows, self._number = sheet, None, 0
        elif tag == _TABLE:
            if self._sheet is not None and self._sheet in self._sheets:
                if self._table_rows is not None:
                    raise SourceError("monthly report repeats a table")
                raw = attributes.get(_NS + "ExpandedRowCount")
                if (
                    raw is None
                    or _ROW_COUNT.fullmatch(raw) is None
                    or int(raw) > _TABLE_ROWS[self._sheet]
                ):
                    raise SourceError("monthly report table row count is invalid")
                self._table_rows, self._in_table = int(raw), True
        elif tag == _ROW:
            if not self._in_sheet:
                raise SourceError("monthly report places a row outside a worksheet")
            if self._sheet in self._sheets:
                if not self._in_table:
                    raise SourceError("monthly report places a row outside a table")
                self._row, self._row_depth = [], len(self._path)
        elif self._row is not None:
            self._start_in_row(self._row, tag, attributes)

    def _start_in_row(
        self, row: list[_Cell], tag: str, attributes: dict[str, str]
    ) -> None:
        inside = self._path[self._row_depth :]
        if inside == [_CELL]:
            if len(row) == _MAX_CELLS:
                raise SourceError("monthly report row exceeds its column bound")
            row.append(
                _Cell(
                    attributes.get(_NS + "Index"), attributes.get(_NS + "MergeAcross")
                )
            )
        elif inside[:2] == [_CELL, _DATA]:
            # Why: formatted text keeps its characters in child elements.
            if tag != _DATA or len(inside) > 2 or row[-1].has_data:
                raise SourceError(
                    "monthly report cell holds formatted or repeated data"
                )
            row[-1].has_data = True

    def data(self, text: str) -> None:
        self.events += 1
        if self._row and self._path[self._row_depth :] == [_CELL, _DATA]:
            cell = self._row[-1]
            cell.text += text
            if len(cell.text) > _MAX_TEXT:
                raise SourceError("monthly report cell exceeds its text bound")

    def end(self, tag: str) -> None:
        self.events += 1
        _ = self._path.pop()
        if tag == _WORKSHEET:
            if self._sheet in self._sheets:
                if self._table_rows is None:
                    raise SourceError("monthly report sheet has no table")
                if self._number != self._table_rows:
                    raise SourceError("monthly report row count differs from its table")
            self._in_sheet, self._in_table = False, False
            self._sheet, self._table_rows = None, None
        elif tag == _TABLE:
            if self._sheet in self._sheets:
                self._in_table = False
        elif tag == _ROW:
            self._number += 1
            if self._row is not None and self._sheet is not None:
                row, self._row = self._row, None
                self._take(self._sheet, self._number, row)


def _read_rows(source: BinaryIO, reader: _RowReader) -> None:
    parser = XMLParser(target=reader, forbid_dtd=True)
    seen = stalled = 0
    try:
        while chunk := source.read(_CHUNK_BYTES):
            parser.feed(chunk)
            stalled = stalled + 1 if reader.events == seen else 0
            seen = reader.events
            if stalled >= _MAX_STALLED_CHUNKS:
                raise SourceError("monthly report holds an oversized tag or comment")
        _ = parser.close()
    except ValueError, LookupError, SyntaxError:
        raise SourceError("monthly report is not readable SpreadsheetML") from None


def _count(text: str | None) -> Count:
    if text is None:
        return None
    if text == "<5":
        return "<5"
    if _COUNT.fullmatch(text) is None:
        raise SourceError("monthly report count is not a whole number")
    return int(text)


def _scaled(text: str | None, places: int) -> int | None:
    if text is None:
        return None
    if _DECIMAL.fullmatch(text) is None:
        raise SourceError("monthly report value is not a plain number")
    try:
        value = Decimal(text, context=_CONTEXT)
    except InvalidOperation:
        raise SourceError("monthly report value is not a number") from None
    if value > Decimal(10) ** 12:
        raise SourceError("monthly report value is outside its bound")
    # Fixed places in a local context keep the stored integers, and the bundle
    # bytes, deterministic whatever the global decimal context is.
    return int(
        value.scaleb(places, context=_CONTEXT).quantize(Decimal(1), context=_CONTEXT)
    )


def _require_header(
    rows: dict[int, dict[int, str]], expected: dict[tuple[int, int], str]
) -> None:
    for (row, column), text in expected.items():
        if rows.get(row, {}).get(column) != text:
            raise SourceError("monthly report header differs from the reviewed layout")


def parse_report(source: BinaryIO, pin: ReportPin) -> ReportFigures:
    """Every Table 2 and Table 4 figure of the report, in source order."""
    measured = measure_report(source, pin)
    if (measured.group_rows, measured.section_rows) != (
        pin.group_rows,
        pin.section_rows,
    ):
        raise SourceError("monthly report does not match the reviewed row counts")
    return measured.figures


def measure_report(source: BinaryIO, pin: ReportPin) -> MeasuredReport:
    """Parse a report whose rows are not reviewed yet; the pin's counts only bound them."""
    digest, size = hashlib.sha256(), 0
    while size <= pin.size_bytes and (chunk := source.read(_CHUNK_BYTES)):
        digest.update(chunk)
        size += len(chunk)
    if size != pin.size_bytes or digest.hexdigest() != pin.sha256:
        raise SourceError("monthly report bytes differ from the pin")
    _ = source.seek(0)
    months = [_label(month_before(pin.month, age)) for age in AGES]
    headers: dict[str, dict[int, dict[int, str]]] = {"Tabela 2": {}, "Tabela 4": {}}
    groups: list[GroupFigure] = []
    sections: list[SectionFigure] = []
    seen_groups: set[tuple[str, str]] = set()
    seen_sections: set[tuple[str, str, str]] = set()

    def take(sheet: str, number: int, row: list[_Cell]) -> None:
        cells, width = _cells(row)
        if number <= 4:
            headers[sheet][number] = cells
        elif width != _WIDTHS[sheet]:
            raise SourceError("monthly report row width differs")
        elif sheet == "Tabela 2":
            _group_row(cells, pin, groups, seen_groups)
        else:
            _section_row(cells, pin, sections, seen_sections)

    _read_rows(source, _RowReader(frozenset(headers), take))
    group_header = {(3, 2): "Sekcja", (3, 3): "Kod produktu"}
    group_header |= {(3, 4): "Poziom szpitala w ramach ryczałtu PSZ"}
    section_header = {(3, 2): "Tryb przyjęcia", (3, 3): "Charakter hospitalizacji"}
    section_header |= {(3, 4): "Sekcja JGP"}
    changes = (f"{months[0]} / {months[1]}", f"{months[0]} / {months[2]}")
    group_header |= {(3, 11): changes[0], (3, 13): changes[1]}
    section_header |= {(3, 14): changes[0], (3, 17): changes[1]}
    for offset, label in enumerate(months):
        group_header |= {
            (3, 5 + 2 * offset): label,
            (4, 5 + 2 * offset): "Hospitalizacje",
            (4, 6 + 2 * offset): "Wartość",
        }
        section_header |= {
            (3, 5 + 3 * offset): label,
            (4, 5 + 3 * offset): "Średnia długość hospitalizacji",
            (4, 6 + 3 * offset): "Liczba hospitalizacji",
            (4, 7 + 3 * offset): "Średni wiek hospitalizowanego pacjenta",
        }
    _require_header(headers["Tabela 2"], group_header)
    _require_header(headers["Tabela 4"], section_header)
    # Table 2's title names the values: points settled for the hospitalizations.
    if (
        not headers["Tabela 2"]
        .get(2, {})
        .get(2, "")
        .startswith("Tabela 2: Liczba hospitalizacji i liczba punktów")
    ):
        raise SourceError("monthly report Table 2 no longer reports points")
    return MeasuredReport(
        ReportFigures(tuple(groups), tuple(sections)),
        group_rows=len(seen_groups),
        section_rows=len(seen_sections),
    )


def _group_row(
    cells: dict[int, str],
    pin: ReportPin,
    groups: list[GroupFigure],
    seen: set[tuple[str, str]],
) -> None:
    section, code, level = cells.get(2), cells.get(3), cells.get(4)
    if section is None or code is None or level not in LEVELS:
        raise SourceError("monthly report group row is incomplete")
    if not code.isascii() or not code.isalnum() or not 2 <= len(code) <= 8:
        raise SourceError("monthly report group code is invalid")
    key = (code, level)
    if key in seen:
        raise SourceError("monthly report repeats a group and hospital level")
    seen.add(key)
    if len(seen) > pin.group_rows:
        raise SourceError("monthly report exceeds its reviewed group rows")
    for offset, age in enumerate(AGES):
        count = _count(cells.get(5 + 2 * offset))
        points = _scaled(cells.get(6 + 2 * offset), 4)
        if count is None and points is None:
            continue
        groups.append(
            GroupFigure(
                section, code, level, month_before(pin.month, age), age, count, points
            )
        )


def _section_row(
    cells: dict[int, str],
    pin: ReportPin,
    sections: list[SectionFigure],
    seen: set[tuple[str, str, str]],
) -> None:
    admission = _ADMISSIONS.get(cells.get(2, ""))
    character = _CHARACTERS.get(cells.get(3, ""))
    section = cells.get(4)
    if admission is None or character is None or section is None:
        raise SourceError("monthly report section row is incomplete")
    key = (admission, character, section)
    if key in seen:
        raise SourceError("monthly report repeats a section row")
    seen.add(key)
    if len(seen) > pin.section_rows:
        raise SourceError("monthly report exceeds its reviewed section rows")
    for offset, age in enumerate(AGES):
        count = _count(cells.get(6 + 3 * offset))
        stay = _scaled(cells.get(5 + 3 * offset), 2)
        mean_age = _scaled(cells.get(7 + 3 * offset), 1)
        if count is None and stay is None and mean_age is None:
            continue
        sections.append(
            SectionFigure(
                section,
                admission,
                character,
                month_before(pin.month, age),
                age,
                count,
                stay,
                mean_age,
            )
        )
