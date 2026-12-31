"""The preflight checks the same parts, sheets and cells as the loader reads (#544)."""

from io import BytesIO
from typing import cast
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook
from openpyxl.chart import BarChart

from minos.domain.reference import SourceError
from minos.ingest.workbook_archive import (
    WorkbookLimits,
    preflight_docx,
    preflight_workbook,
)

LIMITS = WorkbookLimits(max_rows=20, max_columns=28)
SHEET = "xl/worksheets/sheet1.xml"
RELATIONSHIPS = "xl/_rels/workbook.xml.rels"
WORKBOOK = "xl/workbook.xml"
TYPES = "[Content_Types].xml"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
SPREADSHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml."
SHEETS = (
    '<sheets><sheet name="Sheet" sheetId="1" state="visible" r:id="rId1" /></sheets>'
)
WIDE_SHEET = (
    f'<worksheet xmlns="{MAIN}"><sheetData><row r="40">'
    '<c r="AH40"><v>1</v></c></row></sheetData></worksheet>'
)


def _workbook(part: str = "", old: str = "", new: str = "") -> BytesIO:
    """A small workbook with two text cells, one edit, and an unchecked wide sheet."""
    book, plain, output = Workbook(), BytesIO(), BytesIO()
    book.worksheets[0]["A1"] = "x"
    book.worksheets[0]["A2"] = "y"
    book.save(plain)
    with ZipFile(plain) as source, ZipFile(output, "w", ZIP_DEFLATED) as target:
        for name in source.namelist():
            body = source.read(name).decode()
            if name == part:
                assert body.count(old) == 1
                body = body.replace(old, new)
            target.writestr(name, body)
        target.writestr("xl/wide.xml", WIDE_SHEET)
    return output


def _refuse(reason: str, part: str, old: str, new: str) -> None:
    with pytest.raises(SourceError, match=reason):
        _ = preflight_workbook(_workbook(part, old, new), limits=LIMITS)


def test_the_unedited_workbook_is_accepted() -> None:
    [layout] = preflight_workbook(_workbook(), limits=LIMITS).values()
    assert (layout.rows, layout.columns) == (2, 1)


@pytest.mark.parametrize("name", ["Target", "x:Target", "Type"])
def test_a_workbook_relationship_with_a_child_element_is_refused(name: str) -> None:
    _refuse(
        "relationship has a child element",
        RELATIONSHIPS,
        'Target="/xl/worksheets/sheet1.xml" Id="rId1" />',
        'Target="/xl/worksheets/sheet1.xml" Id="rId1">'
        + f'<{name} xmlns:x="urn:x">/xl/wide.xml</{name}></Relationship>',
    )


@pytest.mark.parametrize(
    "child", ['<x r="AH1"/>', '<x:v xmlns:x="urn:x" r="AH1"/>', "<extLst/>"]
)
def test_a_row_child_other_than_a_cell_is_refused(child: str) -> None:
    _refuse(
        "row has a child other than a cell",
        SHEET,
        "</row></sheetData>",
        child + "</row></sheetData>",
    )


@pytest.mark.parametrize("kind", ["sheet", "template"])
def test_a_workbook_part_elsewhere_is_refused(kind: str) -> None:
    override = f'ContentType="{SPREADSHEET}{kind}.main+xml"/>'
    _refuse(
        "main part is not at its standard path",
        TYPES,
        "</Types>",
        f'<Override PartName="/alt/book.xml" {override}</Types>',
    )


def test_a_default_workbook_type_without_a_part_name_is_accepted() -> None:
    default = f'<Default Extension="a" ContentType="{SPREADSHEET}sheet.main+xml"/>'
    _ = preflight_workbook(_workbook(TYPES, "</Types>", default + "</Types>"))


