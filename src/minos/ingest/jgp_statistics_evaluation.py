"""Judge one NFZ monthly JGP report against the live bundle, activating nothing (#365).

The steps are those of a terminology release: propose within the policy's
limits, build twice, compare with the live bundle, then ask both bundles the
reviewed questions.
"""

import sqlite3
from pathlib import Path
from typing import cast

from minos.domain.reference import ArtifactError
from minos.ingest.acceptance import accept_statistics
from minos.ingest.candidate_evaluation import (
    CandidateReport,
    LostSearch,
    Stage,
    build_twice,
    compared,
    untimed,
)
from minos.ingest.candidate_history import (
    ReportChange,
    require_only_one_report_changed,
)
from minos.ingest.heap import return_freed_memory
from minos.ingest.icd10_candidate import CandidateRejected
from minos.ingest.jgp_statistics_candidate import (
    JgpStatisticsPolicy,
    PublishedReport,
    propose_jgp_statistics,
)
from minos.ingest.jgp_statistics_manifest import (
    MAX_REPORTS,
    JgpStatistics,
    MonthlyReport,
)
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.artifact import (
    DATABASE_NAME,
    ArtifactManifest,
    dataset_identity,
)
from minos.store.reference import read_artifact_manifest

_MAX_GROUP_CODES = 20_000


class StatisticsCandidateReport(CandidateReport):
    """The outcome with the new pin and every ratio a limit was checked against.

    ``removed_month`` is the live report that leaves: the pin's own month when it
    is replaced, the oldest one when 36 are full, otherwise absent.
    ``lost_searches`` are the reviewed names accepted as lost.
    """

    removed_month: str | None = None
    pin: MonthlyReport
    measures: dict[str, float]
    lost_searches: tuple[LostSearch, ...]


def judge_statistics_candidate(
    report: PublishedReport,
    *,
    live_bundle: Path,
    archive_root: Path,
    work: Path,
    policy: JgpStatisticsPolicy,
    cases: Path,
    stage: Stage = untimed,
) -> StatisticsCandidateReport:
    """Return ``would_activate`` with the new pin, or raise ``CandidateRejected``.

    The accepted bundle stays in ``work``/first. The canonical extract joins
    ``archive_root``, where every later build reads it.
    """
    live = read_artifact_manifest(live_bundle)
    with stage("propose"):
        proposal = propose_jgp_statistics(
            live.dataset,
            archive_root,
            report=report,
            known_codes=_catalog_codes(live_bundle),
            policy=policy,
        )
    before, after = _statistics(live.dataset), _statistics(proposal.dataset)
    built, change = evaluate_statistics_candidate(
        proposal.dataset,
        live=live.dataset,
        live_bundle=live_bundle,
        archive_root=archive_root,
        work=work,
        stage=stage,
    )
    return_freed_memory()
    with stage("accept"):
        lost = accept_statistics(
            live_bundle,
            work / "first",
            cases=cases,
            max_lost_names=policy.max_lost_name_searches,
        )
    return StatisticsCandidateReport(
        decision="would_activate",
        previous_release_id=before.release_id,
        release_id=after.release_id,
        dataset_id=dataset_identity(proposal.dataset),
        database_sha256=built.database_sha256,
        database_size_bytes=built.database_size_bytes,
        removed_month=change.removed,
        pin=after.reports[-1],
        measures=proposal.measures,
        lost_searches=lost,
    )


def evaluate_statistics_candidate(
    candidate: DatasetManifest,
    *,
    live: DatasetManifest,
    live_bundle: Path,
    archive_root: Path,
    work: Path,
    stage: Stage = untimed,
) -> tuple[ArtifactManifest, ReportChange]:
    """Build the candidate twice in ``work`` and compare it with the live bundle."""
    change = _report_change(live, candidate)
    first = build_twice(candidate, archive_root, work, stage)
    with stage("compare"), compared(work / "first", live_bundle) as (built, served):
        require_only_one_report_changed(built, served, change)
    return first, change


def _report_change(live: DatasetManifest, candidate: DatasetManifest) -> ReportChange:
    """The one report that differs; any other difference refuses the candidate."""
    before, after = _statistics(live), _statistics(candidate)
    if _without_reports(live, before) != _without_reports(candidate, after):
        raise CandidateRejected("history", "candidate_is_not_one_new_report")
    *kept, added = after.reports
    known = before.reports
    if added.sha256 == known[-1].sha256:
        raise CandidateRejected("history", "candidate_is_not_one_new_report")
    if added.month > known[-1].month:
        if tuple(kept) == known:
            return ReportChange(added.month, None)
        if len(known) == MAX_REPORTS and tuple(kept) == known[1:]:
            return ReportChange(added.month, known[0].month)
    elif added.month == known[-1].month and tuple(kept) == known[:-1]:
        return ReportChange(added.month, added.month)
    raise CandidateRejected("history", "candidate_is_not_one_new_report")


def _without_reports(
    dataset: DatasetManifest, statistics: JgpStatistics
) -> tuple[DatasetManifest, dict[str, object]]:
    return (
        dataset.model_copy(update={"jgp_statistics": None}),
        statistics.model_dump(exclude={"release_id", "reports"}),
    )


def _statistics(dataset: DatasetManifest) -> JgpStatistics:
    if dataset.jgp_statistics is None:
        raise CandidateRejected("history", "live_bundle_has_no_statistics")
    return dataset.jgp_statistics


def _catalog_codes(bundle: Path) -> frozenset[str]:
    """Every group code of the live JGP catalogs."""
    path = (bundle / DATABASE_NAME).resolve()
    try:
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        try:
            rows = cast(
                list[tuple[str]],
                connection.execute(
                    "SELECT DISTINCT code FROM group_definition LIMIT ?",
                    (_MAX_GROUP_CODES + 1,),
                ).fetchall(),
            )
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise ArtifactError("live group codes cannot be read") from error
    if len(rows) > _MAX_GROUP_CODES:
        raise ArtifactError("live group codes exceed their bound")
    return frozenset(code for (code,) in rows)
