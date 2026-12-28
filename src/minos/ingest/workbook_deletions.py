"""Refuse NFZ workbooks that carry text struck out as deleted.

NFZ marks deletions in a draft by striking the text through and leaves the
cells in place. The readers see values only, so they would import deleted
points, scopes and groups as valid ones.
"""

from typing import TYPE_CHECKING, BinaryIO, cast

from minos.domain.reference import SourceError

if TYPE_CHECKING:
    from openpyxl.cell.cell import Cell, MergedCell
    from openpyxl.worksheet.worksheet import Worksheet

# Why: P35's financed stay of 4 days is struck in every signed act since 101/2025, never removed.
REVIEWED_STRUCK_CELLS = frozenset({("1a - katalog grup", "P35", "H", "4")})

GROUP_CODE_COLUMN = 2


def refuse_struck_text(source: BinaryIO) -> None:
    """Fail on the first struck, non-blank text outside the reviewed cells.

    The caller has already preflighted these exact bytes.
    """
    import openpyxl

    # Why: the read-only loader drops the runs of inline strings, struck ones included.
    book = openpyxl.load_workbook(source, keep_links=False, rich_text=True)
    try:
        for name in book.sheetnames:
            sheet = cast("Worksheet", book[name])
            for row, cells in enumerate(sheet.iter_rows(), 1):
                for cell in cells:
                    struck = _struck_text(cell)
                    if not struck:
                        continue
                    label = cast(object, sheet.cell(row, GROUP_CODE_COLUMN).value)
                    column = cell.coordinate.rstrip("0123456789")
                    where = (name, str(label).strip(), column, struck)
                    if where not in REVIEWED_STRUCK_CELLS:
                        raise SourceError(
                            f"workbook cell {cell.coordinate} of {name!r} is struck"
                            + " out as deleted text"
                        )
    finally:
        book.close()


def _struck_text(cell: Cell | MergedCell) -> str:
    from openpyxl.cell.rich_text import CellRichText, TextBlock

    value = cell.value
    if value is None:
        return ""
    whole = bool(cast(object, cell.font.strike))
    if not isinstance(value, CellRichText):
        return str(value).strip() if whole else ""
    parts = [
        part.text if isinstance(part, TextBlock) else part
        for part in value
        if (part.font.strike if isinstance(part, TextBlock) else whole)
    ]
    return "".join(parts).strip()
