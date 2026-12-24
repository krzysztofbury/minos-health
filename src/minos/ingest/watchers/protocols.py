from collections.abc import Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Literal, Protocol, final, get_args

from minos.ingest.watchers.archive import BlobArchive
from minos.ingest.watchers.control import (
    BawDispatchDraft,
    BawDispatchRequest,
    ChangeDraft,
    CommittedRun,
    ControlStore,
    IncidentDraft,
    JsonValue,
    ObservationDraft,
    RecordedPage,
    RecoveryReceipt,
    RunClaim,
    ScheduledRunMode,
)
from minos.ingest.watchers.recovery import PublishedRecoveryImage, RecoveryClass

_MAX_COLLECTORS = 64

# Fixed, content-free run failure classes. They reach Telegram through Uptime
# Kuma, so they must never carry source text, URLs or exception messages.
FailureCategory = Literal[
    "archive_failure",
    "claim_deadline",
    "collection_failure",
    "collector_unavailable",
    "control_commit_failure",
    "control_state_failure",
    "reconciliation_failure",
    "source_drift",
    "watcher_runtime_failure",
]
FAILURE_CATEGORIES: frozenset[str] = frozenset(get_args(FailureCategory))

# Why: a failure reason reaches Telegram, so it holds only fixed labels.
FailureClass = Literal[
    "archive",
    "connection_failed",
    "connection_refused",
    "deadline",
    "http_status",
    "parse_error",
    "runtime",
    "source_refused",
    "state",
    "timeout",
    "tls",
]
_DESCRIPTIONS: dict[FailureClass, str] = {
    "archive": "archive",
    "connection_failed": "connection failed",
    "connection_refused": "connection refused",
    "deadline": "deadline",
    "http_status": "HTTP",
    "parse_error": "parse error",
    "runtime": "runtime",
    "source_refused": "refused (HTML page)",
    "state": "state",
    "timeout": "timeout",
    "tls": "TLS",
}


@dataclass(frozen=True, slots=True)
class FailureReason:
    phase: str
    step: str
    error_class: FailureClass
    http_status: int | None
    host: str | None
    attempt: int
    max_attempts: int

    def details(self) -> dict[str, JsonValue]:
        return {
            "phase": self.phase,
            "step": self.step,
            "error_class": self.error_class,
            "http_status": self.http_status,
            "host": self.host,
            "attempt": self.attempt,
            "max_attempts": self.max_attempts,
        }

    def summary(self) -> str:
        description = _DESCRIPTIONS[self.error_class]
        if self.error_class == "http_status" and self.http_status is not None:
            description = f"HTTP {self.http_status}"
        return (
            f"{self.phase} failed: {self.step} {description}, "
            + f"attempt {self.attempt}/{self.max_attempts}"
        )


class WatcherRuntimeError(RuntimeError):
    """The watcher cannot continue without violating its runtime contract."""


class CollectorNotRegisteredError(WatcherRuntimeError):
    """No source collector is registered for a persisted watcher type."""


class RetryableWatcherError(WatcherRuntimeError):
    """A pre-commit watcher operation may be attempted again safely."""


class SourceRefusedError(RetryableWatcherError):
    """A source answered with an HTML page where only data is served.

    A block page or a load balancer page says the source refuses or cannot
    serve the request; it says nothing about the format of the data.
    """

    def __init__(self, message: str, *, host: str) -> None:
        super().__init__(message)
        self.host: str = host


class SourceDriftWatcherError(WatcherRuntimeError):
    """An upstream response changed outside the collector's accepted contract."""


@dataclass(frozen=True, slots=True)
class CollectionContext:
    source_id: str
    configuration: dict[str, JsonValue]
    cursor: dict[str, JsonValue]
    run: RunClaim
    archive: BlobArchive
    pending_baw_dispatches: tuple[BawDispatchRequest, ...] = ()
    retained_baw_roots: tuple[int, ...] = ()
    recorded_pages: Mapping[str, RecordedPage] = field(
        default_factory=dict[str, RecordedPage]
    )


@dataclass(frozen=True, slots=True)
class CollectedRun:
    observations: tuple[ObservationDraft, ...]
    cursor: dict[str, JsonValue]
    changes: tuple[ChangeDraft, ...] = ()
    incidents: tuple[IncidentDraft, ...] = ()
    baw_dispatches: tuple[BawDispatchDraft, ...] = ()
    delivered_baw_ids: tuple[int, ...] = ()
    retained_baw_roots: tuple[int, ...] = ()


