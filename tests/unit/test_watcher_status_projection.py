import ast
import hashlib
import json
import os
import re
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import cast, final

import httpx
import pytest
from loguru import logger

from minos.cli.watcher_status import read_status_projection_input, read_watcher_status
from minos.domain.source_flow import (
    DATA_UPDATE_ON_CALENDAR,
    DATA_UPDATE_RANDOMIZED_DELAY,
    NFZ_CHANGE_PUBLISHERS,
    PUBLISHERS,
    STEP_PUBLISHERS,
)
from minos.domain.source_status import StatusObject, build_status_projection
from minos.http.source_reader import (
    _file as read_public_file,  # pyright: ignore[reportPrivateUsage]
)
from minos.http.source_status_models import SourceStatusProjection
from minos.ingest.watchers.archive import (
    BlobArchiveVerificationError,
    BlobStagingArea,
    FilesystemBlobArchive,
    StagedBlob,
)
from minos.ingest.watchers.config import WATCHER_SOURCE_CONFIGURATION_CODECS
from minos.ingest.watchers.control import (
    BlobReceipt,
    ChangeDraft,
    CommittedRun,
    ControlStore,
    IncidentDraft,
    ObservationDraft,
    RecoveryReceipt,
    RetryPolicy,
    SourceConfiguration,
)
from minos.ingest.watchers.failure import mark_step
from minos.ingest.watchers.orchestrator import WatcherOrchestrator
from minos.ingest.watchers.protocols import (
    CollectedRun,
    CollectionContext,
    CollectorRegistry,
    FailureCategory,
    FailureReason,
    RetryableWatcherError,
    WatcherRuntimeError,
)
from minos.ingest.watchers.publication import PublicPublicationError
from minos.ingest.watchers.publication.status import (
    MAX_STATUS_PROJECTION_BYTES,
    StatusProjectionPublisher,
    StatusProjectionWriter,
)
from minos.ingest.watchers.recovery import PublishedRecoveryImage, RecoveryClass

_ROOT = Path(__file__).resolve().parents[2]
_WORKER_HOST = "minos-dane-proxy.private-worker.workers.dev"
_STATUS = ("status", "sources.json")

type _Step = Callable[[CollectionContext, StagedBlob], CollectedRun]


@final
class _ScriptedCollector:
    """Plays one scripted step per collection attempt."""

    def __init__(self, staging: BlobStagingArea, steps: list[_Step]) -> None:
        self._staging = staging
        self.steps = steps

    @contextmanager
    def collect(self, context: CollectionContext) -> Generator[CollectedRun]:
        step = self.steps.pop(0)
        with self._staging.stage() as writer:
            content = context.run.identity.run_id.encode()
            assert writer.write(content) == len(content)
            blob = writer.seal(media_type="application/json")
            collected = step(context, blob)
        yield collected


@final
class _Recovery:
    def publish_run(self, store: ControlStore, run: CommittedRun) -> RecoveryReceipt:
        _ = store
        digest = "b" * 64
        return RecoveryReceipt(
            run.run_id,
            run.committed_state_revision,
            run.committed_state_revision,
            digest,
            4096,
            f"control-recovery/run/{run.committed_state_revision:020d}/{digest}.sqlite3",
            digest,
            4096,
        )

    def publish_periodic(
        self, store: ControlStore, recovery_class: RecoveryClass
    ) -> PublishedRecoveryImage:
        _ = store, recovery_class
        raise AssertionError("not used")

    def ensure_periodic(
        self, store: ControlStore, recovery_class: RecoveryClass
    ) -> PublishedRecoveryImage | None:
        _ = store, recovery_class
        return None


@final
class _Heartbeat:
    def __init__(self) -> None:
        self.events: list[str] = []

    def start(self, source_id: str) -> None:
        self.events.append(f"start:{source_id}")

    def success(self, source_id: str) -> None:
        self.events.append(f"success:{source_id}")

    def failure(
        self,
        source_id: str,
        category: FailureCategory,
        reason: FailureReason | None = None,
    ) -> None:
        _ = reason
        self.events.append(f"failure:{source_id}:{category}")


