import hashlib
import io
import json
import tracemalloc
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from minos.domain.reference import SourceError
from minos.ingest.jgp_statistics import (
    GroupFigure,
    MeasuredReport,
    ReportFigures,
    SectionFigure,
    measure_report,
    parse_report,
)
from minos.ingest.jgp_statistics_manifest import JgpStatistics, MonthlyReport, ReportPin

# Tables 2 and 4 of the August 2026 report (dane.gov.pl resource 2834329),
# trimmed to six groups and four section rows; cell text is unchanged.
EXCERPT = (
    Path(__file__).parents[1] / "fixtures/jgp_statistics/raport-2026-08-excerpt.xml"
)
URL = "https://api.dane.gov.pl/media/resources/20261020/raport_SZP_i_kardiologia_2026_8.xml"


def _pin(content: bytes, **changes: object) -> ReportPin:
    return ReportPin.model_validate(
        {
            "month": "2026-08",
            "resource_id": 2834329,
            "source_url": URL,
            "published_on": date(2026, 10, 20),
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
            "fetched_at": datetime(2026, 10, 28, tzinfo=UTC),
            "group_rows": 36,
            "section_rows": 4,
            **changes,
        }
    )


def _parse(content: bytes, **changes: object) -> ReportFigures:
    return parse_report(io.BytesIO(content), _pin(content, **changes))


def _measure(content: bytes, **changes: object) -> MeasuredReport:
    return measure_report(
        io.BytesIO(content),
        _pin(content, group_rows=100, section_rows=20, **changes),
    )


def test_excerpt_keeps_suppressed_absent_and_exact_figures_apart() -> None:
    figures = _parse(EXCERPT.read_bytes())
    groups = {
        (item.code, item.hospital_level, item.month): item for item in figures.groups
    }
    section = "A Choroby układu nerwowego"
    # A13 outside PSZ has only a suppressed July 2026 figure: the empty August
    # cells are no figure, not a zero.
    assert [key for key in groups if key[:2] == ("A13", "POZA PSZ")] == [
        ("A13", "POZA PSZ", "2026-07")
    ]
    assert groups["A13", "POZA PSZ", "2026-07"] == GroupFigure(
        section, "A13", "POZA PSZ", "2026-07", 1, "<5", 46883200
    )
    assert groups["A14", "POZA PSZ", "2026-08"] == GroupFigure(
        section, "A14", "POZA PSZ", "2026-08", 0, "<5", 82419000
    )
    assert groups["A22", "POZA PSZ", "2025-08"].hospitalizations == 27
    # Points keep the four decimals NFZ reports (411923.06).
    assert groups["A22", "POZA PSZ", "2025-08"].points_ten_thousandths == 4119230600
    planned = [
        item
        for item in figures.sections
        if (item.admission, item.character) == ("planned", "procedural")
    ]
    # Source text: 7.8972/759/56.8248, 7.3456/900/57.45, 4.2974/3712/56.8928.
    assert planned == [
        SectionFigure(section, "planned", "procedural", "2026-08", 0, 759, 790, 568),
        SectionFigure(section, "planned", "procedural", "2026-07", 1, 900, 735, 574),
        SectionFigure(section, "planned", "procedural", "2025-08", 12, 3712, 430, 569),
    ]


def _edited(old: bytes, new: bytes, *, within: bytes | None = None) -> bytes:
    """Replace the first ``old``, inside the row holding ``within`` if given."""
    content = EXCERPT.read_bytes()
    start, end = 0, len(content)
    if within is not None:
        at = content.index(within)
        start = content.rindex(b"<ss:Row>", 0, at)
        end = content.index(b"</ss:Row>", at)
    position = content.index(old, start, end)
    return content[:position] + new + content[position + len(old) :]


_A22 = b">A22<"


def _case_id(value: object) -> str | None:
    # Name each case by its expected message, not by its edited bytes.
    return value if isinstance(value, str) else None


_EMPTY = b"<ss:Cell />"


