"""A bundle stores a fact once and shows every release as if it were alone (#497)."""

import json
import re
import shutil
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from minos.domain.normalization import normalize_description
from minos.domain.reference import (
    ArtifactError,
    ConceptDescription,
    ReferenceNode,
    ReferenceRelation,
    SourceHeader,
)
from minos.domain.search import SearchHit, SearchRequest, prepare_query
from minos.http.app import create_app
from minos.ingest import reference_artifact
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest, SourceManifest
from minos.store import search, shared_records
from minos.store.artifact import DATABASE_NAME
from minos.store.query_budget import query_budget
from minos.store.reference import open_reference_bundle, read_artifact_manifest
from minos.store.reference_build import (
    finalize_reference,
    import_release,
    initialize_reference,
)
from minos.store.release_diff import compare_bundles
from minos.store.search_hydration import load_hits
from minos.store.shared_records import (
    begin_sharing,
    share_release,
    stage_release,
    validate_shared_records,
)
from minos.store.tree import MAX_CHILDREN, Hierarchy, tree_roots
from tests.integration.test_candidate_history import (
    _candidate,  # pyright: ignore[reportPrivateUsage]
    _live,  # pyright: ignore[reportPrivateUsage]
)

ROOT = Path(__file__).parents[2]
PRODUCTION = ROOT / "manifests/sources/reference-conditions-public-validation.json"
SHARED = DatasetManifest.model_validate_json(
    (ROOT / "manifests/sources/icd10-synthetic.json").read_bytes()
)
SOURCE = SHARED.sources[0]

type Edges = Sequence[tuple[int, int]]
type Release = tuple[Sequence[ReferenceNode], Edges]


def _coded(
    ordinal: int, code: str, text: str, *attributes: tuple[str, str]
) -> ReferenceNode:
    description = ConceptDescription(
        "pl", "preferred", text, normalize_description(text)
    )
    return ReferenceNode(
        ordinal, code, text, attributes, "classification", code, (description,)
    )


def _note(ordinal: int, text: str, *attributes: tuple[str, str]) -> ReferenceNode:
    return ReferenceNode(ordinal, "", text, attributes, "text", None)


def _source(
    number: int, nodes: Sequence[ReferenceNode], edges: Edges
) -> SourceManifest:
    start = datetime(2026, number, 1, tzinfo=UTC)
    expected = SOURCE.expected.model_copy(
        update={
            "nodes": len(nodes),
            "relations": len(edges),
            "concepts": sum(node.lookup_code is not None for node in nodes),
            "descriptions": sum(len(node.descriptions) for node in nodes),
        }
    )
    changes = {"release_id": f"v{number}", "valid_from": start, "expected": expected}
    return SOURCE.model_copy(update=changes)


@pytest.fixture
def connection() -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(":memory:", autocommit=True)) as opened:
        _ = opened.execute("PRAGMA foreign_keys=ON")
        _ = opened.execute("BEGIN")
        initialize_reference(opened, SHARED)
        begin_sharing(opened)
        yield opened


def _share(
    connection: sqlite3.Connection, *releases: Release, line: int = 1
) -> DatasetManifest:
    sources: list[SourceManifest] = []
    for number, (nodes, edges) in enumerate(releases, 1):
        source = _source(number + 3 * (line - 1), nodes, edges)
        relations = (ReferenceRelation(*edge, "contains") for edge in edges)
        stage_release(connection)
        import_release(connection, source, [SourceHeader((), ()), *nodes, *relations])
        share_release(connection, source.release_id, line, number)
        sources.append(source)
    return SHARED.model_copy(update={"sources": tuple(sources)})


def _all(connection: sqlite3.Connection, sql: str) -> list[tuple[object, ...]]:
    return cast(list[tuple[object, ...]], connection.execute(sql).fetchall())


def test_a_changed_fact_ends_and_a_returning_one_starts_again(
    connection: sqlite3.Connection,
) -> None:
    full: Release = ([_coded(1, "A", "Old"), _coded(2, "A.0", "Part")], [(1, 2)])
    _ = _share(
        connection,
        full,
        ([_coded(1, "A", "New")], []),
        ([_coded(1, "A", "New"), _coded(2, "A.0", "Part")], [(1, 2)]),
    )
    history = """SELECT lookup_code, introduced_by, ended_by, substr(valid_from, 1, 10),
        substr(valid_to, 1, 10) FROM terminology_record WHERE fact = '{}'
        ORDER BY lookup_code, introduced_by"""
    first, second, third = "2026-01-01", "2026-02-01", "2026-03-01"
    assert _all(connection, history.format("node")) == [
        ("A", "v1", "v2", first, second),
        ("A", "v2", None, second, None),
        ("A.0", "v1", "v2", first, second),
        ("A.0", "v3", None, third, None),
    ]
    assert _all(connection, history.format("relation")) == [
        ("A.0", "v1", "v2", first, second),
        ("A.0", "v3", None, third, None),
    ]
    assert _all(
        connection,
        """SELECT release_id, lookup_code, change FROM terminology_change
        WHERE fact = 'node' ORDER BY release_id, lookup_code""",
    ) == [
        ("v1", "A", "introduced"),
        ("v1", "A.0", "introduced"),
        ("v2", "A", "changed"),
        ("v2", "A.0", "ended"),
        ("v3", "A.0", "introduced"),
    ]


