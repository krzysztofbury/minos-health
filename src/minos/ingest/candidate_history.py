"""Prove that a candidate bundle still holds everything the live bundle serves.

Contents are compared, not row counts, for every table the live database lists,
so a table added later is covered without a change here. Rows of a terminology
release are read per release; every other table must be equal as a whole. Only
what adding a release has to change is allowed for: row numbers shift, the
previous release gets its end date and synonyms pinned to it lose the pin.
"""

import json
import sqlite3
import sys
from array import array
from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

from minos.ingest.icd10_candidate import CandidateRejected

_RELEASE = "source_release_id"
_BATCH_ROWS = 4096
# Why: these ids number rows across the whole bundle, so an added release shifts them.
_NUMBERED = {
    ("concept_description", "id"): "concept_description",
    ("search_document", "id"): "search_document",
    ("search_document", "description_id"): "concept_description",
    ("search_owner", "document_id"): "search_document",
    ("search_token", "document_id"): "search_document",
}

type _Row = tuple[object, ...]
type _Spans = dict[tuple[str, str], tuple[int, int]]


@dataclass(frozen=True, slots=True)
class Transition:
    """The live releases, the one the candidate closes and the new ones."""

    live: tuple[str, ...]
    closed: str
    successor: str
    added: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Table:
    name: str
    columns: tuple[str, ...]
    key: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Side:
    connection: sqlite3.Connection
    spans: _Spans

    @classmethod
    def of(cls, connection: sqlite3.Connection) -> _Side:
        return cls(connection, _spans(connection))

    def first(self, numbering: str, release: str) -> int:
        return self.spans.get((numbering, release), (0, 0))[0]


def require_unchanged_history(
    built: sqlite3.Connection, served: sqlite3.Connection, change: Transition
) -> None:
    """Refuse a candidate in which any live row is altered, missing or joined."""
    tables = _tables(served)
    if _tables(built) != tables:
        raise CandidateRejected("history", "bundle_layout_changed")
    left, right = _Side.of(built), _Side.of(served)
    for table in tables:
        special = _SPECIAL.get(table.name)
        if special is not None:
            same = special(left, right, change)
        elif _RELEASE in table.columns:
            same = all(_same_release(left, right, table, item) for item in change.live)
        else:
            same = _same_table(left, right, table)
        if not same:
            terminology = table.name in _SPECIAL or _RELEASE in table.columns
            raise CandidateRejected(
                "history",
                "live_release_rows_changed"
                if terminology
                else "non_terminology_rows_changed",
            )


def _tables(connection: sqlite3.Connection) -> tuple[_Table, ...]:
    """Ordinary tables; the build checks each full-text index against its rows."""
    names = cast(
        list[tuple[str]],
        connection.execute(
            """SELECT name FROM pragma_table_list WHERE schema = 'main'
            AND type = 'table' AND name NOT LIKE 'sqlite~_%' ESCAPE '~' ORDER BY name"""
        ).fetchall(),
    )
    tables: list[_Table] = []
    for (name,) in names:
        rows = cast(
            list[tuple[str, int]],
            connection.execute(
                "SELECT name, pk FROM pragma_table_info(?) ORDER BY cid", (name,)
            ).fetchall(),
        )
        key = tuple(column for column, pk in sorted(rows, key=lambda row: row[1]) if pk)
        tables.append(_Table(name, tuple(column for column, _ in rows), key))
    return tuple(tables)


def _spans(connection: sqlite3.Connection) -> _Spans:
    """First and last id of each release in the tables that number rows."""
    spans: _Spans = {}
    for table in sorted(set(_NUMBERED.values())):
        rows = cast(
            list[tuple[str, int, int]],
            connection.execute(
                f"SELECT {_RELEASE}, min(id), max(id) FROM {table} GROUP BY 1"  # nosec B608
            ).fetchall(),
        )
        spans |= {(table, release): (first, last) for release, first, last in rows}
    return spans


def _same_table(built: _Side, served: _Side, table: _Table) -> bool:
    query = f"SELECT {','.join(table.columns)} FROM {table.name} ORDER BY {','.join(table.key)}"  # nosec B608
    return _same_rows(built.connection.execute(query), served.connection.execute(query))


def _same_release(built: _Side, served: _Side, table: _Table, release: str) -> bool:
    return _same_rows(
        _release_rows(built, table, release), _release_rows(served, table, release)
    )


