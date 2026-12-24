import json
import os
import re
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from difflib import unified_diff
from itertools import islice
from pathlib import Path
from typing import cast

from minos.domain.source_flow import PUBLISHER_INCIDENT_RULES

_STATUS_FORMAT_VERSION = 1
_CONTROL_SCHEMA_VERSION = 4
_MAX_SOURCES = 128
_MAX_SCHEDULES_PER_SOURCE = 2
_MAX_RECENT_CHANGES_PER_SOURCE = 10
_MAX_OPEN_INCIDENTS = 10
_MAX_PRODUCTS_PER_SOURCE = 10
_MAX_TIMESTAMP_MS = 253_402_300_799_999
_MAX_QUERY_SECONDS = 10.0
_PROGRESS_INTERVAL_INSTRUCTIONS = 1000
_MAX_PROGRESS_CALLBACKS = 100_000
# Setup, BEGIN, validation, source listing, and global incidents use nine
# executes; each of the at most 128 sources uses exactly eight more.
_FIXED_SQL_EXECUTES = 9
_SQL_EXECUTES_PER_SOURCE = 8
_MAX_FAILURE_DETAILS_BYTES = 65_536
_MAX_CHANGE_CATEGORIES = 64
_FAILURE_STEP = re.compile(r"[a-z][a-z0-9_-]{0,31}:[a-z][a-z0-9_]{0,47}")
_FAILURE_LABEL = re.compile(r"[a-z][a-z_]{0,31}")
_FAILURE_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
_MAX_SQL_EXECUTES = _FIXED_SQL_EXECUTES + (_MAX_SOURCES * _SQL_EXECUTES_PER_SOURCE)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# Immutable reader metadata duplicated from database/control/sqlite/migrations/*.sql
# and schema.sql so this command never imports migration execution/runtime code.
_EXPECTED_MIGRATIONS: tuple[tuple[int, str, str, str, int], ...] = (
    (
        1,
        "initial_control_schema",
        "be2adaa27b180d1b6f5677887b5e649a536cdd81b13a252018ab43b8cb63832b",
        "936380d5b230f7521bd409d18022af96d83b1befccde676d52cee404f8ba116c",
        1,
    ),
    (
        2,
        "durable_schedule_obligations",
        "f965414badfdc0f8d2be1366cc8ef1f1f9ab11c0f5347e99689bd7de4a32b402",
        "4ede51a550339ddca1201c0cd5a045e6de4a33f9745ecdf26a9df5ff4b56bf90",
        2,
    ),
    (
        3,
        "retryable_schedule_obligations",
        "05acc0a63711bc39b2921d30e882548cca3a5c42c6943886fa3ff3ce6a57a075",
        "9431ca930c74c5d8a61652fde7b93eee46f50b2000857d99cbe3db2a09ef4a90",
        3,
    ),
    (
        4,
        "baw_dispatch_outbox",
        "dadacbe0259f8b3156bf67fb88f44a767d0ba9856d7925356b87c61f1d64cc91",
        "ea5f5712689f677c573a3001644c9b1271aa6eb3061182198bcd40edfb45ecec",
        4,
    ),
)

type JsonValue = (
    None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]
)
type JsonObject = dict[str, JsonValue]


class WatcherRuntimeError(RuntimeError):
    """Watcher status cannot be read without violating its safety contract."""


class _StatusConnection(sqlite3.Connection):
    deadline: float = 0.0
    execute_count: int = 0
    max_executes: int = 0


def resolve_status_database(database: Path | None) -> Path:
    if database is not None:
        return database
    configured = os.environ.get("MINOS_WATCHER_DATABASE")
    if configured:
        return Path(configured)
    raise WatcherRuntimeError("watcher status database is not configured")


def read_watcher_status(database: Path, source_id: str | None = None) -> JsonObject:
    if source_id is not None and not 1 <= len(source_id) <= 64:
        raise WatcherRuntimeError("watcher source does not exist")
    connection: _StatusConnection | None = None
    try:
        connection = _open_read_only(database)
        _ = _execute(connection, "BEGIN")
        return _read_snapshot(connection, source_id)
    except WatcherRuntimeError:
        raise
    except OSError, sqlite3.Error, TypeError, ValueError, OverflowError:
        raise WatcherRuntimeError("watcher status is unavailable") from None
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                raise WatcherRuntimeError("watcher status is unavailable") from None