def test_an_added_line_moves_positions_but_stores_only_itself(
    connection: sqlite3.Connection,
) -> None:
    before = [_coded(1, "A", "Title"), _note(2, "Same"), _note(3, "Same")]
    after = [
        _coded(1, "A", "Title"),
        _note(2, "Added"),
        _note(3, "Same", ("EN", "First")),
        _note(4, "Same"),
    ]
    _ = _share(
        connection, (before, [(1, 2), (1, 3)]), (after, [(1, 2), (1, 3), (1, 4)])
    )
    assert _all(connection, "SELECT count(*) FROM node_record") == [(4,)]
    assert _all(
        connection,
        """SELECT release_id, detail, change FROM terminology_change
        WHERE release_id = 'v2' AND fact IN ('node', 'attribute')""",
    ) == [("v2", "", "introduced"), ("v2", "EN", "introduced")]
    assert _all(
        connection,
        """SELECT source_release_id, ordinal, source_text FROM reference_node
        ORDER BY source_release_id, ordinal""",
    ) == [
        ("v1", 1, "Title"),
        ("v1", 2, "Same"),
        ("v1", 3, "Same"),
        ("v2", 1, "Title"),
        ("v2", 2, "Added"),
        ("v2", 3, "Same"),
        ("v2", 4, "Same"),
    ]


def test_a_renamed_parent_keeps_its_children(connection: sqlite3.Connection) -> None:
    def release(title: str) -> Release:
        nodes = [_coded(1, "A", title), _coded(2, "A.0", "Part"), _note(3, "Note")]
        return nodes, [(1, 2), (2, 3)]

    _ = _share(connection, release("Old"), release("New"))
    changed = _all(
        connection,
        """SELECT fact, lookup_code, change FROM terminology_change
        WHERE release_id = 'v2' ORDER BY fact""",
    )
    assert changed == [("description", "A", "changed"), ("node", "A", "changed")]


def test_the_same_note_under_another_line_is_another_item(
    connection: sqlite3.Connection,
) -> None:
    before = [
        _coded(1, "A", "One"),
        _note(2, "Note"),
        _coded(3, "B", "Two"),
        _note(4, "Note"),
    ]
    after = [_coded(1, "A", "One"), _coded(2, "B", "Two"), _note(3, "Note")]
    _ = _share(connection, (before, [(1, 2), (3, 4)]), (after, [(2, 3)]))
    assert _all(
        connection,
        """SELECT fact, item_id, change FROM terminology_change
        WHERE release_id = 'v2' ORDER BY fact""",
    ) == [("node", 2, "ended"), ("relation", 2, "ended")]


def test_parentless_notes_do_not_crowd_out_the_roots(
    connection: sqlite3.Connection,
) -> None:
    notes = [_note(number, f"Note {number}") for number in range(1, MAX_CHILDREN + 1)]
    root = _coded(MAX_CHILDREN + 1, "A", "Title")
    manifest = _share(connection, ([*notes, root], []))
    _ = finalize_reference(connection)
    validate_shared_records(connection, manifest)
    listed = cast(
        list[dict[str, object]],
        tree_roots(connection, Hierarchy("v1", "v1"))["children"],
    )
    assert [child["code"] for child in listed] == ["A"]


def test_a_hit_shows_its_own_description_of_several_in_one_language(
    connection: sqlite3.Connection,
) -> None:
    texts = {"alternate": "Beta", "preferred": "Alfa", "translation": "Gamma"}
    line = ReferenceNode(
        1,
        "A",
        "Alfa",
        (("EN", "Gamma"),),
        "classification",
        "A",
        tuple(
            ConceptDescription("pl", kind, text, normalize_description(text))
            for kind, text in texts.items()
        ),
    )
    _ = _share(connection, ([line], []))
    _ = finalize_reference(connection)
    documents = cast(
        list[tuple[int, str]],
        connection.execute(
            "SELECT id, description_type FROM search_document"
        ).fetchall(),
    )
    hits = load_hits(
        connection,
        "v1",
        [(1, document, "exact_description") for document, _ in documents],
    )
    assert [hit.matched_text for hit in hits] == [texts[kind] for _, kind in documents]
    assert len(hits) == len(texts)


