# pyright: reportMissingTypeStubs=false
import base64
import ctypes
import hashlib
import io
import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from itertools import cycle, islice
from pathlib import Path
from typing import Literal, cast, final

import httpx
import pytest
from botocore.exceptions import ClientError  # type: ignore[import-untyped]

from minos.cli.processor import execute_processor
from minos.domain.jgp_ruleset import TimeZoneUnavailable
from minos.ingest import candidate_evaluation, heap, processor
from minos.ingest.archive_build import ArchiveObject, R2BlobReader, source_files
from minos.ingest.jgp_statistics_manifest import JgpStatistics
from minos.ingest.processor_files import BlobReader
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import MAX_ICD11_SOURCE_BYTES, DatasetManifest
from minos.ingest.watchers.nfz.public_models import (
    Czs,
    Eli,
    Evidence,
    NfzProjection,
    Statistics,
)
from minos.ingest.watchers.publication.filesystem import ImmutableGenerationPublisher
from minos.ingest.watchers.rsk.public_models import (
    RedistributionManifest,
    RskProvenanceEntry,
    RskProvenanceProjection,
    public_entry_sort_key,
)
from minos.ingest.watchers.uptime_kuma import UptimeKumaClient, UptimeKumaTargets
from minos.store.artifact import ARTIFACT_MANIFEST_NAME, ArtifactManifest
from minos.store.reference import read_artifact_manifest
from tests.integration import test_candidate_history as history
from tests.integration import test_icd9_candidate as icd9
from tests.integration import test_icd10_candidate as icd10
from tests.integration.test_conditions_receipt import WRONG_CONDITIONS, reseal
from tests.integration.test_icd11_reference import icd11_bundle
from tests.integration.test_jgp_api import lineage_bundle
from tests.integration.test_jgp_conditions_reference import conditions_manifest
from tests.integration.test_komunikat_reference import later_release_manifest
from tests.unit.test_sources_page import (
    _baw_projection,  # pyright: ignore[reportPrivateUsage]
)

_POLICIES = Path(__file__).parents[2] / "manifests/policy"
_BUCKET = "minos-archive-synthetic"
_TOKEN = "AbCdEfGhIjKlMnOpQrStUvWxYz012345"
ROOT = Path(__file__).parents[2]
_OBSERVED = "2026-10-15T12:00:00.000Z"


@final
class _R2:
    """Serves the test archive as R2 answers HEAD and checksum-mode GET."""

    def __init__(self, root: Path) -> None:
        self.blobs = {
            path.name: path.read_bytes() for path in (root / "blobs/sha256").iterdir()
        }
        self.reads: list[str] = []
        self.stored: list[str] = []
        self.refuses_writes = False

    def _found(self, parameters: Mapping[str, object]) -> tuple[str, bytes]:
        assert parameters["Bucket"] == _BUCKET
        assert parameters["ChecksumMode"] == "ENABLED"
        digest = cast(str, parameters["Key"]).removeprefix("blobs/sha256/")
        if digest not in self.blobs:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")
        return digest, self.blobs[digest]

    def head_object(self, **parameters: object) -> Mapping[str, object]:
        digest, content = self._found(parameters)
        return {
            "ContentLength": len(content),
            "ChecksumSHA256": base64.b64encode(bytes.fromhex(digest)).decode(),
        }

    def get_object(self, **parameters: object) -> Mapping[str, object]:
        digest, content = self._found(parameters)
        self.reads.append(digest)
        return {
            "Body": io.BytesIO(content),
            "ContentLength": len(content),
            "ChecksumSHA256": base64.b64encode(bytes.fromhex(digest)).decode(),
        }

    def put_object(self, **parameters: object) -> Mapping[str, object]:
        assert parameters["Bucket"] == _BUCKET
        assert parameters["IfNoneMatch"] == "*"
        if self.refuses_writes:
            raise ClientError({"Error": {"Code": "AccessDenied"}}, "PutObject")
        content = cast(bytes, parameters["Body"])
        digest = hashlib.sha256(content).hexdigest()
        assert parameters["Key"] == f"blobs/sha256/{digest}"
        self.blobs[digest] = content
        self.stored.append(digest)
        return {}

    def close(self) -> None:
        pass


def _publish(root: Path, source: str, content: bytes, revision: int = 7) -> None:
    """Publish through the watcher's own publisher, so the layout is real."""
    root.mkdir(exist_ok=True)
    digest = hashlib.sha256(content).hexdigest()
    path = f"api/v1/provenance/{source.lower()}.json"
    manifest: dict[str, object] = {
        "projection_path": path,
        "projection_sha256": digest,
        "projection_size_bytes": len(content),
        "redistribution": {"artifacts": [], "schema_version": 1},
        "schema_version": 1,
        "source": source,
        "state_revision": revision,
    }
    encoded = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    _ = ImmutableGenerationPublisher(root, source=source).publish(
        revision, digest, {"manifest.json": encoded, path: content}
    )


def _nfz(public: Path, czs: bytes, *extra: Eli | Statistics, revision: int = 7) -> None:
    entry = Czs(
        source_url="https://slowniki.nfz.gov.pl/WersjeSlownikow/PobierzXml?kodSlownika=ICD9&nrGen=94",
        sha256=hashlib.sha256(czs).hexdigest(),
        observed_at=_OBSERVED,
        title="ICD-9 PL",
        channel="czs",
        code="ICD9",
        generation=94,
        generated_at="2026-10-15T08:00:00",
        year=None,
        grouper_type=None,
        version="5.90",
        published_date=None,
        publisher_valid_from=None,
        display_evidence=None,
    )
    projection = NfzProjection(
        through_state_revision=revision, observed_at=_OBSERVED, entries=(entry, *extra)
    )
    _publish(public / "nfz", "NFZ", projection.model_dump_json().encode(), revision)