@pytest.mark.parametrize(
    ("content", "changes", "message"),
    [
        (None, {"month": "2026-09", "source_url": URL.replace("_8.xml", "_9.xml")},
         "header differs"),
        (None, {"group_rows": 35}, "exceeds its reviewed group rows"),
        (None, {"group_rows": 37}, "reviewed row counts"),
        (None, {"sha256": "0" * 64}, "differ from the pin"),
        (None, {"size_bytes": len(EXCERPT.read_bytes()) + 1}, "differ from the pin"),
        (_edited(b">8241.9<", b">-8241.9<"), {}, "not a plain number"),
        (_edited(b">8241.9<", b">8.2419e3<"), {}, "not a plain number"),
        (_edited(b">8241.9<", b">8_241.9<"), {}, "not a plain number"),
        (_edited(b">8241.9<", ">٨٢٤١<".encode()), {}, "not a plain number"),
        (_edited(b">759<", b">759.5<"), {}, "not a whole number"),
        (_edited(b">759<", b">0759<"), {}, "not a whole number"),
        # A missing empty cell or a backward index would move a value into
        # another month; both are refused.
        (_edited(_EMPTY + _EMPTY, b"", within=_A22), {}, "row width differs"),
        (_edited(b"<ss:Cell><ss:Data ss:Type=\"String\">27<",
                 b"<ss:Cell ss:Index=\"5\"><ss:Data ss:Type=\"String\">27<", within=_A22),
         {}, "cell index is invalid"),
        (_edited(b">A14<", b"><ss:B>A14</ss:B><"), {}, "formatted or repeated"),
        (_edited(b">A14</ss:Data>", b">A14</ss:Data><ss:Data>x</ss:Data>"), {},
         "formatted or repeated"),
        (_edited(b">Sekcja JGP<", b">Sekcja<"), {}, "header differs"),
        (_edited(b">Kod produktu<", b">Kod grupy<"), {}, "header differs"),
        (_edited(b"liczba punkt", b"liczba z\xc5\x82ot"), {}, "no longer reports points"),
        (_edited(b">POZA PSZ<", b">SZPITAL IV STOPNIA<"), {}, "row is incomplete"),
        (_edited(b"?>", b"?><!DOCTYPE x>"), {}, "not readable"),
    ],
    ids=_case_id,
)  # fmt: skip
def test_drifted_or_unpinned_reports_fail_closed(
    content: bytes | None, changes: dict[str, object], message: str
) -> None:
    source = content if content is not None else EXCERPT.read_bytes()
    with pytest.raises(SourceError, match=message):
        _ = _parse(source, **changes)


@pytest.mark.parametrize(
    "encoding", ["minos-unknown", "hex", "utf-7", "utf-16", "undefined", ""]
)
def test_a_report_in_an_unreadable_encoding_fails_closed(encoding: str) -> None:
    content = EXCERPT.read_bytes()
    body = content[content.index(b"?>") + 2 :]
    declared = f'<?xml version="1.0" encoding="{encoding}"?>'.encode() + body
    with pytest.raises(SourceError, match="not readable SpreadsheetML"):
        _ = _parse(declared)


def _row(content: bytes, within: bytes) -> bytes:
    at = content.index(within)
    start = content.rindex(b"<ss:Row>", 0, at)
    return content[start : content.index(b"</ss:Row>", at) + len(b"</ss:Row>")]


@pytest.mark.parametrize(
    ("within", "changes", "message"),
    [
        (b">A14<", {"group_rows": 37}, "repeats a group"),
        (b">Zabiegowy<", {"section_rows": 5}, "repeats a section row"),
    ],
)
def test_a_repeated_row_fails_closed(
    within: bytes, changes: dict[str, object], message: str
) -> None:
    content = EXCERPT.read_bytes()
    row = _row(content, within)
    with pytest.raises(SourceError, match=message):
        _ = _parse(content.replace(row, row + row, 1), **changes)


def test_one_sided_and_exponent_values_parse() -> None:
    content = _edited(b">411923.06<", b"><", within=_A22)
    content = content.replace(b">7.8971999999999998<", b">9.7199999999999995E-2<", 1)
    figures = _parse(content)
    a22 = next(item for item in figures.groups if item.code == "A22")
    assert (a22.month, a22.hospitalizations, a22.points_ten_thousandths) == (
        "2025-08",
        27,
        None,
    )
    assert figures.sections[0].mean_stay_hundredths == 10


def test_a_january_report_spans_the_year_boundary() -> None:
    content = EXCERPT.read_bytes()
    for old, new in (
        ("Sierpień 2026", "Styczeń 2027"),
        ("Sierpień 2025", "Styczeń 2026"),
        ("Lipiec 2026", "Grudzień 2026"),
    ):
        content = content.replace(old.encode(), new.encode())
    figures = _parse(
        content,
        month="2027-01",
        source_url=URL.replace("2026_8.xml", "2027_1.xml"),
        published_on=date(2027, 3, 1),
        fetched_at=datetime(2027, 3, 2, tzinfo=UTC),
    )
    assert sorted({(item.month, item.age_months) for item in figures.groups}) == [
        ("2026-01", 12),
        ("2026-12", 1),
        ("2027-01", 0),
    ]