def test_a_release_the_records_do_not_reproduce_is_refused(
    connection: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    def wrong(
        rows: Iterator[tuple[int, str, str, str, str | None, int | None, str | None]],
    ) -> Iterator[tuple[int, bytes, str | None]]:
        for ordinal, *_ in rows:
            yield ordinal, bytes([ordinal]), f"X{ordinal}"

    monkeypatch.setattr(shared_records, "_identities", wrong)
    with pytest.raises(ArtifactError, match="do not reproduce a release: concept"):
        _ = _share(connection, ([_coded(1, "A", "Title")], []))


def test_a_relation_to_a_missing_line_is_refused(
    connection: sqlite3.Connection,
) -> None:
    with pytest.raises(ArtifactError, match="unresolved reference hierarchy"):
        _ = _share(connection, ([_coded(1, "A", "Title")], [(1, 2)]))


@pytest.mark.parametrize(
    ("change", "fault"),
    [
        ("UPDATE node_record SET to_version = 3 WHERE to_version = 2", "node_record"),
        ("UPDATE node_record SET source_text = 'New'", "node_record"),
        ("UPDATE attribute_record SET to_version = 3", "attribute_record"),
        ("UPDATE attribute_record SET source_text = 'x'", "attribute_record"),
        (
            """INSERT INTO relation_record SELECT parent_id, child_id, relation_type,
            2, to_version FROM relation_record""",
            "relation_record",
        ),
        ("UPDATE description_record SET to_version = 3", "description_record"),
        ("UPDATE search_document_record SET line = 9", "search_document_record"),
        ("UPDATE search_owner_item SET owner_id = item_id", "search_owner_item"),
    ],
)
def test_the_build_refuses_records_at_fault(
    connection: sqlite3.Connection, change: str, fault: str
) -> None:
    def release(title: str) -> Release:
        nodes = [
            _coded(1, "A", title, ("status", title)),
            _coded(2, "A.0", "Part"),
            _note(3, "Note"),
        ]
        return nodes, [(1, 2), (1, 3)]

    manifest = _share(connection, release("Old"), release("New"))
    _ = finalize_reference(connection)
    validate_shared_records(connection, manifest)
    assert connection.execute(change).rowcount > 0
    with pytest.raises(ArtifactError, match=f"inconsistent: {fault}"):
        validate_shared_records(connection, manifest)


def _described(text: str, *, marker: str, order: int, alternate: str) -> Release:
    """One line whose own row and EN attribute change while its names stay."""
    names = (
        ("pl", "preferred", text),
        ("pl", "alternate", alternate),
        ("en", "alternate", "Constant"),
        ("en", "translation", "English"),
    )
    attributes = [("ALPHA", "x"), ("EN", "English")]
    line = ReferenceNode(
        1,
        f"A{marker}",
        text,
        tuple(attributes[::order]),
        "classification",
        "A",
        tuple(
            ConceptDescription(language, kind, name, normalize_description(name))
            for language, kind, name in names
        ),
    )
    return [line], []


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE node_record SET source_text = 'Other' WHERE from_version = 2",
        """UPDATE attribute_record SET source_text = 'Other'
        WHERE name = 'EN' AND from_version = 2""",
        "DELETE FROM attribute_record WHERE name = 'EN'",
        "DELETE FROM attribute_record WHERE name = 'EN' AND from_version = 2",
        "UPDATE description_record SET source_text = 'x' WHERE description_type = 'alternate'",
        """UPDATE description_record SET to_version = 3
        WHERE description_type = 'alternate' AND from_version = 1""",
    ],
    ids=[
        "title-changes-within-a-name",
        "translation-changes-within-a-name",
        "no-translation",
        "translation-ends-within-a-name",
        "same-name-again",
        "two-names-at-once",
    ],
)
def test_the_build_refuses_a_name_that_its_line_does_not_give(
    connection: sqlite3.Connection, change: str
) -> None:
    manifest = _share(
        connection,
        _described("Name", marker="", order=1, alternate="First"),
        _described("Name", marker="*", order=-1, alternate="Second"),
        _described("Name", marker="*", order=-1, alternate="Second"),
    )
    _ = finalize_reference(connection)
    validate_shared_records(connection, manifest)
    for release, names in (("v1", ("First", "Name")), ("v2", ("Name", "Second"))):
        assert _all(
            connection,
            f"""SELECT source_text, normalized_text FROM concept_description
            WHERE source_release_id = '{release}' ORDER BY source_text""",
        ) == [(name, name.lower()) for name in ("Constant", "English", *names)]
    assert _all(
        connection,
        """SELECT description_type, count(*), count(source_text) FROM description_record
        GROUP BY description_type ORDER BY description_type""",
    ) == [("alternate", 3, 3), ("preferred", 1, 0), ("translation", 1, 0)]
    assert connection.execute(change).rowcount > 0
    with pytest.raises(ArtifactError, match="inconsistent: description_record"):
        validate_shared_records(connection, manifest)