@final
class _FailingProjection:
    def __init__(self) -> None:
        self.calls = 0

    def refresh(self) -> None:
        self.calls += 1
        raise PublicPublicationError("injected status projection failure")


@final
class _FailingArchive:
    def __init__(self, delegate: FilesystemBlobArchive) -> None:
        self._delegate = delegate

    def put(self, blob: StagedBlob) -> BlobReceipt:
        _ = blob
        raise BlobArchiveVerificationError("injected archive failure")


@final
class _Harness:
    def __init__(self, tmp_path: Path) -> None:
        self.database = tmp_path / "control.sqlite3"
        self.public = tmp_path / "public"
        self.public.mkdir(mode=0o755)
        self.public.chmod(0o755)
        self.store = ControlStore.open(
            self.database,
            source_configuration_codecs=WATCHER_SOURCE_CONFIGURATION_CODECS,
        )
        staging = BlobStagingArea(tmp_path / "staging", maximum_size_bytes=1 << 20)
        self.collectors = {
            source_id: _ScriptedCollector(staging, [])
            for source_id in ("rsk", "baw", "nfz")
        }
        registry = CollectorRegistry()
        for source_id, collector in self.collectors.items():
            _ = self.store.configure_source(
                SourceConfiguration(source_id, source_id, {}, True)
            )
            registry.register(source_id, collector)
        self.heartbeat = _Heartbeat()
        self.archive = FilesystemBlobArchive(tmp_path / "archive")
        self.projection = StatusProjectionPublisher(
            lambda: read_status_projection_input(self.database),
            StatusProjectionWriter(self.public),
            now_ms=lambda: 1_765_000_000_000,
        )
        self.registry = registry

    def orchestrator(
        self,
        *,
        projection: object | None = None,
        archive: object | None = None,
    ) -> WatcherOrchestrator:
        return WatcherOrchestrator(
            store=self.store,
            archive=cast(FilesystemBlobArchive, archive or self.archive),
            collectors=self.registry,
            recovery_publisher=_Recovery(),
            heartbeat=self.heartbeat,
            status_projection=cast(
                StatusProjectionPublisher, projection or self.projection
            ),
            sleep=lambda _seconds: None,
        )

    def succeed(self, source_id: str, step: _Step | None = None) -> None:
        self.collectors[source_id].steps.append(step or _observe("catalog"))
        _ = self.orchestrator().run_claim(
            self.store.claim_manual(source_id), RetryPolicy(3, 0.01, 0.01)
        )

    def fail(
        self,
        source_id: str,
        steps: list[_Step],
        *,
        projection: object | None = None,
        archive: object | None = None,
    ) -> None:
        self.collectors[source_id].steps.extend(steps)
        with pytest.raises(
            (WatcherRuntimeError, httpx.HTTPError, BlobArchiveVerificationError)
        ):
            _ = self.orchestrator(projection=projection, archive=archive).run_claim(
                self.store.claim_manual(source_id), RetryPolicy(3, 0.01, 0.01)
            )

    def projection_bytes(self) -> bytes:
        return read_public_file(self.public, list(_STATUS), MAX_STATUS_PROJECTION_BYTES)

    def published(self) -> dict[str, dict[str, object]]:
        document = cast(dict[str, object], json.loads(self.projection_bytes()))
        nodes: dict[str, dict[str, object]] = {}
        for key, identifier in (
            ("publishers", "publisher_id"),
            ("watchers", "watcher_id"),
        ):
            for node in cast(list[dict[str, object]], document[key]):
                nodes[f"{key}:{node[identifier]}"] = node
        return nodes

    def close(self) -> None:
        self.store.close()


@pytest.fixture
def harness(tmp_path: Path) -> Generator[_Harness]:
    instance = _Harness(tmp_path)
    try:
        yield instance
    finally:
        instance.close()