def read_status_projection_input(database: Path) -> tuple[JsonObject, JsonObject]:
    """Read the status snapshot and the public projection's watermarks at once.

    Both come from one read transaction, so the watermarks describe the same
    state revision as the snapshot.
    """
    connection: _StatusConnection | None = None
    try:
        connection = _open_read_only(database)
        connection.max_executes += _MAX_SOURCES + 2 * len(PUBLISHER_INCIDENT_RULES)
        _ = _execute(connection, "BEGIN")
        snapshot = _read_snapshot(connection, None)
        source_ids = [
            source["source_id"]
            for source in cast(list[JsonObject], snapshot["sources"])
        ]
        changes: list[JsonValue] = []
        for source_id in source_ids:
            changes.extend(_read_change_watermarks(connection, _text(source_id)))
        incidents: list[JsonValue] = [
            _read_publisher_incident(
                connection,
                rule.source_id,
                rule.incident_category,
                rule.recovery_observation_kind,
            )
            for rule in PUBLISHER_INCIDENT_RULES
            if rule.source_id in source_ids
        ]
        return snapshot, {"changes": changes, "publisher_incidents": incidents}
    except WatcherRuntimeError:
        raise
    except OSError, sqlite3.Error, TypeError, ValueError, OverflowError:
        raise WatcherRuntimeError("watcher status is unavailable") from None
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                raise WatcherRuntimeError("watcher status is unavailable") from None


def review_open_incidents(
    database: Path,
    source_id: str,
    incident_category: str | None = None,
    offset: int = 0,
) -> str:
    """Show a source's open incidents, with the old and new content of its pages.

    Lists them in the order in which `resolve-incidents` closes them, one bounded
    page per call, so each one can be read before it is closed. The text goes only
    to the caller: incidents, status and logs hold its digests.
    """
    if offset < 0:
        raise WatcherRuntimeError("incident offset is invalid")
    connection: _StatusConnection | None = None
    try:
        connection = _open_read_only(database)
        connection.max_executes += 1 + 2 * _MAX_OPEN_INCIDENTS
        _ = _execute(connection, "BEGIN")
        _ = _validate_snapshot(connection)
        if _fetch_rows(
            connection, "SELECT 1 FROM sources WHERE source_id = ?", (source_id,)
        ) != [(1,)]:
            raise WatcherRuntimeError("watcher source does not exist")
        predicate = """source_id = ? AND resolved_at_ms IS NULL
            AND (? IS NULL OR incident_category = ?)"""
        parameters = (source_id, incident_category, incident_category)
        count_row = _fetch_row(
            connection,
            f"SELECT count(*) FROM incidents WHERE {predicate}",  # nosec B608 - fixed text.
            parameters,
        )
        total = _integer(count_row[0] if count_row else None, minimum=0)
        rows = _fetch_rows(
            connection,
            f"""
            SELECT incident_id, incident_category, created_at_ms, details_json
            FROM incidents
            WHERE {predicate}
            ORDER BY created_at_ms, incident_id
            LIMIT ? OFFSET ?
            """,  # nosec B608 - fixed text.
            (*parameters, _MAX_OPEN_INCIDENTS, offset),
        )
        end = offset + len(rows)
        if total == 0:
            return "open incidents: 0"
        shown = f"{offset + 1}-{end}" if rows else "none"
        lines = [f"open incidents: {total}, showing {shown}"]
        for row in rows:
            lines.extend(_open_incident(connection, source_id, row))
        if end < total:
            lines.extend(("", f"Show the next ones with --offset {end}"))
        return "\n".join(lines)
    except WatcherRuntimeError:
        raise
    except OSError, sqlite3.Error, TypeError, ValueError, OverflowError:
        raise WatcherRuntimeError("watcher incidents are unavailable") from None
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                raise WatcherRuntimeError("watcher incidents are unavailable") from None


