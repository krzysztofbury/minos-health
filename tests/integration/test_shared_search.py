"""Search finds the same rows whether releases copy or share their documents (#497)."""

import json
import sqlite3
from array import array
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing
from datetime import UTC, datetime
from itertools import permutations
from typing import cast

import pytest

from minos.domain.morphology import PolishMorphology
from minos.domain.normalization import normalize_description
from minos.domain.reference import (
    ArtifactError,
    ConceptDescription,
    ReferenceNode,
    ReferenceRelation,
    SourceHeader,
)
from minos.domain.search import (
    IndexMode,
    SearchHit,
    SearchRequest,
    fold_polish,
    prepare_query,
)
from minos.http.reference import ReferencePool
from minos.ingest.reference_manifest import DatasetManifest, SourceManifest
from minos.store import name_dictionary, search, search_records_build
from minos.store.artifact import DATABASE_NAME
from minos.store.bundle_cache import BundleCache
from minos.store.query_budget import query_budget
from minos.store.reference import read_artifact_manifest
from minos.store.reference_build import (
    finalize_reference,
    import_release,
    initialize_reference,
    release_sql,
)
from minos.store.shared_records import (
    begin_sharing,
    end_sharing,
    share_release,
    stage_release,
    validate_shared_records,
)
from tests.integration.test_candidate_history import (
    _live,  # pyright: ignore[reportPrivateUsage]
)
from tests.integration.test_name_index import (
    _altered,  # pyright: ignore[reportPrivateUsage]
)
from tests.integration.test_shared_records import SHARED, SOURCE

COPIED = SHARED.model_copy(update={"record_storage": None, "name_index": "stored"})
COUNTS = {"D10": 7, "A": 2, "C": 5, "G": 9}
SEARCH_TABLES = {
    "search_document": "node_ordinal, language, description_type, attribute_name, normalized_text, folded_text",
    "search_owner": "{document}, concept_ordinal",
    "search_word": "language, word, characters",
    "search_token": "language, word, {document}",
    "search_word_lemma": "language, lemma, word",
    "search_word_folded": "language, folded, word",
}
NAMED = """(SELECT json_array(node_ordinal, language, description_type)
    FROM search_document AS named WHERE named.id = document_id
    AND named.source_release_id = {0}.source_release_id)"""

type Event = SourceHeader | ReferenceNode | ReferenceRelation
type Line = tuple[str, str, str, dict[str, str]]


def _code(code: str, text: str, above: str = "", **more: str) -> Line:
    return code, text, above, more


def _note(text: str, above: str = "", **more: str) -> Line:
    return "", text, above, more


FIRST: tuple[Line, ...] = (
    _code("A", "Zapalenie płuc", en="Pneumonia of lung"),
    _code("A.0", "Zapalenie płuc wirusowe", "A"),
    _note("Obejmuje zapalenie oskrzeli", "A", EN="Includes bronchitis"),
    _note("Zapalenie krtani", "A", EN="Laryngitis"),
    _note("Zapalenie gardła", "A"),
    _code("B", "Złamanie żebra"),
    _note("Inne zapalenie stawu", "B"),
    _note("Zapalenie stawu", "B"),
    _code("X1", "Zapalenie dodatkowe", EN="Not searched"),
    _code("C", "Ostre zapalenie płuc"),
    _note("Zapalenie płuc ostre", "C"),
    _note("Zapalenie bez kodu"),
    _code("E12", "Nerka", alternate="Nerka"),
    _code("F", "Zapalenie bezbólowe", en="Złamanie żebra"),
    _code("G", "Zapalenie bez gorączki"),
    _code("H", "Złamanie kości żebra", alternate="Zapalenie kości żebra"),
    _code("I", "Złamanie żebra"),
)
SECOND: tuple[Line, ...] = (
    _code("D10", "Zapalenie nerek"),
    _code("D11", "Zapalenie nerki lewej", "D10"),
    _code("A", "Zapalenie płuc", en="Inflammation of lung"),
    _note("Zapalenie gardła", "A"),
    _note("Zapalenie krtani", "A", EN="Laryngitis"),
    _note("Obejmuje zapalenie oskrzeli", "A", EN="Covers bronchitis"),
    _note("Obrzęk krtani", "A"),
    _code("A.0", "Zapalenie płuc grypowe", "A", en="Influenzal pneumonia"),
    _code("B", "Pęknięcie żebra"),
    _note("Zapalenie stawu", "B"),
    _note("Inne zapalenie stawu", "B"),
    _code("X1", "Zapalenie dodatkowe", EN="Not searched"),
    _code("G", "Zapalenie bez gorączki"),
    _code("E12", "Nerka", alternate="Nerka"),
)
RELEASES = {"v1": FIRST, "v2": SECOND, "v3": (*FIRST, _code("K", "Zapalenie kłębków"))}
QUERIES = (
    "zapalenie",
    "zapale",
    "stawu",
    "zapalenie płuc",
    "zapalenie bez",
    "złamanie żebra",
    "pęknięcie żebra",
    "ostre zapalenie",
    "zapalenia",
    "zapaleniem płucach",
    "zapaleniem płucami wirusowymi",
    "złamaniem żeber",
    "palenie",
    "palenie bez",
    "alenie bez gor",
    "ostr",
    "nerka",
    "zebra",
    "zlaman zebra",
    "zlamanie kosci zebra",
    "zlamanie nerka zebra",
    "zlaman kosci zebra",
    "zapalenie goraczki be",
    "peknieciem zebrami",
    "a.0",
    "d1",
    "d10",
    "e1",
    "x1",
    "krtanx",
    "złamanix",
)
ENGLISH = (
    "złamanie żebra",
    "laryngitis",
    "bronchitis",
    "lung",
    "e12",
    "a.0",
    "ryngit",
    "pneumoni",
)