def test_manifest_binds_url_month_and_order() -> None:
    content = EXCERPT.read_bytes()
    with pytest.raises(ValidationError, match="another month"):
        _ = _pin(content, month="2026-07")
    with pytest.raises(ValidationError, match="must be published after its month"):
        _ = _pin(content, published_on=date(2026, 8, 31))
    # Why: 22:00 UTC on 19 October is already 20 October in Poland, 21:59 is not.
    assert _pin(content, fetched_at=datetime(2026, 10, 19, 22, 0, tzinfo=UTC))
    with pytest.raises(ValidationError, match="must be published before its capture"):
        _ = _pin(content, fetched_at=datetime(2026, 10, 19, 21, 59, tzinfo=UTC))
    extract = {
        "sha256": "e" * 64,
        "size_bytes": 1,
        "group_figures": 1,
        "section_figures": 1,
    }

    def monthly(**changes: object) -> MonthlyReport:
        pin = _pin(content, **changes).model_dump(mode="json")
        return MonthlyReport.model_validate_json(
            json.dumps({**pin, "extract": extract})
        )

    report = monthly()
    july = monthly(
        month="2026-07",
        source_url=URL.replace("_8.xml", "_7.xml"),
        published_on=date(2026, 10, 1),
    )
    base: dict[str, object] = {
        "release_id": "jgp-statistics-test",
        "dataset": "https://dane.gov.pl/pl/dataset/2581",
        "publisher": "Narodowy Fundusz Zdrowia",
        "license": "CC0 1.0",
        "notices": ["Synthetic."],
    }

    def manifest(reports: list[MonthlyReport]) -> str:
        items = ",".join(item.model_dump_json() for item in reports)
        return json.dumps(base)[:-1] + ', "reports": [' + items + "]}"

    assert JgpStatistics.model_validate_json(manifest([july, report]))
    with pytest.raises(ValidationError, match="unique and in month order"):
        _ = JgpStatistics.model_validate_json(manifest([report, july]))
    late_july = july.model_copy(update={"published_on": date(2026, 10, 25)})
    with pytest.raises(ValidationError, match="published in month order"):
        _ = JgpStatistics.model_validate_json(manifest([late_july, report]))


_ROOT_TAG = b'<ss:Workbook xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">'
_IN_ROW = b'<ss:Worksheet ss:Name="Tabela 2"><ss:Table ss:ExpandedRowCount="1"><ss:Row>'


def _hostile(body: bytes) -> bytes:
    return _ROOT_TAG + body


def _numbered(pattern: bytes, count: int) -> bytes:
    return b"".join(pattern % number for number in range(count))


# Why: a refused file ends as a header error only when no bound stopped it first.
@pytest.mark.parametrize(
    ("within", "beyond", "message"),
    [
        # Why: the workbook itself is the first of 32 levels, 256 names, 256 namespaces.
        (b"<a>" * 31 + b"</a>" * 31, b"<a>" * 32, "nesting bound"),
        (_numbered(b"<a%d/>", 255), _numbered(b"<a%d/>", 256), "too many names"),
        (_numbered(b'<a b%d=""/>', 254), _numbered(b'<a b%d=""/>', 255), "too many names"),
        (_numbered(b'<a xmlns:p%d="u"/>', 255), _numbered(b'<a xmlns:p%d="u"/>', 256),
         "too many namespaces"),
        (_numbered(b'<a xmlns:p="u%d"/>', 255), _numbered(b'<a xmlns:p="u%d"/>', 256),
         "too many namespaces"),
        (b"<" + b"a" * 512 + b"/>", b"<" + b"a" * 513 + b"/>", "too many names"),
        (b'<a xmlns:p="' + b"u" * 511 + b'"/>', b'<a xmlns:p="' + b"u" * 512 + b'"/>',
         "too many namespaces"),
        (b"<!--" + b"x" * 40_000 + b"-->", b"<!--" + b"x" * 100_000 + b"-->", "oversized tag"),
        (_IN_ROW + b"<ss:Cell/>" * 32 + b"</ss:Row></ss:Table></ss:Worksheet>",
         _IN_ROW + b"<ss:Cell/>" * 33, "column bound"),
        (_IN_ROW + b"<ss:Cell><ss:Data>" + b"x" * 512
         + b"</ss:Data></ss:Cell></ss:Row></ss:Table></ss:Worksheet>",
         _IN_ROW + b"<ss:Cell><ss:Data>" + b"x" * 513, "text bound"),
        (b"", _IN_ROW + b"<ss:Row>", "nests a sheet or row"),
        (b"", _IN_ROW + b'<ss:Worksheet ss:Name="Tabela 4">', "nests a sheet or row"),
    ],
    ids=_case_id,
)  # fmt: skip
def test_each_parser_bound_admits_its_edge_and_refuses_the_next_value(
    within: bytes, beyond: bytes, message: str
) -> None:
    with pytest.raises(SourceError, match="header differs"):
        _ = _parse(_hostile(within) + b"</ss:Workbook>")
    with pytest.raises(SourceError, match=message):
        _ = _parse(_hostile(beyond))


