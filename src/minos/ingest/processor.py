"""Judge newly archived source files against the live bundle (#141 phase B3).

The processor reads only the watcher's public projections, never its control
database. It fetches every input from the archive with its own key,
runs the shadow candidates and activates nothing. A verdict is stored once per
input, live bundle and policy, so an unchanged rejection is not rebuilt; every
run reports the current verdicts to the data-update Kuma monitor. JGP catalogs
are not built here: a BAW workbook the live bundle lacks is reported as a
manual step until a reviewed release serves it. NFZ monthly reports follow the
ICD classes, in ``processor_statistics``.
"""

import hashlib
import json
import os
import re
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from minos.domain.jgp_ruleset import (
    TimeZoneUnavailable,
    polish_date,
    today_in_poland,
)
from minos.domain.reference import ReferenceError
from minos.http.source_models import BawProjection
from minos.ingest.acceptance import AcceptanceUnavailable, accept_candidate
from minos.ingest.candidate_evaluation import (
    CandidateReport,
    evaluate_candidate,
    rejected,
)
from minos.ingest.capacity import CapacityWarning, Resource, capacity_warnings
from minos.ingest.heap import return_freed_memory
from minos.ingest.icd9_candidate import CzsIcd9Policy, NewWorkbook, propose_icd9_release
from minos.ingest.icd10_candidate import (
    CandidateRejected,
    RskIcd10Policy,
    propose_icd10_release,
)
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
from minos.ingest.processor_statistics import ReportOutcome, run_reports
from minos.ingest.reference_manifest import DatasetManifest
from minos.ingest.watchers.nfz.public_models import (
    Companion,
    Czs,
    Eli,
    NfzProjection,
    Statistics,
)
from minos.ingest.watchers.rsk.public_models import (
    MAX_PUBLIC_JSON_BYTES,
    RskProvenanceProjection,
)
from minos.store.artifact import (
    ARTIFACT_MANIFEST_NAME,
    ArtifactManifest,
    dataset_identity,
)
from minos.store.reference_build import UnsupportedSchemaError, require_schema

ICD10_POLICY = "rsk-icd10-automatic.json"
ICD9_POLICY = "czs-icd9-automatic.json"
MAX_BLOB_BYTES = 64 * 1024 * 1024
MAX_BASIC_INFO_BYTES = 1024 * 1024
MAX_POLICY_BYTES = 64 * 1024
# Two terminologies, each with at most one new input set at a time.
MAX_VERDICTS = 8
# Part of every verdict key: bump it when a judgement rule changes, so stored
# verdicts from older rules are judged again (2: unchanged RSK re-exports;
# 3: RSK3 format, #351; 4: changed titles, #361; 5: file check, #477; 6: contents, #497).
RULES_VERSION = 6
_GENERATION = re.compile(r"generations/[1-9][0-9]*-([0-9a-f]{64})")
# A JGP catalog is built from an original act (BAW AutomaticType 1) or a
# consolidated text (3), as CatalogManifest admits; types 4 and 5 repeat
# earlier versions' attachments and type 6 is the amending act itself.
_CATALOG_ACT_TYPES = frozenset((1, 3))
_IN_FORCE = "Obowiązujący"
MAX_MANUAL_JGP = 4
MAX_MANUAL_RANKS = 2
# ICD-11 PL files the bundle reads; the resource's PDFs are not used (#53).
_ICD11_FILES = re.compile(
    r"icd11_20[0-9]{2}-[0-9]{2}_pl_in|(10To11MapdoJednejKategorii|10To11MapdowieluKategorii|11To10MapdoJednejKategorii)_20[0-9]{2}-[0-9]{2}"
)
_RESOURCE_VERSION = re.compile(r"[0-9A-Za-z.-]{1,16}")


