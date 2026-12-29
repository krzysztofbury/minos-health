"""Text struck out as deleted never reaches a bundle (#536)."""

import sys
from io import BytesIO
from pathlib import Path
from typing import cast
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Font
from openpyxl.worksheet.worksheet import Worksheet

from minos.domain.reference import ReferenceError, SourceError
from minos.ingest import workbook_deletions
from minos.ingest.archive_source import archive_blob
from minos.ingest.workbook_archive import preflight_workbook
from minos.ingest.workbook_deletions import (
    refuse_struck_attachments,
    refuse_struck_text,
)

STRUCK = Font(strike=True)
RELATIONSHIPS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
COMMENTS = (
    '<comments xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    "<authors><author>a</author></authors><commentList>"
    '<comment ref="B2" authorId="0"><text><t>n</t></text></comment>'
    "</commentList></comments>"
)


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


def _with_comment(relationship: str) -> BytesIO:
    plain, output = _source("E7", 2010, struck=False), BytesIO()
    rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
        f'relationships">{relationship}</Relationships>'
    )
    with ZipFile(plain) as source, ZipFile(output, "w", ZIP_DEFLATED) as target:
        for name in source.namelist():
            target.writestr(name, source.read(name))
        target.writestr("xl/worksheets/_rels/sheet1.xml.rels", rels)
        target.writestr("xl/comments/comment1.xml", COMMENTS)
    return output


@pytest.mark.parametrize(
    "relationship",
    [
        f'<Relationship Id="c" Type="{RELATIONSHIPS}/comments"'
        + ' Target="/xl/comments/comment1.xml"/>',
        '<Relationship Id="c" type="comments" Target="../comments/comment1.xml"/>',
        '<Other Id="c" Type="x" Target="x">'
        + f"<Type>{RELATIONSHIPS}/comments</Type>"
        + "<Target>/xl/comments/comment1.xml</Target></Other>",
    ],
)
def test_a_workbook_with_comments_is_refused_before_it_is_loaded(
    relationship: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _with_comment(relationship)
    _ = preflight_workbook(source)

    def load_cells(_reader: object) -> None:
        pytest.fail("openpyxl started loading a workbook with comments")

    monkeypatch.setattr("openpyxl.reader.excel.ExcelReader.read", load_cells)
    with pytest.raises(SourceError, match="carries comments"):
        refuse_struck_text(source)


def _archived(root: Path, *sources: BytesIO) -> list[str]:
    (root / "blobs" / "sha256").mkdir(parents=True)
    return [archive_blob(root, source.getvalue()) for source in sources]


def test_the_child_checks_every_attachment_and_names_the_struck_cell(
    tmp_path: Path,
) -> None:
    clean, struck = _archived(
        tmp_path,
        _source("E7", 2010, struck=False),
        _source("E7", 2010, sheet_name="1ae - skreślone"),
    )
    refuse_struck_attachments(tmp_path, tmp_path, [clean])
    with pytest.raises(SourceError, match="cell E7 of '1ae - skreślone' is struck"):
        refuse_struck_attachments(tmp_path, tmp_path, [clean, struck])


def test_an_attachment_changed_in_the_archive_is_refused(tmp_path: Path) -> None:
    [digest] = _archived(tmp_path, _source("E7", 2010, struck=False))
    blob = tmp_path / "blobs" / "sha256" / digest
    blob.chmod(0o600)
    _ = blob.write_bytes(_source("E7", 2011, struck=False).getvalue())
    with pytest.raises(SourceError, match="checksum"):
        refuse_struck_attachments(tmp_path, tmp_path, [digest])


def _interpreter(root: Path, body: str) -> str:
    script = root / "python"
    _ = script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(0o700)
    return str(script)


@pytest.mark.parametrize(
    ("body", "reason"),
    [("kill -9 $$", "did not finish"), ("exec sleep 60", "timed out")],
)
def test_a_child_that_judged_nothing_is_no_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, reason: str
) -> None:
    monkeypatch.setattr(sys, "executable", _interpreter(tmp_path, body))
    monkeypatch.setattr(workbook_deletions, "_CHILD_TIMEOUT_S", 0.5)
    with pytest.raises(ReferenceError, match=reason) as failure:
        refuse_struck_attachments(tmp_path, tmp_path, ["0" * 64])
    assert type(failure.value) is ReferenceError


def test_a_build_without_attachments_starts_no_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "executable", str(tmp_path / "missing"))
    refuse_struck_attachments(tmp_path, tmp_path, [])