def _open_incident(
    connection: _StatusConnection, source_id: str, row: tuple[object, ...]
) -> list[str]:
    details = cast(dict[str, object], json.loads(_text(row[3])))
    lines = [
        "",
        f"incident: {_display(_text(row[0]))}",
        f"category: {_display(_text(row[1]))}",
        f"created at: {_timestamp(_timestamp_integer(row[2]))}",
    ]
    unverified = details.get("unverified_pages")
    if isinstance(unverified, list):
        lines.append("Changed since the last run, with no earlier text to compare:")
        lines.extend(
            f"page: {_display(_text(url))}" for url in cast(list[object], unverified)
        )
        return lines
    old_observation_id = details.get("old_observation_id")
    if old_observation_id is None:
        lines.append("No page text is stored for this incident.")
        return lines
    _, old, old_truncated = _page_content(
        connection, source_id, _text(old_observation_id)
    )
    url, new, new_truncated = _page_content(
        connection, source_id, _text(details.get("new_observation_id"))
    )
    lines.append(f"page: {_display(url)}")
    for line in islice(unified_diff(old, new, n=0, lineterm=""), 2, None):
        if not line.startswith("@@"):
            lines.append(f"{line[0]} {_display(line[1:])}")
    if old_truncated or new_truncated:
        lines.append(
            "Only the start of this page's content is stored: "
            + "compare the archived pages for the rest."
        )
    return lines


def _page_content(
    connection: _StatusConnection, source_id: str, observation_id: str
) -> tuple[str, list[str], bool]:
    row = _fetch_row(
        connection,
        """
        SELECT source_identity, metadata_json FROM observations
        WHERE observation_id = ? AND source_id = ?
        """,
        (observation_id, source_id),
    )
    if row is None:
        raise WatcherRuntimeError("watcher page content is missing")
    metadata = cast(dict[str, object], json.loads(_text(row[1])))
    content = metadata.get("content")
    if not isinstance(content, dict):
        raise WatcherRuntimeError("watcher page content is missing")
    stored = cast(dict[str, object], content)
    lines = stored.get("lines")
    truncated = stored.get("truncated")
    if not isinstance(lines, list) or type(truncated) is not bool:
        raise WatcherRuntimeError("watcher page content is invalid")
    return _text(row[0]), [_text(line) for line in cast(list[object], lines)], truncated


def _read_snapshot(
    connection: _StatusConnection,
    source_id: str | None,
) -> JsonObject:
    state_revision, updated_at_ms = _validate_snapshot(connection)
    sources = _read_sources(connection, source_id)
    global_incidents, global_incidents_truncated = _read_incidents(connection, None)
    return {
        "format_version": _STATUS_FORMAT_VERSION,
        "schema_version": _CONTROL_SCHEMA_VERSION,
        "state_revision": state_revision,
        "updated_at": _timestamp(updated_at_ms),
        "open_incidents": global_incidents,
        "open_incidents_truncated": global_incidents_truncated,
        "sources": sources,
    }


def _read_change_watermarks(
    connection: _StatusConnection,
    source_id: str,
) -> list[JsonValue]:
    rows = _fetch_rows(
        connection,
        """
        SELECT change_category, MAX(created_at_ms)
        FROM source_changes
        WHERE source_id = ?
        GROUP BY change_category
        ORDER BY change_category
        LIMIT ?
        """,
        (source_id, _MAX_CHANGE_CATEGORIES + 1),
    )
    if len(rows) > _MAX_CHANGE_CATEGORIES:
        raise WatcherRuntimeError("watcher status change category limit is exceeded")
    return [
        {
            "source_id": source_id,
            "change_category": _text(row[0]),
            "latest_created_at": _timestamp(_timestamp_integer(row[1])),
        }
        for row in rows
    ]


def _read_publisher_incident(
    connection: _StatusConnection,
    source_id: str,
    incident_category: str,
    recovery_observation_kind: str,
) -> JsonValue:
    incident = _fetch_row(
        connection,
        """
        SELECT created_at_ms, details_json
        FROM incidents
        WHERE source_id = ? AND incident_category = ?
        ORDER BY created_at_ms DESC, incident_id DESC
        LIMIT 1
        """,
        (source_id, incident_category),
    )
    recovery = _fetch_row(
        connection,
        """
        SELECT MAX(o.observed_at_ms)
        FROM observations AS o
        JOIN watcher_runs AS r
          ON r.run_id = o.run_id AND r.source_id = o.source_id
        WHERE o.source_id = ? AND o.observation_kind = ?
          AND r.status = 'successful'
        """,
        (source_id, recovery_observation_kind),
    )
    return {
        "source_id": source_id,
        "incident_category": incident_category,
        "latest_incident_at": None
        if incident is None
        else _timestamp(_timestamp_integer(incident[0])),
        "reason": None if incident is None else _failure_reason(incident[1]),
        "latest_recovery_at": None
        if recovery is None
        else _optional_timestamp(recovery[0]),
    }


