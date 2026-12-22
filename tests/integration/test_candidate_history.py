"""Nothing the live bundle serves may change behind an automatic update (#497)."""

import json
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple, cast

import pytest

from minos.ingest import candidate_evaluation, candidate_history
from minos.ingest.candidate_history import Transition, require_unchanged_history
from minos.ingest.icd9_candidate import CzsIcd9Policy, propose_icd9_release
from minos.ingest.icd10_candidate import CandidateRejected, propose_icd10_release
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.artifact import DATABASE_NAME
from minos.store.reference import read_artifact_manifest
from minos.store.reference_build import tables_for
from tests.integration import test_icd9_candidate as icd9
from tests.integration import test_icd10_candidate as icd10
from tests.integration import test_jgp_statistics_reference as statistics
from tests.integration.test_jgp_modifier_binding import binding_dataset

_POLICY = Path(__file__).parents[2] / "manifests/policy/czs-icd9-automatic.json"
_FETCHED = datetime(2026, 10, 15, 12, tzinfo=UTC)
_SYNONYM = {
    "id": "pinned-synonym",
    "version": 1,
    "system": "icd10-pl",
    "term": "druga próba",
    "source_wording": "druga kategoria",
    "source_url": "https://example.invalid/synonym",
    "evidence": "Synthetic evidence.",
    "status": "reviewed",
    "reviewer": "Synthetic reviewer",
    "reviewed_on": "2026-10-01",
}


# Why: these two tables name the release a row belongs to in another column.
_OWNER = {"source_release": "id", "name_index": "release_id"}
_CHANGE = {
    "INTEGER": "coalesce({0}, 0) + 1000003",
    "TEXT": "coalesce({0}, '') || 'x'",
    "BLOB": "CAST(substr({0}, 1, length({0}) - 4) || x'7FFFFF7F' AS BLOB)",
}


class Pair(NamedTuple):
    live: Path
    candidate: Path
    change: Transition


def _live(root: Path) -> Path:
    """Rows in every schema 13 table, and a synonym pinned to the ICD-10 release."""
    (root / "modifiers").mkdir()
    value = cast(
        dict[str, object],
        json.loads(statistics._dataset(root)),  # pyright: ignore[reportPrivateUsage]
    )
    sources = cast(list[dict[str, object]], value["sources"])
    [icd10_source] = [item for item in sources if item["system"] == "icd10-pl"]
    icd10_source |= {"valid_from": "2025-01-01T00:00:00Z", "source_version": "002"}
    bound = binding_dataset(root / "modifiers")
    _ = shutil.copytree(root / "modifiers/blobs", root / "blobs", dirs_exist_ok=True)
    value |= bound.model_dump(mode="json", include={"modifiers", "modifier_bindings"})
    [catalog] = cast(list[dict[str, object]], value["catalogs"])
    catalog["service_from"] = bound.catalogs[0].service_from.isoformat()
    value["name_index"] = "stored"
    value["search_synonyms"] = [{**_SYNONYM, "release_id": icd10_source["release_id"]}]
    bundle = root / "history-live"
    _ = build_reference_artifact(
        DatasetManifest.model_validate_json(json.dumps(value)), root, bundle
    )
    return bundle


def _candidate(root: Path, live: DatasetManifest, system: str) -> DatasetManifest:
    if system == "icd9-pl":
        return propose_icd9_release(
            live,
            root,
            czs_sha256=icd9._archive(root, icd9._generation()),  # pyright: ignore[reportPrivateUsage]
            fetched_at=_FETCHED,
            policy=CzsIcd9Policy.load(_POLICY),
        )
    product = icd10._CHANGED  # pyright: ignore[reportPrivateUsage]
    info = json.dumps(icd10._basic_info(product, version="003")).encode()  # pyright: ignore[reportPrivateUsage]
    return propose_icd10_release(
        live,
        root,
        product_sha256=icd10._archive(root, product),  # pyright: ignore[reportPrivateUsage]
        basic_info_sha256=icd10._archive(root, info),  # pyright: ignore[reportPrivateUsage]
        fetched_at=_FETCHED,
        policy=icd10._policy(),  # pyright: ignore[reportPrivateUsage]
    )