@pytest.mark.parametrize("place", [b"", _IN_ROW], ids=["outside", "in a row"])
def test_unexpected_elements_take_no_memory(place: bytes) -> None:
    content = _hostile(place + b"<a/>" * 200_000)
    tracemalloc.start()
    try:
        with pytest.raises(SourceError):
            _ = _parse(content)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 2 * 1024 * 1024


def test_a_file_past_its_pinned_size_is_not_read_to_the_end() -> None:
    content = b"x" * 1_000_000
    source = io.BytesIO(content)
    with pytest.raises(SourceError, match="differ from the pin"):
        _ = parse_report(source, _pin(content, size_bytes=1000))
    assert source.tell() < 100_000


def test_a_sheet_that_is_not_read_may_have_any_row() -> None:
    content = EXCERPT.read_bytes()
    at = content.index(b"<ss:Worksheet")
    other = b'<ss:Worksheet ss:Name="Tabela 1"><ss:Table><ss:Row>'
    other += b"<ss:Cell/>" * 40 + b"</ss:Row></ss:Table><ss:Table/></ss:Worksheet>"
    unnamed = (
        b"<ss:Worksheet><ss:Table><ss:Row><ss:Cell/></ss:Row></ss:Table></ss:Worksheet>"
    )
    tableless = b'<ss:Worksheet ss:Name="Spis"/>'
    wrapped = content[:at] + other + other + unnamed + tableless + content[at:]
    assert _parse(wrapped) == _parse(content)
    assert _measure(wrapped).figures == _measure(content).figures


@pytest.mark.parametrize("sheet", ["Tabela 2", "Tabela 4"])
def test_a_repeated_wanted_sheet_fails_closed(sheet: str) -> None:
    content = EXCERPT.read_bytes()
    extra = f'<ss:Worksheet ss:Name="{sheet}"/>'.encode()
    duplicated = content.replace(b"</ss:Workbook>", extra + b"</ss:Workbook>", 1)
    with pytest.raises(SourceError, match="repeats a worksheet"):
        _ = _measure(duplicated)


@pytest.mark.parametrize(
    "kind",
    ["wanted-named", "wanted-unnamed", "unnamed-open", "unwanted-open"],
)
def test_a_nested_worksheet_fails_closed_under_measure_report(kind: str) -> None:
    content = EXCERPT.read_bytes()
    if kind == "wanted-named":
        marker = b'</ss:Table></ss:Worksheet><ss:Worksheet ss:Name="Tabela 4">'
        end = content.index(marker)
        start = content.rindex(b"<ss:Row>", 0, end)
        nested = content[:start] + b'<ss:Worksheet ss:Name="X"/>' + content[start:]
    elif kind == "wanted-unnamed":
        end = content.index(b"</ss:Table></ss:Worksheet></ss:Workbook>")
        start = content.rindex(b"<ss:Row>", 0, end)
        nested = content[:start] + b"<ss:Worksheet/>" + content[start:]
    elif kind == "unnamed-open":
        at = content.index(b"<ss:Worksheet")
        extra = b'<ss:Worksheet><ss:Worksheet ss:Name="Tabela 1"/></ss:Worksheet>'
        nested = content[:at] + extra + content[at:]
    else:
        at = content.index(b"<ss:Worksheet")
        extra = (
            b'<ss:Worksheet ss:Name="Tabela 1">'
            b'<ss:Worksheet ss:Name="Other"/></ss:Worksheet>'
        )
        nested = content[:at] + extra + content[at:]
    with pytest.raises(SourceError, match="nests a worksheet"):
        _ = _measure(nested)


