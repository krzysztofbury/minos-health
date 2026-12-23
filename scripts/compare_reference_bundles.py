"""Compare every row two bundles serve, whatever schema each one stores it in.

Schema 14 shares records between releases and shows them through views with the
schema 13 names (#497). This reads both bundles by those names, release by
release, and reports each table and release that differs. Run it on two builds
of one dataset before a change of the stored format is released.

Not compared, since they describe the build and not the data: migrations, the
schema version, the conditions receipt and the full-text indexes, which each
build checks against the rows compared here. Schema 14 has no description ids;
that each id named the description of its own row is checked instead.
"""

import argparse
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

from minos.store.artifact import DATABASE_NAME
from minos.store.reference import read_artifact_manifest
from minos.store.reference_build import tables_for

RELEASE = "source_release_id"
BATCH_ROWS = 4096
BUILD_KEYS = "('schema_version', 'conditions_check')"
UNSTORED_IDS = {("concept_description", "id"), ("search_document", "description_id")}
VIEW_KEYS = {
    "concept_description": ("node_ordinal", "language", "description_type"),
}
WRONG_DESCRIPTION_IDS = """SELECT count(*) FROM search_document AS document
    LEFT JOIN concept_description AS description ON description.id = document.description_id
    WHERE document.description_type <> 'context'
      AND (description.source_release_id, description.node_ordinal,
           description.language, description.description_type)
        IS NOT (document.source_release_id, document.node_ordinal,
                document.language, document.description_type)"""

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
    names = [name for name in columns if (table, name) not in UNSTORED_IDS]
    primary = sorted((pk, name) for name, pk in columns.items() if pk)
    key = VIEW_KEYS.get(table) or tuple(name for _, name in primary) or tuple(names)
    where = f"{RELEASE} = ?" if RELEASE in columns else "? IS NULL"
    if table == "build_metadata":
        where += f" AND key NOT IN {BUILD_KEYS}"
    return (
        f"SELECT {','.join(names)} FROM {table} WHERE {where} ORDER BY {','.join(key)}"
    )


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
            query = _query(left, table)
            row = _first_difference(
                left.execute(query, (release,)), right.execute(query, (release,))
            )
            compared += 1
            if row is not None:
                differences.append(Difference(table, release, row))
        if "description_id" in _columns(left, "search_document"):
            wrong = cast(tuple[int], left.execute(WRONG_DESCRIPTION_IDS).fetchone())[0]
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