def format_watcher_status(snapshot: JsonObject) -> str:
    lines = [
        "Watcher status",
        f"format version: {_display(snapshot.get('format_version'))}",
        f"schema version: {_display(snapshot.get('schema_version'))}",
        f"state revision: {_display(snapshot.get('state_revision'))}",
        f"updated at: {_display(snapshot.get('updated_at'))}",
    ]
    incidents = snapshot.get("open_incidents")
    lines.extend(
        _format_collection(
            "global open incidents",
            incidents,
            0,
            _truncated(snapshot.get("open_incidents_truncated")),
        )
    )
    sources = snapshot.get("sources")
    if not isinstance(sources, list):
        raise WatcherRuntimeError("watcher status snapshot is invalid")
    lines.append(f"sources: {len(sources)}")
    for source in sources:
        if not isinstance(source, dict):
            raise WatcherRuntimeError("watcher status snapshot is invalid")
        lines.extend(_format_source(source))
    return "\n".join(lines)


def _open_read_only(database: Path) -> _StatusConnection:
    """Open without logical writes or main DB creation.

    SQLite may still create or manage a shared-memory sidecar while reading a
    live WAL database; filesystem sidecar immutability is not part of this API.
    """
    uri = f"{database.absolute().as_uri()}?mode=ro"
    connection = sqlite3.connect(
        uri,
        uri=True,
        isolation_level=None,
        timeout=5.0,
        factory=_StatusConnection,
    )
    try:
        connection.deadline = time.monotonic() + _MAX_QUERY_SECONDS
        connection.execute_count = 0
        connection.max_executes = _MAX_SQL_EXECUTES
        progress_callbacks = 0

        def enforce_query_bound() -> int:
            nonlocal progress_callbacks
            progress_callbacks += 1
            if progress_callbacks > _MAX_PROGRESS_CALLBACKS:
                return 1
            return int(time.monotonic() >= connection.deadline)

        connection.set_progress_handler(
            enforce_query_bound,
            _PROGRESS_INTERVAL_INSTRUCTIONS,
        )
        _ = _execute(connection, "PRAGMA query_only = ON")
        row = _fetch_row(connection, "PRAGMA query_only")
        if row != (1,):
            raise WatcherRuntimeError("watcher status cannot enforce read-only access")
        return connection
    except BaseException as error:
        try:
            connection.close()
        except sqlite3.Error:
            error.add_note("watcher status connection cleanup also failed")
        raise


def _validate_snapshot(connection: _StatusConnection) -> tuple[int, int]:
    if _fetch_rows(connection, "PRAGMA quick_check(1)") != [("ok",)]:
        raise WatcherRuntimeError("watcher status database is corrupt")
    version_row = _fetch_row(connection, "PRAGMA user_version")
    if version_row != (_CONTROL_SCHEMA_VERSION,):
        raise WatcherRuntimeError("watcher status schema is unsupported")
    migration_rows = _fetch_rows(
        connection,
        """
        SELECT version, name, up_sha256, down_sha256, minimum_reader_version
        FROM control_schema_migrations
        ORDER BY version
        LIMIT ?
        """,
        (len(_EXPECTED_MIGRATIONS) + 1,),
    )
    if migration_rows != list(_EXPECTED_MIGRATIONS):
        raise WatcherRuntimeError("watcher status schema is unsupported")
    rows = _fetch_rows(
        connection,
        """
        SELECT state_revision, schema_version, updated_at_ms
        FROM control_state
        WHERE singleton_id = 1
        LIMIT 2
        """,
    )
    if len(rows) != 1 or rows[0][1] != _CONTROL_SCHEMA_VERSION:
        raise WatcherRuntimeError("watcher status schema is unsupported")
    state_revision = _integer(rows[0][0], minimum=0)
    updated_at_ms = _timestamp_integer(rows[0][2])
    return state_revision, updated_at_ms


def _read_sources(
    connection: _StatusConnection,
    source_id: str | None,
) -> list[JsonValue]:
    if source_id is None:
        rows = _fetch_rows(
            connection,
            """
            SELECT source_id, watcher_type, enabled,
                   current_configuration_revision, fencing_epoch
            FROM sources
            ORDER BY source_id
            LIMIT ?
            """,
            (_MAX_SOURCES + 1,),
        )
        if len(rows) > _MAX_SOURCES:
            raise WatcherRuntimeError("watcher status source limit is exceeded")
    else:
        rows = _fetch_rows(
            connection,
            """
            SELECT source_id, watcher_type, enabled,
                   current_configuration_revision, fencing_epoch
            FROM sources
            WHERE source_id = ?
            LIMIT 2
            """,
            (source_id,),
        )
        if len(rows) != 1:
            raise WatcherRuntimeError("watcher source does not exist")
    return [_source_snapshot(connection, row) for row in rows]


