"""Move imported rows from temporary tables into the records of schema 14 (#497).

A source is imported into temporary tables with the layout and names of the views
that later show it, so its importer and its checks are those of earlier schemas.
Because temporary tables hide the views of the same name, they are dropped before
anything else reads the source.
"""

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from typing import cast

from minos.domain.reference import ArtifactError
from minos.store.reference_build import reference_sql

# Why: these stay tables, and an importer writes only the columns named here.
_WRITTEN = {
    "catalog_sheet": "release_id, catalog, layout, worksheet, title",
    "characteristics_sheet": "release_id, catalog, worksheet",
    "jgp_statistics_report": "release_id, report_month, published_on, sha256",
}


@contextmanager
def staged(
    connection: sqlite3.Connection, tables: tuple[str, ...], source: str
) -> Generator[None]:
    for table in tables:
        _ = connection.execute(
            f"CREATE TEMP TABLE {table} AS SELECT {_columns(table)} FROM main.{table} LIMIT 0"  # nosec B608
        )
    yield
    for table in tables:
        _require_same(connection, table, source)
    for table in tables:
        _ = connection.execute(f"DROP TABLE temp.{table}")


def run_statements(connection: sqlite3.Connection, path: str) -> None:
    for statement in reference_sql(path).split(";"):
        if statement.strip():
            _ = connection.execute(statement)


def _columns(table: str) -> str:
    return _WRITTEN.get(table, "*")


def _require_same(connection: sqlite3.Connection, table: str, source: str) -> None:
    """The view must show a source exactly as it was read."""
    columns = _columns(table)
    staged_rows = f"SELECT {columns} FROM temp.{table}"  # nosec B608
    stored = f"""SELECT {columns} FROM main.{table}
        WHERE release_id IN (SELECT release_id FROM temp.{table})"""  # nosec B608
    different = cast(
        tuple[int],
        connection.execute(
            f"""SELECT (SELECT count(*) FROM ({staged_rows}))
                <> (SELECT count(*) FROM ({stored}))
                OR EXISTS ({staged_rows} EXCEPT {stored})"""  # nosec B608
        ).fetchone(),
    )[0]
    if different:
        raise ArtifactError(f"shared records do not reproduce {source}: {table}")