@pytest.mark.parametrize(
    "placement",
    ["before-first-sheet", "after-tabela-2", "after-tabela-4"],
)
def test_a_row_outside_a_worksheet_fails_closed_under_measure_report(
    placement: str,
) -> None:
    content = EXCERPT.read_bytes()
    if placement == "before-first-sheet":
        at = content.index(b"<ss:Worksheet")
        moved = content[:at] + b"<ss:Row><ss:Cell/></ss:Row>" + content[at:]
    elif placement == "after-tabela-2":
        tail = b'<ss:Worksheet ss:Name="Tabela 4">'
        closing = b"</ss:Table></ss:Worksheet>"
        end = content.index(closing + tail)
        start = content.rindex(b"<ss:Row>", 0, end)
        moved = (
            content[:start]
            + closing
            + content[start:end]
            + tail
            + content[end + len(closing + tail) :]
        ).replace(b'ss:ExpandedRowCount="40"', b'ss:ExpandedRowCount="39"', 1)
    else:
        closing = b"</ss:Table></ss:Worksheet>"
        end = content.index(closing + b"</ss:Workbook>")
        start = content.rindex(b"<ss:Row>", 0, end)
        moved = (
            content[:start] + closing + content[start:end] + b"</ss:Workbook>"
        ).replace(b'ss:ExpandedRowCount="8"', b'ss:ExpandedRowCount="7"', 1)
    with pytest.raises(SourceError, match="row outside a worksheet"):
        _ = _measure(moved)


@pytest.mark.parametrize(
    ("target", "replacement", "message"),
    [
        (
            b'ss:Name="Tabela 2"><ss:Table ss:ExpandedRowCount="40">',
            b'ss:Name="Tabela 2"><ss:Table>',
            "table row count is invalid",
        ),
        (
            b'ss:Name="Tabela 4"><ss:Table ss:ExpandedRowCount="8">',
            b'ss:Name="Tabela 4"><ss:Table>',
            "table row count is invalid",
        ),
        (
            b'ss:ExpandedRowCount="40"',
            b'ss:ExpandedRowCount="0"',
            "table row count is invalid",
        ),
        (
            b'ss:ExpandedRowCount="40"',
            b'ss:ExpandedRowCount="040"',
            "table row count is invalid",
        ),
        (
            b'ss:ExpandedRowCount="40"',
            b'ss:ExpandedRowCount="-40"',
            "table row count is invalid",
        ),
        (
            b'ss:ExpandedRowCount="40"',
            b'ss:ExpandedRowCount="40 "',
            "table row count is invalid",
        ),
        (
            b'ss:ExpandedRowCount="40"',
            b'ss:ExpandedRowCount="4_0"',
            "table row count is invalid",
        ),
        (
            b'ss:ExpandedRowCount="40"',
            'ss:ExpandedRowCount="٤٠"'.encode(),
            "table row count is invalid",
        ),
        (
            b'ss:ExpandedRowCount="40"',
            b'ss:ExpandedRowCount="20005"',
            "table row count is invalid",
        ),
        (
            b'ss:ExpandedRowCount="8"',
            b'ss:ExpandedRowCount="1005"',
            "table row count is invalid",
        ),
        (
            b'ss:ExpandedRowCount="40"',
            b'ss:ExpandedRowCount="41"',
            "row count differs from its table",
        ),
        (
            b'ss:ExpandedRowCount="40"',
            b'ss:ExpandedRowCount="39"',
            "row count differs from its table",
        ),
        (
            b'ss:ExpandedRowCount="8"',
            b'ss:ExpandedRowCount="9"',
            "row count differs from its table",
        ),
        (
            b'ss:ExpandedRowCount="8"',
            b'ss:ExpandedRowCount="7"',
            "row count differs from its table",
        ),
        (
            b'<ss:Table ss:ExpandedRowCount="40">',
            b'<ss:Table ss:ExpandedRowCount="1"/><ss:Table ss:ExpandedRowCount="40">',
            "repeats a table",
        ),
        (
            b'<ss:Table ss:ExpandedRowCount="8">',
            b'<ss:Table ss:ExpandedRowCount="1"/><ss:Table ss:ExpandedRowCount="8">',
            "repeats a table",
        ),
        (
            b'<ss:Table ss:ExpandedRowCount="40">',
            b"",
            "row outside a table",
        ),
        (
            b'</ss:Table></ss:Worksheet><ss:Worksheet ss:Name="Tabela 4">',
            b'</ss:Table><ss:Row><ss:Cell/></ss:Row></ss:Worksheet><ss:Worksheet ss:Name="Tabela 4">',
            "row outside a table",
        ),
    ],
)
def test_stated_table_row_count_and_single_table_are_enforced(
    target: bytes, replacement: bytes, message: str
) -> None:
    content = EXCERPT.read_bytes().replace(target, replacement, 1)
    if target == b'<ss:Table ss:ExpandedRowCount="40">' and replacement == b"":
        content = content.replace(b"</ss:Table>", b"", 1)
    with pytest.raises(SourceError, match=message):
        _ = _measure(content)
    with pytest.raises(SourceError, match=message):
        _ = _parse(content)


