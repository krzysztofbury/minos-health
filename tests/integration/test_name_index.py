import hashlib
import json
import shutil
import sqlite3
from array import array
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from typing import NoReturn, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from minos.domain.morphology import PolishMorphology
from minos.domain.reference import ArtifactError
from minos.domain.search import SearchRequest, fold_polish, prepare_query
from minos.http.app import create_app
from minos.http.reference import ReferencePool
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store import name_dictionary, name_search
from minos.store.artifact import ArtifactManifest, canonical_json, file_identity
from minos.store.bundle_cache import BundleCache
from minos.store.jgp_search import build_group_index
from minos.store.name_dictionary import dictionary_for
from minos.store.name_index import NAME_INDEX_VERSION, load_index, store_index
from minos.store.name_index_build import build_name_indexes
from minos.store.name_search import (
    answer_name,
    catalog_groups,
    catalog_names,
    prepare,
)
from minos.store.reference import open_reference_bundle, read_artifact_manifest
from minos.store.reference_build import (
    MIGRATIONS,
    REFERENCE_SCHEMA_VERSION,
    reference_sql,
)
from minos.store.search import search_reference
from minos.store.word_index import word_columns
from tests.fixtures.records import freeze_views
from tests.integration import test_icd10_candidate as icd10
from tests.integration import test_jgp_statistics_reference as statistics

DAY = date(2026, 10, 4)
QUERIES = (
    "synthetic numeric procedure",
    "synthetic numerc procedure",
    "badanie moczu",
    "wariant z powiklaniami",
    "zabiegi wewnątrzczaszkowe",
    "duże zabiegi klatki",
    "termin indeksu",
)


def _dataset(root: Path, **changes: object) -> DatasetManifest:
    raw = statistics._dataset(root, **changes)  # pyright: ignore[reportPrivateUsage]
    return DatasetManifest.model_validate_json(raw)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """One dataset, built twice."""
    root = tmp_path_factory.mktemp("name-index")
    dataset = _dataset(root)
    bundles = {name: root / name for name in ("stored", "again")}
    for bundle in bundles.values():
        _ = build_reference_artifact(dataset, root, bundle)
    return bundles


def test_every_dictionary_and_catalog_has_an_index_with_identical_bytes(
    built: dict[str, Path],
) -> None:
    first, second = (
        read_artifact_manifest(built[name]) for name in ("stored", "again")
    )
    assert first.database_sha256 == second.database_sha256
    searchable = [item for item in first.dataset.sources if item.context_for is None]
    assert first.row_counts["name_index"] == len(searchable) + len(
        first.dataset.catalogs
    )


def test_stored_indexes_need_a_dataset_with_statistics(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="extend a JGP statistics dataset"):
        _ = _dataset(tmp_path, name_index="stored", jgp_statistics=None)


def _refuse(*_arguments: object) -> NoReturn:
    raise AssertionError("startup tokenised names")


def _block(monkeypatch: pytest.MonkeyPatch, target: str) -> None:
    monkeypatch.setattr(target, _refuse)


def _indexed_again(bundle: Path) -> None:
    """The build's own indexing, which a block must stop to prove that it works."""
    with (
        open_reference_bundle(bundle) as (source, _),
        closing(sqlite3.connect(":memory:")) as connection,
    ):
        source.backup(connection)
        _ = connection.execute("DELETE FROM name_index")
        build_name_indexes(connection)