@final
class _Run:
    def __init__(
        self,
        root: Path,
        bundle: Path,
        policies: Path = _POLICIES,
        acceptance: Path | None = None,
    ) -> None:
        self.acceptance = acceptance
        self.accepted = root / "accepted"
        self.accepted.mkdir()
        self.root = root
        self.bundle = bundle
        self.policies = policies
        self.public = root / "public"
        self.work = root / "work"
        self.state = root / "state.json"
        self.public.mkdir()
        self.work.mkdir()
        targets = root / "targets.json"
        _ = targets.write_text(
            json.dumps({"version": 1, "sources": {"data-update": _TOKEN}})
        )
        self.targets = targets
        self.r2 = _R2(root)
        self.pushes: list[tuple[str, str]] = []
        self.push_fails = False
        # (system, stage) per finished judgment stage, from the last run.
        self.stages: list[tuple[str, str]] = []

    def __call__(self, capsys: pytest.CaptureFixture[str]) -> tuple[int, object]:
        def kuma(targets: UptimeKumaTargets) -> UptimeKumaClient:
            def handle(request: httpx.Request) -> httpx.Response:
                params = request.url.params
                self.pushes.append((params["status"], params["msg"]))
                if self.push_fails:
                    return httpx.Response(500)
                return httpx.Response(200, json={"ok": True})

            return UptimeKumaClient(targets, transport=httpx.MockTransport(handle))

        def reader(bucket: str, _endpoint: str) -> BlobReader:
            return R2BlobReader(self.r2, bucket)

        code = execute_processor(
            {
                "public_directory": self.public,
                "live_bundle": self.bundle,
                "policy_directory": self.policies,
                "work": self.work,
                "state": self.state,
                "uptime_kuma_targets": self.targets,
                "archive_bucket": _BUCKET,
                "archive_endpoint": "https://synthetic.invalid",
                "acceptance_directory": self.acceptance,
                "accepted": self.accepted if self.acceptance else None,
            },
            reader_factory=reader,
            kuma_factory=kuma,
        )
        output = capsys.readouterr().out
        assert str(self.root) not in output
        assert list(self.work.iterdir()) == []
        *stages, summary = output.splitlines()
        self.stages = []
        for line in stages:
            stage = cast(dict[str, object], json.loads(line))
            assert sorted(stage) == ["seconds", "stage", "system", "version"]
            assert isinstance(stage["seconds"], float) and stage["seconds"] >= 0
            self.stages.append((str(stage["system"]), str(stage["stage"])))
        return code, cast(object, json.loads(summary))


@dataclass
class _Held:
    size_bytes: int = 1
    sources: int = 3
    catalogs: int = 0


def _icd9_run(root: Path, czs: bytes, acceptance: Path | None = None) -> _Run:
    _, bundle = icd9._live(root)  # pyright: ignore[reportPrivateUsage]
    _ = icd9._archive(root, czs)  # pyright: ignore[reportPrivateUsage]
    run = _Run(root, bundle, acceptance=acceptance)
    _nfz(run.public, czs)
    return run


def test_new_generation_is_judged_once_and_reported_every_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    czs = icd9._generation()  # pyright: ignore[reportPrivateUsage]
    run = _icd9_run(tmp_path, czs)
    release_id = f"icd9-czs-5-90-gen-94-{hashlib.sha256(czs).hexdigest()[:12]}"

    first = run(capsys)
    reads = len(run.r2.reads)
    stages = run.stages
    second = run(capsys)

    summary = {
        "version": 1,
        "verdicts": [
            {
                "system": "icd9-pl",
                "decision": "would_activate",
                "release_id": release_id,
                "added_codes": 0,
                "removed_codes": 0,
                "changed_preferred_descriptions": 0,
            }
        ],
    }
    assert first == second == (0, summary)
    assert run.pushes == [("up", f"would_activate {release_id} +0 -0 ~0")] * 2
    names = ["fetch", "propose", "first_build", "second_build", "full_check", "compare"]
    assert stages == [("icd9-pl", name) for name in names]
    assert run.stages == []
    assert reads == len(set(run.r2.reads)) > 1
    assert len(run.r2.reads) == reads


def test_a_generation_that_retitles_every_code_holds_the_monitor_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    czs = re.sub(
        rb'nazwa="([^"]+)"',
        rb'nazwa="\1 przepisana"',
        icd9._generation(),  # pyright: ignore[reportPrivateUsage]
    )
    run = _icd9_run(tmp_path, czs)

    code, summary = run(capsys)

    verdict = {
        "system": "icd9-pl",
        "decision": "rejected",
        "criterion": "regression",
        "code": "changed_preferred_descriptions_exceed_bound",
    }
    assert (code, summary) == (0, {"version": 1, "verdicts": [verdict]})
    message = "rejected icd9-pl regression/changed_preferred_descriptions_exceed_bound"
    assert run.pushes == [("down", message)]


@pytest.mark.parametrize(
    ("target", "name", "value"),
    [
        (processor, "RULES_VERSION", processor.RULES_VERSION + 1),
        (sqlite3, "sqlite_version", "3.99.0"),
    ],
    ids=["rules", "sqlite"],
)
def test_a_new_judge_rejudges_stored_inputs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    target: object,
    name: str,
    value: object,
) -> None:
    run = _icd9_run(
        tmp_path,
        icd9._generation(start=icd9.BEYOND_BOUND),  # pyright: ignore[reportPrivateUsage]
    )
    _ = run(capsys)
    run.r2.reads.clear()

    monkeypatch.setattr(target, name, value)
    _ = run(capsys)

    assert run.r2.reads != []


