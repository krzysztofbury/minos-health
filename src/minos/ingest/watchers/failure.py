"""Bounded, content-free reasons for a failed watcher run.

A reason names where a run failed and what kind of failure it was, using only
fixed labels, a validated host name and an HTTP status code. It never holds a
URL, a query string, a header, a response body, an exception message or a
local path, because it reaches logs, incidents and the owner's Telegram alert.
"""

import re
import ssl
from collections.abc import Iterator
from contextvars import ContextVar
from typing import final

import httpx

from minos.ingest.watchers.archive import BlobArchiveError
from minos.ingest.watchers.control import ControlStoreError, JsonValue
from minos.ingest.watchers.protocols import (
    FailureClass,
    FailureReason,
    SourceDriftWatcherError,
    SourceRefusedError,
)

_STEP = re.compile(r"[a-z][a-z0-9_-]{0,31}:[a-z][a-z0-9_]{0,47}")
_PHASE = re.compile(r"[a-z][a-z_]{0,31}")
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
_MAX_CHAIN = 16
_MAX_ATTEMPTS = 100
_PHASE_CLASSES: dict[str, FailureClass] = {
    "archive": "archive",
    "commit": "state",
    "load_state": "state",
    "reconcile": "state",
    "retry_deadline": "deadline",
}


@final
class _StepTrace:
    __slots__: tuple[str, ...] = ("host", "http_status", "step")

    def __init__(self) -> None:
        self.step: str | None = None
        self.http_status: int | None = None
        self.host: str | None = None


_TRACE: ContextVar[_StepTrace | None] = ContextVar("watcher_step_trace", default=None)


@final
class StepTraceScope:
    """Collects the step a collector marks during one collection attempt."""

    def __init__(self) -> None:
        self._trace = _StepTrace()
        self._token = _TRACE.set(self._trace)

    def close(self) -> None:
        _TRACE.reset(self._token)

    @property
    def step(self) -> str | None:
        return self._trace.step

    @property
    def http_status(self) -> int | None:
        return self._trace.http_status

    @property
    def host(self) -> str | None:
        return self._trace.host


def mark_step(step: str) -> None:
    """Name the endpoint group a collector is about to call.

    The label is a fixed `collector:group` constant, never request data.
    """
    if _STEP.fullmatch(step) is None:
        raise ValueError("watcher step label is invalid")
    trace = _TRACE.get()
    if trace is not None:
        trace.step = step
        trace.http_status = None
        trace.host = None


def note_rejected_response(response: httpx.Response) -> None:
    """Record the status and host of the step's latest response if it is rejected.

    A successful response clears them, so a retry that succeeds never leaves
    an earlier status to name a later, different failure.
    """
    trace = _TRACE.get()
    if trace is None:
        return
    status = response.status_code
    if 200 <= status <= 299:
        trace.http_status = None
        trace.host = None
        return
    trace.http_status = status if 100 <= status <= 599 else None
    try:
        trace.host = _safe_host(response.request.url.host)
    except RuntimeError:
        trace.host = None


def classify_failure(
    error: BaseException,
    *,
    phase: str,
    trace: StepTraceScope | None,
    source_id: str,
    attempt: int,
    max_attempts: int,
) -> FailureReason:
    safe_phase = phase if _PHASE.fullmatch(phase) is not None else "runtime"
    marked = trace.step if trace is not None else None
    step = marked if marked is not None else _default_step(source_id, safe_phase)
    bounded_max = min(max(max_attempts, 1), _MAX_ATTEMPTS)
    bounded_attempt = min(max(attempt, 1), bounded_max)
    error_class, http_status, host = _classify_chain(error)
    if error_class is None:
        error_class = _PHASE_CLASSES.get(safe_phase)
    if error_class is None and trace is not None and trace.http_status is not None:
        error_class, http_status, host = "http_status", trace.http_status, trace.host
    if error_class is None:
        error_class = _classify_kind(error)
    return FailureReason(
        safe_phase,
        step,
        error_class,
        http_status,
        host,
        bounded_attempt,
        bounded_max,
    )


def transport_failure_details(error: BaseException) -> dict[str, JsonValue]:
    """Name the kind of a fetch failure a collector tolerates without failing."""
    error_class, http_status, host = _classify_chain(error)
    trace = _TRACE.get()
    if error_class is None and trace is not None and trace.http_status is not None:
        error_class, http_status, host = "http_status", trace.http_status, trace.host
    return {
        "error_class": error_class or _classify_kind(error),
        "http_status": http_status,
        "host": host,
    }


def _default_step(source_id: str, phase: str) -> str:
    candidate = f"{source_id[:32]}:{phase}"
    return candidate if _STEP.fullmatch(candidate) is not None else f"watcher:{phase}"


def _chain(error: BaseException) -> Iterator[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and len(seen) < _MAX_CHAIN and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__


def _classify_chain(
    error: BaseException,
) -> tuple[FailureClass | None, int | None, str | None]:
    for item in _chain(error):
        if isinstance(item, SourceRefusedError):
            return "source_refused", None, _safe_host(item.host)
        if isinstance(item, httpx.HTTPStatusError):
            status = item.response.status_code
            return (
                "http_status",
                status if 100 <= status <= 599 else None,
                _request_host(item),
            )
        if isinstance(item, httpx.TimeoutException):
            return "timeout", None, _request_host(item)
        if isinstance(item, httpx.TransportError):
            return _transport_class(item), None, _request_host(item)
    return None, None, None


def _transport_class(error: httpx.TransportError) -> FailureClass:
    for item in _chain(error):
        if isinstance(item, ssl.SSLError):
            return "tls"
        if isinstance(item, ConnectionRefusedError):
            return "connection_refused"
    return "connection_failed"


def _classify_kind(error: BaseException) -> FailureClass:
    for item in _chain(error):
        if isinstance(item, BlobArchiveError):
            return "archive"
        if isinstance(item, ControlStoreError):
            return "state"
        if isinstance(item, SourceDriftWatcherError | ValueError):
            return "parse_error"
    return "runtime"


def _request_host(error: httpx.RequestError | httpx.HTTPStatusError) -> str | None:
    try:
        return _safe_host(error.request.url.host)
    except RuntimeError:
        return None


def _safe_host(host: str) -> str | None:
    lowered = host.lower()
    return lowered if _HOST.fullmatch(lowered) is not None else None