def _release_rows(side: _Side, table: _Table, release: str) -> sqlite3.Cursor:
    """One release's rows, its global row numbers counted from its first one."""
    columns: list[str] = []
    values: list[object] = []
    for column in table.columns:
        numbering = _NUMBERED.get((table.name, column))
        if numbering is None:
            columns.append(column)
        else:
            columns.append(f"{column} - ?")
            values.append(side.first(numbering, release))
    where = f"{_RELEASE} = ?"
    values.append(release)
    if table.key == ("id",):
        # Why: reading the id range beats sorting a release found through an index.
        where = f"+{where} AND id BETWEEN ? AND ?"
        values += side.spans.get((table.name, release), (0, 0))
    return side.connection.execute(
        f"SELECT {','.join(columns)} FROM {table.name} WHERE {where} ORDER BY {','.join(f'{table.name}.{column}' for column in table.key)}",  # nosec B608
        values,
    )


def _same_rows(built: sqlite3.Cursor, served: sqlite3.Cursor) -> bool:
    while True:
        rows = cast(list[_Row], served.fetchmany(_BATCH_ROWS))
        if cast(list[_Row], built.fetchmany(_BATCH_ROWS)) != rows:
            return False
        if not rows:
            return True


def _same_sources(built: _Side, served: _Side, change: Transition) -> bool:
    """Only the closed release may differ, and only by its successor's start."""
    query = "SELECT * FROM source_release ORDER BY id"
    before = _by_id(served.connection.execute(query))
    after = _by_id(built.connection.execute(query))
    if after.keys() != {*before, *change.added}:
        return False
    before[change.closed]["valid_to"] = after[change.successor]["valid_from"]
    return all(after[release] == row for release, row in before.items())


def _by_id(cursor: sqlite3.Cursor) -> dict[str, dict[str, object]]:
    names = [cast(str, item[0]) for item in cursor.description]
    values = cast(list[_Row], cursor.fetchall())
    rows = [dict(zip(names, row, strict=True)) for row in values]
    return {cast(str, row["id"]): row for row in rows}


def _same_synonyms(built: _Side, served: _Side, change: Transition) -> bool:
    query = "SELECT * FROM search_synonym ORDER BY id"
    expected = _by_id(served.connection.execute(query))
    pin = f'"release_id":"{change.closed}",'
    for row in expected.values():
        row["entry_json"] = cast(str, row["entry_json"]).replace(pin, "", 1)
    return _by_id(built.connection.execute(query)) == expected


def _same_metadata(built: _Side, served: _Side, change: Transition) -> bool:
    """The other keys describe the build; opening a bundle checks those it needs."""
    live = {
        release: target
        for release, target in _supporting(built.connection).items()
        if not {release, target} <= {*change.added}
    }
    return live == _supporting(served.connection)


def _supporting(connection: sqlite3.Connection) -> dict[str, str]:
    row = cast(
        tuple[str] | None,
        connection.execute(
            "SELECT value FROM build_metadata WHERE key='supporting_sources'"
        ).fetchone(),
    )
    return {} if row is None else cast(dict[str, str], json.loads(row[0]))


def _same_name_indexes(built: _Side, served: _Side, change: Transition) -> bool:
    query = """SELECT release_id, documents, kind, language, version, words,
        posting_starts, postings, norms, lemmas, lemma_starts, lemma_words, owners
        FROM name_index WHERE release_id NOT IN (SELECT value FROM json_each(?))
        ORDER BY kind, release_id, language"""
    added = (json.dumps(change.added),)
    left = built.connection.execute(query, added)
    right = served.connection.execute(query, added)
    while True:
        # Why: one index is megabytes, so only one of each side is held at a time.
        before = cast(
            tuple[str, bytes | None, *tuple[object, ...]] | None, right.fetchone()
        )
        after = cast(
            tuple[str, bytes | None, *tuple[object, ...]] | None, left.fetchone()
        )
        if before is None or after is None:
            return before is after
        if (
            after[0] != before[0]
            or after[2:] != before[2:]
            or _positions(after[1], built.first("search_document", after[0]))
            != _positions(before[1], served.first("search_document", before[0]))
        ):
            return False


def _positions(documents: bytes | None, first: int) -> list[int] | None:
    if documents is None:
        return None
    values = array("i")
    values.frombytes(documents)
    if sys.byteorder == "big":
        values.byteswap()
    return [value - first for value in values]


_SPECIAL: dict[str, Callable[[_Side, _Side, Transition], bool]] = {
    "build_metadata": _same_metadata,
    "name_index": _same_name_indexes,
    "search_synonym": _same_synonyms,
    "source_release": _same_sources,
}
