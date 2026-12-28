"""A January catalog signed late, whose own rows switch again in April (#536)."""

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO, cast

import pytest

from minos.domain.jgp_ruleset import GroupNotOnDate
from minos.domain.reference import SourceError
from minos.ingest import workbook_deletions
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.jgp_ruleset import catalog_group, resolve_ruleset
from minos.store.reference import open_reference_bundle, read_artifact_manifest
from tests.fixtures import grouping_interface
from tests.fixtures.grouping_interface import grouping_bundle, stage_product_catalogs
from tests.fixtures.jgp_catalog import (
    Row,
    catalog_workbook,
    default_sheets,
    stage_catalog,
)
from tests.integration.test_jgp_api import dataset

if TYPE_CHECKING:
    from openpyxl.worksheet.worksheet import Worksheet

    from minos.ingest.jgp_catalog_layout import CatalogLayout

SIGNED = date(2027, 1, 7)
NEXT_1A = (
    Row(1, "A01", "5.51.01.0001001", "Zabiegi wewnątrzczaszkowe *", {"E": 15000},
        {15: 1}, "- w chirurgii ogólnej do 31.03.2027 r."),
    Row(2, "A01", "5.51.01.0001001", "Zabiegi wewnątrzczaszkowe *", {"E": 15000},
        {50: 1}, "- rozliczanych od 01.04.2027 r."),
    Row(3, "H21", "5.51.01.0008021", "Artroskopowa rekonstrukcja *", {"E": 4000},
        {58: 1}),
)  # fmt: skip
NEXT_1AE = (
    Row(1, "PZDU02", "5.51.02.0018028", "Duże zabiegi klatki piersiowej -AE *",
        {"E": 9000, "H": 9000}),
)  # fmt: skip
NEXT = {"nfz-1a-74-2026": NEXT_1A, "nfz-1ae-74-2026": NEXT_1AE}


def _window(ordinal: int, start: date | None, end: date | None, note: str) -> object:
    return {
        "catalog": "1a",
        "ordinals": (ordinal,),
        "service_from": start,
        "service_to": end,
        "note_marker": note,
        "evidence": "Synthetic § 4.",
    }


def _two_years(root: Path) -> DatasetManifest:
    current = stage_catalog(root, catalog_workbook(default_sheets()))
    following = stage_catalog(
        root,
        catalog_workbook(NEXT),
        sheets=NEXT,
        release={
            "release_id": "jgp-catalog-next-year",
            "baw_document_id": 45000,
            "document_url": "https://baw.nfz.gov.pl/NFZ/document/45000/Synthetic",
            "act_date": SIGNED,
            "entry_into_force": date(2027, 1, 8),
            "published_on": SIGNED,
            "service_from": date(2027, 1, 1),
            "supersedes": current.release_id,
            "row_applicability": (
                _window(1, None, date(2027, 3, 31), "do 31.03.2027"),
                _window(2, date(2027, 4, 1), None, "od 01.04.2027"),
            ),
        },
    )
    catalogs = [item.model_dump(mode="json") for item in (current, following)]
    data = dataset(root, catalogs[:1]).model_dump(mode="json")
    data["catalogs"] = catalogs
    data["catalog_knowledge_as_of"] = "2027-01-10"
    return DatasetManifest.model_validate_json(json.dumps(data))