@pytest.mark.parametrize("sheet", ["Tabela 2", "Tabela 4"])
def test_a_wanted_sheet_without_a_table_fails_closed(sheet: str) -> None:
    content = EXCERPT.read_bytes()
    marker = f'<ss:Worksheet ss:Name="{sheet}">'.encode()
    start = content.index(marker)
    end = content.index(b"</ss:Worksheet>", start) + len(b"</ss:Worksheet>")
    empty_sheet = content[:start] + marker + b"</ss:Worksheet>" + content[end:]
    with pytest.raises(SourceError, match="has no table"):
        _ = _measure(empty_sheet)
    with pytest.raises(SourceError, match="has no table"):
        _ = _parse(empty_sheet)


@pytest.mark.parametrize(
    "shape",
    [
        "unnamed-sheet",
        "unprefixed-name-sheet",
        "trailing-space-sheet",
        "non-ss-row",
        "tabela-2-header-row-1",
        "tabela-4-header-row-1",
    ],
)
def test_lost_row_shapes_fail_closed_under_measure_report(shape: str) -> None:
    content = EXCERPT.read_bytes()
    t4_marker = b'</ss:Table></ss:Worksheet><ss:Worksheet ss:Name="Tabela 4">'
    end2 = content.index(t4_marker)
    start2 = content.rindex(b"<ss:Row>", 0, end2)
    row2 = content[start2:end2]
    without_last2 = content[:start2] + content[end2:]
    if shape == "unnamed-sheet":
        extra = b"<ss:Worksheet><ss:Table>" + row2 + b"</ss:Table></ss:Worksheet>"
        damaged = without_last2.replace(b"</ss:Workbook>", extra + b"</ss:Workbook>", 1)
    elif shape == "unprefixed-name-sheet":
        extra = (
            b'<ss:Worksheet Name="Tabela 2"><ss:Table>'
            + row2
            + b"</ss:Table></ss:Worksheet>"
        )
        damaged = without_last2.replace(b"</ss:Workbook>", extra + b"</ss:Workbook>", 1)
    elif shape == "trailing-space-sheet":
        extra = (
            b'<ss:Worksheet ss:Name="Tabela 2 "><ss:Table>'
            + row2
            + b"</ss:Table></ss:Worksheet>"
        )
        damaged = without_last2.replace(b"</ss:Workbook>", extra + b"</ss:Workbook>", 1)
    elif shape == "non-ss-row":
        unns = row2.replace(b"<ss:Row>", b'<Row xmlns="">', 1).replace(
            b"</ss:Row>", b"</Row>", 1
        )
        damaged = content[:start2] + unns + content[end2:]
    elif shape == "tabela-2-header-row-1":
        t2_start = without_last2.index(b'<ss:Worksheet ss:Name="Tabela 2">')
        r1_start = without_last2.index(b"<ss:Row>", t2_start)
        r1_end = without_last2.index(b"</ss:Row>", r1_start) + len(b"</ss:Row>")
        damaged = without_last2[:r1_start] + row2 + without_last2[r1_end:]
    else:
        end4 = content.index(b"</ss:Table></ss:Worksheet></ss:Workbook>")
        start4 = content.rindex(b"<ss:Row>", 0, end4)
        row4 = content[start4:end4]
        without_last4 = content[:start4] + content[end4:]
        t4_start = without_last4.index(b'<ss:Worksheet ss:Name="Tabela 4">')
        r1_start = without_last4.index(b"<ss:Row>", t4_start)
        r1_end = without_last4.index(b"</ss:Row>", r1_start) + len(b"</ss:Row>")
        damaged = without_last4[:r1_start] + row4 + without_last4[r1_end:]
    with pytest.raises(SourceError, match="row count differs from its table"):
        _ = _measure(damaged)
    with pytest.raises(SourceError, match="row count differs from its table"):
        _ = _parse(damaged)