def test_shared_strings_elsewhere_are_refused() -> None:
    _refuse(
        "main part is not at its standard path",
        TYPES,
        "</Types>",
        '<Override PartName="/xl/worksheets/strings.xml" '
        + f'ContentType="{SPREADSHEET}sharedStrings+xml"/></Types>',
    )


@pytest.mark.parametrize(
    "child",
    [
        "<PartName>/alt/book.xml</PartName>",
        f"<ContentType>{SPREADSHEET}sheet.main+xml</ContentType>",
    ],
)
def test_a_content_type_with_a_child_element_is_refused(child: str) -> None:
    _refuse(
        "content type has a child element",
        TYPES,
        "</Types>",
        f'<Override PartName="/xl/a.xml" ContentType="a">{child}</Override></Types>',
    )


@pytest.mark.parametrize(
    "extra",
    [
        '<other name="Wide" sheetId="2" r:id="rId9"/>',
        '<x:sheet xmlns:x="urn:x" name="Wide" sheetId="2" r:id="rId9"/>',
    ],
)
def test_a_sheet_under_another_name_is_refused(extra: str) -> None:
    _refuse(
        "sheet list has an unsupported element",
        WORKBOOK,
        "</sheets>",
        extra.replace("r:id", f'xmlns:r="{OFFICE}" r:id') + "</sheets>",
    )


@pytest.mark.parametrize("lists", ["", SHEETS + '<x:sheets xmlns:x="urn:x"/>'])
def test_a_missing_or_second_sheet_list_is_refused(lists: str) -> None:
    _refuse("must have one sheet list", WORKBOOK, SHEETS, lists)


def test_a_sheet_with_a_child_element_is_refused() -> None:
    _refuse(
        "sheet list has an unsupported element",
        WORKBOOK,
        'r:id="rId1" /></sheets>',
        'r:id="rId1"><id>rId9</id></sheet></sheets>',
    )


def test_a_workbook_relationship_with_a_type_shorthand_is_refused() -> None:
    _refuse(
        "relationship has a type shorthand",
        RELATIONSHIPS,
        'Id="rId1" />',
        'Id="rId1" type="chartsheet" />',
    )


def _formula(attributes: str, characters: int) -> BytesIO:
    """Row 3 holds one formula of so many characters."""
    cell = f'<c r="A3"><f{attributes}>{"1" * characters}</f></c>'
    return _workbook(SHEET, "</sheetData>", f'<row r="3">{cell}</row></sheetData>')


def test_a_shared_formula_past_its_limit_is_refused() -> None:
    shared = ' t="shared" si="0" ref="A3:A20"'
    _ = preflight_workbook(_formula(shared, 256))
    with pytest.raises(SourceError, match="shared formula exceeds limit"):
        _ = preflight_workbook(_formula(shared, 257))


@pytest.mark.parametrize("attributes", ["", ' t="array" ref="A3"'])
def test_a_long_formula_that_is_not_shared_is_accepted(attributes: str) -> None:
    _ = preflight_workbook(_formula(attributes, 257))


def test_a_row_marked_as_shared_is_still_checked_as_a_row() -> None:
    _refuse(
        "row has a child other than a cell",
        SHEET,
        "</row></sheetData>",
        '</row><row r="3" t="shared"><x r="AH3"/></row></sheetData>',
    )


def test_the_shared_formula_limit_must_be_positive() -> None:
    with pytest.raises(ValueError, match="must be positive"):
        _ = WorkbookLimits(max_shared_formula_characters=0)


def _entry(name: str, body: bytes) -> BytesIO:
    """The workbook with one more entry, stored so that no ratio limit is met."""
    output = _workbook()
    with ZipFile(output, "a") as target:
        target.writestr(name, body)
    return output