def _source_snapshot(
    connection: _StatusConnection,
    row: tuple[object, ...],
) -> JsonValue:
    source_id = _text(row[0])
    recent_changes, recent_changes_truncated = _read_changes(connection, source_id)
    open_incidents, open_incidents_truncated = _read_incidents(connection, source_id)
    products, products_truncated = _read_products(connection, source_id)
    return {
        "source_id": source_id,
        "watcher_type": _text(row[1]),
        "enabled": _boolean(row[2]),
        "configuration_revision": _optional_integer(row[3], minimum=1),
        "fencing_epoch": _integer(row[4], minimum=0),
        "schedules": _read_schedules(connection, source_id),
        "latest_run": _read_run(connection, source_id, successful_only=False),
        "latest_successful_run": _read_run(connection, source_id, successful_only=True),
        "latest_failure": _read_latest_failure(connection, source_id),
        "open_outage": _read_open_outage(connection, source_id),
        "recent_changes": recent_changes,
        "recent_changes_truncated": recent_changes_truncated,
        "open_incidents": open_incidents,
        "open_incidents_truncated": open_incidents_truncated,
        "verified_downloaded_products": products,
        "verified_downloaded_products_truncated": products_truncated,
    }


def _read_schedules(
    connection: _StatusConnection,
    source_id: str,
) -> list[JsonValue]:
    rows = _fetch_rows(
        connection,
        """
        SELECT run_mode, cron_expression, next_due_at_ms,
               misfire_grace_seconds, retry_max_attempts,
               retry_base_seconds, retry_max_seconds,
               pending_scheduled_at_ms, pending_run_mode,
               retry_not_before_ms, retry_failure_count, updated_at_ms
        FROM source_schedules
        WHERE source_id = ?
        ORDER BY run_mode
        LIMIT ?
        """,
        (source_id, _MAX_SCHEDULES_PER_SOURCE + 1),
    )
    if len(rows) > _MAX_SCHEDULES_PER_SOURCE:
        raise WatcherRuntimeError("watcher status schedule limit is exceeded")
    return [_schedule_snapshot(row) for row in rows]


def _schedule_snapshot(row: tuple[object, ...]) -> JsonValue:
    return {
        "run_mode": _text(row[0]),
        "cron_expression": _text(row[1]),
        "next_due_at": _timestamp(_timestamp_integer(row[2])),
        "misfire_grace_seconds": _integer(row[3], minimum=1),
        "retry_max_attempts": _integer(row[4], minimum=1),
        "retry_base_seconds": _number(row[5]),
        "retry_max_seconds": _number(row[6]),
        "pending_scheduled_at": _optional_timestamp(row[7]),
        "pending_run_mode": _optional_text(row[8]),
        "retry_not_before": _optional_timestamp(row[9]),
        "retry_failure_count": _integer(row[10], minimum=0),
        "updated_at": _timestamp(_timestamp_integer(row[11])),
    }


def _read_run(
    connection: _StatusConnection,
    source_id: str,
    *,
    successful_only: bool,
) -> JsonValue:
    status_filter = "AND status = 'successful'" if successful_only else ""
    row = _fetch_row(
        connection,
        f"""
        SELECT run_id, run_mode, status, fencing_epoch, configuration_revision,
               scheduled_at_ms, started_at_ms, deadline_at_ms, committed_at_ms,
               finished_at_ms, committed_state_revision, error_category
        FROM watcher_runs
        WHERE source_id = ? {status_filter}
        ORDER BY started_at_ms DESC, run_id DESC
        LIMIT 1
        """,  # nosec B608 - the fragment is selected from a fixed boolean branch.
        (source_id,),
    )
    if row is None:
        return None
    return {
        "run_id": _text(row[0]),
        "run_mode": _text(row[1]),
        "status": _text(row[2]),
        "fencing_epoch": _integer(row[3], minimum=1),
        "configuration_revision": _integer(row[4], minimum=1),
        "scheduled_at": _timestamp(_timestamp_integer(row[5])),
        "started_at": _timestamp(_timestamp_integer(row[6])),
        "deadline_at": _timestamp(_timestamp_integer(row[7])),
        "committed_at": _optional_timestamp(row[8]),
        "finished_at": _optional_timestamp(row[9]),
        "committed_state_revision": _optional_integer(row[10], minimum=1),
        "error_category": _optional_text(row[11]),
    }


