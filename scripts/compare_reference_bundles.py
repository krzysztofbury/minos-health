"""Compare every row two bundles serve, whatever schema each one stores it in.

Schema 14 shares records between releases and shows them through views with the
schema 13 names (#497). This reads both bundles by those names, release by
release, and reports each table and release that differs. Run it on two builds
of one dataset before a change of the stored format is released.

A search document has one id per bundle, so an id is compared as the document it
names: its line, language and type. Two bundles of schema 14 are also compared by
their records, whose ids are equal when one dataset is built twice.

Not compared, since they describe the build and not the data: migrations, the
schema version, the conditions receipt and the full-text indexes, which each
build checks against the rows compared here. Schema 14 has no description ids and
no list of a document's words beside the words themselves; that each id named the
description of its own row, and each list the words of its document, is checked
instead.
"""

import argparse
import json
import sqlite3
import struct
from collections.abc import Iterator
from contextlib import closing
from dataclasses import asdict, dataclass
from itertools import zip_longest
from pathlib import Path
from typing import cast

from minos.store.artifact import DATABASE_NAME
from minos.store.reference import read_artifact_manifest
from minos.store.reference_build import tables_for

RELEASE = "source_release_id"
BATCH_ROWS = 4096
BUILD_KEYS = "('schema_version', 'conditions_check')"
UNSTORED = {
    ("concept_description", "id"),
    ("search_document", "id"),
    ("search_document", "description_id"),
    ("search_document", "token_text"),
}
VIEW_KEYS = {
    "concept_description": ("node_ordinal", "language", "description_type"),
    "search_document": ("node_ordinal", "language", "description_type"),
}
NAMED_DOCUMENT = """(SELECT json_array(node_ordinal, language, description_type)
    FROM search_document AS document WHERE document.id = {0}.document_id
    AND document.source_release_id = {0}.source_release_id) AS document_id"""
WRONG_DESCRIPTION_IDS = """SELECT count(*) FROM search_document AS document
    LEFT JOIN concept_description AS description ON description.id = document.description_id
    WHERE document.description_type <> 'context'
      AND (description.source_release_id, description.node_ordinal,
           description.language, description.description_type)
        IS NOT (document.source_release_id, document.node_ordinal,
                document.language, document.description_type)"""
WRONG_WORD_LISTS = """SELECT count(*) FROM search_document AS document
    LEFT JOIN (SELECT document_id, group_concat(word, ' ' ORDER BY word) AS words
               FROM search_token GROUP BY document_id) AS token
      ON token.document_id = document.id
    WHERE document.token_text <> coalesce(token.words, '')"""

type Row = tuple[object, ...]


@dataclass(frozen=True)
class Difference:
    table: str
    release: str | None
    row: int


def _open(bundle: Path) -> sqlite3.Connection:
    uri = (bundle / DATABASE_NAME).resolve().as_uri() + "?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)


def _columns(connection: sqlite3.Connection, table: str) -> dict[str, int]:
    rows = connection.execute("SELECT name, pk FROM pragma_table_info(?)", (table,))
    return dict(cast(list[tuple[str, int]], rows.fetchall()))


def _query(before: sqlite3.Connection, table: str) -> str:
    """Selected and ordered by names both schemas have."""
    columns = _columns(before, table)
    names = [name for name in columns if (table, name) not in UNSTORED]
    primary = sorted((pk, name) for name, pk in columns.items() if pk)
    key = VIEW_KEYS.get(table) or tuple(name for _, name in primary) or tuple(names)
    where = f"{RELEASE} = ?" if RELEASE in columns else "? IS NULL"
    if table == "build_metadata":
        where += f" AND key NOT IN {BUILD_KEYS}"
    selected = [
        NAMED_DOCUMENT.format(table)
        if name == "document_id" and RELEASE in columns
        else name
        for name in names
    ]
    order = (str(names.index(name) + 1) for name in key)
    return f"SELECT {','.join(selected)} FROM {table} WHERE {where} ORDER BY {','.join(order)}"


