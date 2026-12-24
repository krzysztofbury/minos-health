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
from tests.fixtures.jgp_acts import ACTS, conditions_of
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
_OWNER = {
    "source_release": "id",
    "name_index": "release_id",
    "release_version": "release_id",
}
_SHOWN = """{0} IN (SELECT position.item_id FROM node_position AS position
    JOIN release_version AS release ON release.id = position.version_id
    WHERE release.release_id = ?)"""
_HELD = """ AND (SELECT version FROM release_version WHERE release_id = ?1)
    BETWEEN from_version AND to_version - 1"""
_WORD_HELD = (
    """line = (SELECT line FROM release_version WHERE release_id = ?1)""" + _HELD
)
# Why: a shared row names no release, so these find the rows one release shows.
_SHARED_ROWS = {
    "attribute_record": _SHOWN.format("item_id") + _HELD,
    "description_record": _SHOWN.format("item_id") + _HELD,
    "node_position": "version_id = (SELECT id FROM release_version WHERE release_id = ?)",
    "node_record": _SHOWN.format("item_id") + _HELD,
    "relation_record": _SHOWN.format("child_id") + _HELD,
    "search_document_record": _SHOWN.format("item_id") + _HELD,
    "search_folded_record": _WORD_HELD,
    "search_lemma_record": _WORD_HELD,
    "search_life": _WORD_HELD,
    "search_owner_item": _SHOWN.format("item_id"),
    "search_token_record": f"word_id IN (SELECT id FROM search_word_record WHERE {_WORD_HELD})",
    "search_word_record": _WORD_HELD,
    "terminology_item": _SHOWN.format("id"),
}
_CHANGE = {
    "INTEGER": "coalesce({0}, 0) + 1000003",
    "TEXT": "coalesce({0}, '') || 'x'",
    "BLOB": "CAST(coalesce(substr({0}, 1, length({0}) - 4), '') || x'7FFFFF7F' AS BLOB)",
}
_CONDITION_VIEWS = {
    "catalog_scope",
    "characteristics_catalog_row",
    "characteristics_code",
    "characteristics_code_evidence",
    "characteristics_evidence",
    "characteristics_group",
    "characteristics_group_catalog",
    "condition_selector",
    "directional_list",
    "directional_member",
    "group_base_value",
    "group_condition",
    "group_definition",
    "group_scope",
    "icd11_map_row",
    "jgp_group_statistic",
    "jgp_section_statistic",
    "modifier_group",
    "modifier_period",
    "search_jgp_count",
    "search_jgp_member",
    "tariff_modifier",
}
_VIEWS = {
    "concept",
    "concept_description",
    "reference_line",
    "reference_node",
    "reference_node_attribute",
    "reference_relation",
    "search_document",
    "search_owner",
    "search_token",
    "search_word",
    "search_word_folded",
    "search_word_lemma",
}
# Why: how the names of the tables that hold catalogs, acts, figures and the map start.
_ACT_TABLES = (
    "catalog_",
    "characteristics_",
    "condition_",
    "directional_",
    "evidence_",
    "group_",
    "icd11_map_",
    "jgp_",
    "list_",
    "modifier_",
    "search_jgp_",
    "selector_",
    "tariff_",
)
# Why: the refusal tells the owner whether a release or other data changed.
_RELEASE_TABLES = {
    *_VIEWS,
    *_SHARED_ROWS,
    "name_index",
    "release_version",
    "search_synonym",
    "source_release",
}


class Pair(NamedTuple):
    live: Path
    candidate: Path
    change: Transition

    @property
    def stored(self) -> set[str]:
        """Every table that holds rows; schema 14 shows some names as views."""
        schema = read_artifact_manifest(self.live).schema_version
        views = _VIEWS | _CONDITION_VIEWS if schema >= 14 else set[str]()
        return {*tables_for(schema), "schema_migration"} - views

    @property
    def tokens(self) -> str:
        return ({"search_token", "search_token_record"} & self.stored).pop()


def _live(root: Path, storage: str | None) -> Path:
    """Rows in every table, and a synonym pinned to the ICD-10 release."""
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
    # Why: this act also cites codes that none of its lists holds.
    value["characteristics"] = [
        conditions_of(
            root,
            ACTS[2],
            catalog=cast(str, catalog["release_id"]),
            document=cast(int, catalog["baw_document_id"]),
        )
    ]
    value["name_index"] = "stored"
    value["record_storage"] = storage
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