def _read_latest_failure(
    connection: _StatusConnection,
    source_id: str,
) -> JsonValue:
    row = _fetch_row(
        connection,
        """
        SELECT r.run_id, r.status, r.started_at_ms, r.finished_at_ms,
               r.error_category,
               (
                   SELECT i.details_json
                   FROM incidents AS i
                   WHERE i.run_id = r.run_id AND i.source_id = r.source_id
                     AND i.incident_category = r.error_category
                   ORDER BY i.created_at_ms DESC, i.incident_id DESC
                   LIMIT 1
               )
        FROM watcher_runs AS r
        WHERE r.source_id = ? AND r.status IN ('failed', 'expired')
        ORDER BY r.started_at_ms DESC, r.run_id DESC
        LIMIT 1
        """,
        (source_id,),
    )
    if row is None:
        return None
    reason = _failure_reason(row[5])
    return {
        "run_id": _text(row[0]),
        "status": _text(row[1]),
        "started_at": _timestamp(_timestamp_integer(row[2])),
        "finished_at": _optional_timestamp(row[3]),
        "error_category": _optional_text(row[4]),
        **reason,
    }


def _read_open_outage(
    connection: _StatusConnection,
    source_id: str,
) -> JsonValue:
    row = _fetch_row(
        connection,
        """
        SELECT COUNT(*), MIN(started_at_ms)
        FROM watcher_runs
        WHERE source_id = ? AND status IN ('failed', 'expired')
          AND started_at_ms > COALESCE(
              (
                  SELECT MAX(started_at_ms)
                  FROM watcher_runs
                  WHERE source_id = ? AND status = 'successful'
              ),
              0
          )
        """,
        (source_id, source_id),
    )
    if row is None:
        raise WatcherRuntimeError("watcher status contains invalid state")
    failed_runs = _integer(row[0], minimum=0)
    if failed_runs == 0:
        return None
    return {
        "began_at": _timestamp(_timestamp_integer(row[1])),
        "failed_runs": failed_runs,
    }


def _failure_reason(details_json: object) -> dict[str, JsonValue]:
    reason: dict[str, JsonValue] = {
        "phase": None,
        "step": None,
        "error_class": None,
        "http_status": None,
        "host": None,
        "attempt": None,
        "max_attempts": None,
    }
    if details_json is None:
        return reason
    if (
        not isinstance(details_json, str)
        or len(details_json) > _MAX_FAILURE_DETAILS_BYTES
    ):
        raise WatcherRuntimeError("watcher status contains invalid state")
    try:
        decoded = cast(object, json.loads(details_json))
    except RecursionError, ValueError:
        raise WatcherRuntimeError("watcher status contains invalid state") from None
    if not isinstance(decoded, dict):
        raise WatcherRuntimeError("watcher status contains invalid state")
    details = cast(dict[str, object], decoded)
    for key, pattern in (
        ("phase", _FAILURE_LABEL),
        ("step", _FAILURE_STEP),
        ("error_class", _FAILURE_LABEL),
        ("host", _FAILURE_HOST),
    ):
        value = details.get(key)
        if isinstance(value, str) and pattern.fullmatch(value) is not None:
            reason[key] = value
    for key, minimum, maximum in (
        ("http_status", 100, 599),
        ("attempt", 1, 100),
        ("max_attempts", 1, 100),
    ):
        value = details.get(key)
        if type(value) is int and minimum <= value <= maximum:
            reason[key] = value
    return reason


def _read_changes(
    connection: _StatusConnection,
    source_id: str,
) -> tuple[list[JsonValue], bool]:
    rows = _fetch_rows(
        connection,
        """
        SELECT change_id, run_id, observation_id, change_category,
               state_revision, created_at_ms
        FROM source_changes
        WHERE source_id = ?
        ORDER BY created_at_ms DESC, change_id DESC
        LIMIT ?
        """,
        (source_id, _MAX_RECENT_CHANGES_PER_SOURCE + 1),
    )
    truncated = len(rows) > _MAX_RECENT_CHANGES_PER_SOURCE
    return [
        {
            "change_id": _text(row[0]),
            "run_id": _text(row[1]),
            "observation_id": _text(row[2]),
            "category": _text(row[3]),
            "state_revision": _integer(row[4], minimum=1),
            "created_at": _timestamp(_timestamp_integer(row[5])),
        }
        for row in rows[:_MAX_RECENT_CHANGES_PER_SOURCE]
    ], truncated


