"""Build a shadow dataset candidate and evaluate it against the live bundle.

Evaluation never activates anything (#141 phase B). It proves a deterministic
build, bounds the terminology change, and checks that everything the live
bundle answers for earlier periods is unchanged in the candidate.
"""

import shutil
import sqlite3
from collections.abc import Callable, Generator
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from pathlib import Path
from typing import ClassVar, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict

from minos.domain.reference import ArtifactError, SourceError
from minos.ingest.candidate_history import Transition, require_unchanged_history
from minos.ingest.icd10_candidate import CandidateRejected, Criterion
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.artifact import (
    ARTIFACT_MANIFEST_NAME,
    DATABASE_NAME,
    ArtifactManifest,
    dataset_identity,
)
from minos.store.reference import open_reference_bundle
from minos.store.reference_build import require_schema


class RegressionBounds(Protocol):
    @property
    def max_removed_code_ratio(self) -> float: ...
    @property
    def max_concept_count_change_ratio(self) -> float: ...
    @property
    def max_changed_preferred_description_ratio(self) -> float: ...


class CandidateReport(BaseModel):
    """Privacy-safe outcome of one candidate; it carries no paths or source text."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    version: Literal[1] = 1
    decision: Literal["would_activate", "rejected"]
    criterion: Criterion | None = None
    code: str | None = None
    previous_release_id: str | None = None
    release_id: str | None = None
    dataset_id: str | None = None
    database_sha256: str | None = None
    database_size_bytes: int | None = None
    previous_concepts: int | None = None
    concepts: int | None = None
    added_codes: int | None = None
    removed_codes: int | None = None
    changed_preferred_descriptions: int | None = None


class LostSearch(BaseModel):
    """A reviewed name whose expected groups left the top five of its search."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)

    name: str
    groups: tuple[str, ...]


class NameSearchesLost(CandidateRejected):
    """More reviewed name searches lost their groups than the policy allows."""

    def __init__(self, lost: tuple[LostSearch, ...]) -> None:
        super().__init__("regression", "name_search_groups_lost")
        self.lost_searches: tuple[LostSearch, ...] = lost


class LostSearchesReport(CandidateReport):
    """A refusal that names the lost searches, taken from the reviewed cases."""

    lost_searches: tuple[LostSearch, ...]


def rejected(error: CandidateRejected) -> CandidateReport:
    if isinstance(error, NameSearchesLost):
        return LostSearchesReport(
            decision="rejected",
            criterion=error.criterion,
            code=error.code,
            lost_searches=error.lost_searches,
        )
    return CandidateReport(
        decision="rejected", criterion=error.criterion, code=error.code
    )


type Stage = Callable[[str], AbstractContextManager[None]]


def untimed(_name: str) -> AbstractContextManager[None]:
    return nullcontext()


def evaluate_candidate(
    candidate: DatasetManifest,
    *,
    terminology: tuple[str, str],
    live_bundle: Path,
    archive_root: Path,
    work: Path,
    policy: RegressionBounds,
    stage: Stage = untimed,
) -> CandidateReport:
    """Build the candidate twice in ``work`` and judge it against the live bundle.

    ``terminology`` is the (system, origin) of the one new canonical release;
    ``stage`` wraps each build and the comparison, so a caller can time them.
    """
    live = ArtifactManifest.model_validate_json(
        (live_bundle / ARTIFACT_MANIFEST_NAME).read_bytes()
    )
    require_schema(live.schema_version)
    transition = _transition(live.dataset, candidate, terminology)
    previous_id, release_id = transition.closed, transition.successor
    first = build_twice(candidate, archive_root, work, stage)
    with stage("compare"), compared(work / "first", live_bundle) as (built, served):
        require_unchanged_history(built, served, transition)
        previous_codes = _codes(built, previous_id)
        codes = _codes(built, release_id)
        removed = previous_codes.keys() - codes.keys()
        added = codes.keys() - previous_codes.keys()
        changed = sum(
            1
            for code in previous_codes.keys() & codes.keys()
            if previous_codes[code] != codes[code]
        )
    if len(removed) > policy.max_removed_code_ratio * len(previous_codes):
        raise CandidateRejected("regression", "removed_codes_exceed_bound")
    change = abs(len(codes) - len(previous_codes))
    if change > policy.max_concept_count_change_ratio * len(previous_codes):
        raise CandidateRejected("regression", "concept_count_change_exceeds_bound")
    # Why: titles are what search returns; a mass rewrite changes every answer.
    if changed > policy.max_changed_preferred_description_ratio * len(previous_codes):
        raise CandidateRejected(
            "regression", "changed_preferred_descriptions_exceed_bound"
        )
    return CandidateReport(
        decision="would_activate",
        previous_release_id=previous_id,
        release_id=release_id,
        dataset_id=dataset_identity(candidate),
        database_sha256=first.database_sha256,
        database_size_bytes=first.database_size_bytes,
        previous_concepts=len(previous_codes),
        concepts=len(codes),
        added_codes=len(added),
        removed_codes=len(removed),
        changed_preferred_descriptions=changed,
    )