def _observe(
    kind: str,
    *,
    changes: tuple[str, ...] = (),
    incidents: tuple[IncidentDraft, ...] = (),
) -> _Step:
    def step(context: CollectionContext, blob: StagedBlob) -> CollectedRun:
        _ = context.archive.put(blob)
        observation_id = "obs-" + context.run.identity.run_id
        observation = ObservationDraft(
            observation_id,
            kind,
            "https://source.invalid/listing?query=private",
            blob.sha256,
            context.run.started_at_ms,
            {},
        )
        return CollectedRun(
            (observation,),
            {"cursor": context.run.identity.run_id},
            tuple(
                ChangeDraft(
                    f"change-{category}-{context.run.identity.run_id}",
                    observation_id,
                    category,
                    {},
                )
                for category in changes
            ),
            incidents,
        )

    return step


def _raise_retryable(context: CollectionContext, blob: StagedBlob) -> CollectedRun:
    _ = context, blob
    mark_step("nfz:dane_gov_listing")
    raise RetryableWatcherError("first attempt fails")


def _raise_http(step_label: str, status: int) -> _Step:
    def step(context: CollectionContext, blob: StagedBlob) -> CollectedRun:
        _ = context, blob
        mark_step(step_label)
        request = httpx.Request("GET", f"https://{_WORKER_HOST}/api/x?token=secret")
        response = httpx.Response(status, request=request)
        raise httpx.HTTPStatusError(
            "upstream failed", request=request, response=response
        )

    return step


def _unreachable_incident(run_marker: str) -> IncidentDraft:
    return IncidentDraft(
        hashlib.sha256(run_marker.encode()).hexdigest(),
        "jgp_statistics_unreachable",
        {
            "grace_days": 7,
            "error_class": "timeout",
            "http_status": None,
            "host": _WORKER_HOST,
        },
    )


def _succeed_everywhere(harness: _Harness) -> None:
    harness.succeed("rsk")
    harness.succeed("baw")
    harness.succeed("nfz", _observe("czs_dictionary", changes=("czs_dictionary",)))


def test_dane_gov_step_failure_marks_only_dane_gov_failing(harness: _Harness) -> None:
    _succeed_everywhere(harness)
    before = harness.published()

    harness.fail("nfz", [_raise_retryable, _raise_http("nfz:dane_gov_listing", 503)])

    nodes = harness.published()
    nfz = cast(dict[str, object], read_watcher_status(harness.database, "nfz"))
    source = cast(list[dict[str, dict[str, object]]], nfz["sources"])[0]
    assert source["latest_failure"]["step"] == "nfz:dane_gov_listing"
    assert nodes["publishers:dane_gov"]["result"] == "failing"
    assert (
        nodes["publishers:dane_gov"]["failing_since"]
        == source["open_outage"]["began_at"]
    )
    assert source["open_outage"]["began_at"] == source["latest_failure"]["started_at"]
    assert nodes["publishers:dane_gov"]["failed_runs"] == 1
    assert nodes["publishers:dane_gov"]["reason"] == {
        "error_class": "http_status",
        "http_status": 503,
        "attempt": 2,
        "max_attempts": 3,
    }
    for publisher in ("nfz_gov", "nfz_slowniki", "aotmit", "sejm_eli", "rsk", "baw"):
        assert nodes[f"publishers:{publisher}"] == before[f"publishers:{publisher}"]
        assert nodes[f"publishers:{publisher}"]["result"] in {"ok", "changed"}
    assert nodes["publishers:nfz_slowniki"]["result"] == "changed"
    assert nodes["publishers:nfz_gov"]["result"] == "ok"
    assert nodes["watchers:nfz"]["result"] == "ok"
    assert nodes["watchers:rsk"] == before["watchers:rsk"]
    assert harness.heartbeat.events[-1] == "failure:nfz:collection_failure"