def test_refused_generation_stays_down_without_a_rebuild(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _icd9_run(
        tmp_path,
        icd9._generation(start=icd9.BEYOND_BOUND),  # pyright: ignore[reportPrivateUsage]
    )

    first = run(capsys)
    run.r2.reads.clear()
    second = run(capsys)

    verdict = {
        "system": "icd9-pl",
        "decision": "rejected",
        "criterion": "history",
        "code": "retroactive_amendment_exceeds_bound",
    }
    assert first == second == (0, {"version": 1, "verdicts": [verdict]})
    message = "rejected icd9-pl history/retroactive_amendment_exceeds_bound"
    assert run.pushes == [("down", message)] * 2
    assert run.r2.reads == []


def test_unchanged_republication_reports_idle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _icd9_run(
        tmp_path,
        icd9._generation(closes=None),  # pyright: ignore[reportPrivateUsage]
    )

    result = run(capsys)

    verdict = {
        "system": "icd9-pl",
        "decision": "rejected",
        "criterion": "history",
        "code": "release_content_unchanged",
    }
    assert result == (0, {"version": 1, "verdicts": [verdict]})
    # A down push would hold the monitor red and hide the next real alert.
    assert run.pushes == [("up", "idle")]


@pytest.mark.parametrize("fault", ["missing_blob", "altered_projection"])
def test_fault_is_reported_and_retried_without_a_stored_verdict(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], fault: str
) -> None:
    czs = icd9._generation()  # pyright: ignore[reportPrivateUsage]
    run = _icd9_run(tmp_path, czs)
    if fault == "missing_blob":
        del run.r2.blobs[hashlib.sha256(czs).hexdigest()]
    else:
        projection = next((run.public / "nfz/generations").iterdir())
        path = projection / "api/v1/provenance/nfz.json"
        path.chmod(0o644)
        _ = path.write_bytes(path.read_bytes().replace(b"ICD-9 PL", b"ICD-9 XX"))

    code, summary = run(capsys)

    failure = "fetch" if fault == "missing_blob" else "projection"
    assert (code, summary) == (1, {"version": 1, "failed": failure})
    # Only finished stages are journaled; the failed fetch is the next one.
    assert run.stages == []
    assert run.pushes == [("down", f"failed: {failure}")]
    assert not run.state.exists()


def test_inputs_already_live_report_idle_without_any_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, bundle = icd9._live(tmp_path)  # pyright: ignore[reportPrivateUsage]
    run = _Run(tmp_path, bundle)
    live_czs = (tmp_path / "blobs/sha256" / base.sources[1].sha256).read_bytes()
    _nfz(run.public, live_czs)

    result = run(capsys)

    assert result == (0, {"version": 1, "verdicts": []})
    assert run.pushes == [("up", "idle")]
    assert run.r2.reads == []


@pytest.mark.parametrize(
    "findings", [(), ("amendment:DU/2026/1500",)], ids=["reviewed", "amended"]
)
def test_an_amended_legal_dictionary_holds_the_monitor_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], findings: tuple[str, ...]
) -> None:
    base, bundle = icd9._live(tmp_path)  # pyright: ignore[reportPrivateUsage]
    run = _Run(tmp_path, bundle)
    live_czs = (tmp_path / "blobs/sha256" / base.sources[1].sha256).read_bytes()
    acts = "https://api.sejm.gov.pl/eli/acts/"
    eli = Eli(
        channel="eli",
        title="Kody trybu wypisu ze szpitala",
        source_url=acts + "DU/2025/1588",
        sha256="e" * 64,
        observed_at=_OBSERVED,
        dictionary="discharge_modes",
        eli="DU/2025/1588",
        base_eli="DU/2019/1207",
        in_force="IN_FORCE",
        findings=findings,
        base_evidence=Evidence(
            source_url=acts + "DU/2019/1207", sha256="f" * 64, observed_at=_OBSERVED
        ),
    )
    _nfz(run.public, live_czs, eli)

    code, summary = run(capsys)

    expected: dict[str, object] = {"version": 1, "verdicts": []}
    if findings:
        expected["manual_eli"] = ["discharge_modes"]
    assert (code, summary) == (0, expected)
    assert run.pushes == [
        ("down", "manual eli discharge_modes") if findings else ("up", "idle")
    ]


def _report(month: str, day: str, resource: int, size: int) -> Statistics:
    return Statistics(
        channel="statistics",
        title="Raport dot. hospitalizacji JGP",
        source_url="https://api.dane.gov.pl/media/resources/"
        + f"{day}/raport_SZP_i_kardiologia_{month[:4]}_{int(month[5:])}.xml",
        sha256="e" * 64,
        observed_at=_OBSERVED,
        month=month,
        resource_id=resource,
        published_date=f"{day[:4]}-{day[4:6]}-{day[6:]}",
        size_bytes=size,
    )


def _pinned_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[_Run, bytes]:
    """A live bundle pinning the real reports up to August 2026.

    Cut at August so a newly pinned month does not turn September into a pin.
    """
    base, bundle = icd9._live(tmp_path)  # pyright: ignore[reportPrivateUsage]
    pinned_reports = JgpStatistics.model_validate_json(
        (ROOT / "manifests/sources/jgp-statistics.json").read_bytes()
    )
    pins = pinned_reports.model_copy(
        update={
            "reports": tuple(r for r in pinned_reports.reports if r.month <= "2026-08")
        }
    )
    live = processor._read_live  # pyright: ignore[reportPrivateUsage]

    def pinned(path: Path) -> ArtifactManifest:
        manifest = live(path)
        dataset = manifest.dataset.model_copy(update={"jgp_statistics": pins})
        return manifest.model_copy(update={"dataset": dataset})

    monkeypatch.setattr(processor, "_read_live", pinned)
    czs = (tmp_path / "blobs/sha256" / base.sources[1].sha256).read_bytes()
    return _Run(tmp_path, bundle), czs


def _line(month: str, state: str) -> dict[str, str]:
    status = f"{state} statistics {month}"
    return {"system": "jgp-statistics", "month": month, "status": status}


AUGUST = ("2026-08", "20261020", 2834329, 57567445)
SEPTEMBER = ("2026-09", "20261120", 2900000, 57567445)