def test_names_that_a_release_repeats_are_stored_once(
    connection: sqlite3.Connection,
) -> None:
    same = _described("Name", marker="", order=1, alternate="First")
    _ = _share(connection, same, same)
    assert _all(connection, "SELECT count(*) FROM description_record") == [(4,)]


@pytest.mark.parametrize(
    "change",
    [
        "source_text = 'x' WHERE description_type = 'preferred'",
        "source_text = NULL WHERE description_type = 'alternate'",
    ],
)
def test_a_name_is_stored_only_where_its_line_does_not_hold_it(
    connection: sqlite3.Connection, change: str
) -> None:
    _ = _share(connection, _described("Name", marker="", order=1, alternate="First"))
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _ = connection.execute(f"UPDATE description_record SET {change}")


@pytest.mark.parametrize("kind", ["preferred", "translation"])
def test_a_name_that_is_not_the_text_of_its_line_is_refused(
    connection: sqlite3.Connection, kind: str
) -> None:
    nodes, edges = _described("Name", marker="", order=1, alternate="First")
    other = "Differs"
    names = tuple(
        ConceptDescription(
            item.language, item.description_type, other, normalize_description(other)
        )
        if item.description_type == kind
        else item
        for item in nodes[0].descriptions
    )
    line = replace(nodes[0], descriptions=names)
    with pytest.raises(ArtifactError, match="a release: concept_description"):
        _ = _share(connection, ([line], edges))


@pytest.mark.parametrize(
    "change",
    [
        """INSERT INTO relation_record SELECT gone.id, kept.id, 'contains', 2, 1000000
        FROM terminology_item AS gone, terminology_item AS kept
        WHERE gone.lookup_code = 'B' AND kept.lookup_code = 'A'""",
        """INSERT INTO relation_record SELECT kept.id, gone.id, 'is_a', 2, 1000000
        FROM terminology_item AS gone, terminology_item AS kept
        WHERE gone.lookup_code = 'B' AND kept.lookup_code = 'A'""",
        """INSERT INTO node_record SELECT id, 2, 1000000, 'range', 'B', 'Back'
        FROM terminology_item WHERE lookup_code = 'B'""",
        """INSERT INTO attribute_record SELECT id, 'status', 2, 1000000, 1, 'Back'
        FROM terminology_item WHERE lookup_code = 'B'""",
        """INSERT INTO description_record
        SELECT id, 'en', 'alternate', 2, 1000000, 'Back'
        FROM terminology_item WHERE lookup_code = 'B'""",
        """INSERT INTO attribute_record SELECT id, 'status', 3, 1000000, 1, 'Later'
        FROM terminology_item WHERE lookup_code = 'A'""",
        """INSERT INTO attribute_record SELECT id, 'status', 2, 3, 1, 'Later'
        FROM terminology_item WHERE lookup_code = 'A'""",
    ],
    ids=[
        "parent",
        "child",
        "node",
        "attribute",
        "description",
        "opens-in-no-release",
        "ends-in-no-release",
    ],
)
def test_the_build_refuses_a_record_that_no_view_shows(
    connection: sqlite3.Connection, change: str
) -> None:
    both = [_coded(1, "A", "Kept"), _coded(2, "B", "Gone")]
    manifest = _share(connection, (both, []), ([_coded(1, "A", "Kept")], []))
    other: Release = ([_coded(1, "Z", "Other dictionary")], [])
    _ = _share(connection, other, other, other, line=2)
    _ = finalize_reference(connection)
    validate_shared_records(connection, manifest)
    assert connection.execute(change).rowcount == 1
    with pytest.raises(ArtifactError, match="inconsistent: terminology_record"):
        validate_shared_records(connection, manifest)


