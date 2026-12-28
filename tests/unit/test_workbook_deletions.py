"""Text struck out as deleted never reaches a bundle (#536)."""

from io import BytesIO
from typing import cast

import pytest
from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Font
from openpyxl.worksheet.worksheet import Worksheet

from minos.domain.reference import SourceError
from minos.ingest.workbook_deletions import refuse_struck_text

STRUCK = Font(strike=True)


def _source(
    coordinate: str,
    value: object,
    *,
    struck: bool = True,
    code: str = "A01",
    sheet_name: str = "1a - katalog grup",
    also_struck: tuple[str, str] | None = None,
) -> BytesIO:
    book = Workbook()
    sheet = cast(Worksheet, book.active)
    sheet.title = sheet_name
    sheet["A1"] = "Katalog grup"
    sheet["B7"] = code
    sheet[coordinate] = cast(str, value)
    if struck:
        sheet[coordinate].font = STRUCK
    if also_struck is not None:
        name, cell = also_struck
        other = sheet if name == sheet_name else book.create_sheet(name)
        other[cell] = "skreślone"
        other[cell].font = STRUCK
    output = BytesIO()
    book.save(output)
    return output


def _partly_struck(deleted: str) -> CellRichText:
    return CellRichText("H2", TextBlock(InlineFont(strike=True), deleted), "1b")


@pytest.mark.parametrize(
    ("coordinate", "value", "struck"),
    [
        ("B7", "A01", True),
        ("E7", 2010, True),
        ("AA7", 1, True),
        ("C7", _partly_struck("3"), False),
        ("C7", CellRichText("deleted", TextBlock(InlineFont(), "kept")), True),
    ],
)
def test_struck_text_is_refused_at_its_cell(
    coordinate: str, value: object, struck: bool
) -> None:
    with pytest.raises(SourceError, match=f"cell {coordinate} of .* is struck"):
        refuse_struck_text(_source(coordinate, value, struck=struck))


@pytest.mark.parametrize(
    ("coordinate", "value", "struck"),
    [
        ("E7", 2010, False),
        ("F7", " \xa0", True),
        ("C7", _partly_struck(" "), False),
    ],
)
def test_live_values_and_struck_blanks_are_accepted(
    coordinate: str, value: object, struck: bool
) -> None:
    refuse_struck_text(_source(coordinate, value, struck=struck))


def test_only_the_reviewed_p35_financed_stay_may_stay_struck() -> None:
    refuse_struck_text(_source("H7", 4, code="P35"))
    for source in (
        _source("H7", 5, code="P35"),
        _source("I7", 4, code="P35"),
        _source("H7", 4, code="P37"),
        _source("H7", 4, code="P35", sheet_name="1ae - katalog grup"),
    ):
        with pytest.raises(SourceError, match="is struck"):
            refuse_struck_text(source)


@pytest.mark.parametrize(
    ("sheet_name", "coordinate"),
    [("1a - katalog grup", "I7"), ("1ae - katalog grup", "B7")],
)
def test_the_check_goes_on_past_the_reviewed_cell(
    sheet_name: str, coordinate: str
) -> None:
    source = _source("H7", 4, code="P35", also_struck=(sheet_name, coordinate))
    with pytest.raises(SourceError, match=f"cell {coordinate} of '{sheet_name}' is"):
        refuse_struck_text(source)
