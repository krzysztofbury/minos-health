"""The preflight checks the same parts, sheets and cells as the loader reads (#544)."""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook

from minos.domain.reference import SourceError
from minos.ingest.workbook_archive import WorkbookLimits, preflight_workbook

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