def _read_incidents(
    connection: _StatusConnection,
    source_id: str | None,
) -> tuple[list[JsonValue], bool]:
    predicate = "source_id IS NULL" if source_id is None else "source_id = ?"
    parameters: tuple[object, ...] = (
        (_MAX_OPEN_INCIDENTS + 1,)
        if source_id is None
        else (source_id, _MAX_OPEN_INCIDENTS + 1)
    )
    rows = _fetch_rows(
        connection,
        f"""
        SELECT incident_id, run_id, incident_category,
               state_revision, created_at_ms
        FROM incidents
        WHERE {predicate} AND resolved_at_ms IS NULL
        ORDER BY created_at_ms DESC, incident_id DESC
        LIMIT ?
        """,  # nosec B608 - the predicate is selected from a fixed branch.
        parameters,
    )
    truncated = len(rows) > _MAX_OPEN_INCIDENTS
    return [
        {
            "incident_id": _text(row[0]),
            "run_id": _optional_text(row[1]),
            "category": _text(row[2]),
            "state_revision": _integer(row[3], minimum=1),
            "created_at": _timestamp(_timestamp_integer(row[4])),
        }
        for row in rows[:_MAX_OPEN_INCIDENTS]
    ], truncated


def _read_products(
    connection: _StatusConnection,
    source_id: str,
) -> tuple[list[JsonValue], bool]:
    rows = _fetch_rows(
        connection,
        """
        SELECT o.observation_id, o.run_id, o.observation_kind, o.observed_at_ms,
               o.state_revision, ob.ordinal, b.sha256, b.size_bytes, b.media_type,
               r.status
        FROM observations AS o
        JOIN watcher_runs AS r
          ON r.run_id = o.run_id AND r.source_id = o.source_id
        JOIN observation_blobs AS ob ON ob.observation_id = o.observation_id
        JOIN blobs AS b ON b.sha256 = ob.sha256
        WHERE o.source_id = ?
           AND ob.blob_role = 'product'
          AND r.status IN ('committed', 'heartbeat_pending', 'successful')
        ORDER BY o.observed_at_ms DESC, o.observation_id DESC,
                 ob.ordinal ASC, b.sha256 ASC
        LIMIT ?
        """,
        (source_id, _MAX_PRODUCTS_PER_SOURCE + 1),
    )
    truncated = len(rows) > _MAX_PRODUCTS_PER_SOURCE
    return [
        {
            "observation_id": _text(row[0]),
            "run_id": _text(row[1]),
            "observation_kind": _text(row[2]),
            "observed_at": _timestamp(_timestamp_integer(row[3])),
            "state_revision": _integer(row[4], minimum=1),
            "ordinal": _integer(row[5], minimum=0),
            "sha256": _digest(row[6]),
            "size_bytes": _integer(row[7], minimum=0),
            "media_type": _optional_text(row[8]),
            "run_status": _text(row[9]),
        }
        for row in rows[:_MAX_PRODUCTS_PER_SOURCE]
    ], truncated


def _format_source(source: dict[str, JsonValue]) -> list[str]:
    source_id = _display(source.get("source_id"))
    lines = [f"\nSource {source_id}"]
    scalar_fields = (
        "watcher_type",
        "enabled",
        "configuration_revision",
        "fencing_epoch",
        "latest_run",
        "latest_successful_run",
        "latest_failure",
        "open_outage",
    )
    for field in scalar_fields:
        value = source.get(field)
        if isinstance(value, dict):
            lines.append(f"  {field.replace('_', ' ')}:")
            lines.extend(_format_mapping(value, 4))
        else:
            lines.append(f"  {field.replace('_', ' ')}: {_display(value)}")
    for field, truncated_field in (
        ("schedules", None),
        ("recent_changes", "recent_changes_truncated"),
        ("open_incidents", "open_incidents_truncated"),
        (
            "verified_downloaded_products",
            "verified_downloaded_products_truncated",
        ),
    ):
        truncated = (
            False
            if truncated_field is None
            else _truncated(source.get(truncated_field))
        )
        lines.extend(
            _format_collection(field.replace("_", " "), source.get(field), 2, truncated)
        )
    return lines


