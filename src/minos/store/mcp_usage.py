"""Daily MCP usage counts (#463): a day, a name and two numbers, nothing else."""

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import NamedTuple, cast

USAGE_DATABASE = Path("/var/lib/minos/usage/mcp-usage.sqlite3")
# Why: parentheses cannot occur in a tool name, so these never collide with one.
SESSION = "(session)"
UNKNOWN_TOOL = "(unknown)"
BUSY_TIMEOUT_S = 2.0
_SCHEMA = """
CREATE TABLE IF NOT EXISTS mcp_usage_daily (
    day TEXT NOT NULL,
    name TEXT NOT NULL,
    calls INTEGER NOT NULL CHECK (calls >= 0),
    errors INTEGER NOT NULL CHECK (errors BETWEEN 0 AND calls),
    PRIMARY KEY (day, name)
) STRICT, WITHOUT ROWID
"""


class UsageKey(NamedTuple):
    day: date
    name: str


class UsageCount(NamedTuple):
    calls: int
    errors: int


class UsageRow(NamedTuple):
    day: str
    name: str
    calls: int
    errors: int


def add_usage(database: Path, counts: Mapping[UsageKey, UsageCount]) -> None:
    """Add the counts in one transaction; two API colours may write at once."""
    with closing(sqlite3.connect(database, timeout=BUSY_TIMEOUT_S)) as connection:
        with connection:
            _ = connection.execute("BEGIN IMMEDIATE")
            _ = connection.execute(_SCHEMA)
            _ = connection.executemany(
                """
                INSERT INTO mcp_usage_daily (day, name, calls, errors)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (day, name) DO UPDATE SET
                    calls = calls + excluded.calls,
                    errors = errors + excluded.errors
                """,
                [
                    (key.day.isoformat(), key.name, count.calls, count.errors)
                    for key, count in counts.items()
                ],
            )


def read_usage(database: Path, days: int) -> list[UsageRow]:
    """The newest `days` days that have counts, newest first, names in order."""
    uri = database.absolute().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=BUSY_TIMEOUT_S)) as connection:
        rows = cast(
            list[tuple[str, str, int, int]],
            connection.execute(
                """
                SELECT day, name, calls, errors FROM mcp_usage_daily
                WHERE day IN (
                    SELECT DISTINCT day FROM mcp_usage_daily ORDER BY day DESC LIMIT ?
                )
                ORDER BY day DESC, name
                """,
                (days,),
            ).fetchall(),
        )
    return [UsageRow(*row) for row in rows]