def build_twice(
    candidate: DatasetManifest, archive_root: Path, work: Path, stage: Stage
) -> ArtifactManifest:
    """Build the candidate as ``work``/first, prove it repeats and check the file."""
    with stage("first_build"):
        first = _build(candidate, archive_root, work / "first")
    with stage("second_build"):
        second = _build(candidate, archive_root, work / "second")
    # Only the first bundle is kept; the second exists to prove determinism.
    shutil.rmtree(work / "second")
    if first.database_sha256 != second.database_sha256:
        raise CandidateRejected("build", "build_is_not_deterministic")
    with stage("full_check"):
        _require_valid_file(work / "first")
    return first


@contextmanager
def compared(
    candidate: Path, live: Path
) -> Generator[tuple[sqlite3.Connection, sqlite3.Connection]]:
    with (
        closing(_read_only(candidate / DATABASE_NAME)) as built,
        closing(_read_only(live / DATABASE_NAME)) as served,
    ):
        yield built, served


def _transition(
    live: DatasetManifest, candidate: DatasetManifest, terminology: tuple[str, str]
) -> Transition:
    live_ids = tuple(source.release_id for source in live.sources)
    added = [
        source for source in candidate.sources if source.release_id not in live_ids
    ]
    new = [source for source in added if source.context_for is None]
    # Only the new release's own supporting workbook may arrive beside it.
    if (
        len(new) != 1
        or (new[0].system, new[0].origin) != terminology
        or any(
            source.context_for != new[0].release_id
            for source in added
            if source is not new[0]
        )
    ):
        raise CandidateRejected("history", "candidate_is_not_one_new_release")
    closed = [
        source
        for source in candidate.sources
        if source.release_id in live_ids
        and (source.system, source.origin) == terminology
        and source.context_for is None
        and source.valid_to == new[0].valid_from
    ]
    if len(closed) != 1:
        raise CandidateRejected("history", "previous_release_is_not_closed")
    return Transition(
        live=live_ids,
        closed=closed[0].release_id,
        successor=new[0].release_id,
        added=tuple(source.release_id for source in added),
    )


def _build(
    manifest: DatasetManifest, archive_root: Path, output: Path
) -> ArtifactManifest:
    try:
        return build_reference_artifact(manifest, archive_root, output)
    except ArtifactError, SourceError:
        raise CandidateRejected("build", "candidate_build_failed") from None


def _require_valid_file(bundle: Path) -> None:
    """Check the finished file in full, whatever its conditions receipt says.

    The API trusts that receipt, so nothing after this repeats the check before
    an unattended activation (#477).
    """
    try:
        with open_reference_bundle(bundle, full_conditions_check=True):
            pass
    except ArtifactError, SourceError:
        raise CandidateRejected("build", "candidate_check_failed") from None


def _read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def _codes(connection: sqlite3.Connection, release_id: str) -> dict[str, str]:
    rows = cast(
        list[tuple[str, str]],
        connection.execute(
            """SELECT c.lookup_code, min(d.source_text) FROM concept c
            JOIN concept_description d ON d.source_release_id=c.source_release_id
            AND d.node_ordinal=c.node_ordinal AND d.description_type='preferred'
            WHERE c.source_release_id=? GROUP BY c.lookup_code""",
            (release_id,),
        ).fetchall(),
    )
    return dict(rows)
