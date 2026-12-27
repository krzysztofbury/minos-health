"""Judge captured NFZ monthly JGP reports on the processor's timer (#365).

A report that the live bundle lacks is judged once per live bundle and policy,
at most one per run, the oldest first, and only when no ICD release needs the
run. An attempt is recorded before it starts, so a judgment that the kernel or
the runner killed is reported by the next run and tried at most twice. Alerts
name the month and a fixed reason, and each is sent once.
"""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from minos.domain.jgp_ruleset import TimeZoneUnavailable
from minos.domain.reference import ReferenceError
from minos.ingest.acceptance import AcceptanceUnavailable
from minos.ingest.candidate_evaluation import CandidateReport, rejected
from minos.ingest.icd10_candidate import CandidateRejected
from minos.ingest.jgp_statistics import month_before
from minos.ingest.jgp_statistics_candidate import JgpStatisticsPolicy, PublishedReport
from minos.ingest.jgp_statistics_evaluation import (
    StatisticsCandidateReport,
    judge_statistics_candidate,
)
from minos.ingest.jgp_statistics_manifest import JgpStatistics
from minos.ingest.processor_files import (
    MAX_STATE_BYTES,
    BlobReader,
    ProcessorError,
    ProcessorPaths,
    accepted_database,
    clear,
    fetch_inputs,
    hand_over,
    journaled_stage,
    read_bounded,
    write_private,
)
from minos.ingest.watchers.nfz.public_models import Statistics
from minos.store.artifact import ArtifactManifest

SYSTEM = "jgp-statistics"
POLICY = "jgp-statistics-automatic.json"
MAX_ATTEMPTS = 2
# Why: part of every judgment's key; raise it when a rule for reports changes.
RULES_VERSION = 1
_MAX_REPORTS = 8
_MAX_TOLD = 16

type Step = Literal["fetch", "killed", "build", "acceptance", "extract"]


class _StepFailed(Exception):
    def __init__(self, step: Step) -> None:
        super().__init__(step)
        self.step: Step = step


