"""Import and damage a reference database whose facts are shared records (#497)."""

import sqlite3
from collections.abc import Iterable
from typing import cast

from minos.ingest.icd10 import ReferenceEvent
from minos.ingest.reference_manifest import SourceManifest
from minos.store.reference_build import import_release
from minos.store.shared_records import (
    begin_sharing,
    end_sharing,
    share_release,
    stage_release,
)

type Release = tuple[SourceManifest, Iterable[ReferenceEvent]]


def import_lines(connection: sqlite3.Connection, *lines: Iterable[Release]) -> None:
    """Import each line's releases, oldest first, as the builder does."""
    begin_sharing(connection)
    for line, releases in enumerate(lines, 1):
        for version, (source, events) in enumerate(releases, 1):
            stage_release(connection)
            import_release(connection, source, events)
            share_release(connection, source.release_id, line, version)
    end_sharing(connection)


def freeze_views(connection: sqlite3.Connection) -> None:
    """Turn every view into a table of its rows, so that a test can damage one.

    A reader of the record tables does not see such a change; only code that reads
    the view does.
    """
    views = [
        name
        for (name,) in cast(
            list[tuple[str]],
            connection.execute(
                "SELECT name FROM sqlite_schema WHERE type = 'view'"
            ).fetchall(),
        )
    ]
    for view in views:
        _ = connection.execute(f"CREATE TABLE frozen_{view} AS SELECT * FROM {view}")  # nosec B608
    for view in views:
        _ = connection.execute(f"DROP VIEW {view}")
    _ = connection.execute("PRAGMA legacy_alter_table = ON")
    for view in views:
        _ = connection.execute(f"ALTER TABLE frozen_{view} RENAME TO {view}")