def test_unreachable_incident_on_successful_run_marks_dane_gov_until_it_recovers(
    harness: _Harness,
) -> None:
    _succeed_everywhere(harness)

    harness.succeed(
        "nfz", _observe("nfz_listing", incidents=(_unreachable_incident("a"),))
    )

    nodes = harness.published()
    assert nodes["publishers:dane_gov"]["result"] == "failing"
    assert nodes["publishers:dane_gov"]["reason"] == {
        "error_class": "timeout",
        "http_status": None,
        "attempt": None,
        "max_attempts": None,
    }
    assert nodes["publishers:nfz_gov"]["result"] == "ok"
    assert nodes["publishers:aotmit"]["result"] == "ok"
    assert nodes["watchers:nfz"]["result"] == "ok"
    assert _WORKER_HOST.encode() not in harness.projection_bytes()

    harness.succeed("nfz", _observe("nfz_listing"))
    assert harness.published()["publishers:dane_gov"]["result"] == "failing"

    harness.succeed("nfz", _observe("jgp_statistics_report"))
    assert harness.published()["publishers:dane_gov"]["result"] == "ok"


def test_archive_failure_is_the_watchers_own_failure(harness: _Harness) -> None:
    _succeed_everywhere(harness)

    def archive_then_fail(context: CollectionContext, blob: StagedBlob) -> CollectedRun:
        mark_step("nfz:czs_xml")
        _ = context.archive.put(blob)
        raise AssertionError("archive failure stops the attempt")

    harness.fail("nfz", [archive_then_fail], archive=_FailingArchive(harness.archive))

    nodes = harness.published()
    assert nodes["watchers:nfz"]["result"] == "failing"
    assert nodes["watchers:nfz"]["reason"] == {
        "error_class": None,
        "http_status": None,
        "attempt": 1,
        "max_attempts": 3,
    }
    assert all(
        node["result"] != "failing"
        for key, node in nodes.items()
        if key.startswith("publishers:")
    )


@pytest.mark.parametrize(
    ("phase", "error_class"),
    [
        ("commit", "state"),
        ("collect", "runtime"),
        ("collect", "archive"),
        ("load_state", "state"),
    ],
)
def test_unattributable_failure_stays_on_the_watcher_node(
    phase: str, error_class: str
) -> None:
    snapshot = _snapshot(
        latest_failure={
            "phase": phase,
            "step": "nfz:dane_gov_listing",
            "error_class": error_class,
            "started_at": "2026-12-14T04:00:00.000Z",
            "finished_at": "2026-12-14T04:01:00.000Z",
        },
    )

    projection = build_status_projection(snapshot, {}, generated_at=_NOW)

    nodes = _nodes(projection)
    assert nodes["watchers:nfz"]["result"] == "failing"
    assert nodes["publishers:dane_gov"]["result"] == "ok"


def test_a_refusal_reaches_the_page_in_a_class_the_deployed_reader_knows() -> None:
    snapshot = _snapshot(
        latest_failure={
            "run_id": "run-1",
            "phase": "collect",
            "step": "nfz:rsk_icd9_catalog",
            "error_class": "source_refused",
            "http_status": None,
            "host": "rsk3.ezdrowie.gov.pl",
            "attempt": 3,
            "max_attempts": 3,
            "started_at": "2026-12-14T04:00:00.000Z",
            "finished_at": "2026-12-14T04:01:00.000Z",
        },
    )

    projection = build_status_projection(snapshot, {}, generated_at=_NOW)

    rsk = _nodes(projection)["publishers:rsk"]
    assert rsk["result"] == "failing"
    assert cast(dict[str, object], rsk["reason"])["error_class"] == "connection_refused"
    _ = SourceStatusProjection.model_validate(projection)


def test_projection_carries_no_host_url_run_id_or_unknown_category() -> None:
    run_id = "run-0123456789abcdef"
    snapshot = _snapshot(
        latest_failure={
            "run_id": run_id,
            "phase": "collect",
            "step": "nfz:dane_gov_listing",
            "error_class": "http_status",
            "http_status": 503,
            "host": _WORKER_HOST,
            "attempt": 2,
            "max_attempts": 3,
            "started_at": "2026-12-14T04:00:00.000Z",
            "finished_at": "2026-12-14T04:01:00.000Z",
        },
        open_incidents=[
            {"incident_id": "i-1", "run_id": run_id, "category": "mystery_category"}
        ],
    )
    facts: StatusObject = {
        "changes": [
            {
                "source_id": "nfz",
                "change_category": "mystery_category",
                "latest_created_at": "2026-12-14T04:00:00.000Z",
            }
        ],
        "publisher_incidents": [
            {
                "source_id": "nfz",
                "incident_category": "jgp_statistics_unreachable",
                "latest_incident_at": "2026-12-14T04:00:00.000Z",
                "latest_recovery_at": None,
                "reason": {"host": _WORKER_HOST, "step": "nfz:dane_gov_listing"},
            }
        ],
    }

    content = json.dumps(
        build_status_projection(snapshot, facts, generated_at=_NOW)
    ).encode()

    for secret in (
        _WORKER_HOST,
        run_id,
        "https://",
        "http:",
        "?",
        "mystery_category",
        "nfz:",
    ):
        assert secret.encode() not in content


