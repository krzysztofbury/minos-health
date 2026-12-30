"""Word indexes of names as plain values in the bundle.

Each row holds little-endian integers and floats and newline-separated UTF-8,
checked in full before use: a row that is missing, malformed or of another
version refuses the bundle, and nothing is rebuilt in its place.
"""

import json
import sqlite3
import sys
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import islice
from math import isfinite
from operator import lt
from typing import Literal, cast

from minos.domain.reference import ArtifactError
from minos.store.word_index import (
    MAX_DOCUMENTS,
    MAX_POSTINGS,
    MAX_WORD,
    WordColumns,
)

# Why: raise it with any change to the stored bytes; bundle and image then ship together (#476).
NAME_INDEX_VERSION = 1
MAX_DICTIONARY_ROWS = 400_000
_MAX_TEXT_BYTES = 32 * 1024 * 1024

type IndexKind = Literal["dictionary", "catalog"]


@dataclass(frozen=True)
class StoredIndex:
    """`documents` and `owners` pair up as rows; a catalog index has none."""

    columns: WordColumns
    documents: array[int]
    owners: array[int]


def store_index(
    connection: sqlite3.Connection,
    kind: IndexKind,
    release: str,
    columns: WordColumns,
    rows: tuple[array[int], array[int]] | None = None,
) -> None:
    """Write one index and read it back, so the build fails, not a startup."""
    documents, owners = rows or (None, None)
    _ = connection.execute(
        "INSERT INTO name_index VALUES (?,?,'pl',?,?,?,?,?,?,?,?,?,?)",
        (
            kind,
            release,
            NAME_INDEX_VERSION,
            _text(columns.words),
            _bytes(columns.posting_starts),
            _bytes(columns.postings),
            _bytes(columns.norms),
            _text(columns.lemmas),
            _bytes(columns.lemma_starts),
            _bytes(columns.lemma_words),
            None if documents is None else _bytes(documents),
            None if owners is None else _bytes(owners),
        ),
    )
    _ = load_index(connection, kind, release, "pl")


def load_index(
    connection: sqlite3.Connection, kind: IndexKind, release: str, language: str
) -> StoredIndex:
    key = (kind, release, language)
    sizes = cast(
        tuple[int, ...] | None,
        connection.execute(
            """SELECT version, length(words), length(lemmas), length(postings),
                length(posting_starts), length(norms), length(lemma_starts),
                length(lemma_words), coalesce(length(documents), 0),
                coalesce(length(owners), 0)
            FROM name_index WHERE kind=? AND release_id=? AND language=?""",
            key,
        ).fetchone(),
    )
    if sizes is None:
        raise ArtifactError("stored name index is missing")
    if sizes[0] != NAME_INDEX_VERSION:
        raise ArtifactError("stored name index has another version")
    bounds = (
        _MAX_TEXT_BYTES,
        _MAX_TEXT_BYTES,
        4 * MAX_POSTINGS,
        4 * (MAX_POSTINGS + 1),
        8 * MAX_DOCUMENTS,
        4 * (MAX_DICTIONARY_ROWS + 1),
        4 * MAX_DICTIONARY_ROWS,
        4 * MAX_DICTIONARY_ROWS,
        4 * MAX_DICTIONARY_ROWS,
    )
    if any(size > bound for size, bound in zip(sizes[1:], bounds, strict=True)):
        raise ArtifactError("stored name index exceeds its bound")
    row = cast(
        tuple[bytes, ...],
        connection.execute(
            """SELECT words, posting_starts, postings, norms, lemmas, lemma_starts,
                lemma_words, coalesce(documents, x''), coalesce(owners, x'')
            FROM name_index WHERE kind=? AND release_id=? AND language=?""",
            key,
        ).fetchone(),
    )
    columns = WordColumns(
        _words(row[0]),
        _integers(row[1]),
        _integers(row[2]),
        _floats(row[3]),
        _words(row[4]),
        _integers(row[5]),
        _integers(row[6]),
    )
    _check_runs(columns.posting_starts, columns.postings, len(columns.words))
    _check_positions(columns.postings, len(columns.norms))
    _check_runs(columns.lemma_starts, columns.lemma_words, len(columns.lemmas))
    _check_positions(columns.lemma_words, len(columns.words))
    if columns.norms and not (
        min(columns.norms) > 0 and all(map(isfinite, columns.norms))
    ):
        raise ArtifactError("stored name index has an invalid norm")
    documents, owners = _integers(row[7]), _integers(row[8])
    if len(documents) != len(owners):
        raise ArtifactError("stored name index has mismatched lengths")
    return StoredIndex(columns, documents, owners)


