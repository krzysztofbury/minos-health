"""Ranges the full loader would fill are bounded before any reader opens them (#536)."""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook

from minos.domain.reference import SourceError
from minos.ingest.workbook_archive import WorkbookLimits, preflight_workbook

LIMITS = WorkbookLimits(max_rows=20, max_columns=28)
SHEET = "xl/worksheets/sheet1.xml"
ELEMENTS = {
    "merge": '<mergeCells count="1"><mergeCell ref="{}"/></mergeCells>',
    "link": '<hyperlinks><hyperlink ref="{}" location="A1"/></hyperlinks>',
}


def _with_cell(coordinate: str) -> BytesIO:
    book, output = Workbook(), BytesIO()
    book.worksheets[0][coordinate] = "x"
    book.save(output)
    return output


def _with_range(kind: str, reference: str) -> BytesIO:
    return _with_element(ELEMENTS[kind].format(reference))


def _with_element(element: str) -> BytesIO:
    plain, output = BytesIO(), BytesIO()
    Workbook().save(plain)
    with ZipFile(plain) as source, ZipFile(output, "w", ZIP_DEFLATED) as target:
        for name in source.namelist():
            body = source.read(name)
            if name == SHEET:
                assert body.count(b"</sheetData>") == 1
                body = body.replace(b"</sheetData>", b"</sheetData>" + element.encode())
            target.writestr(name, body)
    return output


@pytest.mark.parametrize("kind", ELEMENTS)
@pytest.mark.parametrize("reference", ["A1:AB20", "AB20", "AB20:AB20"])
def test_a_range_up_to_the_limits_is_accepted(kind: str, reference: str) -> None:
    [layout] = preflight_workbook(_with_range(kind, reference), limits=LIMITS).values()
    assert layout.merges == ((reference,) if kind == "merge" else ())


@pytest.mark.parametrize("kind", ELEMENTS)
@pytest.mark.parametrize(
    "reference",
    ["A1:A21", "A1:AC1", "A21", "AC1", "AC1:A2", "A1:XFD1048576", "A:A", "1:1", ""],
)
def test_a_range_past_the_limits_is_refused(kind: str, reference: str) -> None:
    with pytest.raises(SourceError, match="merge or link range"):
        _ = preflight_workbook(_with_range(kind, reference), limits=LIMITS)


@pytest.mark.parametrize(
    "child",
    [
        "<ref>A1:XFD1048576</ref>",
        '<x:ref xmlns:x="urn:x">A1:XFD1048576</x:ref>',
        "<location>A2</location>",
    ],
)
def test_a_hyperlink_with_a_child_element_is_refused(child: str) -> None:
    link = f'<hyperlinks><hyperlink ref="A1">{child}</hyperlink></hyperlinks>'
    with pytest.raises(SourceError, match="hyperlink has a child element"):
        _ = preflight_workbook(_with_element(link), limits=LIMITS)


def test_a_cell_is_bounded_by_its_own_column() -> None:
    [layout] = preflight_workbook(_with_cell("AB20"), limits=LIMITS).values()
    assert (layout.rows, layout.columns) == (20, 28)
    with pytest.raises(SourceError, match="cell coordinate exceeds limit"):
        _ = preflight_workbook(_with_cell("AC20"), limits=LIMITS)