@pytest.fixture(
    scope="module",
    params=[
        ("icd9-pl", None),
        ("icd10-pl", None),
        ("icd9-pl", "shared"),
        ("icd10-pl", "shared"),
    ],
    ids=["icd9-pl", "icd10-pl", "icd9-pl-shared", "icd10-pl-shared"],
)
def pair(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Pair:
    system, storage = cast(tuple[str, str | None], request.param)
    root = tmp_path_factory.mktemp("history")
    live = _live(root, storage)
    before = read_artifact_manifest(live).dataset
    dataset = _candidate(root, before, system)
    candidate = root / "history-candidate"
    _ = build_reference_artifact(dataset, root, candidate)
    origin = "czs" if system == "icd9-pl" else "rsk"
    change = candidate_evaluation._transition(  # pyright: ignore[reportPrivateUsage]
        before, dataset, (system, origin)
    )
    return Pair(live, candidate, change)


def test_a_candidate_is_built_in_the_storage_format_of_the_live_bundle(
    pair: Pair,
) -> None:
    live, candidate = map(read_artifact_manifest, (pair.live, pair.candidate))

    assert live.schema_version == (14 if live.dataset.record_storage else 13)
    assert candidate.schema_version == live.schema_version


def _refusal(
    built: sqlite3.Connection, served: sqlite3.Connection, change: Transition
) -> str | None:
    try:
        require_unchanged_history(built, served, change)
    except CandidateRejected as refused:
        assert refused.criterion == "history"
        return refused.code
    return None


def _edge_rows(
    connection: sqlite3.Connection, added: tuple[str, ...]
) -> Iterator[tuple[str, str, list[tuple[str, str, int]], str]]:
    """Per table and live release, its columns and a filter for its first and last row."""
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
        names = {name for name, _, _ in columns}
        owner = _OWNER.get(table, "source_release_id")
        releases = {""}
        shown = _SHARED_ROWS.get(table)
        if shown is not None:
            found = cast(
                list[tuple[str]],
                connection.execute("SELECT release_id FROM release_version").fetchall(),
            )
            releases = {release for (release,) in found} - {*added}
        elif owner in names:
            found = cast(
                list[tuple[str]],
                connection.execute(f"SELECT DISTINCT {owner} FROM {table}").fetchall(),
            )
            releases = {release for (release,) in found} - {*added}
        for release in sorted(releases):
            where = shown or (f"{owner} = ?" if release else "? = ''")
            for order in (key, key.replace(",", " DESC,") + " DESC"):
                edge = f"({key}) = (SELECT {key} FROM {table} WHERE {where} ORDER BY {order} LIMIT 1)"
                yield table, release, columns, edge


def _changes(live: sqlite3.Connection) -> Iterator[tuple[str, str, str]]:
    """Each column changed, and one row gone, per table and live release."""
    _ = live.execute("PRAGMA ignore_check_constraints = ON")
    for table, release, columns, edge in _edge_rows(live, ()):
        statements = {"(row)": f"DELETE FROM {table} WHERE {edge}"} | {
            name: f"UPDATE {table} SET {name} = {_CHANGE[kind].format(name)} WHERE {edge}"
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
        refusals = [
            (change, _refusal(built, live, pair.change)) for change in _changes(live)
        ]

    changes = {change for change, _ in refusals}
    tested = {table for table, _, _ in changes}
    assert pair.stored - tested == {"modifier_candidate"}
    for table in ("source_release", pair.tokens, "name_index"):
        assert (table, "(row)", pair.change.closed) in changes
    assert ("name_index", "(row)", "jgp-catalog-synthetic") in changes
    unnoticed = {change for change, code in refusals if code is None}
    # Why: an open record that ends later still shows in every live release.
    unnoticed -= {
        change
        for change in changes
        if change[0] in _SHARED_ROWS and change[1] == "to_version"
    }
    # Why: an image upgrade changes build_metadata; a closed end comes from its successor.
    assert {change for change in unnoticed if change[0] != "build_metadata"} == {
        ("source_release", "valid_to", pair.change.closed)
    }
    codes = {(table, code) for (table, _, _), code in refusals if code}
    assert codes == {
        (
            table,
            "live_release_rows_changed"
            if table in _RELEASE_TABLES
            else "non_terminology_rows_changed",
        )
        for table in tested - {"build_metadata"}
    }


def test_a_live_row_missing_from_the_candidate_is_refused(
    pair: Pair, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(candidate_history, "_BATCH_ROWS", 1)
    refusals: list[tuple[tuple[str, str], str | None]] = []
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        for table, release, _, edge in _edge_rows(built, pair.change.added):
            # Why: an image upgrade may drop build_metadata keys; its roles are tested apart.
            if table == "build_metadata":
                continue
            if built.execute(f"DELETE FROM {table} WHERE {edge}", (release,)).rowcount:
                refusal = _refusal(built, live, pair.change)
                refusals.append(((table, release), refusal))
            built.rollback()

    drops = {drop for drop, _ in refusals}
    tested = {table for table, _ in drops}
    assert pair.stored - tested == {"modifier_candidate"}
    assert {("source_release", item) for item in pair.change.live} <= drops
    for table in (pair.tokens, "name_index"):
        assert (table, pair.change.closed) in drops
    assert ("name_index", "jgp-catalog-synthetic") in drops
    assert [drop for drop, code in refusals if code is None] == []


@pytest.mark.parametrize(
    "layout",
    [
        "CREATE TABLE probe (id TEXT PRIMARY KEY)",
        "DROP TABLE modifier_candidate",
        "ALTER TABLE search_synonym ADD COLUMN probe TEXT",
        "ALTER TABLE modifier_candidate RENAME COLUMN catalog_release_id TO probe",
        """DROP TABLE build_metadata;
        CREATE TABLE build_metadata (key TEXT, value TEXT PRIMARY KEY)""",
    ],
    ids=["new-table", "lost-table", "new-column", "renamed-column", "other-key"],
)
def test_a_candidate_with_another_layout_is_refused(pair: Pair, layout: str) -> None:
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        # Why: SQLite commits a layout change at once unless a transaction is open.
        _ = built.executescript(f"BEGIN; {layout};")
        assert _refusal(built, live, pair.change) == "bundle_layout_changed"
        built.rollback()


@pytest.mark.parametrize("key", ["INTEGER", "TEXT"])
def test_a_release_table_added_later_is_compared_by_content(
    pair: Pair, key: str
) -> None:
    layout = f"""BEGIN; CREATE TABLE probe
        (id {key} PRIMARY KEY, source_release_id TEXT NOT NULL, value TEXT NOT NULL)"""
    row = "INSERT INTO probe VALUES (1, ?, ?)"
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        _ = live.executescript(layout).execute(row, (pair.change.closed, "served"))
        _ = built.executescript(layout).execute(row, (pair.change.closed, "served"))
        assert _refusal(built, live, pair.change) is None
        _ = built.execute("UPDATE probe SET value = 'changed'")
        assert _refusal(built, live, pair.change) == "live_release_rows_changed"
        built.rollback()
        live.rollback()


def test_a_name_index_column_added_later_is_compared(pair: Pair) -> None:
    layout = "BEGIN; ALTER TABLE name_index ADD COLUMN probe TEXT DEFAULT 'served'"
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        _ = live.executescript(layout)
        _ = built.executescript(layout)
        assert _refusal(built, live, pair.change) is None
        _ = built.execute(
            "UPDATE name_index SET probe = 'changed' WHERE release_id = ?",
            (pair.change.closed,),
        )
        assert _refusal(built, live, pair.change) == "live_release_rows_changed"
        built.rollback()
        live.rollback()


def test_a_column_added_later_to_a_shared_table_is_refused(pair: Pair) -> None:
    shared = sorted(pair.stored & {*_SHARED_ROWS, "release_version"})
    if not shared:
        pytest.skip("schema 13 has no shared tables")
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        refusals: dict[str, str | None] = {}
        for table in shared:
            layout = (
                f"BEGIN; ALTER TABLE {table} ADD COLUMN probe TEXT DEFAULT 'served'"
            )
            _ = live.executescript(layout)
            _ = built.executescript(layout)
            _ = built.execute(f"UPDATE {table} SET probe = 'changed'")
            refusals[table] = _refusal(built, live, pair.change)
            built.rollback()
            live.rollback()
        assert _refusal(built, live, pair.change) is None
    assert refusals == dict.fromkeys(
        [*sorted(_SHARED_ROWS), "release_version"], "shared_column_not_compared"
    )


def test_a_column_added_later_to_an_act_or_its_figures_is_compared(pair: Pair) -> None:
    acts = sorted(
        pair.stored
        & {name for name in tables_for(14) if name.startswith(_ACT_TABLES)}
        - {"modifier_candidate"}
    )
    assert len(acts) > 20
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        refusals: dict[str, str | None] = {}
        for table in acts:
            layout = (
                f"BEGIN; ALTER TABLE {table} ADD COLUMN probe TEXT DEFAULT 'served'"
            )
            _ = live.executescript(layout)
            _ = built.executescript(layout)
            assert built.execute(f"UPDATE {table} SET probe = 'changed'").rowcount
            refusals[table] = _refusal(built, live, pair.change)
            built.rollback()
            live.rollback()
    assert refusals == dict.fromkeys(acts, "non_terminology_rows_changed")


# Why: three texts of one line, with one word that only the first of them has.
_THREE_TEXTS = """BEGIN;
CREATE TEMP TABLE place AS SELECT position.item_id, version.line, version.version,
    (SELECT max(id) FROM search_document_record) AS document,
    (SELECT max(id) + 1 FROM search_word_record) AS word
FROM release_version AS version
JOIN node_position AS position ON position.version_id = version.id
WHERE version.release_id = '{release}' ORDER BY position.ordinal LIMIT 1;
INSERT INTO search_document_record
SELECT document + kind.key + 1, line, item_id, version, version + 1,
    json_extract(kind.value, '$[0]'), json_extract(kind.value, '$[1]'), NULL, 'x', NULL
FROM place, json_each('[["aa","preferred"],["bb","preferred"],["aa","alternate"]]') AS kind;
INSERT INTO search_life SELECT line, language.value, version, version + 1
FROM place, json_each('["aa","bb"]') AS language;
INSERT INTO search_word_record SELECT word, line, 'aa', 'x', 1, version, version + 1, 0 FROM place;
INSERT INTO search_token_record SELECT word, document + 1 FROM place;"""


@pytest.mark.parametrize("other", [2, 3], ids=["language", "kind"])
def test_a_live_word_moved_to_another_text_of_its_line_is_refused(
    pair: Pair, other: int
) -> None:
    if "search_token_record" not in pair.stored:
        pytest.skip("schema 13 compares the numbers of documents")
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        for connection in (built, live):
            _ = connection.executescript(
                _THREE_TEXTS.format(release=pair.change.closed)
            )
        assert _refusal(built, live, pair.change) is None
        _ = built.execute(
            """UPDATE search_token_record SET document_id = (SELECT document + ? FROM place)
            WHERE word_id = (SELECT word FROM place)""",
            (other,),
        )
        assert _refusal(built, live, pair.change) == "live_release_rows_changed"
        built.rollback()
        live.rollback()


def test_a_line_of_releases_keeps_its_number(pair: Pair) -> None:
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        if "release_version" not in pair.stored:
            pytest.skip("schema 13 has no lines")
        # Why: both sides move, so every view still shows the rows it did.
        for table in ("release_version", "terminology_item"):
            assert built.execute(f"UPDATE {table} SET line = line + 90").rowcount > 0
        assert _refusal(built, live, pair.change) == "live_release_rows_changed"


@pytest.mark.parametrize("end", [None, "2026-01-02T00:00:00+00:00"])
def test_the_closed_release_ends_when_its_successor_starts(
    pair: Pair, end: str | None
) -> None:
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        changed = built.execute(
            "UPDATE source_release SET valid_to = ? WHERE id = ? AND valid_to IS NOT ?",
            (end, pair.change.closed, end),
        ).rowcount
        refusal = _refusal(built, live, pair.change)
    assert (changed, refusal) == (1, "live_release_rows_changed")


def test_every_added_release_has_its_record(pair: Pair) -> None:
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        for release in pair.change.added:
            changed = built.execute(
                "DELETE FROM source_release WHERE id = ?", (release,)
            ).rowcount
            refusal = _refusal(built, live, pair.change)
            built.rollback()
            assert (changed, refusal) == (1, "live_release_rows_changed")


def test_a_synonym_loses_its_pin_only_with_the_closed_release(pair: Pair) -> None:
    query = "SELECT entry_json FROM search_synonym"
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        [(pinned,)] = cast(list[tuple[str]], live.execute(query).fetchall())
        [(expected,)] = cast(list[tuple[str]], built.execute(query).fetchall())
        pin = f'"release_id":"{json.loads(pinned)["release_id"]}",'
        [wrong] = {pinned, pinned.replace(pin, "")} - {expected}
        _ = built.execute("UPDATE search_synonym SET entry_json = ?", (wrong,))
        assert _refusal(built, live, pair.change) == "live_release_rows_changed"


def test_a_live_supporting_workbook_keeps_its_release(pair: Pair) -> None:
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        [(roles,)] = cast(
            list[tuple[str]],
            live.execute(
                "SELECT value FROM build_metadata WHERE key = 'supporting_sources'"
            ).fetchall(),
        )
        [workbook] = cast(dict[str, str], json.loads(roles))
        for target in ("icd10-synthetic-v1", pair.change.successor):
            changed = built.execute(
                """UPDATE build_metadata SET value = json_set(value, ?, ?)
                WHERE key = 'supporting_sources'""",
                (f'$."{workbook}"', target),
            ).rowcount
            refusal = _refusal(built, live, pair.change)
            built.rollback()
            assert (changed, refusal) == (1, "live_release_rows_changed")


def test_a_missing_supporting_record_means_no_supporting_workbook(pair: Pair) -> None:
    drop = "DELETE FROM build_metadata WHERE key = 'supporting_sources'"
    with (
        closing(sqlite3.connect(pair.candidate / DATABASE_NAME)) as built,
        closing(sqlite3.connect(pair.live / DATABASE_NAME)) as live,
    ):
        assert built.execute(drop).rowcount == 1
        assert _refusal(built, live, pair.change) == "live_release_rows_changed"
        assert live.execute(drop).rowcount == 1
        assert _refusal(built, live, pair.change) is None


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