def _source(number: int, lines: Sequence[Line]) -> tuple[SourceManifest, list[Event]]:
    ordinals: dict[str, int] = {}
    nodes: list[ReferenceNode] = []
    relations: list[ReferenceRelation] = []
    for ordinal, (code, text, above, more) in enumerate(lines, 1):
        # Why: every parser takes a translation from the line's EN attribute.
        attributes = tuple(("EN", more[name]) for name in more if name in ("EN", "en"))
        descriptions = [("pl", "preferred", text)] if code else []
        if "alternate" in more:
            descriptions.append(("pl", "alternate", more["alternate"]))
        if "en" in more:
            descriptions.append(("en", "translation", more["en"]))
        nodes.append(
            ReferenceNode(
                ordinal,
                code,
                text,
                attributes,
                "classification" if code else "text",
                code or None,
                tuple(
                    ConceptDescription(
                        language,
                        kind,
                        value,
                        normalize_description(value),
                    )
                    for language, kind, value in descriptions
                ),
            )
        )
        if above:
            relations.append(ReferenceRelation(ordinals[above], ordinal, "contains"))
        if code:
            ordinals[code] = ordinal
    expected = SOURCE.expected.model_copy(
        update={
            "nodes": len(nodes),
            "relations": len(relations),
            "concepts": len(ordinals),
            "descriptions": sum(len(node.descriptions) for node in nodes),
        }
    )
    changes: dict[str, object] = {
        "release_id": f"v{number}",
        # Why: only ICD-11 has supplementary codes, which follow every other code.
        "system": "icd11-pl",
        "valid_from": datetime(2026, number, 1, tzinfo=UTC),
        "expected": expected,
    }
    events: list[Event] = [SourceHeader((), ()), *nodes, *relations]
    return SOURCE.model_copy(update=changes), events


def _stored(
    manifest: DatasetManifest, releases: Mapping[str, Sequence[Line]]
) -> tuple[sqlite3.Connection, DatasetManifest]:
    connection = sqlite3.connect(":memory:", autocommit=True)
    _ = connection.execute("PRAGMA foreign_keys=ON")
    _ = connection.execute("BEGIN")
    shared = manifest.record_storage is not None
    initialize_reference(connection, manifest)
    if shared:
        begin_sharing(connection)
    sources: list[SourceManifest] = []
    for number, lines in enumerate(releases.values(), 1):
        source, events = _source(number, lines)
        if shared:
            stage_release(connection)
        import_release(connection, source, events)
        if shared:
            share_release(connection, source.release_id, 1, number)
        sources.append(source)
    if shared:
        end_sharing(connection)
    _ = finalize_reference(connection)
    complete = manifest.model_copy(update={"sources": tuple(sources)})
    if shared:
        validate_shared_records(connection, complete)
    return connection, complete


@pytest.fixture(scope="module")
def formats() -> Iterator[dict[str, sqlite3.Connection]]:
    copied, _ = _stored(COPIED, RELEASES)
    shared, _ = _stored(SHARED, RELEASES)
    with closing(copied), closing(shared):
        yield {"copied": copied, "shared": shared}


def _search_rows(
    connection: sqlite3.Connection, table: str, release: str
) -> list[tuple[object, ...]]:
    columns = SEARCH_TABLES[table].format(document=NAMED.format(table))
    return sorted(
        cast(
            list[tuple[object, ...]],
            connection.execute(
                f"SELECT {columns} FROM {table} WHERE source_release_id = ?", (release,)
            ).fetchall(),
        ),
        key=repr,
    )


@pytest.mark.parametrize("table", SEARCH_TABLES)
def test_every_release_shows_the_search_rows_it_had_as_a_copy(
    formats: dict[str, sqlite3.Connection], table: str
) -> None:
    for release in RELEASES:
        rows = _search_rows(formats["copied"], table, release)
        assert rows
        assert _search_rows(formats["shared"], table, release) == rows, release


