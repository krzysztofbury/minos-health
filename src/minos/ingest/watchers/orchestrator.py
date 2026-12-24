import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol, final
from uuid import uuid4

from loguru import logger

from minos.ingest.watchers.archive import (
    MAX_BLOB_SIZE_BYTES,
    BlobArchive,
    BlobArchiveError,
    BlobArchiveVerificationError,
    StagedBlob,
    blob_key,
)
from minos.ingest.watchers.control import (
    BlobReceipt,
    CommittedRun,
    ControlStore,
    IncidentDraft,
    ObservationCommit,
    RecoveryReceipt,
    RetryPolicy,
    RunClaim,
    UncertainControlOutcomeError,
)
from minos.ingest.watchers.failure import StepTraceScope, classify_failure
from minos.ingest.watchers.protocols import (
    CollectedRun,
    CollectionContext,
    CollectorNotRegisteredError,
    CollectorRegistry,
    FailureCategory,
    FailureReason,
    HeartbeatClient,
    NoopPublicProjectionPublisher,
    NoopStatusProjection,
    PublicProjectionPublisher,
    RecoveryPublisher,
    RetryableWatcherError,
    SourceDriftWatcherError,
    StatusProjection,
    WatcherRuntimeError,
)
from minos.ingest.watchers.recovery import (
    ListedRecoveryImage,
    PublishedRecoveryImage,
    RecoveryClass,
    RecoveryImageRequest,
    RecoveryImageStagingArea,
    StagedRecoveryImage,
    parse_recovery_key,
    recovery_period,
    recovery_receipt,
)

_MAX_BLOBS = 256
_MAX_OBSERVATIONS = 256
_MAX_CHANGES = 256
_MAX_INCIDENTS = 256
_MAX_PERIODIC_RECOVERY_IMAGES = 1024


class _RecoveryStore(Protocol):
    def publish(self, image: StagedRecoveryImage) -> PublishedRecoveryImage: ...

    def list_images(
        self,
        recovery_class: RecoveryClass,
        *,
        maximum_objects: int,
        page_size: int = 1000,
    ) -> tuple[ListedRecoveryImage, ...]: ...


@dataclass(frozen=True, slots=True)
class CompletedRun:
    source_id: str
    run_id: str
    committed_state_revision: int


@final
class _CollectionArchive:
    def __init__(
        self,
        archive: BlobArchive,
        set_phase: Callable[[str], None],
    ) -> None:
        self._archive = archive
        self._set_phase = set_phase
        self._receipts: list[BlobReceipt] = []
        self._digests: set[str] = set()
        self._sealed = False

    def put(self, blob: StagedBlob) -> BlobReceipt:
        if self._sealed:
            raise WatcherRuntimeError("collection archive is sealed")
        if len(self._receipts) >= _MAX_BLOBS:
            raise WatcherRuntimeError("collected blob count exceeds its bound")
        if blob.sha256 in self._digests:
            raise WatcherRuntimeError("collector archived a duplicate blob")

        self._set_phase("archive")
        receipt = self._archive.put(blob)
        _validate_archive_receipt(blob, receipt)
        self._receipts.append(receipt)
        self._digests.add(receipt.sha256)
        self._set_phase("collect")
        return receipt

    def seal(self) -> tuple[BlobReceipt, ...]:
        if self._sealed:
            raise WatcherRuntimeError("collection archive is already sealed")
        self._sealed = True
        return tuple(self._receipts)