@pytest.mark.parametrize(
    ("report", "pending"),
    [
        (AUGUST, False),
        (SEPTEMBER, True),
        (("2026-08", "20261120", 2900000, 57567445), True),
        (("2026-08", "20261020", 2834329, 57000000), True),
        (("2026-07", "20261120", 2900000, 57567445), False),
    ],
    ids=["pinned", "new", "new resource", "new size", "older"],
)
def test_a_report_past_the_pins_alerts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    report: tuple[str, str, int, int],
    *,
    pending: bool,
) -> None:
    run, czs = _pinned_run(tmp_path, monkeypatch)
    _nfz(run.public, czs, _report(*report))

    code, summary = run(capsys)

    expected: dict[str, object] = {"version": 1, "verdicts": []}
    if pending:
        expected["statistics"] = [_line(report[0], "manual")]
    assert (code, summary) == (0, expected)
    assert run.pushes == [
        ("down", f"manual statistics {report[0]}") if pending else ("up", "idle")
    ]


@pytest.mark.parametrize(
    ("replaced", "newest"),
    [
        (("2026-08", "20261019", 2900001, 57567445), SEPTEMBER),
        (("2026-08", "20261130", 2900001, 57567445), SEPTEMBER),
    ],
    ids=["replaced first", "newest first"],
)
def test_each_of_two_uncovered_reports_is_named_oldest_first(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    replaced: tuple[str, str, int, int],
    newest: tuple[str, str, int, int],
) -> None:
    run, czs = _pinned_run(tmp_path, monkeypatch)
    listed = sorted(
        (_report(*replaced), _report(*newest)), key=lambda entry: entry.source_url
    )
    _nfz(run.public, czs, *listed)

    _ = run(capsys)

    message = "manual statistics 2026-08; manual statistics 2026-09"
    assert run.pushes == [("down", message)]