def test_every_marked_step_names_its_publisher() -> None:
    labels: set[str] = set()
    for path in (_ROOT / "src/minos/ingest/watchers").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "mark_step"
            ):
                argument = node.args[0]
                assert isinstance(argument, ast.Constant), f"{path}: dynamic step label"
                labels.add(cast(str, argument.value))

    assert labels == set(STEP_PUBLISHERS)
    publisher_ids = {publisher.publisher_id for publisher in PUBLISHERS}
    assert set(STEP_PUBLISHERS.values()) <= publisher_ids


def test_every_nfz_change_category_names_its_publisher() -> None:
    path = _ROOT / "src/minos/ingest/watchers/nfz/collector.py"
    categories: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "ChangeDraft"
        ):
            category = node.args[2]
            branches = (
                [category.body, category.orelse]
                if isinstance(category, ast.IfExp)
                else [category]
            )
            for branch in branches:
                assert isinstance(branch, ast.Constant), (
                    f"dynamic category {ast.dump(branch)}"
                )
                categories.add(cast(str, branch.value))

    assert categories == set(NFZ_CHANGE_PUBLISHERS)


def test_data_update_schedule_matches_the_processor_timer() -> None:
    timer = (_ROOT / "infra/ansible/files/minos-processor.timer").read_text()

    assert f"OnCalendar={DATA_UPDATE_ON_CALENDAR}\n" in timer
    assert f"RandomizedDelaySec={DATA_UPDATE_RANDOMIZED_DELAY}\n" in timer


def _run_success_then_failure(
    harness: _Harness, projection: object | None
) -> tuple[str, dict[str, object]]:
    harness.collectors["rsk"].steps.append(_observe("catalog"))
    completed = harness.orchestrator(projection=projection).run_claim(
        harness.store.claim_manual("rsk"), RetryPolicy(3, 0.01, 0.01)
    )
    harness.fail(
        "rsk", [_raise_http("rsk:catalog_metadata", 500)], projection=projection
    )
    status = read_watcher_status(harness.database, "rsk")
    rsk = cast(list[dict[str, dict[str, object]]], status["sources"])[0]
    return completed.run_id, {
        "state_revision": status["state_revision"],
        "successful": rsk["latest_successful_run"]["run_id"] == completed.run_id,
        "latest_status": rsk["latest_run"]["status"],
        "error_category": rsk["latest_run"]["error_category"],
        "heartbeats": list(harness.heartbeat.events),
    }


def test_projection_failure_changes_no_run_result_push_or_state(
    harness: _Harness, tmp_path: Path
) -> None:
    reference_path = tmp_path / "reference"
    reference_path.mkdir()
    reference = _Harness(reference_path)
    try:
        _run_id, expected = _run_success_then_failure(reference, None)
    finally:
        reference.close()
    projection = _FailingProjection()
    records: list[dict[str, object]] = []
    sink = logger.add(
        lambda message: records.append(dict(message.record["extra"])), level="WARNING"
    )
    try:
        _run_id, observed = _run_success_then_failure(harness, projection)
    finally:
        logger.remove(sink)

    assert observed == expected
    assert observed["successful"] is True
    assert observed["heartbeats"] == [
        "start:rsk",
        "success:rsk",
        "start:rsk",
        "failure:rsk:collection_failure",
    ]
    assert projection.calls == 2
    assert [record["event"] for record in records].count(
        "watcher_status_projection_failed"
    ) == 2
    assert not (harness.public / "status").exists()
    assert (reference_path / "public" / "status" / "sources.json").exists()


