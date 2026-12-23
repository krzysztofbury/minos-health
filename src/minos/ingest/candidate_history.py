"""Prove that a candidate bundle still holds everything the live bundle serves.

Contents are compared, not row counts, for every table the live database lists,
so a table added later is covered without a change here. Rows of a terminology
release are read per release; every other table must be equal as a whole. From
schema 14 releases share their records, search rows included, so each release is
read through the views that put it back together. A shared table that no view
shows would be compared as a whole and refused, never skipped, and a column added
to one later is refused until this check compares it. Only what adding a release has to
change is allowed for: row numbers shift, the previous release gets its end date
and synonyms pinned to it lose the pin.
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

# Why: a view has no key of its own, and rows compare in a fixed order.
_VIEW_KEYS = {
    "concept": ("node_ordinal",),
    "concept_description": ("node_ordinal", "language", "description_type"),
    "reference_line": ("ordinal",),
    "reference_node": ("ordinal",),
    "reference_node_attribute": ("node_ordinal", "name"),
    "reference_relation": ("child_ordinal", "parent_ordinal", "relation_type"),
    "search_document": ("node_ordinal", "language", "description_type"),
    "search_owner": ("document_id", "concept_ordinal"),
    "search_token": ("language", "word", "document_id"),
    "search_word": ("language", "word"),
    "search_word_folded": ("language", "folded", "word"),
    "search_word_lemma": ("language", "lemma", "word"),
}
# Why: a shared document keeps one id in every release, so an id compares as the text it names.
_NAMED_DOCUMENT = """(SELECT json_array(position.ordinal, document.language, document.description_type)
    FROM search_document_record AS document
    JOIN node_position AS position ON position.item_id = document.item_id
     AND position.version_id = (SELECT id FROM release_version WHERE release_id = {release})
    WHERE document.id = {column})"""
_SHOWN_BY_VIEWS = {
    "attribute_record": frozenset(
        ("item_id", "name", "from_version", "to_version", "source_order", "source_text")
    ),
    "description_record": frozenset(
        (
            "item_id",
            "language",
            "description_type",
            "from_version",
            "to_version",
            "source_text",
            "normalized_text",
        )
    ),
    "node_position": frozenset(("version_id", "ordinal", "item_id")),
    "node_record": frozenset(
        ("item_id", "from_version", "to_version", "kind", "source_code", "source_text")
    ),
    "relation_record": frozenset(
        ("parent_id", "child_id", "relation_type", "from_version", "to_version")
    ),
    "search_document_record": frozenset(
        (
            "id",
            "line",
            "item_id",
            "from_version",
            "to_version",
            "language",
            "description_type",
            "attribute_name",
            "normalized_text",
            "token_text",
            "folded_text",
        )
    ),
    "search_folded_record": frozenset(
        ("line", "language", "folded", "from_version", "to_version", "word_id")
    ),
    "search_lemma_record": frozenset(
        ("line", "language", "lemma", "from_version", "to_version", "word_id")
    ),
    "search_life": frozenset(("line", "language", "from_version", "to_version")),
    "search_owner_item": frozenset(("item_id", "owner_id")),
    "search_token_record": frozenset(("word_id", "document_id")),
    "search_word_record": frozenset(
        (
            "id",
            "line",
            "language",
            "word",
            "characters",
            "from_version",
            "to_version",
            "covered_to",
        )
    ),
    "terminology_item": frozenset(("id", "line", "lookup_code")),
}
# Why: a column outside these sets reaches no comparison, so its table is refused.
_COMPARED_COLUMNS = {
    **_SHOWN_BY_VIEWS,
    "release_version": frozenset(("id", "release_id", "line", "version")),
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
    view: bool = False


@dataclass(frozen=True, slots=True)
class _Side:
    connection: sqlite3.Connection
    spans: _Spans

    @classmethod
    def of(cls, connection: sqlite3.Connection, tables: tuple[_Table, ...]) -> _Side:
        return cls(connection, _spans(connection, tables))

    def first(self, numbering: str, release: str) -> int:
        return self.spans.get((numbering, release), (0, 0))[0]


def require_unchanged_history(
    built: sqlite3.Connection, served: sqlite3.Connection, change: Transition
) -> None:
    """Refuse a candidate in which any live row is altered, missing or joined."""
    tables = _tables(served)
    if _tables(built) != tables:
        raise CandidateRejected("history", "bundle_layout_changed")
    for table in tables:
        columns = frozenset(table.columns)
        if columns - _COMPARED_COLUMNS.get(table.name, columns):
            raise CandidateRejected("history", "shared_column_not_compared")
    left, right = _Side.of(built, tables), _Side.of(served, tables)
    for table in tables:
        if table.name in _SHOWN_BY_VIEWS:
            continue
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
    """Ordinary tables, and the views that show shared records.

    The build checks each full-text index against its rows.
    """
    names = cast(
        list[tuple[str, bool]],
        connection.execute(
            """SELECT name, type = 'view' FROM pragma_table_list WHERE schema = 'main'
            AND (type = 'table' AND name NOT LIKE 'sqlite~_%' ESCAPE '~'
                OR type = 'view' AND name IN (SELECT value FROM json_each(?)))
            ORDER BY name""",
            (json.dumps(list(_VIEW_KEYS)),),
        ).fetchall(),
    )
    tables: list[_Table] = []
    for name, view in names:
        rows = cast(
            list[tuple[str, int]],
            connection.execute(
                "SELECT name, pk FROM pragma_table_info(?) ORDER BY cid", (name,)
            ).fetchall(),
        )
        key = tuple(column for column, pk in sorted(rows, key=lambda row: row[1]) if pk)
        columns = tuple(column for column, _ in rows)
        tables.append(
            _Table(name, columns, key or _VIEW_KEYS.get(name, columns), bool(view))
        )
    return tuple(tables)


def _spans(connection: sqlite3.Connection, tables: tuple[_Table, ...]) -> _Spans:
    """First and last id of each release in the tables that number rows."""
    spans: _Spans = {}
    numbering = {
        table.name for table in tables if "id" in table.columns and not table.view
    }
    for table in sorted(numbering.intersection(_NUMBERED.values())):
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
    """One release's rows, without the numbers that depend on the whole bundle.

    A copied row's number is counted from the release's first row; a shared
    document's number stands for the document it names.
    """
    columns: dict[str, str] = {}
    values: list[object] = []
    for column in table.columns:
        numbering = _NUMBERED.get((table.name, column))
        if numbering is None:
            columns[column] = column
        elif table.view:
            columns[column] = _NAMED_DOCUMENT.format(
                release=f"{table.name}.{_RELEASE}", column=f"{table.name}.{column}"
            )
        else:
            columns[column] = f"{column} - ?"
            values.append(side.first(numbering, release))
    where = f"{_RELEASE} = ?"
    values.append(release)
    if "id" in table.columns and not table.view and (table.name, "id") in _NUMBERED:
        # Why: reading the id range beats sorting a release found through an index.
        where = f"+{where} AND id BETWEEN ? AND ?"
        values += side.spans.get((table.name, release), (0, 0))
    order = (
        str(table.columns.index(column) + 1) if table.view else f"{table.name}.{column}"
        for column in table.key
    )
    return side.connection.execute(
        f"SELECT {','.join(columns.values())} FROM {table.name} WHERE {where} ORDER BY {','.join(order)}",  # nosec B608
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


def _same_versions(built: _Side, served: _Side, change: Transition) -> bool:
    """Numbers shift with an added release; lines and the order in them do not."""
    query = """SELECT release_id, line FROM release_version
        WHERE release_id NOT IN (SELECT value FROM json_each(?))
        ORDER BY line, version"""
    added = (json.dumps(change.added),)
    return _same_rows(
        built.connection.execute(query, added), served.connection.execute(query, added)
    )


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
    query = """SELECT * FROM name_index
        WHERE release_id NOT IN (SELECT value FROM json_each(?))
        ORDER BY kind, release_id, language"""
    added = (json.dumps(change.added),)
    left = built.connection.execute(query, added)
    right = served.connection.execute(query, added)
    while True:
        # Why: one index is megabytes, so only one of each side is held at a time.
        before = _name_index(served, right)
        if _name_index(built, left) != before:
            return False
        if before is None:
            return True


def _name_index(side: _Side, cursor: sqlite3.Cursor) -> dict[str, object] | None:
    """The next index with every column, its positions counted within its release."""
    values = cast(_Row | None, cursor.fetchone())
    if values is None:
        return None
    names = [cast(str, item[0]) for item in cursor.description]
    row = dict(zip(names, values, strict=True))
    row["documents"] = _documents(
        side, cast(str, row["release_id"]), cast(bytes | None, row["documents"])
    )
    return row


def _documents(side: _Side, release: str, stored: bytes | None) -> list[object] | None:
    """The documents of an index, by what they are and not by their number."""
    if stored is None:
        return None
    values = array("i")
    values.frombytes(stored)
    if sys.byteorder == "big":
        values.byteswap()
    if ("search_document", release) in side.spans:
        first = side.first("search_document", release)
        return [value - first for value in values]
    rows = cast(
        list[tuple[int, int, str, str]],
        side.connection.execute(
            f"""SELECT id, node_ordinal, language, description_type
            FROM search_document WHERE {_RELEASE} = ?""",  # nosec B608
            (release,),
        ).fetchall(),
    )
    named = {identity: name for identity, *name in rows}
    return [named.get(value) for value in values]


_SPECIAL: dict[str, Callable[[_Side, _Side, Transition], bool]] = {
    "build_metadata": _same_metadata,
    "name_index": _same_name_indexes,
    "release_version": _same_versions,
    "search_synonym": _same_synonyms,
    "source_release": _same_sources,
}