@final
class RunRecoveryPublisher:
    def __init__(
        self,
        staging: RecoveryImageStagingArea,
        recovery_store: _RecoveryStore,
    ) -> None:
        self._staging = staging
        self._recovery_store = recovery_store

    def publish_run(
        self,
        store: ControlStore,
        run: CommittedRun,
    ) -> RecoveryReceipt:
        request = RecoveryImageRequest(
            "run",
            _utc_now_ms(),
            run.run_id,
            run.committed_state_revision,
        )
        with self._staging.create(store, request) as image:
            published = self._recovery_store.publish(image)
        return recovery_receipt(published)

    def publish_periodic(
        self,
        store: ControlStore,
        recovery_class: RecoveryClass,
    ) -> PublishedRecoveryImage:
        if recovery_class not in ("daily", "weekly", "monthly"):
            raise WatcherRuntimeError("periodic recovery class is unsupported")
        request = RecoveryImageRequest(
            recovery_class,
            _utc_now_ms(),
            None,
            None,
        )
        with self._staging.create(store, request) as image:
            return self._recovery_store.publish(image)

    def ensure_periodic(
        self,
        store: ControlStore,
        recovery_class: RecoveryClass,
    ) -> PublishedRecoveryImage | None:
        if recovery_class not in ("daily", "weekly", "monthly"):
            raise WatcherRuntimeError("periodic recovery class is unsupported")
        created_at_ms = _utc_now_ms()
        expected_period = recovery_period(recovery_class, created_at_ms)
        listed = self._recovery_store.list_images(
            recovery_class,
            maximum_objects=_MAX_PERIODIC_RECOVERY_IMAGES,
        )
        if any(
            parse_recovery_key(item.key).period == expected_period for item in listed
        ):
            return None
        request = RecoveryImageRequest(
            recovery_class,
            created_at_ms,
            None,
            None,
        )
        with self._staging.create(store, request) as image:
            return self._recovery_store.publish(image)