@pytest.mark.parametrize(
    ("parent", "child", "kind", "to_version"),
    [("Z", "A", "contains", 1000000), ("A", "Z", "is_a", 2)],
    ids=["hides-a-top-line", "ended"],
)
def test_the_build_refuses_a_relation_between_dictionaries(
    connection: sqlite3.Connection,
    parent: str,
    child: str,
    kind: str,
    to_version: int,
) -> None:
    ours: Release = ([_coded(1, "A", "Title")], [])
    manifest = _share(connection, ours, ours)
    other: Release = ([_coded(1, "Z", "Other dictionary")], [])
    _ = _share(connection, other, other, line=2)
    _ = finalize_reference(connection)
    validate_shared_records(connection, manifest)
    added = connection.execute(
        """INSERT INTO relation_record SELECT parent.id, child.id, ?, 1, ?
        FROM terminology_item AS parent, terminology_item AS child
        WHERE parent.lookup_code = ? AND child.lookup_code = ?""",
        (kind, to_version, parent, child),
    )
    assert added.rowcount == 1
    with pytest.raises(ArtifactError, match="inconsistent: relation_record"):
        validate_shared_records(connection, manifest)


def test_the_build_refuses_a_line_placed_in_another_dictionary(
    connection: sqlite3.Connection,
) -> None:
    nodes = [
        _coded(1, "A", "Title"),
        ReferenceNode(2, "", "Box", (), "container", None),
    ]
    manifest = _share(connection, (nodes, [(1, 2)]))
    _ = finalize_reference(connection)
    validate_shared_records(connection, manifest)
    _ = connection.execute(
        "UPDATE terminology_item SET line = 2 WHERE lookup_code IS NULL"
    )
    with pytest.raises(ArtifactError, match="inconsistent: node_position"):
        validate_shared_records(connection, manifest)


def test_the_build_refuses_a_release_that_misses_its_reviewed_counts(
    connection: sqlite3.Connection,
) -> None:
    manifest = _share(connection, ([_coded(1, "A", "Title")], []))
    _ = connection.execute("DELETE FROM description_record")
    with pytest.raises(ArtifactError, match="lost rows of a release"):
        validate_shared_records(connection, manifest)


def test_lines_run_from_the_oldest_release_and_workbooks_follow_their_catalog() -> None:
    def source(
        name: str, origin: str, day: int | None, fetched: int, **more: object
    ) -> SourceManifest:
        start = None if day is None else datetime(2026, 1, day, tzinfo=UTC)
        return SOURCE.model_copy(
            update={
                "release_id": name,
                "system": "icd9-pl",
                "origin": origin,
                "valid_from": start,
                "fetched_at": datetime(2026, 6, fetched, tzinfo=UTC),
                **more,
            }
        )

    sources = (
        source("czs-new", "czs", 20, 1),
        source("czs-between", "czs", 10, 9),
        source("czs-first", "czs", None, 5),
        source("nfz-new", "nfz-workbook", None, 1, context_for="czs-new"),
        source("nfz-first", "nfz-workbook", None, 9, context_for="czs-first"),
    )
    lines = SHARED.model_copy(update={"sources": sources}).release_lines()
    assert [[item.release_id for item in line] for line in lines] == [
        ["czs-first", "czs-between", "czs-new"],
        ["nfz-first", "nfz-new"],
    ]


