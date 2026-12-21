"""Private report of the daily MCP usage counts (#463)."""

import json
import sqlite3
from argparse import ArgumentParser, ArgumentTypeError
from itertools import groupby
from pathlib import Path
from typing import TypedDict, cast

from minos.store.mcp_usage import SESSION, USAGE_DATABASE, read_usage

DEFAULT_DAYS = 30
MAX_DAYS = 3660


class ToolUsage(TypedDict):
    name: str
    calls: int
    errors: int


class DayUsage(TypedDict):
    day: str
    sessions: int
    calls: int
    errors: int
    tools: list[ToolUsage]


def _days(value: str) -> int:
    if not value.isascii() or not value.isdigit() or not 1 <= int(value) <= MAX_DAYS:
        raise ArgumentTypeError("days are out of range")
    return int(value)


def add_usage_arguments(parser: ArgumentParser) -> None:
    _ = parser.add_argument("--database", type=Path, default=USAGE_DATABASE)
    _ = parser.add_argument("--days", type=_days, default=DEFAULT_DAYS)
    _ = parser.add_argument("--json", action="store_true", dest="usage_json")


def usage_days(database: Path, days: int) -> list[DayUsage]:
    report: list[DayUsage] = []
    for day, group in groupby(read_usage(database, days), key=lambda row: row.day):
        rows = list(group)
        tools = [
            ToolUsage(name=row.name, calls=row.calls, errors=row.errors)
            for row in rows
            if row.name != SESSION
        ]
        report.append(
            DayUsage(
                day=day,
                sessions=sum(row.calls for row in rows if row.name == SESSION),
                calls=sum(tool["calls"] for tool in tools),
                errors=sum(tool["errors"] for tool in tools),
                tools=tools,
            )
        )
    return report


def format_usage(report: list[DayUsage]) -> str:
    lines: list[str] = []
    for day in report:
        lines.append(
            f"{day['day']}  sessions {day['sessions']}"
            + f"  calls {day['calls']}  errors {day['errors']}"
        )
        lines.extend(
            f"  {tool['name']}  calls {tool['calls']}  errors {tool['errors']}"
            for tool in day["tools"]
        )
    return "\n".join(lines)


def execute_mcp_usage(arguments: dict[str, object]) -> int:
    database, days = cast(Path, arguments["database"]), cast(int, arguments["days"])
    try:
        report = usage_days(database, days)
    except sqlite3.Error, OSError:
        return 1
    if arguments.get("usage_json") is True:
        print(json.dumps({"version": 1, "days": report}, separators=(",", ":")))
    else:
        print(format_usage(report))
    return 0