def load_words(
    connection: sqlite3.Connection, systems: Sequence[str] | None = None
) -> set[str]:
    """The words of every stored index, without the rest of each index.

    With `systems`, only of their dictionaries and of the JGP catalogs.
    """
    found: set[str] = set()
    for version, size, kind, release in cast(
        list[tuple[int, int, IndexKind, str]],
        connection.execute(
            """SELECT version, length(words), kind, release_id
            FROM name_index WHERE language='pl' AND (?1 IS NULL OR kind='catalog'
                OR release_id IN (SELECT id FROM source_release
                    WHERE system IN (SELECT value FROM json_each(?1))))
            ORDER BY kind, release_id""",
            (None if systems is None else json.dumps(systems),),
        ).fetchall(),
    ):
        if version != NAME_INDEX_VERSION:
            raise ArtifactError("stored name index has another version")
        if size > _MAX_TEXT_BYTES:
            raise ArtifactError("stored name index exceeds its bound")
        (content,) = cast(
            tuple[bytes],
            connection.execute(
                """SELECT words FROM name_index
                WHERE kind=? AND release_id=? AND language='pl'""",
                (kind, release),
            ).fetchone(),
        )
        found.update(_words(content))
    return found


def ascending[T: (int, str)](values: Sequence[T]) -> bool:
    """Strictly, so sorted and without a repeat."""
    return all(map(lt, values, islice(values, 1, None), strict=False))


def _text(words: Sequence[str]) -> bytes:
    if any("\n" in word for word in words):
        raise ArtifactError("a name index word holds a line break")
    return "\n".join(words).encode()


def _bytes(values: array[int] | array[float]) -> bytes:
    if sys.byteorder == "big":
        values = values[:]
        values.byteswap()
    return values.tobytes()


def _words(content: bytes) -> tuple[str, ...]:
    if not content:
        return ()
    try:
        words = tuple(content.decode().split("\n"))
    except UnicodeDecodeError:
        raise ArtifactError("stored name index is not UTF-8") from None
    if not words[0] or not ascending(words) or max(map(len, words)) > MAX_WORD:
        raise ArtifactError("stored name index words are not sorted and unique")
    return words


def _integers(content: bytes) -> array[int]:
    return cast(array[int], _array("i", content))


def _floats(content: bytes) -> array[float]:
    return cast(array[float], _array("d", content))


def _array(kind: Literal["i", "d"], content: bytes) -> array[int] | array[float]:
    values: array[int] | array[float] = array("i") if kind == "i" else array("d")
    if len(content) % values.itemsize:
        raise ArtifactError("stored name index has a cut value")
    values.frombytes(content)
    if sys.byteorder == "big":
        values.byteswap()
    return values


def _check_runs(starts: array[int], values: array[int], keys: int) -> None:
    if (
        len(starts) != keys + 1
        or starts[0] != 0
        or starts[-1] != len(values)
        or not ascending(starts)
    ):
        raise ArtifactError("stored name index has mismatched lengths")


def _check_positions(positions: array[int], count: int) -> None:
    if positions and not 0 <= min(positions) <= max(positions) < count:
        raise ArtifactError("stored name index position is out of range")