class SourceCollector(Protocol):
    def collect(
        self,
        context: CollectionContext,
    ) -> AbstractContextManager[CollectedRun]: ...


class RecoveryPublisher(Protocol):
    def publish_run(
        self,
        store: ControlStore,
        run: CommittedRun,
    ) -> RecoveryReceipt: ...

    def publish_periodic(
        self,
        store: ControlStore,
        recovery_class: RecoveryClass,
    ) -> PublishedRecoveryImage: ...

    def ensure_periodic(
        self,
        store: ControlStore,
        recovery_class: RecoveryClass,
    ) -> PublishedRecoveryImage | None: ...


class PublicProjectionPublisher(Protocol):
    def publish(self, store: ControlStore, run: CommittedRun) -> None: ...

    def restore(self, store: ControlStore) -> None: ...


@final
class NoopPublicProjectionPublisher:
    def publish(self, store: ControlStore, run: CommittedRun) -> None:
        _ = store, run

    def restore(self, store: ControlStore) -> None:
        _ = store


@final
class SourcePublicProjectionPublisher:
    def __init__(self, publishers: Mapping[str, PublicProjectionPublisher]) -> None:
        self._publishers = dict(publishers)

    def publish(self, store: ControlStore, run: CommittedRun) -> None:
        publisher = self._publishers.get(run.source_id)
        if publisher is not None:
            publisher.publish(store, run)

    def restore(self, store: ControlStore) -> None:
        for source_id in sorted(self._publishers):
            self._publishers[source_id].restore(store)


class StatusProjection(Protocol):
    def refresh(self) -> None: ...


@final
class NoopStatusProjection:
    def refresh(self) -> None:
        pass


class HeartbeatClient(Protocol):
    def start(self, source_id: str) -> None: ...

    def success(self, source_id: str) -> None: ...

    def failure(
        self,
        source_id: str,
        category: FailureCategory,
        reason: FailureReason | None = None,
        /,
    ) -> None: ...


class CapacityGate(Protocol):
    def require_capacity(self) -> None: ...


class PreflightProbe(Protocol):
    def check(self) -> object: ...


@final
class CollectorRegistry:
    def __init__(self) -> None:
        self._collectors: dict[str, SourceCollector] = {}
        self._required_schedule_modes: dict[str, tuple[ScheduledRunMode, ...]] = {}

    def register(
        self,
        watcher_type: str,
        collector: SourceCollector,
        *,
        required_schedule_modes: tuple[ScheduledRunMode, ...] = (),
    ) -> None:
        _validate_watcher_type(watcher_type)
        if len(required_schedule_modes) > 2 or len(set(required_schedule_modes)) != len(
            required_schedule_modes
        ):
            raise WatcherRuntimeError("required schedule modes are invalid")
        if any(
            mode not in ("scheduled", "weekly_verification")
            for mode in required_schedule_modes
        ):
            raise WatcherRuntimeError("required schedule mode is unsupported")
        if watcher_type in self._collectors:
            raise WatcherRuntimeError("watcher type is already registered")
        if len(self._collectors) >= _MAX_COLLECTORS:
            raise WatcherRuntimeError("collector registry exceeds its bound")
        self._collectors[watcher_type] = collector
        self._required_schedule_modes[watcher_type] = tuple(
            sorted(required_schedule_modes)
        )

    def resolve(self, watcher_type: str) -> SourceCollector:
        _validate_watcher_type(watcher_type)
        collector = self._collectors.get(watcher_type)
        if collector is None:
            raise CollectorNotRegisteredError("source collector is not registered")
        return collector

    def registered_types(self) -> tuple[str, ...]:
        return tuple(sorted(self._collectors))

    def required_schedule_modes(
        self,
        watcher_type: str,
    ) -> tuple[ScheduledRunMode, ...]:
        _ = self.resolve(watcher_type)
        return self._required_schedule_modes[watcher_type]


def _validate_watcher_type(watcher_type: object) -> None:
    if not isinstance(watcher_type, str):
        raise WatcherRuntimeError("watcher type must be text")
    if len(watcher_type) < 1 or len(watcher_type) > 64:
        raise WatcherRuntimeError("watcher type length is outside the supported range")