def _names(
    connection: sqlite3.Connection, release: str
) -> dict[int, tuple[object, ...]]:
    rows = connection.execute(
        """SELECT id, node_ordinal, language, description_type FROM search_document
        WHERE source_release_id = ?""",
        (release,),
    ).fetchall()
    return {
        row[0]: row[1:] for row in cast(list[tuple[int, *tuple[object, ...]]], rows)
    }


def _statements(
    connection: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> tuple[dict[tuple[str, ...], object], dict[str, int]]:
    """Every search's hits and the rows of each statement, documents by name."""
    names = {release: _names(connection, release) for release in RELEASES}
    run = search._rows  # pyright: ignore[reportPrivateUsage]
    found: dict[tuple[str, ...], object] = {}
    filled: dict[str, int] = {}
    steps: list[object] = []

    def recorded(
        opened: sqlite3.Connection, filename: str, parameters: Mapping[str, object]
    ) -> list[tuple[int, ...]]:
        rows = cast(list[tuple[int, ...]], run(opened, filename, parameters))
        release = cast(str, parameters["release_id"])
        filled[filename] = filled.get(filename, 0) + sum(any(row) for row in rows)
        steps.append(
            (
                filename,
                [
                    (row[0], names[release][row[1]]) if len(row) == 2 else row
                    for row in rows
                ],
            )
        )
        return rows

    def counts(*_: object) -> tuple[dict[str, int], None]:
        return COUNTS, None

    analyzer = PolishMorphology()
    with monkeypatch.context() as patched:
        patched.setattr(search, "_rows", recorded)
        patched.setattr(search, "membership_counts", counts)
        for release in RELEASES:
            for language, queries in (("pl", QUERIES), ("en", ENGLISH)):
                for index in cast(tuple[IndexMode, ...], ("auto", "portable")):
                    for text in queries:
                        for limit in (2, 20):
                            steps.clear()
                            request = SearchRequest(
                                "icd11-pl",
                                prepare_query(text, language=language),
                                release,
                                language=language,
                                limit=limit,
                                index=index,
                            )
                            answer = search.search_reference(
                                connection, request, analyzer=analyzer
                            )
                            found[release, language, index, text, str(limit)] = (
                                answer,
                                [*steps],
                            )
    return found, filled


def test_every_search_statement_finds_the_same_rows_in_both_formats(
    formats: dict[str, sqlite3.Connection], monkeypatch: pytest.MonkeyPatch
) -> None:
    copied, filled = _statements(formats["copied"], monkeypatch)
    shared, _ = _statements(formats["shared"], monkeypatch)
    assert filled.keys() == {
        "search_exact_code.sql",
        "search_exact_description.sql",
        "search_folded.sql",
        "search_folded_frequency.sql",
        "search_fts.sql",
        "search_morphology.sql",
        "search_morphology_frequency.sql",
        "search_portable.sql",
        "search_spelling.sql",
        "search_substring.sql",
        "search_token_frequency.sql",
    }
    assert min(filled.values()) > 0, filled
    assert [key for key in copied if shared[key] != copied[key]] == []


def _direct(
    connection: sqlite3.Connection, release: str, language: str, text: str
) -> Iterator[tuple[str, dict[str, object]]]:
    """Every statement for one query, also those a search would not have reached."""
    request = SearchRequest(
        "icd11-pl", prepare_query(text, language=language), release, language=language
    )
    analyzer = PolishMorphology()
    tokens = tuple(dict.fromkeys(request.query.tokens))
    base: dict[str, object] = {
        **search._parameters(request),  # pyright: ignore[reportPrivateUsage]
        "jgp_counts": json.dumps(COUNTS),
        "folded_ranges": search._folded_ranges(request, analyzer),  # pyright: ignore[reportPrivateUsage]
        "folded_text": fold_polish(request.query.effective_text),
        "driver_word": "",
    }
    for cap in (1, 5000):
        for position, token in enumerate(tokens):
            counted = base | {"cap": cap, "word": token, "position": position}
            yield "search_token_frequency.sql", counted
            yield "search_folded_frequency.sql", counted
            forms = json.dumps(analyzer.variants(token))
            yield "search_morphology_frequency.sql", counted | {"alternatives": forms}
    lengths = {"shortest": len(text) - 2, "longest": len(text) + 2}
    for limit in (2, 1000):
        yield "search_spelling.sql", base | lengths | {"row_limit": limit}
    [(lines,)] = cast(
        list[tuple[int]],
        connection.execute(
            "SELECT max(ordinal) FROM reference_node WHERE source_release_id = ?",
            (release,),
        ).fetchall(),
    )
    for excluded in ([], [*range(2, lines, 3)]):
        for limit in (1, 3, 50):
            page = base | {"excluded": json.dumps(excluded), "row_limit": limit}
            yield "search_exact_code.sql", page
            yield "search_exact_description.sql", page
            yield "search_fts.sql", page
            yield "search_portable.sql", page
            for word in ("", *tokens):
                yield "search_substring.sql", page | {"driver_word": word}
            for order in permutations(range(len(tokens))):
                forms = json.dumps([analyzer.variants(tokens[item]) for item in order])
                yield "search_morphology.sql", page | {"variants": forms}
                positions = {
                    "folded_positions": json.dumps(order),
                    "driver_position": order[0],
                    "second_position": order[1] if len(order) > 1 else -1,
                }
                yield "search_folded.sql", page | positions


@pytest.mark.parametrize("release", RELEASES)
@pytest.mark.parametrize("language", ["pl", "en"])
def test_every_statement_ranks_the_same_rows_in_both_formats(
    formats: dict[str, sqlite3.Connection], release: str, language: str
) -> None:
    found: dict[str, list[tuple[str, dict[str, object], object]]] = {}
    for name, connection in formats.items():
        documents = _names(connection, release)
        found[name] = []
        for text in (*QUERIES, *ENGLISH):
            for filename, parameters in _direct(connection, release, language, text):
                rows: list[tuple[object, ...]] = search._rows(  # pyright: ignore[reportPrivateUsage]
                    connection, filename, parameters
                )
                named = [
                    (row[0], documents[cast(int, row[1])]) if len(row) == 2 else row
                    for row in rows
                ]
                found[name].append((filename, parameters, named))
    differ = [
        (old[0], old[1]["text"], old[2], new[2])
        for old, new in zip(found["copied"], found["shared"], strict=True)
        if old != new
    ]
    assert differ[:1] == []


@pytest.mark.parametrize("release", RELEASES)
def test_a_document_is_read_only_in_a_release_that_has_it(
    formats: dict[str, sqlite3.Connection], release: str
) -> None:
    texts: dict[str, list[tuple[object, ...]]] = {}
    for name, connection in formats.items():
        [(last,)] = cast(
            list[tuple[int]],
            connection.execute("SELECT max(id) FROM search_document").fetchall(),
        )
        rows = connection.execute(
            release_sql(connection, "search_documents.sql"),
            {
                "release_id": release,
                "documents": json.dumps([*range(1, last + 1)]),
            },
        ).fetchall()
        texts[name] = sorted(row[1:] for row in cast(list[tuple[object, ...]], rows))
    assert texts["copied"]
    assert texts["shared"] == texts["copied"]


@pytest.mark.parametrize("storage", ["copied", "shared"])
@pytest.mark.parametrize("index", ["auto", "portable"])
def test_a_line_is_shown_by_its_best_ranked_document(
    formats: dict[str, sqlite3.Connection], storage: str, index: IndexMode
) -> None:
    def matched(release: str) -> dict[str | None, str]:
        request = SearchRequest(
            "icd11-pl", prepare_query("zapalenie"), release, index=index
        )
        hits: tuple[SearchHit, ...] = search.search_reference(
            formats[storage], request
        ).hits
        return {hit.code: hit.matched_text for hit in hits}

    first, second = matched("v1"), matched("v2")
    # Why: the note that begins with the word comes later in v1 and earlier in v2.
    assert first["B"] == second["B"] == "Zapalenie stawu"
    # Why: a title wins over a note, also when only the note begins with the word.
    assert first["C"] == "Ostre zapalenie płuc"


def _repeated(changed: int) -> dict[str, tuple[Line, ...]]:
    """Eight releases, each renaming some of the lines the one before it had."""
    texts = [f"Zapalenie odmiana{number}" for number in range(400)]
    releases: dict[str, tuple[Line, ...]] = {}
    for release in range(1, 9):
        for number in range(release, release + changed):
            texts[number * 7] = f"Zapalenie odmiana{number * 7} wydanie{release}"
        releases[f"v{release}"] = tuple(
            _code(f"A{number}", text) for number, text in enumerate(texts)
        )
    return releases


COSTED = ("odmiana", "zapaleniem", "zapalenie odmiana", "alenie", "zapalx")


def _statement_costs(
    connection: sqlite3.Connection, release: str
) -> dict[tuple[str, str], list[int]]:
    """Exact operations of every call of each statement."""
    costs: dict[tuple[str, str], list[int]] = {}
    count = [0]
    found: list[int] = []

    def step() -> int:
        count[0] += 1
        return 0

    connection.set_progress_handler(step, 1)
    for text in COSTED:
        for filename, parameters in _direct(connection, release, "pl", text):
            count[0] = 0
            rows: list[tuple[object, ...]] = search._rows(  # pyright: ignore[reportPrivateUsage]
                connection, filename, parameters
            )
            found.append(len(rows))
            costs.setdefault((filename, text), []).append(count[0])
    connection.set_progress_handler(None, 0)
    assert any(found)
    return costs


@pytest.mark.parametrize(
    ("changed", "share", "fixed"),
    [(0, 1.0, 0), (20, 1.1, 300)],
    ids=["repeated", "renamed"],
)
@pytest.mark.parametrize("release", ["v1", "v4", "v8"])
def test_a_statement_costs_the_same_beside_seven_other_releases(
    release: str, changed: int, share: float, fixed: int
) -> None:
    releases = _repeated(changed)
    beside, _ = _stored(SHARED, releases)
    alone, _ = _stored(SHARED, {"v1": releases[release]})
    with closing(beside), closing(alone):
        dearer, expected = (
            _statement_costs(beside, release),
            _statement_costs(alone, "v1"),
        )
    assert {
        key: (sum(costs), sum(expected[key]))
        for key, costs in dearer.items()
        if sum(costs) > sum(expected[key]) * share + fixed * len(costs)
    } == {}


def _renamed_and_ended() -> dict[str, tuple[Line, ...]]:
    """Eight releases, each with other names for ten lines and without ten others."""
    releases: dict[str, tuple[Line, ...]] = {}
    for release in range(1, 9):
        lines: list[Line] = []
        for number in range(160):
            if number % 16 == release:
                continue
            text = f"Zapalenie odmiana{number}"
            if number % 16 == 0:
                text += f" wydanie{release}"
            more = {"en": f"{text} translated", "alternate": f"{text} inaczej"}
            lines.append(_code(f"A{number}", text, **more))
        releases[f"v{release}"] = tuple(lines)
    return releases


@pytest.mark.parametrize("release", ["v1", "v4", "v8"])
def test_names_cost_the_same_beside_seven_other_releases(release: str) -> None:
    releases = _renamed_and_ended()
    beside, _ = _stored(SHARED, releases)
    alone, _ = _stored(SHARED, {"v1": releases[release]})
    copied, _ = _stored(COPIED, releases)

    def read(
        connection: sqlite3.Connection, name: str, code: str = ""
    ) -> tuple[int, list[tuple[object, ...]]]:
        count = [0]

        def step() -> int:
            count[0] += 1
            return 0

        connection.set_progress_handler(step, 1)
        rows = connection.execute(
            """SELECT node_ordinal, language, description_type, source_text,
                normalized_text FROM concept_description
            WHERE source_release_id = ?1 AND (?2 = '' OR node_ordinal = (
                SELECT node_ordinal FROM concept
                WHERE source_release_id = ?1 AND lookup_code = ?2))""",
            (name, code),
        ).fetchall()
        connection.set_progress_handler(None, 0)
        return count[0], sorted(cast(list[tuple[object, ...]], rows))

    # Why: a line renamed in every release takes a few steps over each earlier name.
    allowed = {"": 10 * 3 * 7 * 25, "A0": 3 * 7 * 25, "A25": 20}
    with closing(beside), closing(alone), closing(copied):
        for code, more in allowed.items():
            cost, names = read(beside, release, code)
            assert len(names) == (3 if code else 450)
            assert names == read(copied, release, code)[1]
            assert cost <= read(alone, "v1", code)[0] + more, code


@pytest.mark.parametrize("changed", [0, 20], ids=["repeated", "renamed"])
def test_a_search_among_eight_releases_costs_no_more_than_with_copies(
    changed: int,
) -> None:
    costs: dict[str, list[int]] = {}
    for name, manifest in (("copied", COPIED), ("shared", SHARED)):
        connection, _ = _stored(manifest, _repeated(changed))
        costs[name] = []
        with closing(connection):
            # Why: the first search also loads the name index of every release.
            cache = BundleCache()
            for release in ("v4", "v4", "v8"):
                with query_budget(connection) as budget:
                    for text in COSTED:
                        request = SearchRequest(
                            "icd11-pl", prepare_query(text), release, index="portable"
                        )
                        _ = search.search_reference(connection, request, cache=cache)
                    costs[name].append(budget.operations)
    # Why: finding the lives takes a fixed few hundred operations, visible only here.
    assert costs["shared"][1] <= costs["copied"][1] * 1.02
    assert costs["shared"][2] <= costs["copied"][2] * 1.02


def test_a_word_has_one_record_for_each_life_of_its_texts(
    formats: dict[str, sqlite3.Connection],
) -> None:
    def lives(word: str) -> list[tuple[int, int]]:
        return cast(
            list[tuple[int, int]],
            formats["shared"]
            .execute(
                """SELECT from_version, to_version FROM search_word_record
                WHERE word = ? AND language = 'pl' ORDER BY from_version""",
                (word,),
            )
            .fetchall(),
        )

    assert lives("ostre") == [(1, 2), (3, 1_000_000)]
    assert lives("złamanie") == [(1, 2), (3, 1_000_000)]
    assert lives("żebra") == [(1, 2), (2, 3), (3, 1_000_000)]
    # Why: titles of A and G never change, those of C and F are away in v2.
    assert lives("zapalenie") == [(1, 2), (1, 1_000_000), (2, 3), (3, 1_000_000)]
    assert lives("pęknięcie") == [(2, 3)]


def test_a_release_with_one_changed_title_adds_its_words_and_no_others() -> None:
    changed = tuple(
        _code("B", "Uraz żebra") if line[0] == "B" else line for line in FIRST
    )
    counts: list[tuple[int, ...]] = []
    for releases in ({"v1": FIRST}, {"v1": FIRST, "v2": changed}):
        connection, _ = _stored(SHARED, releases)
        with closing(connection):
            counts.append(
                tuple(
                    cast(
                        tuple[int],
                        connection.execute(f"SELECT count(*) FROM {table}").fetchone(),
                    )[0]
                    for table in (
                        "search_document_record",
                        "search_token_record",
                        "search_word_record",
                        "search_owner_item",
                    )
                )
            )
    before, after = counts
    # Why: the ended title's two words and the new one's two each get that life.
    assert [new - old for old, new in zip(before, after, strict=True)] == [1, 2, 4, 0]


def test_the_build_bounds_what_a_source_can_make_it_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deep = [_code("A", "Tytuł")]
    monkeypatch.setattr(search_records_build, "_MAX_DOCUMENTS", 1)
    with pytest.raises(ArtifactError, match="document count exceeds limit"):
        _ = _stored(SHARED, {"v1": (*deep, _note("Uwaga", "A"))})
    monkeypatch.undo()
    monkeypatch.setattr(search_records_build, "_MAX_OWNERS", 0)
    with pytest.raises(ArtifactError, match="attribution count exceeds limit"):
        _ = _stored(SHARED, {"v1": (*deep, _note("Uwaga", "A"))})


@pytest.mark.parametrize(("notes", "refused"), [(63, False), (70, True)])
def test_notes_nested_past_the_depth_limit_are_refused(
    notes: int, refused: bool
) -> None:
    connection = sqlite3.connect(":memory:", autocommit=True)
    with closing(connection):
        _ = connection.execute("BEGIN")
        initialize_reference(connection, SHARED)
        begin_sharing(connection)
        source, events = _source(1, [_code("A", "Tytuł")])
        nodes = [
            ReferenceNode(number, "", f"Uwaga {number}", (), "text", None)
            for number in range(2, notes + 2)
        ]
        edges = [
            ReferenceRelation(number, number + 1, "contains")
            for number in range(1, notes + 1)
        ]
        expected = source.expected.model_copy(
            update={"nodes": notes + 1, "relations": notes}
        )
        source = source.model_copy(update={"expected": expected})
        stage_release(connection)
        import_release(connection, source, [*events, *nodes, *edges])
        share_release(connection, "v1", 1, 1)
        if refused:
            with pytest.raises(ArtifactError, match="hierarchy depth limit"):
                _ = finalize_reference(connection)
        else:
            _ = finalize_reference(connection)
            owned = connection.execute(
                "SELECT count(DISTINCT item_id) FROM search_owner_item"
            ).fetchall()
            assert owned == [(notes,)]


def _faulty(statement: str) -> str:
    connection, manifest = _stored(SHARED, RELEASES)
    with closing(connection):
        _ = connection.execute("COMMIT")
        _ = connection.execute("PRAGMA foreign_keys=OFF")
        assert connection.execute(statement).rowcount > 0
        with pytest.raises(ArtifactError) as refused:
            validate_shared_records(connection, manifest)
    return str(refused.value)


@pytest.mark.parametrize(
    ("statement", "fault"),
    [
        (
            "UPDATE search_document_record SET normalized_text = 'x' WHERE description_type = 'preferred'",
            "search_document_record",
        ),
        (
            "UPDATE search_document_record SET to_version = 3 WHERE description_type = 'context' AND attribute_name IS NULL AND from_version = 1 AND to_version > 3",
            "search_document_record",
        ),
        (
            "UPDATE search_document_record SET to_version = 9 WHERE attribute_name = 'EN' AND to_version = 2",
            "search_document_record",
        ),
        ("UPDATE search_document_record SET line = 2", "search_document_record"),
        (
            "UPDATE search_document_record SET to_version = 9 WHERE description_type = 'preferred' AND to_version = 2",
            "search_document_record",
        ),
        ("UPDATE search_word_record SET line = 2", "search_token_record"),
        (
            """UPDATE search_document_record SET item_id = (SELECT item_id FROM node_record WHERE source_text = 'Zapalenie krtani')
            WHERE normalized_text = 'zapalenie stawu'""",
            "search_document_record",
        ),
        (
            "UPDATE search_owner_item SET owner_id = item_id",
            "search_owner_item",
        ),
        (
            "UPDATE search_owner_item SET owner_id = (SELECT id FROM terminology_item WHERE lookup_code = 'C')",
            "search_owner_item",
        ),
        (
            "UPDATE search_owner_item SET item_id = (SELECT id FROM terminology_item WHERE lookup_code = 'A') WHERE item_id = (SELECT min(item_id) FROM search_owner_item)",
            "search_owner_item",
        ),
        (
            "UPDATE search_word_record SET to_version = 9 WHERE to_version = 2",
            "search_token_record",
        ),
        (
            "UPDATE search_word_record SET from_version = 1 WHERE word = 'grypowe'",
            "search_token_record",
        ),
        (
            "UPDATE search_word_record SET language = 'xx' WHERE word = 'grypowe'",
            "search_token_record",
        ),
        (
            """DELETE FROM search_token_record WHERE word_id =
            (SELECT id FROM search_word_record WHERE word = 'grypowe')""",
            "search_word_record",
        ),
        *(
            (
                f"UPDATE search_{form}_record SET {column} = {value}",
                f"search_{form}_record",
            )
            for form in ("lemma", "folded")
            for column, value in (
                ("line", "2"),
                ("language", "'xx'"),
                ("from_version", "from_version + 5"),
                ("to_version", "to_version + 5"),
            )
        ),
        (
            "UPDATE search_word_record SET covered_to = 2 WHERE covered_to = 0",
            "search_word_record",
        ),
        (
            "UPDATE search_word_record SET covered_to = 0 WHERE covered_to > 0",
            "search_word_record",
        ),
        *(
            (change.format(table=f"search_{form}_record", form=form), fault)
            for form, fault in (
                ("lemma", "search_lemma_record"),
                ("folded", "search_folded_record"),
            )
            for change in (
                "DELETE FROM {table} WHERE word_id IN (SELECT id FROM search_word_record WHERE covered_to > 0)",
                "DELETE FROM {table} WHERE word_id IN (SELECT id FROM search_word_record WHERE covered_to = 0 AND word = 'zapalenie')",
                "UPDATE {table} SET {form} = {form} || 'x' WHERE word_id = (SELECT max(id) FROM search_word_record WHERE covered_to > 0)",
                """INSERT INTO {table} (line, language, {form}, from_version, to_version, word_id)
                SELECT line, language, 'x', from_version, to_version, id
                FROM search_word_record WHERE covered_to > 0""",
            )
        ),
        ("DELETE FROM search_life WHERE from_version = 2", "search_life"),
        ("INSERT INTO search_life VALUES (1, 'pl', 5, 6)", "search_life"),
        (
            "UPDATE search_document_record SET normalized_text = 'x' WHERE description_type = 'context' AND attribute_name IS NULL",
            "search_document_record",
        ),
        (
            "UPDATE search_document_record SET normalized_text = 'x' WHERE attribute_name = 'EN'",
            "search_document_record",
        ),
        (
            "DELETE FROM search_document_record WHERE id = 1",
            "lost a searchable text",
        ),
        (
            "UPDATE search_document_record SET folded_text = 'x' WHERE folded_text IS NOT NULL",
            "search_document_record",
        ),
        (
            "UPDATE search_document_record SET folded_text = NULL",
            "search_document_record",
        ),
        (
            """DELETE FROM search_token_record WHERE document_id = (
                SELECT id FROM search_document_record WHERE normalized_text = 'zapalenie bez gorączki')
            AND word_id IN (SELECT id FROM search_word_record WHERE word = 'zapalenie')""",
            "search_token_record",
        ),
        (
            """INSERT INTO search_token_record SELECT word.id, document.id
            FROM search_word_record AS word JOIN search_document_record AS document
              ON (document.line, document.language, document.from_version, document.to_version)
               = (word.line, word.language, word.from_version, word.to_version)
            WHERE word.word = 'gorączki' AND document.normalized_text = 'nerka'""",
            "search_token_record",
        ),
        (
            # Why: another line keeps these words, so only this text is left without any.
            """DELETE FROM search_token_record WHERE document_id = (
                SELECT document.id FROM search_document_record AS document
                JOIN terminology_item AS item ON item.id = document.item_id
                WHERE item.lookup_code = 'I' AND document.from_version = 1)""",
            "search_token_record",
        ),
        *(
            (
                # Why: the same words in another order keep every other check content.
                f"""UPDATE search_document_record SET normalized_text = '{other}',
                folded_text = nullif('{fold_polish(other)}', '{other}')
                WHERE normalized_text = '{text}'""",
                "search_document_record",
            )
            for text, other in (
                ("zapalenie płuc", "płuc zapalenie"),
                ("includes bronchitis", "bronchitis includes"),
                ("zapalenie krtani", "krtani zapalenie"),
            )
        ),
    ],
)
def test_the_build_refuses_search_rows_at_fault(statement: str, fault: str) -> None:
    assert fault in _faulty(statement)


def test_two_owners_of_one_note_both_find_it() -> None:
    connection = sqlite3.connect(":memory:", autocommit=True)
    with closing(connection):
        _ = connection.execute("BEGIN")
        initialize_reference(connection, SHARED)
        begin_sharing(connection)
        source, events = _source(
            1,
            [
                _code("C", "Trzeci"),
                _code("A", "Pierwszy"),
                _code("B", "Drugi"),
                _note("Wspólna uwaga"),
            ],
        )
        expected = source.expected.model_copy(update={"relations": 2})
        source = source.model_copy(update={"expected": expected})
        edges = [
            ReferenceRelation(2, 4, "contains"),
            ReferenceRelation(3, 4, "contains"),
        ]
        stage_release(connection)
        import_release(connection, source, [*events, *edges])
        share_release(connection, "v1", 1, 1)
        # Why: only a line above owns a note, not one it is a kind of.
        _ = connection.execute(
            """INSERT INTO relation_record SELECT kind.id, note.id, 'is_a', 1, 1000000
            FROM terminology_item AS kind, terminology_item AS note
            WHERE kind.lookup_code = 'C' AND note.lookup_code IS NULL"""
        )
        _ = finalize_reference(connection)
        for index in cast(tuple[IndexMode, ...], ("auto", "portable")):
            request = SearchRequest(
                "icd11-pl", prepare_query("wspólna"), "v1", index=index
            )
            hits = search.search_reference(connection, request).hits
            assert [(hit.code, hit.matched_node_ordinal) for hit in hits] == [
                ("A", 4),
                ("B", 4),
            ]
        assert json.loads(
            cast(
                tuple[str],
                connection.execute(
                    """SELECT json_group_array(concept_ordinal) FROM search_owner
                    WHERE document_id = (SELECT id FROM search_document WHERE node_ordinal = 4)"""
                ).fetchone(),
            )[0]
        ) == [2, 3]


def test_a_name_index_orders_the_texts_of_one_line_by_kind() -> None:
    lines = (_code("H", "Nerka lewa", alternate="Zapalenie nerki"), _code("I", "Nerka"))
    connection, _ = _stored(SHARED, {"v1": lines})
    with closing(connection):
        _ = connection.execute("COMMIT")
        _ = connection.execute("PRAGMA foreign_keys=OFF")
        # Why: now neither the numbers nor the texts happen to follow the kinds.
        _ = connection.executescript(
            """UPDATE search_document_record SET id = -id WHERE item_id =
                (SELECT id FROM terminology_item WHERE lookup_code = 'H');
            UPDATE search_document_record SET id = 3 + id WHERE id < 0;"""
        )
        named = _names(connection, "v1")
        assert named[1] == (1, "pl", "preferred")
        index = name_dictionary.build_dictionary(connection, "v1", "pl")
    assert [named[document] for document in index.documents] == [
        (1, "pl", "alternate"),
        (1, "pl", "preferred"),
        (2, "pl", "preferred"),
    ]


def test_a_stored_name_index_reads_back_shared_documents(
    formats: dict[str, sqlite3.Connection],
) -> None:
    shared = formats["shared"]
    orders: list[bool] = []
    for release in RELEASES:
        stored = name_dictionary._stored_dictionary(shared, release, "pl")  # pyright: ignore[reportPrivateUsage]
        built = name_dictionary.build_dictionary(shared, release, "pl")
        assert stored.rows() == built.rows()
        assert (stored.shared, stored.codes) == (built.shared, built.codes)
        orders.append(list(stored.documents) == sorted(stored.documents))
    # Why: a release that reorders its lines names shared documents out of order.
    assert False in orders


@pytest.mark.parametrize("step", [-1, 1])
def test_startup_refuses_a_document_of_the_neighbouring_line(
    tmp_path_factory: pytest.TempPathFactory, step: int
) -> None:
    root = tmp_path_factory.mktemp("lines")
    bundle = _live(root, "shared")
    dataset = read_artifact_manifest(bundle).dataset
    with closing(sqlite3.connect(bundle / DATABASE_NAME)) as connection:
        spans = {
            line: (first, last)
            for line, first, last in cast(
                list[tuple[int, int, int]],
                connection.execute(
                    "SELECT line, min(id), max(id) FROM search_document_record GROUP BY line"
                ).fetchall(),
            )
        }
        [(release, line, content)] = cast(
            list[tuple[str, int, bytes]],
            connection.execute(
                """SELECT release_id, line, documents FROM name_index
                JOIN release_version USING (release_id)
                WHERE kind = 'dictionary' AND language = 'pl' AND line BETWEEN 2
                AND (SELECT max(line) - 1 FROM search_document_record)
                ORDER BY line LIMIT 1"""
            ).fetchall(),
        )
        documents = array("i", content)
        end = spans[line][step > 0]
        documents[documents.index(end)] = end + step
        assert any(first <= end + step <= last for first, last in spans.values())
    assert release in {source.release_id for source in dataset.sources}
    altered = _altered(
        bundle,
        root / "altered",
        (
            f"""UPDATE name_index SET documents = ? WHERE kind = 'dictionary'
            AND language = 'pl' AND release_id = '{release}'""",
            documents.tobytes(),
        ),
    )
    with pytest.raises(ArtifactError, match="another release"):
        _ = ReferencePool(altered)