def test_a_report_alerts_once_then_stays_listed_without_holding_the_monitor(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run, czs = _pinned_run(tmp_path, monkeypatch)
    _nfz(run.public, czs, _report(*SEPTEMBER))

    _ = run(capsys)
    code, summary = run(capsys)

    assert (code, summary) == (
        0,
        {
            "version": 1,
            "verdicts": [],
            "statistics": [_line("2026-09", "pending")],
        },
    )
    assert run.pushes == [
        ("down", "manual statistics 2026-09"),
        ("up", "pending statistics 2026-09"),
    ]

    run.pushes.clear()
    _nfz(run.public, czs, _report("2026-09", "20261120", 2900001, 57567445), revision=8)
    _ = run(capsys)
    _nfz(run.public, czs, _report(*AUGUST), revision=9)
    _ = run(capsys)
    assert run.pushes == [("down", "manual statistics 2026-09"), ("up", "idle")]


def test_a_real_failure_after_the_alert_is_not_hidden(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run, czs = _pinned_run(tmp_path, monkeypatch)
    _nfz(run.public, czs, _report(*SEPTEMBER))
    _ = run(capsys)
    _ = run(capsys)

    run.pushes.clear()
    _ = run.state.write_text("not json")
    code, _summary = run(capsys)

    assert code == 1
    assert run.pushes == [("down", "failed: state")]


def test_an_alert_that_never_left_is_sent_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run, czs = _pinned_run(tmp_path, monkeypatch)
    _nfz(run.public, czs, _report(*SEPTEMBER))

    run.push_fails = True
    code, _summary = run(capsys)
    assert code == 1

    run.push_fails = False
    run.pushes.clear()
    _ = run(capsys)
    assert run.pushes == [("down", "manual statistics 2026-09")]


def test_new_rsk_product_is_judged_from_its_projection_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, bundle = icd10._live(tmp_path)  # pyright: ignore[reportPrivateUsage]
    product = icd10._CHANGED  # pyright: ignore[reportPrivateUsage]
    info = json.dumps(icd10._basic_info(product)).encode()  # pyright: ignore[reportPrivateUsage]
    product_sha256 = icd10._archive(tmp_path, product)  # pyright: ignore[reportPrivateUsage]
    policies = tmp_path / "policies"
    policies.mkdir()
    synthetic = icd10._policy()  # pyright: ignore[reportPrivateUsage]
    _ = (policies / "rsk-icd10-automatic.json").write_text(synthetic.model_dump_json())
    run = _Run(tmp_path, bundle, policies)
    entry = RskProvenanceEntry(
        hcd="00CD10",
        resource_name="ICD-10",
        resource_short_name="ICD-10",
        publisher_name=None,
        publisher_short_name=None,
        resource_type=None,
        resource_version="002",
        origin_url="https://rsk3.ezdrowie.gov.pl/api/rsk/file/get/00000000-0000-4000-8000-000000000002",
        valid_from="2026-01-01T00:00:00Z",
        valid_to=None,
        file_uuid="00000000-0000-4000-8000-000000000002",
        file_name=None,
        extension="xml",
        type_label=None,
        size_bytes=len(product),
        file_created_at=None,
        source_archived_at=None,
        metadata_observation_sha256=icd10._archive(tmp_path, info),  # pyright: ignore[reportPrivateUsage]
        product_sha256=product_sha256,
        status="current",
        first_observed_at="2025-12-02T08:00:00Z",
        last_observed_at="2026-10-15T12:00:00Z",
        archive_status="privately_archived_verified",
        downloadable=False,
        download_url=None,
        notices=[],
    )
    projection = RskProvenanceProjection(
        schema_version=1,
        source="RSK",
        through_state_revision=7,
        projected_at="2026-10-15T12:00:00Z",
        included_revisions=[7],
        history_truncated=False,
        entries=[entry],
        redistribution=RedistributionManifest(schema_version=1, artifacts=[]),
        notices=[],
    )
    _publish(run.public, "RSK", projection.model_dump_json().encode())
    run.r2 = _R2(tmp_path)

    code, summary = run(capsys)

    release_id = f"icd10-rsk-002-{product_sha256[:12]}"
    verdict = {
        "system": "icd10-pl",
        "decision": "would_activate",
        "release_id": release_id,
        "added_codes": 0,
        "removed_codes": 0,
        "changed_preferred_descriptions": 1,
    }
    assert (code, summary) == (0, {"version": 1, "verdicts": [verdict]})
    assert run.pushes == [("up", f"would_activate {release_id} +0 -0 ~1")]


def _acceptance(root: Path) -> Path:
    """One search gold case and one real grouping case, as shipped in the image."""
    directory = root / "acceptance"
    directory.mkdir()
    gold = {
        "cases": [
            {
                "id": "moczu",
                "system": "icd9-pl",
                "query": "badanie moczu",
                "codes": ["A01"],
            }
        ]
    }
    _ = (directory / "search-gold-v1.json").write_text(json.dumps(gold))
    shipped = cast(
        dict[str, list[dict[str, object]]],
        json.loads(
            (Path(__file__).parents[1] / "golden/grouping-cases.json").read_text()
        ),
    )
    real = [case for case in shipped["cases"] if case["bundle"] == "real"][:1]
    _ = (directory / "grouping-cases.json").write_text(json.dumps({"cases": real}))
    return directory


def test_accepted_bundle_is_handed_over_with_its_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _icd9_run(
        tmp_path,
        icd9._generation(),  # pyright: ignore[reportPrivateUsage]
        _acceptance(tmp_path),
    )

    code, summary = run(capsys)

    assert code == 0
    [verdict] = cast(
        list[dict[str, object]], cast(dict[str, object], summary)["verdicts"]
    )
    assert verdict["decision"] == "would_activate"
    assert run.stages[-1] == ("icd9-pl", "accept")
    request = cast(
        dict[str, str], json.loads((run.accepted / "request.json").read_text())
    )
    bundle = run.accepted / request["database_sha256"]
    assert (request["system"], request["release_id"]) == (
        "icd9-pl",
        verdict["release_id"],
    )
    assert sorted(path.name for path in bundle.iterdir()) == [
        "manifest.json",
        "minos.db",
        "review.txt",
    ]
    assert (
        hashlib.sha256((bundle / "minos.db").read_bytes()).hexdigest()
        == (request["database_sha256"])
    )


def test_an_update_of_a_bundle_with_every_source_is_accepted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle = history._live(tmp_path)  # pyright: ignore[reportPrivateUsage]
    czs = icd9._generation()  # pyright: ignore[reportPrivateUsage]
    _ = icd9._archive(tmp_path, czs)  # pyright: ignore[reportPrivateUsage]
    run = _Run(tmp_path, bundle, acceptance=_acceptance(tmp_path))
    _nfz(run.public, czs)

    code, _ = run(capsys)

    [accepted] = [path for path in run.accepted.iterdir() if path.is_dir()]
    built, live = map(read_artifact_manifest, (accepted, bundle))
    assert code == 0
    assert built.schema_version == live.schema_version
    assert built.database_sha256 != live.database_sha256


def test_freed_build_memory_is_returned_before_acceptance_starts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    czs = icd9._generation()  # pyright: ignore[reportPrivateUsage]
    run = _icd9_run(tmp_path, czs, _acceptance(tmp_path))
    steps: list[str] = []

    def trim() -> None:
        steps.append("trim")

    def accept(*_paths: object, **_options: object) -> None:
        steps.append("accept")

    monkeypatch.setattr(processor, "return_freed_memory", trim)
    monkeypatch.setattr(processor, "accept_candidate", accept)

    code, _ = run(capsys)

    assert (code, steps) == (0, ["trim", "accept"])


def test_freed_memory_is_returned_by_trimming_this_processs_heap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pads: list[int] = []

    @final
    class CLibrary:
        def malloc_trim(self, pad: int) -> None:
            pads.append(pad)

    libraries: dict[str | None, CLibrary] = {None: CLibrary()}
    monkeypatch.setattr(ctypes, "CDLL", libraries.__getitem__)

    heap.return_freed_memory()

    assert pads == [0]


def _library_without_malloc_trim(_name: str | None) -> object:
    return object()


def _unloadable_library(_name: str | None) -> object:
    raise OSError


@pytest.mark.parametrize("load", [_library_without_malloc_trim, _unloadable_library])
def test_a_c_library_without_heap_trimming_is_skipped(
    monkeypatch: pytest.MonkeyPatch, load: Callable[[str | None], object]
) -> None:
    monkeypatch.setattr(ctypes, "CDLL", load)

    heap.return_freed_memory()


def test_wrong_conditions_behind_a_valid_receipt_reject_the_candidate_once(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = tmp_path / "live"
    _ = build_reference_artifact(conditions_manifest(tmp_path), tmp_path, bundle)
    czs = icd9._generation()  # pyright: ignore[reportPrivateUsage]
    _ = icd9._archive(tmp_path, czs)  # pyright: ignore[reportPrivateUsage]
    run = _Run(tmp_path, bundle, acceptance=_acceptance(tmp_path))
    _nfz(run.public, czs)

    def build(
        manifest: DatasetManifest, archive_root: Path, output: Path
    ) -> ArtifactManifest:
        _ = build_reference_artifact(manifest, archive_root, output)
        reseal(output, WRONG_CONDITIONS)
        return read_artifact_manifest(output)

    monkeypatch.setattr(candidate_evaluation, "build_reference_artifact", build)
    first = run(capsys)
    run.r2.reads.clear()
    second = run(capsys)

    verdict = {
        "system": "icd9-pl",
        "decision": "rejected",
        "criterion": "build",
        "code": "candidate_check_failed",
    }
    assert first == second == (0, {"version": 1, "verdicts": [verdict]})
    message = "rejected icd9-pl build/candidate_check_failed"
    assert run.pushes == [("down", message)] * 2
    assert run.r2.reads == []
    assert list(run.accepted.iterdir()) == []


@pytest.mark.parametrize(
    ("statement", "code"),
    [
        (WRONG_CONDITIONS, "non_terminology_rows_changed"),
        (
            """UPDATE search_lemma_record SET lemma='zmieniony' WHERE (word_id, lemma) =
            (SELECT word_id, lemma FROM search_lemma_record LIMIT 1)""",
            "live_release_rows_changed",
        ),
    ],
    ids=["conditions", "search"],
)
def test_a_changed_row_of_a_live_release_stops_the_update(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], statement: str, code: str
) -> None:
    bundle = tmp_path / "live"
    before = build_reference_artifact(conditions_manifest(tmp_path), tmp_path, bundle)
    reseal(bundle, statement)
    assert read_artifact_manifest(bundle).row_counts == before.row_counts
    czs = icd9._generation()  # pyright: ignore[reportPrivateUsage]
    _ = icd9._archive(tmp_path, czs)  # pyright: ignore[reportPrivateUsage]
    run = _Run(tmp_path, bundle)
    _nfz(run.public, czs)

    status, summary = run(capsys)

    verdict = {
        "system": "icd9-pl",
        "decision": "rejected",
        "criterion": "history",
        "code": code,
    }
    assert (status, summary) == (0, {"version": 1, "verdicts": [verdict]})
    assert run.pushes == [("down", f"rejected icd9-pl history/{code}")]


def _capacity_run(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[_Run, _Held]:
    """A run without news, over a live manifest that holds what the test says."""
    base, bundle = icd9._live(root)  # pyright: ignore[reportPrivateUsage]
    run, held = _Run(root, bundle), _Held()
    _nfz(run.public, (root / "blobs/sha256" / base.sources[1].sha256).read_bytes())
    live = processor._read_live  # pyright: ignore[reportPrivateUsage]

    def filled(path: Path) -> ArtifactManifest:
        manifest = live(path)
        sources = manifest.dataset.sources
        dataset = manifest.dataset.model_copy(
            update={
                "sources": tuple(islice(cycle(sources), held.sources)),
                "catalogs": (None,) * held.catalogs,
            }
        )
        return manifest.model_copy(
            update={"dataset": dataset, "database_size_bytes": held.size_bytes}
        )

    monkeypatch.setattr(processor, "_read_live", filled)
    return run, held


@pytest.mark.parametrize(
    ("resource", "below", "near", "text"),
    [
        ("size_bytes", 751_619_276, 751_619_277, "size 717 of 1024 MiB"),
        ("sources", 14, 15, "sources 15 of 16"),
        ("catalogs", 7, 8, "catalogs 8 of 8"),
    ],
    ids=["70% of the size", "one ICD-9 update", "one JGP act"],
)
def test_a_limit_near_the_live_bundle_alerts_once_then_stays_visible(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    resource: str,
    below: int,
    near: int,
    text: str,
) -> None:
    run, held = _capacity_run(tmp_path, monkeypatch)
    summaries: list[object] = []
    for value in (below, near, near, below, near):
        setattr(held, resource, value)
        code, summary = run(capsys)
        assert code == 0
        summaries.append(summary)

    told, listed = ("down", f"manual {text}"), ("up", f"pending {text}")
    assert run.pushes == [("up", "idle"), told, listed, ("up", "idle"), told]
    base: dict[str, object] = {"version": 1, "verdicts": []}
    assert summaries[1:3] == [
        {**base, "manual_capacity": [text]},
        {**base, "pending_capacity": [text]},
    ]


def test_a_second_limit_alerts_beside_the_one_already_told(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run, held = _capacity_run(tmp_path, monkeypatch)
    held.size_bytes = 900 * 1024 * 1024
    _ = run(capsys)
    held.sources = 16
    _ = run(capsys)
    held.size_bytes += 1
    _ = run(capsys)

    assert run.pushes == [
        ("down", "manual size 900 of 1024 MiB"),
        ("down", "manual sources 16 of 16; pending size 900 of 1024 MiB"),
        ("up", "pending size 901 of 1024 MiB; pending sources 16 of 16"),
    ]


def test_a_limit_alert_that_never_left_is_sent_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    run, held = _capacity_run(tmp_path, monkeypatch)
    held.catalogs, run.push_fails = 8, True
    code, _summary = run(capsys)
    assert code == 1
    run.push_fails = False
    _ = run(capsys)

    assert run.pushes == [("down", "manual catalogs 8 of 8")] * 2


def test_a_lost_search_gold_case_refuses_the_candidate(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    renamed = icd9._generation(closes=None).replace(  # pyright: ignore[reportPrivateUsage]
        b'nazwa="  Badanie moczu  "', b'nazwa="Synthetic renamed"'
    )
    # Why: a retitled code of four is over any valid ceiling; this tests gold.
    load = processor._policy  # pyright: ignore[reportPrivateUsage]

    def lenient(
        directory: Path, system: Literal["icd10-pl", "icd9-pl"]
    ) -> tuple[Path, object]:
        path, policy = load(directory, system)
        update = {"max_changed_preferred_description_ratio": 1.0}
        return path, policy.model_copy(update=update)

    monkeypatch.setattr(processor, "_policy", lenient)
    run = _icd9_run(tmp_path, renamed, _acceptance(tmp_path))

    code, summary = run(capsys)

    assert code == 0
    assert cast(dict[str, object], summary)["verdicts"] == [
        {
            "system": "icd9-pl",
            "decision": "rejected",
            "criterion": "regression",
            "code": "search_gold_case_lost",
        }
    ]
    assert list(run.accepted.iterdir()) == []


def test_an_accepted_bundle_without_an_accepting_verdict_is_dropped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _icd9_run(
        tmp_path,
        icd9._generation(start=icd9.BEYOND_BOUND),  # pyright: ignore[reportPrivateUsage]
        _acceptance(tmp_path),
    )
    stale = run.accepted / ("c" * 64)
    stale.mkdir()
    request = {"version": 1, "database_sha256": "c" * 64}
    _ = (run.accepted / "request.json").write_text(json.dumps(request))

    code, _ = run(capsys)

    assert code == 0
    assert list(run.accepted.iterdir()) == []


def _jgp_run(
    root: Path, workbooks: dict[int, str], *, repealed: int | None = None
) -> _Run:
    """The 46/2026 lineage on BAW beside a live bundle with two of its catalogs.

    Every document gets its act ZIPX and a 1a workbook; ``workbooks`` names a
    digest per document, and the token ``live:<n>`` the nth live catalog's.
    """
    bundle = lineage_bundle(root)
    manifest = ArtifactManifest.model_validate_json(
        (bundle / ARTIFACT_MANIFEST_NAME).read_bytes()
    )
    live = [item.workbook.sha256 for item in manifest.dataset.catalogs]
    run = _Run(root, bundle)
    projection = _baw_projection()
    for document in cast(list[dict[str, object]], projection["documents"]):
        identity = cast(int, document["document_id"])
        digest = workbooks.get(identity, "e" * 64)
        if digest.startswith("live:"):
            digest = live[int(digest.removeprefix("live:"))]
        document["files"] = [
            {"file_id": identity * 10, "name": "Akt_prawny.zipx",
             "size_bytes": 1, "sha256": "c" * 64},
            {"file_id": identity * 10 + 1, "name": "Załącznik 1a.xlsx",
             "size_bytes": 1, "sha256": digest},
        ]  # fmt: skip
        if identity == repealed:
            document["legal_status"] = "Uchylony"
    _publish(run.public / "baw", "BAW", json.dumps(projection).encode())
    return run


# Types 4, 5 and 6 (43944, 43945, 44041, 44043, 44044) carry workbooks the
# live bundle lacks in every case; only an original act or a consolidated
# text in force names a catalog.
_SERVED = {43868: "live:0", 43943: "live:1"}


@pytest.mark.parametrize(
    "workbooks,repealed,manual",
    [
        ({**_SERVED, 44042: "d" * 64}, None, [44042]),
        ({**_SERVED, 44042: "d" * 64}, 44042, []),
        ({**_SERVED, 44042: "live:1"}, None, []),
        ({43868: "d" * 64, 43943: "live:1", 44042: "f" * 64}, None, [44042, 43868]),
    ],
    ids=["new_consolidation", "repealed", "served", "two_newest_first"],
)
def test_a_jgp_workbook_the_live_bundle_lacks_holds_the_monitor_down(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    workbooks: dict[int, str],
    repealed: int | None,
    manual: list[int],
) -> None:
    run = _jgp_run(tmp_path, workbooks, repealed=repealed)

    code, summary = run(capsys)

    expected: dict[str, object] = {"version": 1, "verdicts": []}
    if manual:
        expected["manual_jgp"] = manual
    assert (code, summary) == (0, expected)
    message = "; ".join(f"manual jgp {document}" for document in manual)
    assert run.pushes == [("down", message) if manual else ("up", "idle")]
    assert run.r2.reads == []


def test_a_baw_projection_without_lineage_fails_instead_of_passing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = _Run(tmp_path, lineage_bundle(tmp_path))
    projection = _baw_projection()
    projection["schema_version"] = 1
    for document in cast(list[dict[str, object]], projection["documents"]):
        del document["lineage"]
    _publish(run.public / "baw", "BAW", json.dumps(projection).encode())

    code, summary = run(capsys)

    assert (code, summary) == (1, {"version": 1, "failed": "projection"})
    assert run.pushes == [("down", "failed: projection")]


def _icd11_entry(name: str, uuid: str, size: int, extension: str) -> RskProvenanceEntry:
    return RskProvenanceEntry(
        hcd="99ICD1",
        resource_name="ICD-11 PL",
        resource_short_name="ICD-11 PL",
        publisher_name=None,
        publisher_short_name=None,
        resource_type=None,
        resource_version="002",
        origin_url=f"https://rsk3.ezdrowie.gov.pl/api/rsk/file/get/{uuid}",
        valid_from="2026-01-01T00:00:00Z",
        valid_to=None,
        file_uuid=uuid,
        file_name=name,
        extension=extension,
        type_label=None,
        size_bytes=size,
        file_created_at=None,
        source_archived_at=None,
        metadata_observation_sha256="d" * 64,
        product_sha256=None,
        status="current",
        first_observed_at="2026-09-24T08:00:00Z",
        last_observed_at="2026-10-22T08:00:00Z",
        archive_status="metadata_only",
        downloadable=False,
        download_url=None,
        notices=[],
    )


@pytest.mark.parametrize(
    "change,manual",
    [("none", None), ("xml_size", "002"), ("new_map", "002")],
)
def test_icd11_files_no_live_release_pins_hold_the_monitor_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], change: str, manual: str | None
) -> None:
    bundle = icd11_bundle(tmp_path)
    dataset = ArtifactManifest.model_validate_json(
        (bundle / ARTIFACT_MANIFEST_NAME).read_bytes()
    ).dataset
    xml = next(source for source in dataset.sources if source.system == "icd11-pl")
    assert dataset.icd11_maps is not None
    entries = [
        _icd11_entry(
            "icd11_2026-01_pl_in",
            xml.source_file_id,
            xml.size_bytes + (1 if change == "xml_size" else 0),
            "xml",
        ),
        # The resource's PDFs are not read by the bundle.
        _icd11_entry("Przewodnik", "00000000-0000-4000-8000-0000000000aa", 9, "pdf"),
    ]
    for item in dataset.icd11_maps.files:
        name, uuid = (
            item.file_name.removesuffix(".xlsx"),
            item.source_url.rsplit("/", 1)[1],
        )
        if change == "new_map" and item.kind == "11to10_one":
            name, uuid = (
                "11To10MapdoJednejKategorii_2027-01",
                "00000000-0000-4000-8000-0000000000bb",
            )
        entries.append(_icd11_entry(name, uuid, item.size_bytes, "xlsx"))
    run = _Run(tmp_path, bundle)
    projection = RskProvenanceProjection(
        schema_version=1,
        source="RSK",
        through_state_revision=7,
        projected_at="2026-10-22T08:00:00Z",
        included_revisions=[7],
        history_truncated=False,
        entries=sorted(entries, key=public_entry_sort_key),
        redistribution=RedistributionManifest(schema_version=1, artifacts=[]),
        notices=[],
    )
    _publish(run.public, "RSK", projection.model_dump_json().encode())

    code, summary = run(capsys)

    expected: dict[str, object] = {"version": 1, "verdicts": []}
    if manual is not None:
        expected["manual_icd11"] = manual
    assert (code, summary) == (0, expected)
    assert run.pushes == [
        ("down", f"manual icd11 {manual}") if manual else ("up", "idle")
    ]


@pytest.mark.parametrize("ranked", [True, False], ids=["bound", "unbound"])
def test_a_live_icd9_release_without_a_rank_list_holds_the_monitor_down(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], ranked: bool
) -> None:
    bundle = tmp_path / "bundle"
    _ = build_reference_artifact(
        later_release_manifest(tmp_path, ranked=ranked), tmp_path, bundle
    )
    run = _Run(tmp_path, bundle)

    code, summary = run(capsys)

    expected: dict[str, object] = {"version": 1, "verdicts": []}
    if not ranked:
        expected["manual_ranks"] = ["icd9-czs-synthetic-v2"]
    assert (code, summary) == (0, expected)
    assert run.pushes == [
        ("up", "idle") if ranked else ("down", "manual ranks icd9-czs-synthetic-v2")
    ]


def _unbound_bundle(root: Path) -> Path:
    """The rank list binds only the first release; three later ones start later."""
    data = later_release_manifest(root, ranked=False).model_dump(mode="json")
    sources = cast(list[dict[str, object]], data["sources"])
    for release_id, valid_from in (
        ("icd9-czs-synthetic-v4", "2027-01-31T23:00:00Z"),
        ("icd9-czs-synthetic-v3", "2026-12-31T23:00:00Z"),
    ):
        sources.append(
            {**sources[1], "release_id": release_id, "valid_from": valid_from}
        )
    bundle = root / "bundle"
    _ = build_reference_artifact(
        DatasetManifest.model_validate_json(json.dumps(data)), root, bundle
    )
    return bundle


@pytest.mark.parametrize(
    "today,named",
    [
        (date(2026, 12, 12), ["icd9-czs-synthetic-v2", "icd9-czs-synthetic-v3"]),
        (date(2027, 1, 15), ["icd9-czs-synthetic-v3", "icd9-czs-synthetic-v4"]),
    ],
    ids=["three_unbound", "after_a_boundary"],
)
def test_unbound_releases_are_named_from_today_in_force_first_at_most_two(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    today: date,
    named: list[str],
) -> None:
    run = _Run(tmp_path, _unbound_bundle(tmp_path))
    monkeypatch.setattr(processor, "today_in_poland", lambda: today)

    code, summary = run(capsys)

    assert (code, summary) == (
        0,
        {"version": 1, "verdicts": [], "manual_ranks": named},
    )
    assert run.pushes == [
        ("down", "; ".join(f"manual ranks {release}" for release in named))
    ]


def test_a_missing_time_zone_fails_the_run_instead_of_passing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = tmp_path / "bundle"
    _ = build_reference_artifact(
        later_release_manifest(tmp_path, ranked=True), tmp_path, bundle
    )
    run = _Run(tmp_path, bundle)

    def missing() -> date:
        raise TimeZoneUnavailable("Europe/Warsaw time zone data is missing")

    monkeypatch.setattr(processor, "today_in_poland", missing)

    code, summary = run(capsys)

    assert (code, summary) == (1, {"version": 1, "failed": "clock"})
    assert run.pushes == [("down", "failed: clock")]


def test_every_blob_a_reviewed_build_reads_is_a_live_input() -> None:
    # Product catalogs and grouping dictionaries were not fetched, so every
    # candidate build on the host failed (#351). A raw NFZ statistics report is
    # provenance only: builds read its extract.
    manifest = DatasetManifest.model_validate_json(
        (
            Path(__file__).parents[2]
            / "manifests/sources/reference-conditions-public-validation.json"
        ).read_text()
    )
    raw_reports = {
        report.sha256
        for report in (
            manifest.jgp_statistics.reports if manifest.jgp_statistics else ()
        )
    }
    pinned: set[str] = set()

    def collect(value: object) -> None:
        if isinstance(value, dict):
            fields = cast(dict[str, object], value)
            if isinstance(fields.get("sha256"), str) and "size_bytes" in fields:
                pinned.add(cast(str, fields["sha256"]))
            for item in fields.values():
                collect(item)
        elif isinstance(value, list):
            for item in cast(list[object], value):
                collect(item)

    collect(manifest.model_dump(mode="json"))
    assert manifest.product_catalogs and manifest.grouping_dictionaries
    assert pinned - raw_reports == {blob.sha256 for blob in source_files(manifest)}


def test_every_reviewed_source_size_can_be_fetched_as_a_live_input() -> None:
    # The 117 MB ICD-11 PL source once failed every run with failed: fetch.
    manifest = DatasetManifest.model_validate_json(
        (
            Path(__file__).parents[2]
            / "manifests/sources/reference-conditions-public-validation.json"
        ).read_text()
    )
    objects = [
        ArchiveObject(sha256=blob.sha256, size_bytes=blob.size_bytes)
        for blob in source_files(manifest)
    ]
    assert max(item.size_bytes for item in objects) > 64 * 1024 * 1024
    assert ArchiveObject(sha256="a" * 64, size_bytes=MAX_ICD11_SOURCE_BYTES)
