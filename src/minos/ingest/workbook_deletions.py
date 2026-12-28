"""Refuse NFZ workbooks that carry text struck out as deleted.

NFZ marks deletions in a draft by striking the text through and leaves the
cells in place. The readers see values only, so they would import deleted
points, scopes and groups as valid ones. The full loader this needs holds every
cell, and a process keeps part of that memory for good, so a build runs the check
in a child process (#536).
"""

import json
import subprocess  # nosec B404 - runs this module itself, never a shell.
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, cast
from zipfile import ZipFile

from minos.domain.reference import ReferenceError, SourceError
from minos.ingest.archive_source import ArchivedBlob, verified_source

if TYPE_CHECKING:
    from openpyxl.cell.cell import Cell, MergedCell
    from openpyxl.worksheet.worksheet import Worksheet

# Why: P35's financed stay of 4 days is struck in every signed act since 101/2025, never removed.
REVIEWED_STRUCK_CELLS = frozenset({("1a - katalog grup", "P35", "H", "4")})

GROUP_CODE_COLUMN = 2

_REFUSED = 3
_CHILD_TIMEOUT_S = 1800


def refuse_struck_attachments(
    archive_root: Path, staging: Path, digests: Sequence[str]
) -> None:
    """Check archived workbooks that this build has already preflighted.

    A child that was killed or timed out judged nothing, so it raises the plain
    ``ReferenceError``: the processor tries again instead of storing a refusal.
    """
    if not digests:
        return
    try:
        completed = subprocess.run(  # nosec B603 - fixed argv, this interpreter.
            [
                sys.executable,
                "-I",
                "-m",
                "minos.ingest.workbook_deletions",
                str(archive_root),
                str(staging),
                *digests,
            ],
            capture_output=True,
            timeout=_CHILD_TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ReferenceError("struck-out text check timed out") from None
    if completed.returncode == _REFUSED:
        raise SourceError(cast(str, json.loads(completed.stdout)))
    if completed.returncode != 0:
        raise ReferenceError("struck-out text check did not finish")


def _child(arguments: list[str]) -> int:
    archive_root, staging, *digests = arguments
    root = Path(archive_root)
    try:
        for digest in digests:
            blob = ArchivedBlob.at(root, digest)
            with verified_source(root, blob, staging_directory=Path(staging)) as source:
                refuse_struck_text(source)
    except SourceError as error:
        print(json.dumps(str(error)))
        return _REFUSED
    return 0


def refuse_struck_text(source: BinaryIO) -> None:
    """Fail on the first struck, non-blank text outside the reviewed cells.

    The caller has already preflighted these exact bytes.
    """
    import openpyxl

    _refuse_comments(source)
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


def _refuse_comments(source: BinaryIO) -> None:
    """Refuse comments: the full loader creates every cell that one refers to."""
    from openpyxl.packaging.relationship import get_dependents
    from openpyxl.xml.constants import COMMENTS_NS

    # Why: openpyxl's own parser, as a child element can override a relationship attribute.
    with ZipFile(source) as archive:
        for name in archive.namelist():
            if name.endswith(".rels") and any(
                get_dependents(archive, name).find(COMMENTS_NS)
            ):
                raise SourceError("workbook carries comments, which are not accepted")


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


if __name__ == "__main__":
    sys.exit(_child(sys.argv[1:]))