def test_writer_replaces_the_file_in_a_form_the_public_reader_accepts(
    tmp_path: Path,
) -> None:
    root = tmp_path / "public"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    writer = StatusProjectionWriter(root)

    writer.write(b'{"first":1}')
    writer.write(b'{"second":2}')

    assert (
        read_public_file(root, list(_STATUS), MAX_STATUS_PROJECTION_BYTES)
        == b'{"second":2}'
    )
    assert sorted(os.listdir(root / "status")) == ["sources.json"]
    assert os.stat(root / "status" / "sources.json").st_mode & 0o777 == 0o444


def test_writer_refuses_oversized_content_and_a_redirected_directory(
    tmp_path: Path,
) -> None:
    root = tmp_path / "public"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    writer = StatusProjectionWriter(root)

    with pytest.raises(PublicPublicationError):
        writer.write(b"x" * (MAX_STATUS_PROJECTION_BYTES + 1))
    with pytest.raises(PublicPublicationError):
        writer.write(b"")
    (tmp_path / "elsewhere").mkdir()
    (root / "status").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(PublicPublicationError):
        writer.write(b"{}")
    assert os.listdir(tmp_path / "elsewhere") == []


def test_startup_refresh_publishes_before_any_run(harness: _Harness) -> None:
    harness.orchestrator().refresh_status_projection()

    nodes = harness.published()
    assert {node["result"] for node in nodes.values()} == {"unknown"}
    assert nodes["watchers:rsk"]["schedules"] == [
        {"run_mode": "scheduled", "next_due_at": None},
        {"run_mode": "weekly_verification", "next_due_at": None},
    ]


def test_projection_reads_schedules_from_the_control_database(
    harness: _Harness,
) -> None:
    from minos.ingest.watchers.control import SourceSchedule

    _ = harness.store.set_schedule(
        SourceSchedule("baw", "0 5 * * *", 3600, 3, 0.5, 30.0)
    )
    harness.orchestrator().refresh_status_projection()

    schedules = cast(
        list[dict[str, object]], harness.published()["watchers:baw"]["schedules"]
    )
    assert len(schedules) == 1
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T05:00:00\.000Z", cast(str, schedules[0]["next_due_at"])
    )


def test_projection_input_is_the_status_snapshot_plus_watermarks(
    harness: _Harness,
) -> None:
    _succeed_everywhere(harness)

    snapshot, facts = read_status_projection_input(harness.database)

    assert snapshot == read_watcher_status(harness.database)
    assert facts["publisher_incidents"] == [
        {
            "source_id": "nfz",
            "incident_category": "jgp_statistics_unreachable",
            "latest_incident_at": None,
            "reason": None,
            "latest_recovery_at": None,
        }
    ]


_NOW = "2026-12-15T12:00:00.000Z"


def _snapshot(
    *,
    latest_failure: dict[str, object],
    open_incidents: list[dict[str, object]] | None = None,
) -> StatusObject:
    success = {
        "run_id": "run-success",
        "status": "successful",
        "started_at": "2026-12-13T04:00:00.000Z",
        "finished_at": "2026-12-13T04:05:00.000Z",
    }
    return cast(
        StatusObject,
        {
            "sources": [
                {
                    "source_id": "nfz",
                    "watcher_type": "nfz",
                    "enabled": True,
                    "schedules": [],
                    "latest_run": latest_failure,
                    "latest_successful_run": success,
                    "latest_failure": latest_failure,
                    "open_outage": {
                        "began_at": latest_failure["started_at"],
                        "failed_runs": 1,
                    },
                    "open_incidents": open_incidents or [],
                }
            ]
        },
    )


def _nodes(projection: StatusObject) -> dict[str, dict[str, object]]:
    nodes: dict[str, dict[str, object]] = {}
    for key, identifier in (("publishers", "publisher_id"), ("watchers", "watcher_id")):
        for node in cast(list[dict[str, object]], projection[key]):
            nodes[f"{key}:{node[identifier]}"] = node
    return nodes
