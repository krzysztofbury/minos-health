"""Build the allowlisted public status of each publisher and watcher.

The input is the private watcher status snapshot plus a few watermarks; the
output holds fixed identifiers, enumerated results, UTC timestamps and bounded
integers only. Nothing from the input is copied unless it passes an allowlist,
so hosts, steps, run IDs, URLs and free text never reach the public file.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from minos.domain.source_flow import (
    PUBLISHER_INCIDENT_RULES,
    PUBLISHERS,
    STEP_PUBLISHERS,
    WATCHERS,
    change_publisher,
)

STATUS_PROJECTION_FORMAT_VERSION = 1
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z"
)
# Why: a deployed API refuses a file with a class it does not know, so a new one is renamed.
_PUBLIC_ERROR_CLASSES = {
    "connection_failed": "connection_failed",
    "connection_refused": "connection_refused",
    "http_status": "http_status",
    "parse_error": "parse_error",
    "source_refused": "connection_refused",
    "timeout": "timeout",
    "tls": "tls",
}
_WATCHER_NODE = "watcher"

type StatusValue = (
    None | bool | int | float | str | list[StatusValue] | dict[str, StatusValue]
)
type StatusObject = dict[str, StatusValue]


@dataclass(frozen=True, slots=True)
class _Failure:
    node: str
    since: str
    failed_runs: int | None
    checked_at: str
    reason: StatusObject


def build_status_projection(
    snapshot: Mapping[str, StatusValue],
    facts: Mapping[str, StatusValue],
    *,
    generated_at: str,
) -> StatusObject:
    if _timestamp(generated_at) is None:
        raise ValueError("status projection time is invalid")
    sources = {
        source_id: source
        for source in _list(snapshot.get("sources"))
        if isinstance(source, dict)
        and (source_id := _identifier(source.get("source_id"))) is not None
        and source.get("enabled") is True
    }
    failures = {
        source_id: _attributed_failure(source) for source_id, source in sources.items()
    }
    return {
        "format_version": STATUS_PROJECTION_FORMAT_VERSION,
        "generated_at": generated_at,
        "watchers": [
            _watcher_status(
                definition.watcher_id,
                tuple(schedule.run_mode for schedule in definition.schedules),
                sources.get(definition.watcher_id),
                failures.get(definition.watcher_id),
            )
            for definition in WATCHERS
        ],
        "publishers": [
            _publisher_status(
                definition.publisher_id,
                definition.watcher_id,
                sources,
                failures,
                facts,
            )
            for definition in PUBLISHERS
        ],
    }


def _watcher_status(
    watcher_id: str,
    run_modes: tuple[str, ...],
    source: Mapping[str, StatusValue] | None,
    failure: _Failure | None,
) -> StatusObject:
    status: StatusObject = {
        "watcher_id": watcher_id,
        "schedules": [
            {"run_mode": run_mode, "next_due_at": _next_due(source, run_mode)}
            for run_mode in run_modes
        ],
        "last_run_at": None,
        "last_success_at": None,
        "result": "unknown",
        "failing_since": None,
        "failed_runs": None,
        "reason": None,
    }
    if source is None:
        return status
    latest = _mapping(source.get("latest_run"))
    success = _mapping(source.get("latest_successful_run"))
    status["last_run_at"] = _finished(latest)
    status["last_success_at"] = _finished(success)
    if failure is not None and failure.node == _WATCHER_NODE:
        status.update(_failing(failure))
    elif success is not None:
        status["result"] = "ok"
    return status


def _publisher_status(
    publisher_id: str,
    watcher_id: str,
    sources: Mapping[str, Mapping[str, StatusValue]],
    failures: Mapping[str, _Failure | None],
    facts: Mapping[str, StatusValue],
) -> StatusObject:
    status: StatusObject = {
        "publisher_id": publisher_id,
        "watcher_id": watcher_id,
        "last_checked_at": None,
        "result": "unknown",
        "failing_since": None,
        "failed_runs": None,
        "reason": None,
        "last_change_at": _last_change(publisher_id, facts),
    }
    source = sources.get(watcher_id)
    success = None if source is None else _mapping(source.get("latest_successful_run"))
    if success is not None:
        status["last_checked_at"] = _finished(success)
        started = _timestamp(success.get("started_at"))
        last_change = _timestamp(status["last_change_at"])
        changed = (
            started is not None and last_change is not None and last_change >= started
        )
        status["result"] = "changed" if changed else "ok"
        incident = _incident_failure(publisher_id, facts, status["last_checked_at"])
        if incident is not None:
            status.update(_failing(incident))
    attributed = sorted(
        (
            failure
            for failure in failures.values()
            if failure is not None and failure.node == publisher_id
        ),
        key=lambda failure: failure.since,
    )
    if attributed:
        status.update(_failing(attributed[0]))
    return status


def _attributed_failure(source: Mapping[str, StatusValue]) -> _Failure | None:
    outage = _mapping(source.get("open_outage"))
    failure = _mapping(source.get("latest_failure"))
    if outage is None or failure is None:
        return None
    since = _timestamp(outage.get("began_at"))
    failed_runs = _bounded(outage.get("failed_runs"), 1, 1_000_000)
    checked_at = _timestamp(failure.get("finished_at")) or _timestamp(
        failure.get("started_at")
    )
    if since is None or failed_runs is None or checked_at is None:
        return None
    error_class = failure.get("error_class")
    step = failure.get("step")
    node = _WATCHER_NODE
    if (
        failure.get("phase") == "collect"
        and isinstance(error_class, str)
        and error_class in _PUBLIC_ERROR_CLASSES
        and isinstance(step, str)
    ):
        node = STEP_PUBLISHERS.get(step, _WATCHER_NODE)
    return _Failure(node, since, failed_runs, checked_at, _reason(failure))


def _incident_failure(
    publisher_id: str,
    facts: Mapping[str, StatusValue],
    checked_at: StatusValue,
) -> _Failure | None:
    checked = _timestamp(checked_at)
    if checked is None:
        return None
    for watermark in _list(facts.get("publisher_incidents")):
        if not isinstance(watermark, dict):
            continue
        rule = next(
            (
                rule
                for rule in PUBLISHER_INCIDENT_RULES
                if rule.publisher_id == publisher_id
                and rule.source_id == watermark.get("source_id")
                and rule.incident_category == watermark.get("incident_category")
            ),
            None,
        )
        if rule is None:
            continue
        incident_at = _timestamp(watermark.get("latest_incident_at"))
        recovered_at = _timestamp(watermark.get("latest_recovery_at"))
        if incident_at is None or (
            recovered_at is not None and recovered_at > incident_at
        ):
            continue
        reason = _mapping(watermark.get("reason")) or {}
        return _Failure(publisher_id, incident_at, None, checked, _reason(reason))
    return None


def _last_change(publisher_id: str, facts: Mapping[str, StatusValue]) -> str | None:
    latest: str | None = None
    for watermark in _list(facts.get("changes")):
        if not isinstance(watermark, dict):
            continue
        source_id = watermark.get("source_id")
        category = watermark.get("change_category")
        created_at = _timestamp(watermark.get("latest_created_at"))
        if (
            isinstance(source_id, str)
            and isinstance(category, str)
            and created_at is not None
            and change_publisher(source_id, category) == publisher_id
            and (latest is None or created_at > latest)
        ):
            latest = created_at
    return latest


def _failing(failure: _Failure) -> StatusObject:
    return {
        "result": "failing",
        "failing_since": failure.since,
        "failed_runs": failure.failed_runs,
        "reason": failure.reason,
        **(
            {"last_checked_at": failure.checked_at}
            if failure.node != _WATCHER_NODE
            else {}
        ),
    }


def _reason(details: Mapping[str, StatusValue]) -> StatusObject:
    error_class = details.get("error_class")
    return {
        "error_class": _PUBLIC_ERROR_CLASSES.get(error_class)
        if isinstance(error_class, str)
        else None,
        "http_status": _bounded(details.get("http_status"), 100, 599),
        "attempt": _bounded(details.get("attempt"), 1, 100),
        "max_attempts": _bounded(details.get("max_attempts"), 1, 100),
    }


def _next_due(source: Mapping[str, StatusValue] | None, run_mode: str) -> str | None:
    if source is None:
        return None
    for schedule in _list(source.get("schedules")):
        if isinstance(schedule, dict) and schedule.get("run_mode") == run_mode:
            return _timestamp(schedule.get("next_due_at"))
    return None


def _finished(run: Mapping[str, StatusValue] | None) -> str | None:
    if run is None:
        return None
    return _timestamp(run.get("finished_at")) or _timestamp(run.get("started_at"))


def _mapping(value: StatusValue) -> Mapping[str, StatusValue] | None:
    return value if isinstance(value, dict) else None


def _list(value: StatusValue) -> Sequence[StatusValue]:
    return value if isinstance(value, list) else ()


def _identifier(value: StatusValue) -> str | None:
    return (
        value
        if isinstance(value, str) and value.isascii() and value.isidentifier()
        else None
    )


def _timestamp(value: StatusValue) -> str | None:
    return value if isinstance(value, str) and _TIMESTAMP.fullmatch(value) else None


def _bounded(value: StatusValue, minimum: int, maximum: int) -> int | None:
    return value if type(value) is int and minimum <= value <= maximum else None