@pytest.mark.parametrize(
    "target",
    ["minos.store.word_index.word_columns", "minos.store.name_dictionary.titles"],
)
def test_startup_builds_no_index(
    built: dict[str, Path], monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    _block(monkeypatch, target)
    with TestClient(create_app(built["stored"])) as client:
        for system in ("jgp", "icd9-pl"):
            payload: dict[str, object] = {
                "system": system,
                "query": "synthetic numerc procedure",
            }
            if system != "jgp":
                payload["service_date"] = DAY.isoformat()
            assert client.post("/api/v1/search", json=payload).status_code == 200
    with pytest.raises(AssertionError, match="tokenised names"):
        _indexed_again(built["stored"])


def test_catalog_names_are_not_tokenised_at_startup(
    built: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    for module in ("name_search", "name_index_build"):
        _block(monkeypatch, f"minos.store.{module}.catalog_names")
    ReferencePool(built["stored"]).close()
    with pytest.raises(AssertionError, match="tokenised names"):
        _indexed_again(built["stored"])


def _answers(bundle: Path) -> list[object]:
    found: list[object] = []
    with open_reference_bundle(bundle) as (connection, manifest):
        analyzer, cache = PolishMorphology(), BundleCache()
        index = build_group_index(connection, analyzer)
        prepare(connection, cache)
        for query in map(prepare_query, QUERIES):
            found.append(answer_name(connection, index, query, DAY, analyzer, cache))
            for source in manifest.dataset.sources:
                if source.context_for is not None:
                    continue
                request = SearchRequest(
                    source.system, query, release_id=source.release_id
                )
                result = search_reference(
                    connection, request, analyzer=analyzer, cache=cache
                )
                found.append(asdict(result))
                words = dictionary_for(connection, cache, source.release_id, "pl").words
                found.append(
                    words.rank(
                        query.tokens,
                        [analyzer.variants(token) for token in query.tokens],
                        limit=1000,
                    )
                )
    return found


def _built_catalog(connection: sqlite3.Connection, release: str) -> name_search.Catalog:
    groups = catalog_groups(connection, release)
    return name_search.Catalog(catalog_names(groups, PolishMorphology()), groups)


def test_stored_indexes_answer_exactly_as_built_ones(
    built: dict[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    stored = _answers(built["stored"])
    monkeypatch.setattr(
        name_dictionary, "_stored_dictionary", name_dictionary.build_dictionary
    )
    monkeypatch.setattr(name_search, "_catalog", _built_catalog)
    _block(monkeypatch, "minos.store.name_index.load_index")
    _block(monkeypatch, "minos.store.name_search.load_index")
    _block(monkeypatch, "minos.store.name_dictionary.load_index")
    assert _answers(built["stored"]) == stored
    kinds = json.dumps(stored, default=str)
    assert "corrected_tokens" in kinds and "partial_tokens" in kinds


def _altered(source: Path, target: Path, *statements: tuple[str, object]) -> Path:
    """A copy with changed rows whose checksums all match again."""
    _ = shutil.copytree(source, target)
    database = target / "minos.db"
    with closing(sqlite3.connect(database)) as connection:
        for sql, value in statements:
            _ = connection.execute("PRAGMA ignore_check_constraints = ON")
            changed = connection.execute(sql, () if value is None else (value,))
            assert changed.rowcount == 1
        connection.commit()
    return _resealed(source, target)


def _resealed(source: Path, target: Path) -> Path:
    checksum, size = file_identity(target / "minos.db")
    manifest = read_artifact_manifest(source).model_copy(
        update={"database_sha256": checksum, "database_size_bytes": size}
    )
    _ = (target / "manifest.json").write_bytes(canonical_json(manifest))
    return target


def _integers(*values: int) -> bytes:
    return array("i", values).tobytes()


def _swap_first_words(content: bytes) -> bytes:
    first, second, *rest = content.split(b"\n")
    return b"\n".join((second, first, *rest))


def _repeat_first_word(content: bytes) -> bytes:
    first, _second, *rest = content.split(b"\n")
    return b"\n".join((first, first, *rest))


def _negative(content: bytes) -> bytes:
    return _integers(-1) + content[4:]


def _far(content: bytes) -> bytes:
    return content[:-4] + _integers(1_000_000)


def _last_norm(value: float) -> Callable[[bytes], bytes]:
    return lambda content: content[:-8] + array("d", (value,)).tobytes()


type Edit = Callable[[bytes], bytes]
CATALOG = "kind='catalog'"
DICTIONARY = (
    "release_id=(SELECT id FROM source_release WHERE system='icd9-pl' AND origin='czs')"
)


ALTERED: list[tuple[str, Edit, str]] = [
    ("postings", lambda value: value[:-1], "cut value"),
    ("postings", lambda value: value[:-4], "mismatched lengths"),
    ("postings", _far, "out of range"),
    ("postings", _negative, "out of range"),
    ("postings", lambda value: value + value[-4:], "mismatched lengths"),
    ("posting_starts", _negative, "mismatched lengths"),
    ("lemma_starts", _negative, "mismatched lengths"),
    ("posting_starts", lambda value: value[4:], "mismatched lengths"),
    ("posting_starts", lambda _value: b"", "mismatched lengths"),
    (
        "posting_starts",
        lambda value: value[:4] + _integers(0) + value[8:],
        "mismatched lengths",
    ),
    ("norms", lambda value: value[:-8], "out of range|mismatched lengths"),
    ("norms", lambda value: value + value[-8:], "mismatched lengths"),
    (
        "norms",
        lambda value: array("d", (float("nan"),)).tobytes() + value[8:],
        "invalid norm",
    ),
    ("norms", _last_norm(0.0), "invalid norm"),
    ("norms", _last_norm(-1.0), "invalid norm"),
    ("norms", _last_norm(float("inf")), "invalid norm"),
    ("norms", _last_norm(float("nan")), "invalid norm"),
    ("words", _swap_first_words, "not sorted"),
    ("words", _repeat_first_word, "not sorted"),
    ("words", lambda value: b"\n" + value, "not sorted"),
    ("words", lambda value: value + b"\n" + b"\xc5\xbc" * 65, "not sorted"),
    ("words", lambda value: b"\xff" + value, "not UTF-8"),
    ("words", lambda _value: b"", "mismatched lengths"),
    ("lemmas", _swap_first_words, "not sorted"),
    ("lemma_starts", lambda value: value[:-4], "mismatched lengths"),
    ("lemma_words", _far, "out of range"),
    ("lemma_words", _negative, "out of range"),
]


@pytest.mark.parametrize("where", [DICTIONARY, CATALOG], ids=["dictionary", "catalog"])
@pytest.mark.parametrize(
    ("column", "edit", "message"),
    ALTERED,
)
def test_startup_refuses_an_altered_index_with_matching_checksums(
    built: dict[str, Path],
    tmp_path: Path,
    where: str,
    column: str,
    edit: Edit,
    message: str,
) -> None:
    with closing(sqlite3.connect(built["stored"] / "minos.db")) as connection:
        release, content = cast(
            tuple[str, bytes],
            connection.execute(
                f"SELECT release_id, {column} FROM name_index WHERE {where} LIMIT 1"
            ).fetchone(),
        )
    changed = edit(content)
    assert changed != content
    bundle = _altered(
        built["stored"],
        tmp_path / "altered",
        (f"UPDATE name_index SET {column}=? WHERE release_id='{release}'", changed),
    )
    with pytest.raises(ArtifactError, match=message):
        _ = ReferencePool(bundle)


@pytest.mark.parametrize("where", [DICTIONARY, CATALOG], ids=["dictionary", "catalog"])
@pytest.mark.parametrize("column", ["postings", "lemma_words"])
def test_startup_refuses_a_position_one_past_the_last(
    built: dict[str, Path], tmp_path: Path, where: str, column: str
) -> None:
    with closing(sqlite3.connect(built["stored"] / "minos.db")) as connection:
        release, content, norms, words = cast(
            tuple[str, bytes, bytes, bytes],
            connection.execute(
                f"""SELECT release_id, {column}, norms, words FROM name_index
                WHERE {where} LIMIT 1"""
            ).fetchone(),
        )
    count = len(norms) // 8 if column == "postings" else len(words.split(b"\n"))
    bundle = _altered(
        built["stored"],
        tmp_path / "altered",
        (
            f"UPDATE name_index SET {column}=? WHERE release_id='{release}'",
            content[:-4] + _integers(count),
        ),
    )
    with pytest.raises(ArtifactError, match="out of range"):
        _ = ReferencePool(bundle)


@pytest.mark.parametrize(("end", "step"), [(0, -1), (-1, 1)], ids=["before", "after"])
def test_startup_refuses_a_document_of_the_neighbouring_release(
    built: dict[str, Path], tmp_path: Path, end: int, step: int
) -> None:
    with closing(sqlite3.connect(built["stored"] / "minos.db")) as connection:
        release, content = cast(
            tuple[str, bytes],
            connection.execute(
                f"SELECT release_id, documents FROM name_index WHERE {DICTIONARY}"
            ).fetchone(),
        )
        documents = array("i", content)
        documents[end] += step
        neighbour = cast(
            tuple[str] | None,
            connection.execute(
                "SELECT source_release_id FROM search_document WHERE id=?",
                (documents[end],),
            ).fetchone(),
        )
    assert neighbour is not None and neighbour[0] != release
    bundle = _altered(
        built["stored"],
        tmp_path / "altered",
        (f"UPDATE name_index SET documents=? WHERE {DICTIONARY}", documents.tobytes()),
    )
    with pytest.raises(ArtifactError, match="another release"):
        _ = ReferencePool(bundle)


ALTERED_ROWS: list[tuple[str, Edit, str]] = [
    ("documents", _far, "another release"),
    ("documents", _negative, "another release"),
    ("owners", _far, "another release"),
    ("owners", lambda value: value[:-4], "mismatched lengths"),
    ("documents", lambda value: value[4:8] + value[4:], "mismatched lengths"),
]


@pytest.mark.parametrize(
    ("column", "edit", "message"),
    ALTERED_ROWS,
)
def test_startup_refuses_altered_document_rows(
    built: dict[str, Path], tmp_path: Path, column: str, edit: Edit, message: str
) -> None:
    with closing(sqlite3.connect(built["stored"] / "minos.db")) as connection:
        (content,) = cast(
            tuple[bytes],
            connection.execute(
                f"SELECT {column} FROM name_index WHERE {DICTIONARY}"
            ).fetchone(),
        )
    bundle = _altered(
        built["stored"],
        tmp_path / "altered",
        (f"UPDATE name_index SET {column}=? WHERE {DICTIONARY}", edit(content)),
    )
    with pytest.raises(ArtifactError, match=message):
        _ = ReferencePool(bundle)


def test_startup_refuses_a_catalog_index_of_one_name_fewer(
    built: dict[str, Path], tmp_path: Path
) -> None:
    bundle = tmp_path / "altered"
    _ = shutil.copytree(built["stored"], bundle)
    with closing(sqlite3.connect(bundle / "minos.db")) as connection:
        (release,) = cast(
            tuple[str],
            connection.execute(
                f"SELECT release_id FROM name_index WHERE {CATALOG}"
            ).fetchone(),
        )
        groups = catalog_groups(connection, release)
        shorter = catalog_names(groups[:-1], PolishMorphology()).columns
        _ = connection.execute("DELETE FROM name_index WHERE release_id=?", (release,))
        store_index(connection, "catalog", release, shorter)
        connection.commit()
    with pytest.raises(ArtifactError, match="mismatched lengths"):
        _ = ReferencePool(_resealed(built["stored"], bundle))


@pytest.mark.parametrize("where", [DICTIONARY, CATALOG], ids=["dictionary", "catalog"])
@pytest.mark.parametrize(
    ("sql", "value", "message"),
    [
        ("DELETE FROM name_index", None, "is missing"),
        ("UPDATE name_index SET version=?", NAME_INDEX_VERSION + 1, "another version"),
        ("UPDATE name_index SET version=?", NAME_INDEX_VERSION - 1, "another version"),
    ],
    ids=["missing", "newer", "older"],
)
def test_startup_refuses_a_missing_index_or_another_version(
    built: dict[str, Path],
    tmp_path: Path,
    where: str,
    sql: str,
    value: object,
    message: str,
) -> None:
    one = f" WHERE rowid=(SELECT rowid FROM name_index WHERE {where} LIMIT 1)"
    bundle = _altered(built["stored"], tmp_path / "altered", (sql + one, value))
    with (
        pytest.raises(ArtifactError, match=message),
        TestClient(create_app(bundle)),
    ):
        pass


# Why: a change of these bytes needs a new NAME_INDEX_VERSION beside the new digest (#476).
GOLDEN = (1, "89de93968a69c871d06f096437c6e90c5f50b076307f935c0515cd8c6d8c9b4f")
_RELEASE = "fixture-release"
_CATALOG = "fixture-catalog"


def _columns(connection: sqlite3.Connection, table: str) -> list[str]:
    rows = connection.execute("SELECT name FROM pragma_table_info(?)", (table,))
    return [name for (name,) in cast(list[tuple[str]], rows.fetchall())]


_CONCEPTS = (
    (1, "E10", None),
    (2, "E10.9", 1),
    (3, "E10.90", 2),
    (4, "E10.901", 3),
    (5, "E10.9012", 4),
    (6, "F10", None),
    (7, "F10.1", 6),
    (8, "F10.10", 7),
    (9, "I10", None),
    (10, "I10.0", 9),
    (11, "Z99", 9),
    (12, "I", None),
    (13, "I10.9", 9),
    (14, "G61", None),
)
_LONG_WORD = "ź" * 64
# Why: the deepest concept comes first; a parent-first order hides the title depth (#476).
_DOCUMENTS: tuple[tuple[str, str, tuple[int, ...]], ...] = (
    ("preferred", "u sportowca", (5,)),
    ("preferred", "od dzieciństwa", (4,)),
    ("preferred", "leczona dietą", (3,)),
    ("preferred", "bez powikłań", (2,)),
    ("preferred", "cukrzyca insulinozależna", (1,)),
    ("context", "żółć i kwasica ketonowa", (1, 2, 3)),
    ("preferred", "zatrucie alkoholem", (6,)),
    ("preferred", "ostre", (7,)),
    ("preferred", "alkoholem metylowym", (8,)),
    ("preferred", "nadciśnienie tętnicze", (9,)),
    ("preferred", "nadciśnienie złośliwe", (10,)),
    ("preferred", "dializa", (11,)),
    ("preferred", "choroba układu krążenia", (12,)),
    ("preferred", "nieokreślone", (13,)),
    ("alternate", "postać utajona", (4,)),
    ("preferred", "postać młodzieńcza", (4,)),
    ("preferred", "postać mieszana", (3, 4)),
    (
        "preferred",
        "zespół guillaina-barrego 2.5 mg/l 1,5 mg down's witamina_b12 "
        + f"{'s' * 40} {_LONG_WORD} {'r' * 65}",
        (14,),
    ),
)


def _fixture_database() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:", autocommit=True)
    for name in MIGRATIONS:
        _ = connection.executescript(reference_sql("migrations/" + name))
    _ = connection.execute(f"PRAGMA user_version = {REFERENCE_SCHEMA_VERSION}")
    _ = connection.execute("PRAGMA ignore_check_constraints = ON")
    freeze_views(connection)
    _ = connection.execute("BEGIN")
    columns = len(_columns(connection, "source_release"))
    _ = connection.execute(
        f"INSERT INTO source_release VALUES ({','.join('?' * columns)})",
        (_RELEASE, "icd10-pl", *("1" * (columns - 2))),
    )
    for ordinal, code, parent in _CONCEPTS:
        _ = connection.execute(
            "INSERT INTO concept VALUES (?,?,?)", (_RELEASE, ordinal, code)
        )
        if parent is not None:
            _ = connection.execute(
                "INSERT INTO reference_relation VALUES (?,?,?,'contains')",
                (_RELEASE, parent, ordinal),
            )
    _ = connection.execute(
        "INSERT INTO reference_relation VALUES (?,12,13,'contains')", (_RELEASE,)
    )
    documents = [
        *(("pl", *document) for document in _DOCUMENTS),
        ("en", "preferred", "diabetes mellitus", (1,)),
    ]
    for identity, (language, kind, text, owners) in enumerate(documents, 1):
        _ = connection.execute(
            "INSERT INTO search_document VALUES (?,?,?,?,?,NULL,?,?)",
            (
                identity,
                _RELEASE,
                identity,
                language,
                kind,
                text,
                fold_polish(text),
            ),
        )
        for owner in owners:
            _ = connection.execute(
                "INSERT INTO search_owner VALUES (?,?,?)", (_RELEASE, identity, owner)
            )
    for lemma, word in (
        ("cukrzyca", "cukrzyca"),
        ("cukrzyk", "cukrzyca"),
        ("powikłanie", "powikłań"),
        ("powikłanie", "powikłaniami"),
    ):
        _ = connection.execute(
            "INSERT INTO search_word_lemma VALUES (?,'pl',?,?)", (_RELEASE, lemma, word)
        )
    # Why: a stored index is checked against the line that numbers its documents.
    _ = connection.execute("INSERT INTO release_version VALUES (1,?,1,1)", (_RELEASE,))
    _ = connection.execute(
        """INSERT INTO search_document_record SELECT id, 1, 1, 1, 2, language,
            description_type, attribute_name, normalized_text, NULL
        FROM search_document"""
    )
    return connection


def _store_fixture(connection: sqlite3.Connection) -> str:
    fields = _columns(connection, "group_definition")
    release = _columns(connection, "catalog_release")
    _ = connection.execute(
        f"INSERT INTO catalog_release VALUES ({','.join('?' * len(release))})",
        [_CATALOG if name == "id" else "1" for name in release],
    )
    for catalog, row, name in (
        ("1b", 6, f"Zabiegi 2.5-krotne {_LONG_WORD}"),
        ("1a", 7, "Duże zabiegi"),
        ("1a", 6, "Zapalenie płuc < 18 r.ż."),
    ):
        values: dict[str, object] = {
            "release_id": _CATALOG,
            "catalog": catalog,
            "source_row": row,
            "code": f"D{row}",
            "name": name,
            "service_from": "2026-01-01",
        }
        _ = connection.execute(
            f"INSERT INTO group_definition VALUES ({','.join('?' * len(fields))})",
            [values.get(field, 1) for field in fields],
        )
    build_name_indexes(connection)
    digest = hashlib.sha256()
    rows = connection.execute("SELECT * FROM name_index ORDER BY kind, release_id")
    for stored in cast(list[tuple[object, ...]], rows.fetchall()):
        for value in stored:
            digest.update(repr(value).encode() + b"\n")
    return digest.hexdigest()


def test_changed_index_bytes_need_a_new_index_version() -> None:
    with closing(_fixture_database()) as connection:
        assert (NAME_INDEX_VERSION, _store_fixture(connection)) == GOLDEN


@pytest.mark.parametrize(
    ("lemma", "message"),
    [("ż" * 65, "not sorted"), ("", "mismatched lengths"), ("a\nb", "line break")],
)
def test_the_build_refuses_an_index_that_startup_would(
    lemma: str, message: str
) -> None:
    columns = word_columns([("wariant", 1.0)], {"wariant": [lemma]})
    with (
        closing(_fixture_database()) as connection,
        pytest.raises(ArtifactError, match=message),
    ):
        store_index(connection, "catalog", _CATALOG, columns)


# Why: written out, so a loosened constant in the code fails too (#494).
_LOAD_LIMITS = [
    ("words", 32 * 1024 * 1024, "not sorted"),
    ("lemmas", 32 * 1024 * 1024, "not sorted"),
    ("postings", 16_000_000, "mismatched lengths"),
    ("posting_starts", 16_000_004, "mismatched lengths"),
    ("norms", 3_200_000, "invalid norm"),
    ("lemma_starts", 1_600_004, "mismatched lengths"),
    ("lemma_words", 1_600_000, "mismatched lengths"),
    ("documents", 1_600_000, "mismatched lengths"),
    ("owners", 1_600_000, "mismatched lengths"),
]


# Why: not through startup, whose own limit on `words` would refuse it first.
@pytest.mark.parametrize("over", [0, 1], ids=["at", "over"])
@pytest.mark.parametrize(
    ("column", "limit", "content_refusal"),
    _LOAD_LIMITS,
    ids=[column for column, _limit, _refusal in _LOAD_LIMITS],
)
def test_load_refuses_a_column_only_over_its_size_limit(
    column: str, limit: int, content_refusal: str, over: int
) -> None:
    with closing(_fixture_database()) as connection:
        _ = _store_fixture(connection)
        changed = connection.execute(
            f"UPDATE name_index SET {column}=zeroblob(?) WHERE kind='dictionary'",
            (limit + over,),
        )
        assert changed.rowcount == 1
        message = "exceeds its bound" if over else content_refusal
        with pytest.raises(ArtifactError, match=message):
            _ = load_index(connection, "dictionary", _RELEASE, "pl")


def test_a_shared_document_reaches_all_its_concepts_from_a_stored_index() -> None:
    with closing(_fixture_database()) as connection:
        _ = _store_fixture(connection)
        dictionary = dictionary_for(connection, BundleCache(), _RELEASE, "pl")
    assert list(dictionary.documents) == list(range(1, len(_DOCUMENTS) + 1))
    assert [dictionary.owners_of(position) for position in range(len(_DOCUMENTS))] == [
        owners for _kind, _text, owners in _DOCUMENTS
    ]


def test_an_automatic_candidate_adds_one_index_and_keeps_the_live_history(
    built: dict[str, Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = built["stored"].parent
    base = read_artifact_manifest(built["stored"]).dataset
    sources = tuple(
        source.model_copy(
            update={
                "valid_from": datetime(2025, 1, 1, tzinfo=UTC),
                "source_version": "002",
            }
        )
        if source.system == "icd10-pl"
        else source
        for source in base.sources
    )
    archive = tmp_path / "archive"
    _ = shutil.copytree(root / "blobs", archive / "blobs")
    live = archive / "live"
    served = build_reference_artifact(
        base.model_copy(update={"sources": sources}), archive, live
    )
    code, report = icd10._run_cli(  # pyright: ignore[reportPrivateUsage]
        archive,
        live,
        icd10._CHANGED,  # pyright: ignore[reportPrivateUsage]
        icd10._policy(),  # pyright: ignore[reportPrivateUsage]
        capsys,
    )
    assert (code, report["decision"], report.get("code")) == (0, "would_activate", None)
    candidate = ArtifactManifest.model_validate_json(
        (archive / "work/first/manifest.json").read_bytes()
    )
    assert candidate.row_counts["name_index"] == served.row_counts["name_index"] + 1
    ReferencePool(archive / "work/first").close()
