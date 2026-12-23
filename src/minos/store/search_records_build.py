"""Search documents and words stored once for all releases of a line (#497).

A document is one searchable text of a terminology record and lives exactly as
long as that record. A word lives while any document of its line has it, so one
that disappears and returns is two records. A token repeats the life of its
document, which lets a search test the release on the word it starts from and
nowhere after it.
"""

import sqlite3
from collections.abc import Iterable, Iterator
from functools import lru_cache
from itertools import groupby
from typing import cast

from minos.domain.morphology import PolishMorphology
from minos.domain.normalization import normalize_description
from minos.domain.reference import ArtifactError
from minos.domain.search import fold_polish, index_tokens
from minos.store.query_budget import query_budget

_MAX_DOCUMENTS = 3_200_000
_MAX_OWNERS = 6_400_000
_MAX_DEPTH = 65

type _Source = tuple[int, int, int, int, str, str, str | None, str]
type _Token = tuple[int, int, int]
type _Life = tuple[int, int, list[_Token]]


def build_search_records(
    connection: sqlite3.Connection, sources_sql: str, owners_sql: str
) -> None:
    _ = connection.execute(
        """CREATE TEMP TABLE staged_token (
            line INTEGER NOT NULL, language TEXT NOT NULL, word TEXT NOT NULL,
            document_id INTEGER NOT NULL, from_version INTEGER NOT NULL,
            to_version INTEGER NOT NULL
        ) STRICT"""
    )
    _store_documents(connection, sources_sql)
    _store_words(connection)
    _ = connection.execute("DROP TABLE temp.staged_token")
    _store_owners(connection, owners_sql)


def _store_documents(connection: sqlite3.Connection, sources_sql: str) -> None:
    rows = cast(Iterable[_Source], connection.execute(sources_sql))
    for document_id, row in enumerate(rows, 1):
        if document_id > _MAX_DOCUMENTS:
            raise ArtifactError("search document count exceeds limit")
        line, item, start, end, language, kind, attribute, text = row
        normalized = normalize_description(text)
        words = index_tokens(normalized)
        _ = connection.execute(
            "INSERT INTO search_document_record VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                document_id,
                line,
                item,
                start,
                end,
                language,
                kind,
                attribute,
                normalized,
                " ".join(words),
                fold_polish(normalized),
            ),
        )
        _ = connection.executemany(
            "INSERT INTO temp.staged_token VALUES (?,?,?,?,?,?)",
            ((line, language, word, document_id, start, end) for word in words),
        )


def _store_words(connection: sqlite3.Connection) -> None:
    forms = lru_cache(maxsize=100_000)(PolishMorphology().variants)
    rows = cast(
        Iterable[tuple[int, str, str, int, int, int]],
        connection.execute(
            """SELECT line, language, word, from_version, to_version, document_id
            FROM temp.staged_token
            ORDER BY line, language, word, from_version, document_id"""
        ),
    )
    word_id = 0
    for (line, language, word), group in groupby(rows, key=lambda row: row[:3]):
        variants = forms(word) if language == "pl" else (word,)
        folded = (
            sorted({fold_polish(word), *(fold_polish(form) for form in variants)})
            if language == "pl"
            else ()
        )
        for start, end, tokens in _lives(row[3:] for row in group):
            word_id += 1
            _ = connection.execute(
                "INSERT INTO search_word_record VALUES (?,?,?,?,?,?,?)",
                (word_id, line, language, word, len(word), start, end),
            )
            _ = connection.executemany(
                "INSERT INTO search_token_record VALUES (?,?,?,?)",
                (
                    (word_id, document, first, last)
                    for document, first, last in sorted(tokens)
                ),
            )
            _ = connection.executemany(
                "INSERT INTO search_lemma_record VALUES (?,?,?,?)",
                ((line, language, form, word_id) for form in dict.fromkeys(variants)),
            )
            _ = connection.executemany(
                "INSERT INTO search_folded_record VALUES (?,?,?,?)",
                ((line, language, form, word_id) for form in folded),
            )


def _lives(tokens: Iterable[tuple[int, int, int]]) -> Iterator[_Life]:
    """Runs of releases that have the word, from tokens ordered by first release."""
    life: _Life | None = None
    for start, end, document in tokens:
        if life is not None and start <= life[1]:
            life = (life[0], max(life[1], end), life[2])
        else:
            if life is not None:
                yield life
            life = (start, end, [])
        life[2].append((document, start, end))
    if life is not None:
        yield life


def _store_owners(connection: sqlite3.Connection, owners_sql: str) -> None:
    """The coded lines nearest above each uncoded one.

    An uncoded line is the same line only while everything above it stays the
    same, so its owners hold for every release that has it.
    """
    lines = cast(
        tuple[int],
        connection.execute("SELECT count(*) FROM release_version").fetchone(),
    )[0]
    with query_budget(
        connection, seconds=10 * max(1, lines), operations=50_000_000 * max(1, lines)
    ):
        owners = cast(Iterable[tuple[int, int, int]], connection.execute(owners_sql))
        for count, (item, owner, depth) in enumerate(owners, 1):
            if count > _MAX_OWNERS:
                raise ArtifactError("search attribution count exceeds limit")
            if depth >= _MAX_DEPTH:
                raise ArtifactError("search attribution exceeds hierarchy depth limit")
            _ = connection.execute(
                "INSERT INTO search_owner_item VALUES (?,?)", (item, owner)
            )