@dataclass(frozen=True, slots=True)
class _Input:
    system: Literal["icd10-pl", "icd9-pl"]
    # Archived digest to its HEAD byte bound; the candidate needs all of them.
    blobs: tuple[tuple[str, int], ...]
    fetched_at: datetime
    workbook: NewWorkbook | None = None

    def key(self, live_database: str, policy: str) -> str:
        identity = {
            "system": self.system,
            "blobs": [digest for digest, _ in self.blobs],
            "fetched_at": self.fetched_at.isoformat(),
            "live_database_sha256": live_database,
            "policy_sha256": policy,
            "rules": RULES_VERSION,
            # The engine runs the candidate: a rejection made on one SQLite
            # says nothing about the next (#294 changed its query plans).
            "sqlite": sqlite3.sqlite_version,
        }
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()


class Verdict(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid", strict=True, frozen=True
    )
    system: Literal["icd10-pl", "icd9-pl"]
    report: CandidateReport


class _State(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    verdicts: Annotated[dict[str, Verdict], Field(max_length=MAX_VERDICTS)] = {}


@dataclass(frozen=True, slots=True)
class Judged:
    """The verdict for each new ICD input and where each waiting report stands."""

    verdicts: tuple[Verdict, ...]
    reports: tuple[ReportOutcome, ...]


def run_processor(
    paths: ProcessorPaths, reader_factory: Callable[[], BlobReader]
) -> Judged:
    """Judge the unseen ICD inputs, then a monthly report if none needed the run."""
    live = _read_live(paths.live_bundle)
    inputs = (
        *_icd10_inputs(paths.public_directory, live.dataset),
        *_icd9_inputs(paths.public_directory, live.dataset),
    )
    state = _read_state(paths.state)
    current: dict[str, Verdict] = {}
    icd_first = False
    for item in inputs:
        policy_path, policy = _policy(paths.policy_directory, item.system)
        key = item.key(live.database_sha256, _sha256_file(policy_path))
        verdict = state.verdicts.get(key)
        if verdict is None:
            icd_first = True
            verdict = Verdict(
                system=item.system,
                report=_judge(item, live.dataset, paths, policy, reader_factory),
            )
        current[key] = verdict
    # Only verdicts for the current inputs are kept, so the file stays bounded.
    if current != state.verdicts:
        _write_state(paths.state, _State(verdicts=current))
    accepted = {
        verdict.report.database_sha256
        for verdict in current.values()
        if verdict.report.decision == "would_activate"
    }
    # Why: judging a report would replace an accepted ICD bundle that still waits.
    run = run_reports(
        paths,
        live,
        _listed_reports(paths.public_directory),
        icd_first=icd_first or bool(accepted),
        reader_factory=reader_factory,
    )
    _drop_stale_acceptance(paths, accepted | run.accepted)
    return Judged(tuple(current.values()), run.outcomes)


def manual_jgp(paths: ProcessorPaths) -> tuple[int, ...]:
    """BAW documents in force whose JGP workbooks the live bundle lacks.

    The answer is recomputed each run from the watcher projection and the live
    bundle, so it clears once a reviewed release serves those workbooks. The
    newest documents come first and the count is bounded for the Kuma message.
    """
    projection = _read_projection(
        paths.public_directory / "baw", "api/v1/provenance/baw.json", BawProjection
    )
    if projection is None:
        return ()
    dataset = _read_live(paths.live_bundle).dataset
    live = {item.workbook.sha256 for item in dataset.catalogs} | {
        item.workbook.sha256 for item in dataset.characteristics
    }
    pending: list[int] = []
    for document in projection.documents:
        # Without lineage the act type is unknown; guessing could hide a catalog.
        if document.lineage is None:
            raise ProcessorError("projection")
        if (
            document.legal_status != _IN_FORCE
            or document.lineage.automatic_type not in _CATALOG_ACT_TYPES
        ):
            continue
        # The watcher keeps only the act's ZIPX and its 1a and 9 workbooks, so
        # every other file is a workbook; display names vary and are not read.
        if any(
            not item.name.casefold().endswith(".zipx") and item.sha256 not in live
            for item in document.files
        ):
            pending.append(document.document_id)
    return tuple(sorted(pending, reverse=True)[:MAX_MANUAL_JGP])


def manual_ranks(paths: ProcessorPaths) -> tuple[str, ...]:
    """Live ICD-9 releases shown from today on that no reviewed rank list binds (#410).

    A new CZS release activates without a rank binding, which only a reviewed
    manifest adds, so its pages show no rank. Recomputed from the live bundle
    each run, the answer clears once a reviewed release binds the rank list.
    """
    dataset = _read_live(paths.live_bundle).dataset
    try:
        today = today_in_poland()
    except TimeZoneUnavailable:
        raise ProcessorError("clock") from None
    return dataset.releases_without_rank_list(today)[:MAX_MANUAL_RANKS]


def manual_eli(paths: ProcessorPaths) -> tuple[str, ...]:
    """Legal grouping dictionaries whose Dziennik Ustaw act changed since review.

    The watcher compares each pinned act with its reviewed amendments, so the
    answer clears once a reviewed re-pin or review update reaches the watcher.
    """
    projection = _read_projection(
        paths.public_directory / "nfz", "api/v1/provenance/nfz.json", NfzProjection
    )
    if projection is None:
        return ()
    return tuple(
        sorted(
            entry.dictionary
            for entry in projection.entries
            if isinstance(entry, Eli) and entry.findings
        )
    )


def manual_capacity(paths: ProcessorPaths) -> tuple[CapacityWarning, ...]:
    """Limits the live bundle is close to; empty once a release leaves room (#497)."""
    return capacity_warnings(_read_live(paths.live_bundle))


class _ToldCapacity(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", frozen=True)
    resources: frozenset[Resource]


def capacity_alerted(paths: ProcessorPaths) -> frozenset[Resource]:
    """Limits the owner was already told about; unreadable means tell them again."""
    try:
        return _ToldCapacity.model_validate_json(
            read_bounded(_capacity_path(paths), MAX_STATE_BYTES)
        ).resources
    except ValidationError, OSError:
        return frozenset()


def mark_capacity_alerted(
    paths: ProcessorPaths, resources: frozenset[Resource]
) -> None:
    """Replace the set, so a limit that was solved alerts again if it returns."""
    told = _ToldCapacity(resources=resources)
    write_private(_capacity_path(paths), told.model_dump_json().encode())


def _capacity_path(paths: ProcessorPaths) -> Path:
    return paths.state.with_name("capacity-alert.json")


def manual_icd11(paths: ProcessorPaths) -> str | None:
    """The RSK version of ICD-11 PL files no live release pins, if any.

    ICD-11 is built by hand, and the watcher keeps only its metadata, so the
    check compares RSK file identities and sizes with the live pins. It stays
    silent while the live bundle serves no ICD-11 at all.
    """
    projection = _read_projection(
        paths.public_directory, "api/v1/provenance/rsk.json", RskProvenanceProjection
    )
    if projection is None:
        return None
    dataset = _read_live(paths.live_bundle).dataset
    live = {
        (source.source_file_id, source.size_bytes)
        for source in dataset.sources
        if source.system == "icd11-pl"
    }
    if not live:
        return None
    if dataset.icd11_maps is not None:
        live |= {
            (item.source_url.rsplit("/", 1)[1], item.size_bytes)
            for item in dataset.icd11_maps.files
        }
    pending = [
        entry.resource_version
        for entry in projection.entries
        if entry.hcd == "99ICD1"
        and entry.status == "current"
        and entry.file_name is not None
        and _ICD11_FILES.fullmatch(entry.file_name)
        and (entry.file_uuid, entry.size_bytes) not in live
    ]
    if not pending:
        return None
    if not _RESOURCE_VERSION.fullmatch(pending[0]):
        raise ProcessorError("projection")
    return pending[0]


def _drop_stale_acceptance(paths: ProcessorPaths, accepted: set[str | None]) -> None:
    """An accepted bundle lives only while a current verdict still accepts it."""
    if paths.accepted is None:
        return
    database = accepted_database(paths.accepted)
    if database is not None and database not in accepted:
        clear(paths.accepted)


def _judge(
    item: _Input,
    live: DatasetManifest,
    paths: ProcessorPaths,
    policy: RskIcd10Policy | CzsIcd9Policy,
    reader_factory: Callable[[], BlobReader],
) -> CandidateReport:
    clear(paths.work)

    def stage(name: str) -> AbstractContextManager[None]:
        return journaled_stage(item.system, name)

    try:
        archive = paths.work / "archive"
        with stage("fetch"):
            fetch_inputs(item.blobs, live, archive, reader_factory)
        work = paths.work / "build"
        work.mkdir(mode=0o700)
        try:
            with stage("propose"):
                candidate = _propose(item, live, archive, policy)
            report = evaluate_candidate(
                candidate,
                terminology=(
                    item.system,
                    "rsk" if item.system == "icd10-pl" else "czs",
                ),
                live_bundle=paths.live_bundle,
                archive_root=archive,
                work=work,
                policy=policy,
                stage=stage,
            )
            if report.decision == "would_activate":
                _accept(item.system, report, paths, work / "first", stage)
            return report
        except CandidateRejected as error:
            return rejected(error)
        except ReferenceError, ValidationError, OSError, AcceptanceUnavailable:
            raise ProcessorError("build") from None
    finally:
        clear(paths.work)


def _accept(
    system: str,
    report: CandidateReport,
    paths: ProcessorPaths,
    bundle: Path,
    stage: Callable[[str], AbstractContextManager[None]],
) -> None:
    """Run criterion 4, then hand the first build to the host runner."""
    if paths.acceptance_directory is None or paths.accepted is None:
        return
    built = ArtifactManifest.model_validate_json(
        read_bounded(bundle / ARTIFACT_MANIFEST_NAME, MAX_PUBLIC_JSON_BYTES)
    )
    [release] = [
        source
        for source in built.dataset.sources
        if source.release_id == report.release_id
    ]
    if release.valid_from is None or report.database_sha256 != built.database_sha256:
        raise CandidateRejected("build", "accepted_bundle_identity_differs")
    return_freed_memory()
    with stage("accept"):
        accept_candidate(
            paths.live_bundle,
            bundle,
            system=system,
            effective=polish_date(release.valid_from),
            cases=paths.acceptance_directory,
        )
    request: dict[str, object] = {
        "system": system,
        "release_id": report.release_id,
        "dataset_id": dataset_identity(built.dataset),
    }
    hand_over(paths.accepted, bundle, built.database_sha256, request)


def _propose(
    item: _Input,
    live: DatasetManifest,
    archive: Path,
    policy: RskIcd10Policy | CzsIcd9Policy,
) -> DatasetManifest:
    if isinstance(policy, RskIcd10Policy):
        (product, _), (basic_info, _) = item.blobs
        return propose_icd10_release(
            live,
            archive,
            product_sha256=product,
            basic_info_sha256=basic_info,
            fetched_at=item.fetched_at,
            policy=policy,
        )
    return propose_icd9_release(
        live,
        archive,
        czs_sha256=item.blobs[0][0],
        fetched_at=item.fetched_at,
        policy=policy,
        workbook=item.workbook,
    )


def _icd10_inputs(public: Path, live: DatasetManifest) -> tuple[_Input, ...]:
    projection = _read_projection(
        public, "api/v1/provenance/rsk.json", RskProvenanceProjection
    )
    if projection is None:
        return ()
    current = [
        entry
        for entry in projection.entries
        if entry.hcd == "00CD10"
        and entry.status == "current"
        and entry.product_sha256 is not None
    ]
    if len(current) > 1:
        raise ProcessorError("projection")
    if not current or _live_has(live, current[0].product_sha256):
        return ()
    entry = current[0]
    product = entry.product_sha256
    if product is None:
        raise ProcessorError("projection")
    return (
        _Input(
            system="icd10-pl",
            blobs=(
                (product, MAX_BLOB_BYTES),
                (entry.metadata_observation_sha256, MAX_BASIC_INFO_BYTES),
            ),
            fetched_at=datetime.fromisoformat(entry.first_observed_at),
        ),
    )


def _icd9_inputs(public: Path, live: DatasetManifest) -> tuple[_Input, ...]:
    projection = _read_projection(
        public / "nfz", "api/v1/provenance/nfz.json", NfzProjection
    )
    if projection is None:
        return ()
    czs = [
        entry
        for entry in projection.entries
        if isinstance(entry, Czs) and entry.code == "ICD9"
    ]
    if not czs or _live_has(live, czs[0].sha256):
        return ()
    companions = [entry for entry in projection.entries if isinstance(entry, Companion)]
    # The projection pairs a companion only with this CZS version; the live
    # workbook bytes need no new pin and are reused by the proposal.
    workbook = (
        NewWorkbook(companions[0].sha256, companions[0].source_url)
        if companions and not _live_has(live, companions[0].sha256)
        else None
    )
    blobs: tuple[tuple[str, int], ...] = ((czs[0].sha256, MAX_BLOB_BYTES),)
    if workbook is not None:
        blobs = (*blobs, (workbook.sha256, MAX_BLOB_BYTES))
    return (
        _Input(
            system="icd9-pl",
            blobs=blobs,
            fetched_at=datetime.fromisoformat(czs[0].observed_at),
            workbook=workbook,
        ),
    )


def _listed_reports(public: Path) -> tuple[Statistics, ...]:
    projection = _read_projection(
        public / "nfz", "api/v1/provenance/nfz.json", NfzProjection
    )
    entries = () if projection is None else projection.entries
    return tuple(entry for entry in entries if isinstance(entry, Statistics))


def _live_has(live: DatasetManifest, digest: str | None) -> bool:
    return any(source.sha256 == digest for source in live.sources)


def _read_projection[T: BaseModel](
    root: Path, relative: str, model: type[T]
) -> T | None:
    """Read the generation ``current`` names, verified against its digest.

    The watcher owns these files, so the publisher's owner checks do not apply
    here. Resolving ``current`` once keeps a concurrent switch from mixing two
    generations; superseded generations stay readable for a while.
    """
    try:
        target = os.readlink(root / "current")
    except FileNotFoundError:
        return None
    except OSError:
        raise ProcessorError("projection") from None
    match = _GENERATION.fullmatch(target)
    if match is None:
        raise ProcessorError("projection")
    try:
        content = read_bounded(root / target / relative, MAX_PUBLIC_JSON_BYTES)
        if hashlib.sha256(content).hexdigest() != match.group(1):
            raise ProcessorError("projection")
        return model.model_validate_json(content)
    except ValidationError, OSError:
        raise ProcessorError("projection") from None


def _read_live(bundle: Path) -> ArtifactManifest:
    try:
        live = ArtifactManifest.model_validate_json(
            read_bounded(bundle / ARTIFACT_MANIFEST_NAME, MAX_PUBLIC_JSON_BYTES)
        )
    except ValidationError, OSError:
        raise ProcessorError("live_bundle") from None
    try:
        require_schema(live.schema_version)
    except UnsupportedSchemaError:
        raise ProcessorError("live_schema") from None
    return live


def _policy(
    directory: Path, system: Literal["icd10-pl", "icd9-pl"]
) -> tuple[Path, RskIcd10Policy | CzsIcd9Policy]:
    try:
        if system == "icd10-pl":
            path = directory / ICD10_POLICY
            return path, RskIcd10Policy.load(path)
        path = directory / ICD9_POLICY
        return path, CzsIcd9Policy.load(path)
    except ValueError, OSError:
        raise ProcessorError("policy") from None


def _read_state(path: Path) -> _State:
    try:
        return _State.model_validate_json(read_bounded(path, MAX_STATE_BYTES))
    except FileNotFoundError:
        return _State()
    except ValidationError, OSError:
        raise ProcessorError("state") from None


def _write_state(path: Path, state: _State) -> None:
    try:
        write_private(path, state.model_dump_json(exclude_none=True).encode())
    except OSError:
        raise ProcessorError("state") from None


def _sha256_file(path: Path) -> str:
    try:
        content = read_bounded(path, MAX_POLICY_BYTES)
    except OSError:
        raise ProcessorError("policy") from None
    return hashlib.sha256(content).hexdigest()