@pytest.fixture(scope="module", params=["icd9-pl", "icd10-pl"])
def pair(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Pair:
    system = cast(str, request.param)
    root = tmp_path_factory.mktemp("history")
    live = _live(root)
    before = read_artifact_manifest(live).dataset
    dataset = _candidate(root, before, system)
    candidate = root / "history-candidate"
    _ = build_reference_artifact(dataset, root, candidate)
    origin = "czs" if system == "icd9-pl" else "rsk"
    change = candidate_evaluation._transition(  # pyright: ignore[reportPrivateUsage]
        before, dataset, (system, origin)
    )
    return Pair(live, candidate, change)


def _refusal(
    built: sqlite3.Connection, served: sqlite3.Connection, change: Transition
) -> str | None:
    try:
        require_unchanged_history(built, served, change)
    except CandidateRejected as refused:
        assert refused.criterion == "history"
        return refused.code
    return None


def _last_rows(
    connection: sqlite3.Connection, releases: tuple[str, ...]
) -> Iterator[tuple[str, str, list[tuple[str, str, int]], str]]:
    """Per table and live release, its columns and a filter for its last row by key."""
    layout: dict[str, list[tuple[str, str, int]]] = {}
    columns_of = cast(
        list[tuple[str, str, str, int]],
        connection.execute(
            """SELECT m.name, c.name, c.type, c.pk FROM sqlite_schema m
            JOIN pragma_table_info(m.name) c WHERE m.type='table'
            AND m.name NOT LIKE '%_fts%' AND m.name NOT LIKE 'sqlite_%'
            ORDER BY m.name, c.cid"""
        ).fetchall(),
    )
    for table, name, kind, pk in columns_of:
        layout.setdefault(table, []).append((name, kind, pk))
    for table, columns in layout.items():
        key = ",".join(name for name, _, pk in columns if pk)
        order = key.replace(",", " DESC,") + " DESC"
        names = {name for name, _, _ in columns}
        owner = _OWNER.get(table, "source_release_id")
        for release in releases if owner in names else ("",):
            where = f"{owner} = ?" if release else "? = ''"
            last = f"({key}) = (SELECT {key} FROM {table} WHERE {where} ORDER BY {order} LIMIT 1)"
            yield table, release, columns, last


def _changes(
    live: sqlite3.Connection, releases: tuple[str, ...]
) -> Iterator[tuple[str, str, str]]:
    """Each column changed, and one row gone, per table and live release."""
    _ = live.execute("PRAGMA ignore_check_constraints = ON")
    for table, release, columns, last in _last_rows(live, releases):
        statements = {"(row)": f"DELETE FROM {table} WHERE {last}"} | {
            name: f"UPDATE {table} SET {name} = {_CHANGE[kind].format(name)} WHERE {last}"
            for name, kind, _ in columns
        }
        for name, statement in statements.items():
            if live.execute(statement, (release,)).rowcount:
                yield table, name, release
            live.rollback()


def test_adding_a_release_leaves_the_history_unchanged(pair: Pair) -> None:
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        assert _refusal(built, live, pair.change) is None


def test_one_changed_value_or_missing_row_in_any_live_table_is_refused(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(candidate_history, "_BATCH_ROWS", 1)
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        refusals = {
            change: _refusal(built, live, pair.change)
            for change in _changes(live, pair.change.live)
        }

    tested = {table for table, _, _ in refusals}
    assert {*tables_for(13), "schema_migration"} - tested == {"modifier_candidate"}
    for table in ("source_release", "search_token", "name_index"):
        assert (table, "(row)", pair.change.closed) in refusals
    unnoticed = {change for change, code in refusals.items() if code is None}
    # Why: an image upgrade changes build_metadata; a closed end comes from its successor.
    assert {change for change in unnoticed if change[0] != "build_metadata"} == {
        ("source_release", "valid_to", pair.change.closed)
    }


def test_a_live_row_missing_from_the_candidate_is_refused(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(candidate_history, "_BATCH_ROWS", 1)
    refusals: dict[tuple[str, str], str | None] = {}
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        for table, release, _, last in _last_rows(built, pair.change.live):
            # Why: an image upgrade may drop build_metadata keys; its roles are tested apart.
            if table == "build_metadata":
                continue
            if built.execute(f"DELETE FROM {table} WHERE {last}", (release,)).rowcount:
                refusals[table, release] = _refusal(built, live, pair.change)
            built.rollback()

    tested = {table for table, _ in refusals}
    assert {*tables_for(13), "schema_migration"} - tested == {"modifier_candidate"}
    assert {("source_release", item) for item in pair.change.live} <= refusals.keys()
    for table in ("search_token", "name_index"):
        assert (table, pair.change.closed) in refusals
    assert [drop for drop, code in refusals.items() if code is None] == []


def test_a_live_supporting_workbook_keeps_its_role(pair: Pair) -> None:
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        changed = live.execute(
            """UPDATE build_metadata SET value = json_set(value, '$.lost', 'owner')
            WHERE key = 'supporting_sources'"""
        ).rowcount
        refusal = _refusal(built, live, pair.change)
        assert (changed, refusal) == (1, "live_release_rows_changed")


@pytest.mark.parametrize("live_end", ["release", "target"])
def test_no_new_supporting_role_touches_a_live_release(
    pair: Pair, live_end: str
) -> None:
    new, old = pair.change.successor, pair.change.closed
    release, target = (old, new) if live_end == "release" else (new, old)
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as served,
    ):
        _ = built.execute(
            """UPDATE build_metadata SET value = json_set(value, ?, ?)
            WHERE key = 'supporting_sources'""",
            (f'$."{release}"', target),
        )
        with pytest.raises(CandidateRejected) as refused:
            require_unchanged_history(built, served, pair.change)
    assert refused.value.code == "live_release_rows_changed"