@pytest.mark.parametrize(
    "name", ["xl/printerSettings/printerSettings1.bin", "docProps/thumbnail.emf"]
)
@pytest.mark.parametrize(
    "body",
    [
        b"<a/>",
        "<a/>".encode("utf-8-sig"),
        "<a/>".encode("utf-16"),
        "\n<a/>".encode("utf-16-be"),
        b" \t\r\n" * 5000 + b"<a/>",
    ],
    ids=["plain", "utf-8-mark", "utf-16-mark", "utf-16-be", "long-blank-start"],
)
def test_xml_under_a_binary_name_is_refused(name: str, body: bytes) -> None:
    with pytest.raises(SourceError, match="binary part holds XML"):
        _ = preflight_workbook(_entry(name, body))


@pytest.mark.parametrize(
    "body",
    [
        "Printer".encode("utf-16-le") + bytes(64),
        b"\x01\x00\x00\x00<a/>",
        b"\x01" * 16 * 1024 + b"<a/>",
        b"",
    ],
    ids=["printer-settings", "metafile", "later-chunk", "empty"],
)
def test_binary_content_under_a_binary_name_is_accepted(body: bytes) -> None:
    _ = preflight_workbook(_entry("xl/printerSettings/printerSettings1.bin", body))


@pytest.mark.parametrize(
    "target",
    [None, "/xl/worksheets/sheet1.xml", "worksheets/sheet1.xml"],
    ids=["same-id", "second-id", "second-id-relative"],
)
def test_two_sheets_on_one_worksheet_part_are_refused(target: str | None) -> None:
    identity = "rId1" if target is None else "rId9"
    entry = f'<sheet xmlns:r="{OFFICE}" name="Again" sheetId="2" r:id="{identity}"/>'
    output = _workbook(WORKBOOK, "</sheets>", entry + "</sheets>")
    if target is not None:
        relation = f'<Relationship Id="rId9" Type="{OFFICE}/worksheet" '
        with ZipFile(output) as source:
            body = source.read(RELATIONSHIPS).decode()
        output = _replaced(
            output,
            RELATIONSHIPS,
            body.replace(
                "</Relationships>", relation + f'Target="{target}"/></Relationships>'
            ),
        )
    with pytest.raises(SourceError, match="worksheet identities or relationships"):
        _ = preflight_workbook(output)


def test_two_sheets_on_their_own_parts_are_accepted() -> None:
    book, output = Workbook(), BytesIO()
    _ = cast("object", book.create_sheet("Second"))
    book.save(output)
    assert len(preflight_workbook(output)) == 2


def _replaced(workbook: BytesIO, part: str, body: str) -> BytesIO:
    output = BytesIO()
    with ZipFile(workbook) as source, ZipFile(output, "w", ZIP_DEFLATED) as target:
        for name in source.namelist():
            target.writestr(name, body if name == part else source.read(name))
    return output


def _relationships(*targets: str, child: str = "") -> bytes:
    rows = "".join(
        f'<Relationship Id="rId{number}" Type="{OFFICE}/drawing" Target="{target}">'
        + f"{child}</Relationship>"
        for number, target in enumerate(targets, 1)
    )
    namespace = "http://schemas.openxmlformats.org/package/2006/relationships"
    return f'<Relationships xmlns="{namespace}">{rows}</Relationships>'.encode()


SHEET_RELATIONSHIPS = "xl/worksheets/_rels/sheet1.xml.rels"
DRAWING = "../drawings/drawing1.xml"


@pytest.mark.parametrize(
    "second",
    [DRAWING, "/xl/drawings/drawing1.xml", "../drawings/./drawing1.xml"],
    ids=["repeated", "absolute", "dotted"],
)
def test_two_relationships_of_one_part_to_one_entry_are_refused(second: str) -> None:
    body = _relationships(DRAWING, second)
    with pytest.raises(SourceError, match="two relationships to one entry"):
        _ = preflight_workbook(_entry(SHEET_RELATIONSHIPS, body))


def test_relationships_to_different_entries_are_accepted() -> None:
    body = _relationships(DRAWING, "../drawings/drawing2.xml")
    _ = preflight_workbook(_entry(SHEET_RELATIONSHIPS, body))