def _named_index(connection: sqlite3.Connection) -> Iterator[Row]:
    """Each stored name index with its document ids replaced by what they name."""
    cursor = connection.execute("SELECT * FROM name_index ORDER BY kind, release_id")
    names = [cast(str, item[0]) for item in cursor.description]
    for row in cast(Iterator[Row], cursor):
        values = dict(zip(names, row, strict=True))
        stored = cast(bytes | None, values["documents"])
        if stored is not None:
            rows = cast(
                Iterator[tuple[int, int, str]],
                connection.execute(
                    """SELECT id, node_ordinal, description_type
                    FROM search_document WHERE source_release_id = ?""",
                    (values["release_id"],),
                ),
            )
            named = {identity: (ordinal, kind) for identity, ordinal, kind in rows}
            documents = cast(
                tuple[int, ...], struct.unpack(f"<{len(stored) // 4}i", stored)
            )
            values["documents"] = [named.get(document) for document in documents]
        yield tuple(values.values())


def _first_difference(before: sqlite3.Cursor, after: sqlite3.Cursor) -> int | None:
    """The number of the first row that differs, or None when all are equal."""
    read = 0
    while True:
        left = cast(list[Row], before.fetchmany(BATCH_ROWS))
        right = cast(list[Row], after.fetchmany(BATCH_ROWS))
        if left != right:
            pairs = zip(left, right, strict=False)
            same = (index for index, (a, b) in enumerate(pairs) if a != b)
            return read + next(same, min(len(left), len(right))) + 1
        if not left:
            return None
        read += len(left)


def _parts(
    before: sqlite3.Connection, tables: tuple[str, ...]
) -> Iterator[tuple[str, str | None]]:
    found = before.execute("SELECT id FROM source_release ORDER BY id").fetchall()
    releases = [release for (release,) in cast(list[tuple[str]], found)]
    for table in tables:
        if RELEASE in _columns(before, table):
            yield from ((table, release) for release in releases)
        else:
            yield table, None


def compare(before: Path, after: Path) -> tuple[int, list[Difference]]:
    """How many tables, split by release, were compared, and which differ."""
    schemas = [read_artifact_manifest(item).schema_version for item in (before, after)]
    if schemas[0] > schemas[1]:
        raise ValueError("the bundle with the older schema comes first")
    tables = (*tables_for(schemas[0]), "build_metadata")
    differences: list[Difference] = []
    compared = 0
    with closing(_open(before)) as left, closing(_open(after)) as right:
        for table, release in _parts(left, tables):
            if table == "name_index":
                compared += 1
                pairs = zip_longest(_named_index(left), _named_index(right))
                differences += [
                    Difference(table, None, row)
                    for row, (a, b) in enumerate(pairs, 1)
                    if a != b
                ][:1]
                continue
            query = _query(left, table)
            row = _first_difference(
                left.execute(query, (release,)), right.execute(query, (release,))
            )
            compared += 1
            if row is not None:
                differences.append(Difference(table, release, row))
        for column, query in (
            ("description_id", WRONG_DESCRIPTION_IDS),
            ("token_text", WRONG_WORD_LISTS),
        ):
            if column in _columns(left, "search_document"):
                wrong = cast(tuple[int], left.execute(query).fetchone())[0]
                compared += 1
                if wrong:
                    differences.append(Difference("search_document", None, wrong))
    return compared, differences


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("before", type=Path, help="the bundle in the older schema")
    _ = parser.add_argument("after", type=Path)
    args = parser.parse_args()
    compared, differences = compare(cast(Path, args.before), cast(Path, args.after))
    print(
        json.dumps(
            {
                "event": "reference_bundles_compared",
                "compared": compared,
                "differences": [asdict(item) for item in differences],
            }
        )
    )
    if differences:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
