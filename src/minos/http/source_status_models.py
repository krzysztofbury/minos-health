"""Strict wire boundary for the watcher's public source status projection.

The watcher builds the file from an allowlist (`minos.domain.source_status`);
the API validates it again here, because the page must render a missing,
partial or unexpected file as "live state unavailable", never as a guess.
"""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from minos.domain.source_flow import PUBLISHERS, WATCHERS
from minos.ingest.watchers.rsk.public_models import PublicBoundaryModel, Timestamp

NodeId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")]
Result = Literal["ok", "changed", "failing", "unknown"]
ErrorClass = Literal[
    "connection_failed",
    "connection_refused",
    "http_status",
    "parse_error",
    "timeout",
    "tls",
]
FailedRuns = Annotated[int, Field(ge=1, le=1_000_000)]


class StatusReason(PublicBoundaryModel):
    error_class: ErrorClass | None
    http_status: Annotated[int, Field(ge=100, le=599)] | None
    attempt: Annotated[int, Field(ge=1, le=100)] | None
    max_attempts: Annotated[int, Field(ge=1, le=100)] | None


class WatcherScheduleStatus(PublicBoundaryModel):
    run_mode: NodeId
    next_due_at: Timestamp | None


class WatcherStatus(PublicBoundaryModel):
    watcher_id: NodeId
    schedules: list[WatcherScheduleStatus] = Field(max_length=4)
    last_run_at: Timestamp | None
    last_success_at: Timestamp | None
    result: Result
    failing_since: Timestamp | None
    failed_runs: FailedRuns | None
    reason: StatusReason | None


class PublisherStatus(PublicBoundaryModel):
    publisher_id: NodeId
    watcher_id: NodeId
    last_checked_at: Timestamp | None
    result: Result
    failing_since: Timestamp | None
    failed_runs: FailedRuns | None
    reason: StatusReason | None
    last_change_at: Timestamp | None


class SourceStatusProjection(PublicBoundaryModel):
    format_version: Literal[1]
    generated_at: Timestamp
    watchers: list[WatcherStatus] = Field(max_length=len(WATCHERS))
    publishers: list[PublisherStatus] = Field(max_length=len(PUBLISHERS))

    @model_validator(mode="after")
    def known_nodes(self) -> Self:
        watchers = [status.watcher_id for status in self.watchers]
        publishers = [status.publisher_id for status in self.publishers]
        if len(set(watchers)) != len(watchers) or len(set(publishers)) != len(
            publishers
        ):
            raise ValueError("status nodes are duplicated")
        defined = {publisher.publisher_id: publisher for publisher in PUBLISHERS}
        if not set(watchers) <= {watcher.watcher_id for watcher in WATCHERS}:
            raise ValueError("status names an unknown watcher")
        for status in self.publishers:
            definition = defined.get(status.publisher_id)
            if definition is None or definition.watcher_id != status.watcher_id:
                raise ValueError("status names an unknown publisher")
        failures = [(node.result, node.failing_since) for node in self.watchers] + [
            (node.result, node.failing_since) for node in self.publishers
        ]
        for result, since in failures:
            if (result == "failing") != (since is not None):
                raise ValueError("status failure is incomplete")
        return self
