"""JGP catalogs, modifiers, conditions and memberships as schema 14 keeps them (#497).

An act is imported into temporary tables with the layout and names of the views
that later show it, so its importer and its checks are those of earlier schemas.
It is then moved into tables keyed by the number of its sheet. Texts and the
codes of a list are stored once for all acts, and an act that repeats them names
them again. Because temporary tables hide the views of the same name, they are
dropped before anything else reads an act.
"""

import hashlib
import json
import sqlite3
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from itertools import groupby
from typing import cast

from minos.domain.reference import ArtifactError
from minos.store.membership_records import validate_membership_records
from minos.store.reference_build import reference_sql

_CATALOG = (
    "catalog_sheet",
    "catalog_scope",
    "group_definition",
    "group_base_value",
    "group_scope",
)
_MODIFIERS = ("tariff_modifier", "modifier_period", "modifier_group")
_CONDITIONS = (
    "characteristics_sheet",
    "characteristics_evidence",
    "characteristics_group",
    "characteristics_group_catalog",
    "characteristics_catalog_row",
    "directional_list",
    "characteristics_code",
    "characteristics_code_evidence",
    "directional_member",
    "condition_selector",
    "group_condition",
)
# Why: these two stay tables, and an importer writes only the columns named here.
_SHEET_COLUMNS = {
    "catalog_sheet": "release_id, catalog, layout, worksheet, title",
    "characteristics_sheet": "release_id, catalog, worksheet",
}

type _Member = tuple[str, int, int, str, str]


@contextmanager
def sharing_catalog(connection: sqlite3.Connection) -> Generator[None]:
    with _staged(connection, _CATALOG):
        yield
        _run(connection, "queries/share_catalog.sql")


@contextmanager
def sharing_modifiers(connection: sqlite3.Connection) -> Generator[None]:
    with _staged(connection, _MODIFIERS):
        yield
        _run(connection, "queries/share_modifiers.sql")


@contextmanager
def sharing_conditions(connection: sqlite3.Connection) -> Generator[None]:
    """Import one act inside this; acts come in the order of their publication."""
    with _staged(connection, _CONDITIONS):
        yield
        _name_contents(connection)
        _run(connection, "queries/share_sheets.sql")
        _ = connection.execute("DROP TABLE temp.staged_content")


@contextmanager
def known_conditions(connection: sqlite3.Connection) -> Generator[None]:
    """What the acts imported inside this already stored."""
    _ = connection.execute(
        """CREATE TEMP TABLE known_text (
            source_text TEXT PRIMARY KEY, id INTEGER NOT NULL
        ) STRICT, WITHOUT ROWID"""
    )
    _ = connection.execute(
        """CREATE TEMP TABLE known_content (
            content_id INTEGER PRIMARY KEY, digest BLOB NOT NULL UNIQUE
        ) STRICT"""
    )
    yield
    _ = connection.execute("DROP TABLE temp.known_text")
    _ = connection.execute("DROP TABLE temp.known_content")


@contextmanager
def _staged(connection: sqlite3.Connection, tables: tuple[str, ...]) -> Generator[None]:
    for table in tables:
        _ = connection.execute(
            f"CREATE TEMP TABLE {table} AS SELECT {_columns(table)} FROM main.{table} LIMIT 0"  # nosec B608
        )
    yield
    for table in tables:
        _require_same(connection, table)
    for table in tables:
        _ = connection.execute(f"DROP TABLE temp.{table}")


def _columns(table: str) -> str:
    return _SHEET_COLUMNS.get(table, "*")


def _run(connection: sqlite3.Connection, path: str) -> None:
    for statement in reference_sql(path).split(";"):
        if statement.strip():
            _ = connection.execute(statement)


def _name_contents(connection: sqlite3.Connection) -> None:
    """Give each staged list the number of its codes, a new one for new codes."""
    _ = connection.execute(
        """CREATE TEMP TABLE staged_content (
            catalog TEXT NOT NULL, list_id INTEGER NOT NULL,
            content_id INTEGER NOT NULL, added INTEGER NOT NULL,
            PRIMARY KEY (catalog, list_id)
        ) STRICT, WITHOUT ROWID"""
    )
    rows = cast(
        Iterable[_Member],
        connection.execute(
            """SELECT member.catalog, member.list_id, member.row - list.marker_row,
                member.code, member.marks_json
            FROM temp.directional_member AS member
            JOIN temp.directional_list AS list
              ON list.catalog = member.catalog AND list.id = member.list_id
            ORDER BY member.catalog, member.list_id, member.row"""
        ),
    )
    for (catalog, list_id), members in groupby(rows, key=lambda row: row[:2]):
        content = json.dumps([row[2:] for row in members], separators=(",", ":"))
        digest = hashlib.sha256(content.encode()).digest()
        added = connection.execute(
            "INSERT OR IGNORE INTO temp.known_content (digest) VALUES (?)", (digest,)
        ).rowcount
        _ = connection.execute(
            """INSERT INTO temp.staged_content
            SELECT ?, ?, content_id, ? FROM temp.known_content WHERE digest = ?""",
            (catalog, list_id, added, digest),
        )


def _require_same(connection: sqlite3.Connection, table: str) -> None:
    """The view must show an act exactly as it was read from its source."""
    columns = _columns(table)
    staged = f"SELECT {columns} FROM temp.{table}"  # nosec B608
    stored = f"""SELECT {columns} FROM main.{table}
        WHERE release_id IN (SELECT release_id FROM temp.{table})"""  # nosec B608
    different = cast(
        tuple[int],
        connection.execute(
            f"""SELECT (SELECT count(*) FROM ({staged}))
                <> (SELECT count(*) FROM ({stored}))
                OR EXISTS ({staged} EXCEPT {stored})"""  # nosec B608
        ).fetchone(),
    )[0]
    if different:
        raise ArtifactError(f"shared records do not reproduce an act: {table}")


def validate_condition_records(connection: sqlite3.Connection) -> None:
    """No stored row of the acts is at fault, also where no view shows it."""
    fault = cast(
        tuple[str] | None,
        connection.execute(
            reference_sql("queries/jgp_record_faults.sql").rstrip().rstrip(";")
        ).fetchone(),
    )
    if fault is not None:
        raise ArtifactError(f"shared records are inconsistent: {fault[0]}")
    validate_membership_records(
        connection, reference_sql("queries/act_memberships.sql")
    )