@final
class WatcherOrchestrator:
    def __init__(
        self,
        *,
        store: ControlStore,
        archive: BlobArchive,
        collectors: CollectorRegistry,
        recovery_publisher: RecoveryPublisher,
        heartbeat: HeartbeatClient,
        public_projection_publisher: PublicProjectionPublisher | None = None,
        status_projection: StatusProjection | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self._store = store
        self._archive = archive
        self._collectors = collectors
        self._recovery_publisher = recovery_publisher
        self._public_projection_publisher = (
            public_projection_publisher or NoopPublicProjectionPublisher()
        )
        self._status_projection = status_projection or NoopStatusProjection()
        self._heartbeat = heartbeat
        self._sleep = sleep
        self._now_ms = now_ms or _utc_now_ms

    def publish_periodic_recovery(
        self,
        recovery_class: RecoveryClass,
    ) -> PublishedRecoveryImage:
        return self._recovery_publisher.publish_periodic(
            self._store,
            recovery_class,
        )

    def ensure_periodic_recovery(
        self,
        recovery_class: RecoveryClass,
    ) -> PublishedRecoveryImage | None:
        return self._recovery_publisher.ensure_periodic(
            self._store,
            recovery_class,
        )

    def run_claim(
        self,
        claim: RunClaim,
        retry_policy: RetryPolicy,
    ) -> CompletedRun:
        phase = "load_state"
        committed: CommittedRun | None = None
        attempt = 1
        trace: StepTraceScope | None = None

        def set_phase(value: str) -> None:
            nonlocal phase
            phase = value

        try:
            source = self._store.load_claim_state(claim.identity)
            logger.bind(
                event="watcher_run_started",
                source_id=source.source_id,
                run_id=claim.identity.run_id,
                run_mode=claim.run_mode,
            ).info("Watcher run started")
            phase = "collector_dispatch"
            collector = self._collectors.resolve(source.watcher_type)
            self._deliver_monitor_event(
                "start",
                source.source_id,
                claim.identity.run_id,
            )
            for attempt in range(1, retry_policy.max_attempts + 1):
                if trace is not None:
                    trace.close()
                    trace = None
                phase = "retry_deadline"
                self._require_retry_budget(claim)
                phase = "collect"
                trace = StepTraceScope()
                try:
                    collection_archive = _CollectionArchive(self._archive, set_phase)
                    context = CollectionContext(
                        source.source_id,
                        source.configuration,
                        source.cursor,
                        claim,
                        collection_archive,
                        self._store.list_pending_baw_dispatches()
                        if source.watcher_type == "baw"
                        else (),
                        self._store.list_retained_baw_roots()
                        if source.watcher_type == "baw"
                        else (),
                        self._store.load_recorded_pages(source.source_id)
                        if source.watcher_type == "nfz"
                        else {},
                    )
                    with collector.collect(context) as collected:
                        receipts = collection_archive.seal()
                        _validate_collected_run(collected, receipts)
                    phase = "commit"
                    committed = self._store.commit_observations(
                        claim.identity,
                        ObservationCommit(
                            receipts,
                            collected.observations,
                            collected.cursor,
                            collected.changes,
                            collected.incidents,
                            collected.baw_dispatches,
                            collected.delivered_baw_ids,
                            collected.retained_baw_roots,
                        ),
                    )
                    break
                except RetryableWatcherError:
                    if committed is not None or phase == "commit":
                        raise
                    if attempt == retry_policy.max_attempts:
                        raise
                    retry_delay_seconds = _retry_delay_seconds(retry_policy, attempt)
                    phase = "retry_deadline"
                    self._require_retry_budget(
                        claim,
                        delay_seconds=retry_delay_seconds,
                    )
                    phase = "retry_wait"
                    self._sleep(retry_delay_seconds)
            if committed is None:
                raise WatcherRuntimeError(
                    "watcher retry loop completed without a commit"
                )
            phase = "reconcile"
            self.reconcile_run(committed)
            return CompletedRun(
                committed.source_id,
                committed.run_id,
                committed.committed_state_revision,
            )
        except BaseException as error:
            if committed is None:
                reason = classify_failure(
                    error,
                    phase=phase,
                    trace=trace,
                    source_id=claim.identity.source_id,
                    attempt=attempt,
                    max_attempts=retry_policy.max_attempts,
                )
                if isinstance(error, UncertainControlOutcomeError):
                    self._log_unpersisted_run_failure(claim, phase, error, reason)
                    self._deliver_monitor_event(
                        "failure",
                        claim.identity.source_id,
                        claim.identity.run_id,
                        category=_failure_category(phase, error),
                        reason=reason,
                    )
                else:
                    self._abort_running_claim(claim, phase, error, reason)
            else:
                self._record_reconciliation_failure(committed, phase, error)
            raise
        finally:
            if trace is not None:
                trace.close()

    def _require_retry_budget(
        self,
        claim: RunClaim,
        *,
        delay_seconds: float = 0.0,
    ) -> None:
        now_ms = self._now_ms()
        remaining_ms = claim.identity.deadline_at_ms - now_ms
        delay_ms = math.ceil(delay_seconds * 1000)
        if remaining_ms <= 0 or delay_ms >= remaining_ms:
            raise WatcherRuntimeError(
                "watcher claim deadline has insufficient retry budget"
            )

    def reconcile_all(self, *, limit: int = 100) -> None:
        self._public_projection_publisher.restore(self._store)
        for run in self._store.list_reconcilable_runs(limit=limit):
            try:
                self.reconcile_run(run)
            except BaseException as error:
                if isinstance(error, UncertainControlOutcomeError):
                    self._log_reconciliation_failure(
                        run,
                        "reconcile",
                        persisted=False,
                    )
                    self._deliver_monitor_event(
                        "failure",
                        run.source_id,
                        run.run_id,
                        category="reconciliation_failure",
                    )
                else:
                    self._record_reconciliation_failure(run, "reconcile", error)
                raise

    def reconcile_run(self, run: CommittedRun) -> None:
        if run.status == "committed":
            receipt = self._recovery_publisher.publish_run(self._store, run)
            _ = self._store.mark_heartbeat_pending(
                run.run_id,
                committed_state_revision=run.committed_state_revision,
                recovery_receipt=receipt,
            )
        elif run.status != "heartbeat_pending":
            raise WatcherRuntimeError("run has an unsupported reconciliation status")
        self._public_projection_publisher.publish(self._store, run)
        _ = self._store.mark_successful(
            run.run_id,
            committed_state_revision=run.committed_state_revision,
        )
        self._deliver_monitor_event("success", run.source_id, run.run_id)
        logger.bind(
            event="watcher_run_succeeded",
            source_id=run.source_id,
            run_id=run.run_id,
        ).info("Watcher run succeeded")

    def _abort_running_claim(
        self,
        claim: RunClaim,
        phase: str,
        primary_error: BaseException,
        reason: FailureReason,
    ) -> None:
        category = _failure_category(phase, primary_error)
        incident = IncidentDraft(
            uuid4().hex,
            category,
            reason.details(),
        )
        try:
            transition = self._store.abort_claim(
                claim.identity,
                error_category=category,
                incident=incident,
            )
        except BaseException as abort_error:
            primary_error.add_note(
                f"claim abort also failed: {type(abort_error).__name__}"
            )
            self._log_unpersisted_run_failure(claim, phase, primary_error, reason)
        else:
            if transition.status == "expired":
                event = "watcher_run_expired"
                message = "Watcher run expired"
            elif transition.status == "failed":
                event = "watcher_run_failed"
                message = "Watcher run failed"
            else:
                event = "watcher_run_finalization_failed"
                message = "Watcher run finalization failed"
            logger.bind(
                event=event,
                source_id=claim.identity.source_id,
                run_id=claim.identity.run_id,
                run_mode=claim.run_mode,
                category=category,
                persisted=True,
                **reason.details(),
            ).error(_failed_run_line(message, claim, reason))
        self._deliver_monitor_event(
            "failure",
            claim.identity.source_id,
            claim.identity.run_id,
            category=category,
            reason=reason,
        )

    def _record_reconciliation_failure(
        self,
        run: CommittedRun,
        phase: str,
        primary_error: BaseException,
    ) -> None:
        persisted = False
        try:
            _ = self._store.record_incident(
                IncidentDraft(
                    uuid4().hex,
                    "reconciliation_failure",
                    {"phase": phase},
                ),
                source_id=run.source_id,
                run_id=run.run_id,
            )
            persisted = True
        except BaseException as incident_error:
            primary_error.add_note(
                f"reconciliation incident also failed: {type(incident_error).__name__}"
            )
        self._log_reconciliation_failure(run, phase, persisted=persisted)
        self._deliver_monitor_event(
            "failure",
            run.source_id,
            run.run_id,
            category="reconciliation_failure",
        )

    def _log_unpersisted_run_failure(
        self,
        claim: RunClaim,
        phase: str,
        error: BaseException,
        reason: FailureReason,
    ) -> None:
        logger.bind(
            event="watcher_run_finalization_failed",
            source_id=claim.identity.source_id,
            run_id=claim.identity.run_id,
            run_mode=claim.run_mode,
            category=_failure_category(phase, error),
            persisted=False,
            **reason.details(),
        ).error(_failed_run_line("Watcher run finalization failed", claim, reason))

    def _log_reconciliation_failure(
        self,
        run: CommittedRun,
        phase: str,
        *,
        persisted: bool,
    ) -> None:
        logger.bind(
            event="watcher_run_reconciliation_failed",
            source_id=run.source_id,
            run_id=run.run_id,
            category="reconciliation_failure",
            phase=phase,
            persisted=persisted,
        ).error(
            f"Watcher run reconciliation failed: source_id={run.source_id} "
            + f"run_id={run.run_id} phase={phase}"
        )

    def _deliver_monitor_event(
        self,
        monitor_event: Literal["start", "success", "failure"],
        source_id: str,
        run_id: str,
        *,
        category: FailureCategory | None = None,
        reason: FailureReason | None = None,
    ) -> None:
        try:
            if monitor_event == "start":
                self._heartbeat.start(source_id)
            elif monitor_event == "success":
                self._heartbeat.success(source_id)
            elif category is None:
                raise WatcherRuntimeError("monitor failure has no category")
            else:
                self._heartbeat.failure(source_id, category, reason)
        except BaseException:
            logger.bind(
                event="watcher_monitor_delivery_failed",
                source_id=source_id,
                run_id=run_id,
                monitor_event=monitor_event,
                category=category,
            ).warning("Watcher monitor delivery failed")
        if monitor_event != "start":
            self.refresh_status_projection()

    def refresh_status_projection(self) -> None:
        try:
            self._status_projection.refresh()
        except Exception:
            logger.bind(event="watcher_status_projection_failed").warning(
                "Watcher status projection failed"
            )


# Why: the default Loguru format drops bound fields, so Docker's log gets only the text.
def _failed_run_line(message: str, claim: RunClaim, reason: FailureReason) -> str:
    status = "-" if reason.http_status is None else reason.http_status
    return (
        f"{message}: source_id={claim.identity.source_id} "
        + f"run_id={claim.identity.run_id} phase={reason.phase} step={reason.step} "
        + f"error_class={reason.error_class} http_status={status} "
        + f"host={reason.host or '-'} attempt={reason.attempt}/{reason.max_attempts}"
    )


def _validate_collected_run(
    collected: CollectedRun,
    receipts: tuple[BlobReceipt, ...],
) -> None:
    _validate_count(len(receipts), 1, _MAX_BLOBS, "collected blobs")
    _validate_count(
        len(collected.observations),
        1,
        _MAX_OBSERVATIONS,
        "collected observations",
    )
    _validate_count(len(collected.changes), 0, _MAX_CHANGES, "collected changes")
    _validate_count(len(collected.incidents), 0, _MAX_INCIDENTS, "incidents")
    _validate_count(len(collected.baw_dispatches), 0, 8, "BAW dispatches")
    _validate_count(len(collected.delivered_baw_ids), 0, 8, "BAW deliveries")
    _validate_count(len(collected.retained_baw_roots), 0, 8, "BAW roots")
    digest_set = {receipt.sha256 for receipt in receipts}
    for observation in collected.observations:
        if observation.response_sha256 not in digest_set:
            raise WatcherRuntimeError("observation response has no archived blob")
        if any(blob.sha256 not in digest_set for blob in observation.blobs):
            raise WatcherRuntimeError("observation reference has no archived blob")


def _validate_archive_receipt(blob: StagedBlob, receipt: object) -> None:
    if not isinstance(receipt, BlobReceipt):
        raise BlobArchiveVerificationError("archive receipt type is incorrect")
    if type(receipt.sha256) is not str:
        raise BlobArchiveVerificationError("archive receipt SHA-256 type is incorrect")
    if type(receipt.size_bytes) is not int:
        raise BlobArchiveVerificationError(
            "archive receipt byte count type is incorrect"
        )
    if receipt.size_bytes < 0 or receipt.size_bytes > MAX_BLOB_SIZE_BYTES:
        raise BlobArchiveVerificationError(
            "archive receipt byte count is outside bounds"
        )
    if type(receipt.verified_size_bytes) is not int:
        raise BlobArchiveVerificationError(
            "archive verification byte count type is incorrect"
        )
    if (
        receipt.verified_size_bytes < 0
        or receipt.verified_size_bytes > MAX_BLOB_SIZE_BYTES
    ):
        raise BlobArchiveVerificationError(
            "archive verification byte count is outside bounds"
        )
    if receipt.media_type is not None and type(receipt.media_type) is not str:
        raise BlobArchiveVerificationError("archive receipt media type is incorrect")
    if type(receipt.archive_key) is not str:
        raise BlobArchiveVerificationError("archive receipt key type is incorrect")
    if type(receipt.verified_sha256) is not str:
        raise BlobArchiveVerificationError(
            "archive verification SHA-256 type is incorrect"
        )
    if receipt.sha256 != blob.sha256:
        raise BlobArchiveVerificationError("archive receipt SHA-256 is incorrect")
    if receipt.size_bytes != blob.size_bytes:
        raise BlobArchiveVerificationError("archive receipt byte count is incorrect")
    if receipt.media_type != blob.media_type:
        raise BlobArchiveVerificationError("archive receipt media type is incorrect")
    if receipt.archive_key != blob_key(blob.sha256):
        raise BlobArchiveVerificationError("archive receipt key is incorrect")
    if receipt.verified_sha256 != blob.sha256:
        raise BlobArchiveVerificationError("archive verification SHA-256 is incorrect")
    if receipt.verified_size_bytes != blob.size_bytes:
        raise BlobArchiveVerificationError(
            "archive verification byte count is incorrect"
        )


def _validate_count(count: int, minimum: int, maximum: int, label: str) -> None:
    if count < minimum or count > maximum:
        raise WatcherRuntimeError(f"{label} count is outside the supported range")


def _failure_category(phase: str, error: BaseException) -> FailureCategory:
    if isinstance(error, BlobArchiveError):
        return "archive_failure"
    if isinstance(error, SourceDriftWatcherError):
        return "source_drift"
    if isinstance(error, CollectorNotRegisteredError):
        return "collector_unavailable"
    categories: dict[str, FailureCategory] = {
        "load_state": "control_state_failure",
        "collector_dispatch": "collector_unavailable",
        "retry_deadline": "claim_deadline",
        "retry_wait": "collection_failure",
        "collect": "collection_failure",
        "commit": "control_commit_failure",
    }
    return categories.get(phase, "watcher_runtime_failure")


def _utc_now_ms() -> int:
    return time.time_ns() // 1_000_000


def _retry_delay_seconds(policy: RetryPolicy, completed_attempts: int) -> float:
    delay_seconds = policy.base_seconds
    for _attempt in range(1, completed_attempts):
        delay_seconds = min(delay_seconds * 2, policy.max_seconds)
    return delay_seconds