def _format_collection(
    label: str,
    value: JsonValue,
    indent: int,
    truncated: bool,
) -> list[str]:
    prefix = " " * indent
    if not isinstance(value, list):
        raise WatcherRuntimeError("watcher status snapshot is invalid")
    count = f"{len(value)}+" if truncated else str(len(value))
    lines = [f"{prefix}{label}: {count}"]
    for item in value:
        if not isinstance(item, dict):
            raise WatcherRuntimeError("watcher status snapshot is invalid")
        lines.append(f"{prefix}  -")
        lines.extend(_format_mapping(item, indent + 4))
    return lines


def _format_mapping(value: dict[str, JsonValue], indent: int) -> list[str]:
    prefix = " " * indent
    return [
        f"{prefix}{key.replace('_', ' ')}: {_display(item)}"
        for key, item in sorted(value.items())
    ]


def _display(value: JsonValue) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return "".join(
            character if character.isprintable() else ascii(character)[1:-1]
            for character in value
        )
    if isinstance(value, int | float):
        return str(value)
    raise WatcherRuntimeError("watcher status snapshot is invalid")


def _truncated(value: JsonValue) -> bool:
    if type(value) is not bool:
        raise WatcherRuntimeError("watcher status snapshot is invalid")
    return value


def _timestamp(value_ms: int) -> str:
    if value_ms < 1 or value_ms > _MAX_TIMESTAMP_MS:
        raise WatcherRuntimeError("watcher status contains invalid state")
    return (
        (_EPOCH + timedelta(milliseconds=value_ms))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _fetch_rows(
    connection: _StatusConnection,
    query: str,
    parameters: tuple[object, ...] = (),
) -> list[tuple[object, ...]]:
    rows = cast(
        list[tuple[object, ...]],
        _execute(connection, query, parameters).fetchall(),
    )
    _enforce_deadline(connection)
    return rows


def _fetch_row(
    connection: _StatusConnection,
    query: str,
    parameters: tuple[object, ...] = (),
) -> tuple[object, ...] | None:
    row = cast(
        tuple[object, ...] | None,
        _execute(connection, query, parameters).fetchone(),
    )
    _enforce_deadline(connection)
    return row


def _execute(
    connection: _StatusConnection,
    query: str,
    parameters: tuple[object, ...] = (),
) -> sqlite3.Cursor:
    _enforce_deadline(connection)
    connection.execute_count += 1
    if connection.execute_count > connection.max_executes:
        raise WatcherRuntimeError("watcher status query limit is exceeded")
    try:
        return connection.execute(query, parameters)
    finally:
        _enforce_deadline(connection)


def _enforce_deadline(connection: _StatusConnection) -> None:
    if time.monotonic() >= connection.deadline:
        raise WatcherRuntimeError("watcher status query deadline is exceeded")


def _timestamp_integer(value: object) -> int:
    return _integer(value, minimum=1, maximum=_MAX_TIMESTAMP_MS)


def _optional_timestamp(value: object) -> JsonValue:
    if value is None:
        return None
    return _timestamp(_timestamp_integer(value))


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise WatcherRuntimeError("watcher status contains invalid state")
    return value


def _optional_text(value: object) -> JsonValue:
    return None if value is None else _text(value)


def _integer(
    value: object,
    *,
    minimum: int,
    maximum: int | None = None,
) -> int:
    if type(value) is not int or value < minimum:
        raise WatcherRuntimeError("watcher status contains invalid state")
    if maximum is not None and value > maximum:
        raise WatcherRuntimeError("watcher status contains invalid state")
    return value


def _optional_integer(value: object, *, minimum: int) -> JsonValue:
    return None if value is None else _integer(value, minimum=minimum)


def _boolean(value: object) -> bool:
    if type(value) is not int:
        raise WatcherRuntimeError("watcher status contains invalid state")
    if value not in (0, 1):
        raise WatcherRuntimeError("watcher status contains invalid state")
    return bool(value)


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise WatcherRuntimeError("watcher status contains invalid state")
    number = float(value)
    if number <= 0:
        raise WatcherRuntimeError("watcher status contains invalid state")
    return number


def _digest(value: object) -> str:
    digest = _text(value)
    if len(digest) != 64 or any(
        character not in "0123456789abcdef" for character in digest
    ):
        raise WatcherRuntimeError("watcher status contains invalid state")
    return digest