@pytest.fixture(scope="module")
def bundles(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Two releases of ICD-9, its workbook and ICD-10, with acts and without."""
    root = tmp_path_factory.mktemp("shared-records")
    dataset = read_artifact_manifest(_live(root)).dataset
    for system in ("icd9-pl", "icd10-pl"):
        dataset = _candidate(root, dataset, system)
    plain = SHARED.model_copy(update={"sources": dataset.sources})
    built = {"full": dataset, "again": dataset, "plain": plain}
    for name, manifest in built.items():
        _ = build_reference_artifact(manifest, root, root / name)
    return {name: root / name for name in built}


@pytest.fixture(scope="module")
def alone(
    bundles: dict[str, Path], tmp_path_factory: pytest.TempPathFactory
) -> dict[str, Path]:
    """Each release in a bundle of its own, with only the workbook it needs."""
    root = tmp_path_factory.mktemp("alone")
    sources = read_artifact_manifest(bundles["plain"]).dataset.sources
    built: dict[str, Path] = {}
    for source in _canonical(bundles["plain"]):
        kept = tuple(
            item
            for item in sources
            if source.release_id in (item.release_id, item.context_for)
        )
        bundle = root / source.release_id
        manifest = SHARED.model_copy(update={"sources": kept})
        _ = build_reference_artifact(manifest, bundles["plain"].parent, bundle)
        built |= {item.release_id: bundle for item in kept}
    return built


def test_shared_records_are_fewer_rows_with_identical_bytes(
    bundles: dict[str, Path],
) -> None:
    first, second = (
        read_artifact_manifest(bundles[name]) for name in ("full", "again")
    )
    assert first.database_sha256 == second.database_sha256
    assert len(first.dataset.sources) == 7
    assert first.row_counts["node_record"] < first.row_counts["reference_node"]


@pytest.mark.parametrize("bundle", ["full", "plain"])
def test_every_release_shows_the_rows_it_has_alone(
    bundles: dict[str, Path], alone: dict[str, Path], bundle: str
) -> None:
    columns = {
        "reference_node": "ordinal, source_code, source_text, kind",
        "reference_node_attribute": "node_ordinal, source_order, name, source_text",
        "reference_relation": "parent_ordinal, child_ordinal, relation_type",
        "concept": "node_ordinal, lookup_code",
        "concept_description": "node_ordinal, language, description_type, source_text, normalized_text",
    }
    shown: set[str] = set()
    with closing(sqlite3.connect(bundles[bundle] / DATABASE_NAME)) as together:
        for release, path in alone.items():
            with closing(sqlite3.connect(path / DATABASE_NAME)) as own:
                for table, names in columns.items():
                    query = f"""SELECT {names} FROM {table}
                        WHERE source_release_id = '{release}' ORDER BY {names}"""
                    rows = _all(own, query)
                    shown |= {table} if rows else set()
                    assert _all(together, query) == rows, (release, table)
    assert shown == columns.keys()


def test_the_build_refuses_a_condition_code_linked_to_a_missing_line(
    bundles: dict[str, Path], tmp_path: Path
) -> None:
    manifest = read_artifact_manifest(bundles["full"]).dataset
    database = shutil.copy(bundles["full"] / DATABASE_NAME, tmp_path)
    with closing(sqlite3.connect(database)) as connection:
        validate_shared_records(connection, manifest)
        moved = connection.execute(
            """UPDATE characteristics_code_record SET reference_node = 999
            WHERE reference_node IS NOT NULL"""
        )
        assert moved.rowcount > 0
        with pytest.raises(ArtifactError, match="inconsistent: characteristics_code"):
            validate_shared_records(connection, manifest)


def test_the_build_checks_its_shared_records_before_it_publishes(
    bundles: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def overlapping(connection: sqlite3.Connection) -> dict[str, int]:
        counts = finalize_reference(connection)
        reopened = connection.execute(
            "UPDATE node_record SET to_version = 1000000 WHERE to_version = 2"
        )
        assert reopened.rowcount > 0
        return counts

    manifest = read_artifact_manifest(bundles["full"]).dataset
    monkeypatch.setattr(reference_artifact, "finalize_reference", overlapping)
    with pytest.raises(ArtifactError, match="inconsistent: node_record"):
        _ = build_reference_artifact(
            manifest, bundles["full"].parent, tmp_path / "bundle"
        )
    assert list(tmp_path.iterdir()) == []


type Request = tuple[str, dict[str, object] | None]


def _requests(bundle: Path, newest: set[str]) -> Iterator[Request]:
    """Every tree node and code of every release, and searches over both languages."""
    with open_reference_bundle(bundle) as (connection, manifest):
        for source in manifest.dataset.sources:
            release, system = source.release_id, source.system
            ordinals = connection.execute(
                "SELECT ordinal FROM reference_node WHERE source_release_id = ?",
                (release,),
            )
            for (ordinal,) in cast("list[tuple[int]]", [(0,), *ordinals]):
                yield f"/api/v1/tree/{release}/{ordinal}", None
            codes = connection.execute(
                "SELECT lookup_code FROM concept WHERE source_release_id = ?",
                (release,),
            )
            for (code,) in cast("list[tuple[str]]", codes.fetchall()):
                yield f"/api/v1/concepts/{system}/{release}/{code}", None
                # Why: a page without a date shows the release that has not ended.
                if release in newest:
                    page = system.removesuffix("-pl").replace("icd", "icd-")
                    yield f"/slowniki/{page}/{code}", None
            if source.context_for is not None:
                continue
            words = connection.execute(
                """SELECT DISTINCT word, language FROM search_token
                WHERE source_release_id = ? ORDER BY word, language LIMIT 40""",
                (release,),
            )
            for query, language in cast("list[tuple[str, str]]", words.fetchall()):
                if len(query) > 2:
                    body: dict[str, object] = {
                        "system": system,
                        "query": query,
                        "release_id": release,
                        "language": language,
                        "limit": 20,
                    }
                    yield "/api/v1/search", body


def _answers(bundle: Path, requests: list[Request]) -> Iterator[tuple[str, int, str]]:
    manifest = read_artifact_manifest(bundle)
    with TestClient(create_app(bundle)) as client:
        identity = cast(
            str,
            client.get("/api/v1/releases").json()["dataset_id"],
        )
        for path, body in requests:
            answer = client.get(path) if body is None else client.post(path, json=body)
            text = answer.text.replace(manifest.database_sha256, "database")
            # Why: this footer line names every dictionary of the bundle, not the release shown.
            text, footers = re.subn(r">Dane: ICD-[^<]+</a>", ">Dane</a>", text)
            assert footers == path.startswith("/slowniki/"), path
            yield path, answer.status_code, text.replace(identity, "dataset")


def test_every_release_answers_as_it_does_alone(
    bundles: dict[str, Path], alone: dict[str, Path]
) -> None:
    canonical = _canonical(bundles["plain"])
    newest = {item.release_id for item in canonical if item.valid_to is None}
    assert 0 < len(newest) < len(canonical)
    for source in canonical:
        own = alone[source.release_id]
        requests = list(_requests(own, newest))
        expected = list(_answers(own, requests))
        found = [text for path, _, text in expected if path == "/api/v1/search"]
        assert found
        assert not [text for text in found if '"results":[{' not in text]
        answered = {path.split("/")[-2] for path, code, _ in expected if code == 200}
        assert source.release_id in answered
        given = list(_answers(bundles["plain"], requests))
        assert given == expected, source.release_id


@pytest.mark.parametrize(
    ("text", "index", "filename"),
    [
        ("arian", "auto", "search_substring.sql"),
        ("róbn", "auto", "search_substring.sql"),
        ("ruga kategoria prób", "auto", "search_substring.sql"),
        ("zolc probna", "auto", "search_folded.sql"),
        ("probna", "auto", "search_folded.sql"),
        ("prob", "auto", "search_folded.sql"),
        ("wariant", "portable", "search_portable.sql"),
        ("próbn", "portable", "search_portable.sql"),
        ("E11", "portable", "search_portable.sql"),
    ],
    ids=[
        "fragment",
        "fragment-ranked-by-code",
        "whole-middle-word",
        "folded-words",
        "folded",
        "folded-ranked-by-code",
        "word",
        "prefix",
        "code",
    ],
)
def test_each_search_stage_finds_in_a_release_what_it_finds_there_alone(
    bundles: dict[str, Path],
    alone: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    index: Literal["auto", "portable"],
    filename: str,
) -> None:
    stages: list[tuple[str, list[tuple[object, ...]]]] = []
    stage_rows = search.stage_rows

    def recorded(
        connection: sqlite3.Connection,
        name: str,
        parameters: Mapping[str, object],
        *,
        cap: int | None = None,
    ) -> list[tuple[int, int]]:
        rows = stage_rows(connection, name, parameters, cap=cap)
        named = """SELECT node_ordinal, language, description_type FROM search_document
            WHERE source_release_id = ? AND id = ?"""
        stages.append(
            (
                name,
                [
                    (
                        line,
                        connection.execute(
                            named, (parameters["release_id"], found)
                        ).fetchone(),
                    )
                    for line, found in rows
                ],
            )
        )
        return rows

    def answers(bundle: Path, release: str) -> tuple[list[object], list[SearchHit]]:
        stages.clear()
        request = SearchRequest(
            "icd10-pl", prepare_query(text), release_id=release, index=index
        )
        with open_reference_bundle(bundle) as (connection, _):
            hits = search.search_reference(connection, request).hits
        return [*stages], [*hits]

    monkeypatch.setattr(search, "stage_rows", recorded)
    filled = False
    for source in _canonical(bundles["plain"]):
        if source.system != "icd10-pl":
            continue
        expected = answers(alone[source.release_id], source.release_id)
        if filename == "search_portable.sql":
            filled |= "prefix_tokens" in {hit.match_type for hit in expected[1]}
        else:
            filled |= any(rows for name, rows in stages if name == filename)
        assert answers(bundles["plain"], source.release_id) == expected
    assert filled


def test_the_portable_index_ranks_the_lines_of_its_own_release(
    connection: sqlite3.Connection,
) -> None:
    lines = [
        _coded(1, "X1", "Broad"),
        _coded(2, "E", "Other"),
        _note(3, "Broad"),
        _coded(4, "D", "More broad"),
        _coded(5, "A10", "Broad"),
        _coded(6, "B10", "Broad"),
        _coded(7, "C", "Broad"),
        _coded(8, "F", "Broad"),
    ]
    earlier = [_coded(line.ordinal, f"X{line.ordinal}", "Broad") for line in lines]
    _ = _share(connection, (earlier, []), (lines, [(2, 3)]))
    _ = finalize_reference(connection)
    parameters: dict[str, object] = {
        "release_id": "v2",
        "language": "pl",
        "text": "broad",
        "code_like": 0,
        "code_key": "",
        "code_upper": "",
        "ranges": json.dumps([{"lower": "broad", "upper": "broae", "prefix": True}]),
        "excluded": "[8]",
        "supplementary_prefix": "X",
        "jgp_counts": json.dumps({"B10": 5, "A10": 1}),
        "row_limit": 20,
    }
    rows = search.stage_rows(connection, "search_portable.sql", parameters)
    codes = {line.ordinal: line.lookup_code for line in lines}
    assert [codes[ordinal] for ordinal, _ in rows] == [
        "C",
        "B10",
        "A10",
        "D",
        "E",
        "X1",
    ]


def _broad_notes(release: str) -> str:
    """5000 more texts with one word on the first line of a release."""
    added = """CREATE TEMP TABLE added AS
        WITH RECURSIVE number(n) AS (
            VALUES (1) UNION ALL SELECT n + 1 FROM number WHERE n < 5000)
        SELECT (SELECT max(id) FROM search_document_record) + n AS id FROM number;"""
    return f"""{added}
        CREATE TEMP TABLE place AS SELECT version.line, version.version, position.item_id
        FROM release_version AS version
        JOIN node_position AS position ON position.version_id = version.id
        JOIN terminology_item AS item ON item.id = position.item_id
        WHERE version.release_id = '{release}' AND item.lookup_code IS NOT NULL
        ORDER BY position.ordinal LIMIT 1;
        INSERT INTO search_document_record SELECT id, line, item_id, version, 1000000,
            'pl', 'context', NULL, 'broad', NULL FROM added, place;
        INSERT INTO search_word_record SELECT (SELECT max(id) FROM search_word_record) + 1,
            line, 'pl', 'broad', 5, version, 1000000, 0 FROM place;
        INSERT INTO search_token_record
        SELECT (SELECT max(id) FROM search_word_record), id FROM added;
        INSERT OR IGNORE INTO search_life
        SELECT line, 'pl', version, 1000000 FROM place;"""  # nosec B608


def test_a_broad_portable_search_costs_the_same_beside_other_releases(
    bundles: dict[str, Path], alone: dict[str, Path], tmp_path: Path
) -> None:
    release = next(
        source.release_id
        for source in _canonical(bundles["plain"])
        if source.system == "icd10-pl"
    )
    request = SearchRequest(
        "icd10-pl", prepare_query("broad"), release, index="portable"
    )
    found: dict[str, tuple[SearchHit, ...]] = {}
    operations: dict[str, int] = {}
    for name, bundle in {"alone": alone[release], "beside": bundles["plain"]}.items():
        database = shutil.copy(bundle / DATABASE_NAME, tmp_path / name)
        with closing(sqlite3.connect(database)) as connection:
            _ = connection.executescript(_broad_notes(release))
            with query_budget(connection) as budget:
                found[name] = search.search_reference(connection, request).hits
            operations[name] = budget.operations
    assert found["alone"]
    assert found["beside"] == found["alone"]
    assert operations["beside"] <= operations["alone"] * 1.15


def _canonical(bundle: Path) -> list[SourceManifest]:
    sources = read_artifact_manifest(bundle).dataset.sources
    return [source for source in sources if source.context_for is None]


@pytest.mark.parametrize("system", ["icd9-pl", "icd10-pl"])
def test_two_releases_compare_as_they_do_from_bundles_of_their_own(
    bundles: dict[str, Path], alone: dict[str, Path], system: str
) -> None:
    old, new = (
        item.release_id for item in _canonical(bundles["full"]) if item.system == system
    )
    pair = (f"terminology:{old}:{new}",)
    expected = compare_bundles(alone[old], alone[new], pair).changes
    assert expected
    assert compare_bundles(bundles["plain"], bundles["plain"], pair).changes == expected


def test_a_manifest_names_shared_records_only_beside_stored_indexes() -> None:
    raw = cast("dict[str, object]", json.loads(PRODUCTION.read_bytes()))
    with pytest.raises(ValidationError, match="extend a stored name index dataset"):
        _ = DatasetManifest.model_validate_json(json.dumps({**raw, "name_index": None}))