class _Report(BaseModel):
    """One listed report; without a digest the watcher holds no copy yet."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    month: str
    resource_id: int
    size_bytes: int
    source_url: str
    published_on: date
    sha256: str | None = None
    captured_at: datetime | None = None

    @classmethod
    def of(cls, entry: Statistics) -> Self:
        capture = entry.capture
        return cls(
            month=entry.month,
            resource_id=entry.resource_id,
            size_bytes=entry.size_bytes,
            source_url=entry.source_url,
            published_on=date.fromisoformat(entry.published_date),
            sha256=None if capture is None else capture.sha256,
            captured_at=None
            if capture is None
            else datetime.fromisoformat(capture.captured_at),
        )

    def is_live(self, live: JgpStatistics) -> bool:
        """The bytes decide once captured; until then what the listing says."""
        if self.sha256 is not None:
            return any(pin.sha256 == self.sha256 for pin in live.reports)
        return any(
            (pin.month, pin.resource_id, pin.size_bytes)
            == (self.month, self.resource_id, self.size_bytes)
            for pin in live.reports
        )

    def follows(self, earlier: _Report) -> bool:
        """The same file as last run, perhaps captured since."""
        uncaptured: dict[str, object] = {"sha256": None, "captured_at": None}
        return self == earlier or (
            earlier.sha256 is None and self.model_copy(update=uncaptured) == earlier
        )


class _Progress(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    report: _Report
    key: str | None = None
    attempts: int = 0
    running: bool = False
    verdict: CandidateReport | None = None
    waited: bool = False
    told: Annotated[tuple[str, ...], Field(max_length=_MAX_TOLD)] = ()

    @property
    def accepted(self) -> bool:
        return self.verdict is not None and self.verdict.decision == "would_activate"


class _State(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    reports: Annotated[list[_Progress], Field(max_length=_MAX_REPORTS)] = []


@dataclass(frozen=True, slots=True)
class ReportOutcome:
    """What this run found for one report that the live bundle lacks.

    ``alert`` is the fixed text the owner has to hear, ``fresh`` whether this is
    the first time, ``judged`` the verdict when this run reached one and
    ``failed`` the step that stopped a judgment.
    """

    month: str
    alert: str | None
    fresh: bool
    judged: CandidateReport | None = None
    failed: Step | None = None


@dataclass(frozen=True, slots=True)
class ReportRun:
    outcomes: tuple[ReportOutcome, ...] = ()
    accepted: frozenset[str] = frozenset()


def run_reports(
    paths: ProcessorPaths,
    live: ArtifactManifest,
    listed: tuple[Statistics, ...],
    *,
    icd_first: bool,
    reader_factory: Callable[[], BlobReader],
) -> ReportRun:
    """Judge at most one waiting report and say where each one stands."""
    statistics = live.dataset.jgp_statistics
    if statistics is None:
        return ReportRun()
    state = _read_state(paths)
    waiting = _waiting(statistics, listed, state)
    if not waiting and not state.reports:
        return ReportRun()
    judging = _Judging.create(paths, live, reader_factory) if waiting else None
    failed: dict[str, Step] = {}
    judged: dict[str, CandidateReport] = {}
    if judging is not None:
        for progress in waiting:
            if judging.resume(progress):
                failed[progress.report.month] = "killed"
        due = _due(waiting, statistics)
        if (
            due is not None
            and due.verdict is None
            and due.attempts < MAX_ATTEMPTS
            and not icd_first
            and not failed
        ):
            due.running, due.attempts = True, due.attempts + 1
            _write_state(paths, waiting)
            try:
                due.verdict = judged[due.report.month] = judging.judge(due.report)
            except _StepFailed as error:
                failed[due.report.month] = error.step
                # Why: a missing or unreachable blob costs no judgment.
                due.attempts -= error.step == "fetch"
            due.running = False
        for progress in waiting:
            if progress.verdict is None and progress.attempts >= MAX_ATTEMPTS:
                progress.verdict = CandidateReport(
                    decision="rejected",
                    criterion="build",
                    code="judgment_not_finished",
                )
    outcomes = tuple(
        _outcome(
            progress,
            judged.get(progress.report.month),
            failed.get(progress.report.month),
            judging=judging is not None,
        )
        for progress in waiting
    )
    _write_state(paths, waiting)
    databases = (item.verdict.database_sha256 for item in waiting if item.verdict)
    return ReportRun(outcomes, frozenset(filter(None, databases)))


def mark_told(paths: ProcessorPaths, outcomes: tuple[ReportOutcome, ...]) -> None:
    """Record the alerts that left, so each is sent once."""
    sent = {item.month: item.alert for item in outcomes if item.fresh}
    if not sent:
        return
    state = _read_state(paths)
    for progress in state.reports:
        alert = sent.get(progress.report.month)
        if alert is not None:
            progress.told = (*progress.told, alert)[-_MAX_TOLD:]
    _write_state(paths, state.reports)


def _waiting(
    live: JgpStatistics, listed: tuple[Statistics, ...], state: _State
) -> list[_Progress]:
    """The reports the live bundle lacks, oldest month first, with their progress.

    While the listing is unreachable the projection names no report at all, so
    the ones known from the last run stand.
    """
    newest = live.reports[-1].month
    reports = [_Report.of(entry) for entry in listed] or [
        progress.report for progress in state.reports
    ]
    if len({report.month for report in reports}) != len(reports):
        raise ProcessorError("projection")
    waiting: list[_Progress] = []
    for report in sorted(reports, key=lambda item: item.month):
        if report.month < newest or report.is_live(live):
            continue
        known = [item for item in state.reports if report.follows(item.report)]
        progress = known[0] if known else _Progress(report=report)
        progress.report = report
        waiting.append(progress)
    return waiting[:_MAX_REPORTS]


def _due(waiting: list[_Progress], live: JgpStatistics) -> _Progress | None:
    """The first captured report the policy can take that is not refused yet."""
    newest = live.reports[-1].month
    months = (newest, month_before(newest, -1))
    for progress in waiting:
        refused = progress.verdict is not None and not progress.accepted
        if (
            progress.report.sha256 is not None
            and progress.report.month in months
            and not refused
        ):
            return progress
    return None


def _outcome(
    progress: _Progress,
    judged: CandidateReport | None,
    failed: Step | None,
    *,
    judging: bool,
) -> ReportOutcome:
    month, verdict = progress.report.month, progress.verdict
    alert = None
    if verdict is not None and verdict.decision == "rejected":
        alert = f"rejected {SYSTEM} {month} {verdict.criterion}/{verdict.code}"
    elif failed is not None:
        alert = f"failed statistics {month} {failed}"
    elif judged is None and (
        progress.accepted
        or progress.waited
        or progress.report.sha256 is None
        or not judging
    ):
        alert = f"manual statistics {month}"
    elif judged is None:
        progress.waited = True
    fresh = alert is not None and alert not in progress.told
    return ReportOutcome(month, alert, fresh, judged, failed)


@dataclass(frozen=True, slots=True)
class _Judging:
    """One run's fixed inputs for judging reports."""

    paths: ProcessorPaths
    live: ArtifactManifest
    cases: Path
    accepted: Path
    policy: JgpStatisticsPolicy
    policy_sha256: str
    reader_factory: Callable[[], BlobReader]

    @classmethod
    def create(
        cls,
        paths: ProcessorPaths,
        live: ArtifactManifest,
        reader_factory: Callable[[], BlobReader],
    ) -> Self | None:
        """Nothing is judged where an accepted bundle could not be handed over."""
        if paths.acceptance_directory is None or paths.accepted is None:
            return None
        path = paths.policy_directory / POLICY
        try:
            policy = JgpStatisticsPolicy.load(path)
            digest = hashlib.sha256(read_bounded(path, MAX_STATE_BYTES)).hexdigest()
        except ValueError, OSError:
            raise ProcessorError("policy") from None
        return cls(
            paths,
            live,
            paths.acceptance_directory,
            paths.accepted,
            policy,
            digest,
            reader_factory,
        )

    def resume(self, progress: _Progress) -> bool:
        """Drop progress that no longer holds; true when the last run was killed."""
        killed, progress.running = progress.running, False
        key = self._key()
        if progress.key != key:
            progress.key, progress.verdict, progress.attempts = key, None, 0
        verdict = progress.verdict
        # Why: an accepted ICD release replaces the waiting bundle, so judge again.
        if (
            verdict is not None
            and progress.accepted
            and verdict.database_sha256 != accepted_database(self.accepted)
        ):
            progress.verdict, progress.attempts = None, 0
        return killed

    def _key(self) -> str:
        """What a verdict depends on beside the report itself."""
        identity = {
            "live_database_sha256": self.live.database_sha256,
            "policy_sha256": self.policy_sha256,
            "rules": RULES_VERSION,
            "sqlite": sqlite3.sqlite_version,
        }
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()

    def judge(self, report: _Report) -> CandidateReport:
        """The verdict; an accepted bundle is handed over with its lost searches."""
        try:
            clear(self.paths.work)
            try:
                return self._judge(report)
            except CandidateRejected as error:
                return rejected(error)
            finally:
                clear(self.paths.work)
        except AcceptanceUnavailable, TimeZoneUnavailable:
            raise _StepFailed("acceptance") from None
        except ProcessorError as error:
            step: Step = "fetch" if error.failure == "fetch" else "build"
            raise _StepFailed(step) from None
        except ReferenceError, ValidationError, OSError:
            raise _StepFailed("build") from None

    def _judge(self, report: _Report) -> CandidateReport:
        def stage(name: str) -> AbstractContextManager[None]:
            return journaled_stage(SYSTEM, name)

        if report.sha256 is None or report.captured_at is None:
            raise _StepFailed("fetch")
        archive, build = self.paths.work / "archive", self.paths.work / "build"
        with stage("fetch"):
            fetch_inputs(
                [(report.sha256, self.policy.max_report_bytes)],
                self.live.dataset,
                archive,
                self.reader_factory,
            )
        build.mkdir(mode=0o700)
        verdict = judge_statistics_candidate(
            PublishedReport(
                sha256=report.sha256,
                resource_id=report.resource_id,
                source_url=report.source_url,
                published_on=report.published_on,
                fetched_at=report.captured_at,
            ),
            live_bundle=self.paths.live_bundle,
            archive_root=archive,
            work=build,
            policy=self.policy,
            cases=self.cases,
            stage=stage,
        )
        extract = archive / "blobs" / "sha256" / verdict.pin.extract.sha256
        with stage("extract"):
            self._store(extract.read_bytes())
        self._hand_over(verdict, build / "first")
        return verdict

    def _store(self, extract: bytes) -> None:
        """Every later run downloads the extract, so it is stored before the bundle."""
        try:
            reader = self.reader_factory()
            try:
                reader.store(extract)
            finally:
                reader.close()
        except ReferenceError, OSError:
            raise _StepFailed("extract") from None

    def _hand_over(self, verdict: StatisticsCandidateReport, bundle: Path) -> None:
        if verdict.database_sha256 is None:
            raise _StepFailed("build")
        request: dict[str, object] = {
            "system": SYSTEM,
            "release_id": verdict.release_id,
            "dataset_id": verdict.dataset_id,
            "lost_searches": [
                item.model_dump(mode="json") for item in verdict.lost_searches
            ],
        }
        hand_over(self.accepted, bundle, verdict.database_sha256, request)


def _state_path(paths: ProcessorPaths) -> Path:
    """Beside the ICD verdicts, not in them: an older image still reads that file."""
    return paths.state.with_name("statistics-state.json")


def _read_state(paths: ProcessorPaths) -> _State:
    try:
        return _State.model_validate_json(
            read_bounded(_state_path(paths), MAX_STATE_BYTES)
        )
    except FileNotFoundError:
        return _State()
    except ValidationError, OSError:
        raise ProcessorError("state") from None


def _write_state(paths: ProcessorPaths, reports: list[_Progress]) -> None:
    content = _State(reports=reports).model_dump_json(exclude_defaults=True)
    try:
        write_private(_state_path(paths), content.encode())
    except OSError:
        raise ProcessorError("state") from None