@pytest.fixture(scope="module")
def connection(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[sqlite3.Connection]:
    root = tmp_path_factory.mktemp("next-year")
    _ = build_reference_artifact(_two_years(root), root, root / "bundle")
    with open_reference_bundle(root / "bundle") as (opened, _):
        yield opened


def _row(
    connection: sqlite3.Connection, code: str, day: date, known: date
) -> tuple[str, int]:
    found = cast(
        dict[str, dict[str, object]],
        catalog_group(connection, resolve_ruleset(connection, day, known), code),
    )
    return (
        cast(str, found["ruleset"]["release_id"]),
        cast(int, found["group"]["ordinal"]),
    )


@pytest.mark.parametrize(
    ("code", "day", "known", "release", "ordinal"),
    [
        ("H21", date(2026, 12, 31), date(2027, 1, 10), "synthetic", 3),
        ("A01", date(2026, 12, 31), date(2027, 1, 10), "synthetic", 1),
        ("H21", date(2027, 1, 1), date(2027, 1, 6), "synthetic", 4),
        ("H21", date(2027, 1, 1), SIGNED, "next-year", 3),
        ("A01", date(2027, 1, 1), SIGNED, "next-year", 1),
        ("A01", date(2027, 3, 31), date(2027, 1, 10), "next-year", 1),
        ("A01", date(2027, 4, 1), date(2027, 1, 10), "next-year", 2),
    ],
)
def test_each_service_day_reads_the_row_in_force_as_known(
    connection: sqlite3.Connection,
    code: str,
    day: date,
    known: date,
    release: str,
    ordinal: int,
) -> None:
    assert _row(connection, code, day, known) == (f"jgp-catalog-{release}", ordinal)


def test_a_group_moved_to_1ae_changes_code_on_new_year(
    connection: sqlite3.Connection,
) -> None:
    known = date(2027, 1, 10)
    old, new = date(2026, 12, 31), date(2027, 1, 1)
    assert _row(connection, "PZD02", old, known) == ("jgp-catalog-synthetic", 2)
    assert _row(connection, "PZDU02", new, known) == ("jgp-catalog-next-year", 1)
    for code, day in (("PZD02", new), ("PZDU02", old)):
        with pytest.raises(GroupNotOnDate):
            _ = _row(connection, code, day, known)


def test_a_build_refuses_a_struck_scope_and_leaves_no_bundle(tmp_path: Path) -> None:
    from openpyxl.styles import Font

    def strike(sheet: Worksheet, layout: CatalogLayout) -> None:
        if layout.catalog == "1a":
            sheet["AA7"].font = Font(strike=True)

    struck = stage_catalog(tmp_path, catalog_workbook(default_sheets(), edit=strike))
    manifest = dataset(tmp_path, [struck.model_dump(mode="json")])

    with pytest.raises(SourceError, match="AA7 of '1a - katalog grup' is struck"):
        _ = build_reference_artifact(manifest, tmp_path, tmp_path / "bundle")
    assert not (tmp_path / "bundle").exists()


def test_a_build_checks_every_attachment_it_parses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked: list[bytes] = []

    def record(source: BinaryIO) -> None:
        checked.append(source.read())

    def with_legacy_file(root: Path, document: int) -> list[dict[str, object]]:
        [act] = stage_product_catalogs(root, document)
        content = b"legacy BIFF, pinned but never opened"
        digest = hashlib.sha256(content).hexdigest()
        _ = (root / "blobs" / "sha256" / digest).write_bytes(content)
        legacy = {
            "sheet": "1ts",
            "file_name": "Zalacznik1ts.xls",
            "source_url": "https://baw.nfz.gov.pl/api/file/4/9",
            "sha256": digest,
            "size_bytes": len(content),
            "fetched_at": "2026-10-09T07:00:00Z",
            "parsed": False,
            "expected_rows": 0,
            "expected_codes": 0,
        }
        files = cast(list[dict[str, object]], act["files"])
        names = cast(list[str], act["attachments"])
        return [
            {
                **act,
                "files": [*files, legacy],
                "attachments": [*names, "Zalacznik1ts.xls"],
            }
        ]

    monkeypatch.setattr(grouping_interface, "stage_product_catalogs", with_legacy_file)
    monkeypatch.setattr(workbook_deletions, "refuse_struck_text", record)
    bundle = grouping_bundle(tmp_path, products=True)

    pinned = read_artifact_manifest(bundle).dataset
    pins = [
        *(item.workbook.sha256 for item in pinned.catalogs),
        *(item.workbook.sha256 for item in pinned.characteristics),
        *(
            item.sha256
            for act in pinned.product_catalogs
            for item in act.files
            if item.parsed
        ),
    ]
    archive = tmp_path / "blobs" / "sha256"
    assert len(pins) == 4
    assert checked[-len(pins) :] == [(archive / digest).read_bytes() for digest in pins]