def test_two_parts_may_each_name_the_same_entry() -> None:
    output = _entry(SHEET_RELATIONSHIPS, _relationships(DRAWING))
    with ZipFile(output, "a") as target:
        target.writestr("xl/worksheets/_rels/sheet2.xml.rels", _relationships(DRAWING))
    _ = preflight_workbook(output)


def test_a_target_in_a_child_element_is_the_one_compared() -> None:
    body = _relationships("a.xml", "b.xml", child=f"<Target>{DRAWING}</Target>")
    with pytest.raises(SourceError, match="two relationships to one entry"):
        _ = preflight_workbook(_entry(SHEET_RELATIONSHIPS, body))


def test_relationships_that_the_reader_cannot_parse_are_refused() -> None:
    body = _relationships(DRAWING, child="<to_tree/>")
    with pytest.raises(SourceError, match="relationships cannot be read"):
        _ = preflight_workbook(_entry(SHEET_RELATIONSHIPS, body))


def _drawing(reference: str, parent: str = "a:graphicData") -> bytes:
    return (
        '<wsDr xmlns="http://schemas.openxmlformats.org/drawingml/2006/'
        + 'spreadsheetDrawing" xmlns:a="http://schemas.openxmlformats.org/'
        + 'drawingml/2006/main" xmlns:c="http://schemas.openxmlformats.org/'
        + f'drawingml/2006/chart" xmlns:r="{OFFICE}"><{parent}>{reference}'
        + f"</{parent}></wsDr>"
    ).encode()


@pytest.mark.parametrize("name", ["xl/drawings/drawing1.xml", "xl/other.xml"])
@pytest.mark.parametrize(
    "reference",
    [
        '<c:chart r:id="rId1"/>',
        '<c:chart id="rId1"/>',
        "<chart><id>rId1</id></chart>",
    ],
    ids=["namespaced", "bare", "child"],
)
def test_a_chart_named_in_a_drawing_is_refused(name: str, reference: str) -> None:
    with pytest.raises(SourceError, match="drawing names a chart"):
        _ = preflight_workbook(_entry(name, _drawing(reference)))


@pytest.mark.parametrize(
    "body",
    [
        _drawing('<c:chart r:id="rId1"/>', parent="c:chartSpace"),
        _drawing('<a:tbl r:id="rId1"/>'),
    ],
    ids=["chart-part", "other-graphic"],
)
def test_other_drawing_content_is_accepted(body: bytes) -> None:
    _ = preflight_workbook(_entry("xl/drawings/drawing1.xml", body))


def test_a_workbook_saved_with_a_chart_is_refused() -> None:
    book, output = Workbook(), BytesIO()
    book.worksheets[0].add_chart(BarChart(), "B2")
    book.save(output)
    with pytest.raises(SourceError, match="drawing names a chart"):
        _ = preflight_workbook(output)


def test_a_word_document_is_not_held_to_the_workbook_rules() -> None:
    output = BytesIO()
    with ZipFile(output, "w") as target:
        target.writestr("word/document.xml", _drawing('<c:chart r:id="rId1"/>'))
        target.writestr("[Content_Types].xml", "<Types/>")
        target.writestr(
            "_rels/.rels", _relationships("word/document.xml", "word/document.xml")
        )
    preflight_docx(output)


@pytest.mark.parametrize(
    "caches",
    [
        f'<pivotCaches><pivotCache xmlns:r="{OFFICE}" cacheId="1" r:id="rId9"/>'
        + "</pivotCaches>",
        '<x:pivotCaches xmlns:x="urn:x"/>',
    ],
    ids=["one-cache", "other-namespace"],
)
def test_a_workbook_with_a_pivot_cache_is_refused(caches: str) -> None:
    _refuse("has a pivot cache", WORKBOOK, "</sheets>", "</sheets>" + caches)
