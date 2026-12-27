"""An NFZ monthly report is judged on the processor's timer, after any ICD release (#365)."""

import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import NamedTuple, cast

import pytest

from minos.domain.jgp_ruleset import TimeZoneUnavailable
from minos.domain.reference import SourceError
from minos.ingest import acceptance, processor_statistics
from minos.ingest.acceptance import AcceptanceUnavailable
from minos.ingest.archive_build import R2BlobReader
from minos.ingest.icd10_candidate import CandidateRejected
from minos.ingest.jgp_statistics_candidate import PublishedReport
from minos.ingest.jgp_statistics_evaluation import StatisticsCandidateReport
from minos.ingest.jgp_statistics_manifest import MonthlyReport
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.ingest.watchers.nfz.public_models import (
    Capture,
    Czs,
    NfzProjection,
    Statistics,
)
from minos.store.reference import read_artifact_manifest
from tests.fixtures.monthly_report import (
    Report,
    archive,
    past_reports,
    reviewed,
    with_reports,
)
from tests.integration import test_candidate_history as history
from tests.integration import test_icd9_candidate as icd9
from tests.integration import test_processor as host

type Json = dict[str, object]

_ROOT = Path(__file__).parents[2]
_SEEN = "2026-12-20T12:00:00.000Z"
_CODES = ("A01", "AU35C", "H21", "J01AJ", "PZD02", "SU52")
_NAME: Json = {"name": "synthetic numeric procedure", "jgp": ["A01"], "jgp_child": []}
AUGUST = Report("2026-08", codes=_CODES, resource_id=1001)
SEPTEMBER = Report("2026-09", codes=_CODES, resource_id=1002)
JULY_AGAIN = replace(AUGUST, month="2026-07", stays=("101", "100", "100"))


class Live(NamedTuple):
    root: Path
    bundle: Path
    acceptance: Path


@pytest.fixture(scope="module")
def live(tmp_path_factory: pytest.TempPathFactory) -> Live:
    """Rows in every table and the reports of May to July 2026."""
    root = tmp_path_factory.mktemp("live")
    base = read_artifact_manifest(history._live(root)).dataset  # pyright: ignore[reportPrivateUsage]
    value = with_reports(
        root, base.model_dump(mode="json"), past_reports(3, "2026-07", _CODES)
    )
    bundle = root / "with-reports"
    _ = build_reference_artifact(
        DatasetManifest.model_validate_json(json.dumps(value)), root, bundle
    )
    cases = host._acceptance(root)  # pyright: ignore[reportPrivateUsage]
    _ = (cases / "name-to-points-v1.json").write_text(json.dumps({"cases": [_NAME]}))
    for report in (AUGUST, SEPTEMBER, JULY_AGAIN):
        _ = archive(root, report.content)
    _ = icd9._archive(root, icd9._generation())  # pyright: ignore[reportPrivateUsage]
    return Live(root, bundle, cases)


@pytest.fixture
def run(live: Live, tmp_path: Path) -> host._Run:  # pyright: ignore[reportPrivateUsage]
    (tmp_path / "blobs/sha256").mkdir(parents=True)
    judged = host._Run(  # pyright: ignore[reportPrivateUsage]
        tmp_path, live.bundle, acceptance=live.acceptance
    )
    judged.r2 = host._R2(live.root)  # pyright: ignore[reportPrivateUsage]
    return judged


def _entry(report: Report, *, captured: bool = True) -> Statistics:
    content = report.content
    digest = hashlib.sha256(content).hexdigest()
    return Statistics(
        channel="statistics",
        title="Raport dot. hospitalizacji JGP",
        source_url=report.source_url,
        sha256="e" * 64,
        observed_at=_SEEN,
        month=report.month,
        resource_id=report.resource_id,
        published_date=report.published_on,
        size_bytes=len(content),
        capture=Capture(sha256=digest, captured_at=_SEEN) if captured else None,
    )


def _listing(
    run: host._Run,  # pyright: ignore[reportPrivateUsage]
    *entries: Statistics | Czs,
    revision: int = 7,
) -> None:
    projection = NfzProjection(
        through_state_revision=revision,
        observed_at=_SEEN,
        entries=tuple(sorted(entries, key=lambda item: item.source_url)),
    )
    content = projection.model_dump_json().encode()
    host._publish(run.public / "nfz", "NFZ", content, revision)  # pyright: ignore[reportPrivateUsage]


def _icd9_entry() -> Czs:
    czs = icd9._generation()  # pyright: ignore[reportPrivateUsage]
    return Czs(
        source_url="https://slowniki.nfz.gov.pl/WersjeSlownikow/PobierzXml?kodSlownika=ICD9&nrGen=94",
        sha256=hashlib.sha256(czs).hexdigest(),
        observed_at=_SEEN,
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


def _lines(summary: object) -> list[Json]:
    return cast(list[Json], cast(Json, summary).get("statistics", []))


def _request(run: host._Run) -> Json:  # pyright: ignore[reportPrivateUsage]
    return cast(Json, json.loads((run.accepted / "request.json").read_text()))


def test_a_captured_report_becomes_an_accepted_bundle_with_a_stored_extract(
    live: Live,
    run: host._Run,  # pyright: ignore[reportPrivateUsage]
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answered = acceptance._answers_in_child  # pyright: ignore[reportPrivateUsage]

    def lose(bundle: Path, system: str, day: date, cases: Path) -> Json:
        answers = answered(bundle, system, day, cases)
        return answers if bundle == live.bundle else answers | {"name-0": False}

    monkeypatch.setattr(acceptance, "_answers_in_child", lose)
    _listing(run, _entry(AUGUST))
    expected = reviewed(live.root, AUGUST)
    extract = cast(dict[str, str], expected["extract"])["sha256"]
    assert extract not in run.r2.blobs

    code, summary = run(capsys)

    [line] = _lines(summary)
    digest = hashlib.sha256(AUGUST.content).hexdigest()
    release = f"jgp-statistics-2581-2026-05-2026-08-{digest[:12]}"
    lost = [{"name": "synthetic numeric procedure", "groups": ["A01"]}]
    assert (code, run.pushes) == (0, [("up", f"would_activate {release}")])
    assert (line["month"], line["release_id"]) == ("2026-08", release)
    assert line["lost_searches"] == lost
    assert cast(dict[str, float], line["measures"])["month_total_stays"] == 1.0
    assert run.r2.stored == [extract]
    request = _request(run)
    assert (request["system"], request["release_id"]) == ("jgp-statistics", release)
    assert request["lost_searches"] == lost
    accepted = run.accepted / cast(str, request["database_sha256"])
    statistics = read_artifact_manifest(accepted).dataset.jgp_statistics
    assert statistics is not None
    assert statistics.reports[-1].model_dump(mode="json") == expected
    names = ["fetch", "propose", "first_build", "second_build", "full_check"]
    names += ["compare", "accept", "extract"]
    assert run.stages == [("jgp-statistics", name) for name in names]
    [state] = cast(
        list[Json],
        json.loads((run.root / "statistics-state.json").read_text())["reports"],
    )
    assert "running" not in state and state["attempts"] == 1


def test_an_icd_release_goes_first_and_voids_an_accepted_report(
    run: host._Run,  # pyright: ignore[reportPrivateUsage]
    capsys: pytest.CaptureFixture[str],
) -> None:
    _listing(run, _entry(AUGUST))
    _ = run(capsys)
    assert _request(run)["system"] == "jgp-statistics"
    _listing(run, _entry(AUGUST), _icd9_entry(), revision=8)

    _ = run(capsys)
    systems = {system for system, _ in run.stages}
    first = _request(run)["system"]
    _ = run(capsys)

    assert (systems, first) == ({"icd9-pl"}, "icd9-pl")
    assert (run.stages, _request(run)["system"]) == ([], "icd9-pl")
    [(_, waiting), (up, message)] = run.pushes[1:]
    assert waiting.endswith("; pending statistics 2026-08")
    # Why: an ICD release that waits on an unlisted class must not hide a report.
    assert (up, message.split("; ")[0]) == ("down", "manual statistics 2026-08")


def test_an_icd_release_after_a_second_attempt_acceptance_does_not_reject_the_report(
    run: host._Run,  # pyright: ignore[reportPrivateUsage]
    judge: _Judge,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _listing(run, _entry(AUGUST))
    judge.faults = [AcceptanceUnavailable("acceptance answers are unavailable")]
    _ = run(capsys)
    _ = run(capsys)
    assert _request(run)["system"] == "jgp-statistics"

    _listing(run, _entry(AUGUST), _icd9_entry(), revision=8)
    _ = run(capsys)
    _ = run(capsys)

    assert judge.months == ["2026_8", "2026_8"]
    assert all("rejected jgp-statistics" not in msg for _, msg in run.pushes)
    assert run.pushes[2][1].endswith("; pending statistics 2026-08")
    assert (run.pushes[3][0], run.pushes[3][1].split("; ")[0]) == (
        "down",
        "manual statistics 2026-08",
    )
    [state] = cast(
        list[Json],
        json.loads((run.root / "statistics-state.json").read_text())["reports"],
    )
    assert "attempts" not in state and "verdict" not in state


def test_exhausted_attempts_without_verdict_refuses_without_a_third_attempt(
    run: host._Run,  # pyright: ignore[reportPrivateUsage]
    judge: _Judge,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _listing(run, _entry(AUGUST))
    judge.faults = [AcceptanceUnavailable("acceptance answers are unavailable")]
    _ = run(capsys)
    state_path = run.root / "statistics-state.json"
    stored = cast(Json, json.loads(state_path.read_text()))
    [report_state] = cast(list[Json], stored["reports"])
    report_state["attempts"] = processor_statistics.MAX_ATTEMPTS
    _ = state_path.write_text(json.dumps(stored))

    _ = run(capsys)

    assert judge.months == ["2026_8"]
    assert run.pushes[1] == (
        "down",
        "rejected jgp-statistics 2026-08 build/judgment_not_finished",
    )


class _Judge:
    """Stands in for the two builds; the state around them is what is tested."""

    def __init__(self) -> None:
        self.months: list[str] = []
        self.faults: list[BaseException | None] = []
        self.live: tuple[MonthlyReport, ...] = ()

    def __call__(self, report: PublishedReport, **options: object) -> object:
        self.months.append(report.source_url.rsplit("kardiologia_", 1)[1][:-4])
        fault = self.faults.pop(0) if self.faults else None
        if fault is not None:
            raise fault
        first = cast(Path, options["work"]) / "first"
        first.mkdir()
        database = hashlib.sha256(report.source_url.encode()).hexdigest()
        pin = self.live[-1]
        return StatisticsCandidateReport(
            decision="would_activate",
            release_id=f"jgp-statistics-{database[:12]}",
            dataset_id="d" * 64,
            database_sha256=database,
            pin=pin,
            measures={},
            lost_searches=(),
        )


@pytest.fixture
def judge(live: Live, monkeypatch: pytest.MonkeyPatch) -> _Judge:
    stand_in = _Judge()
    statistics = read_artifact_manifest(live.bundle).dataset.jgp_statistics
    assert statistics is not None
    stand_in.live = statistics.reports
    monkeypatch.setattr(processor_statistics, "judge_statistics_candidate", stand_in)
    return stand_in


type Run = host._Run  # pyright: ignore[reportPrivateUsage]


def test_a_failed_extract_upload_accepts_nothing_and_ends_after_two_attempts(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST))
    run.r2.refuses_writes = True

    results = [run(capsys)[0] for _ in range(4)]

    assert results == [0, 0, 0, 0]
    assert list(run.accepted.iterdir()) == []
    assert judge.months == ["2026_8", "2026_8"]
    refused = "rejected jgp-statistics 2026-08 build/judgment_not_finished"
    assert run.pushes == [
        ("down", "failed statistics 2026-08 extract"),
        ("down", refused),
        ("up", "pending statistics 2026-08"),
        ("up", "pending statistics 2026-08"),
    ]


def test_a_refusal_alerts_once_with_its_reason(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST))
    judge.faults = [CandidateRejected("regression", "month_total_outside_bound")]

    results = [run(capsys)[1] for _ in range(3)]

    alert = "rejected jgp-statistics 2026-08 regression/month_total_outside_bound"
    waiting = ("up", "pending statistics 2026-08")
    assert run.pushes == [("down", alert), waiting, waiting]
    assert _lines(results[0])[0]["code"] == "month_total_outside_bound"
    assert judge.months == ["2026_8"]
    assert list(run.accepted.iterdir()) == []


def test_a_refusal_whose_alert_never_left_is_sent_again_without_a_new_judgment(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST))
    judge.faults = [CandidateRejected("history", "report_skips_a_month")]
    run.push_fails = True
    assert run(capsys)[0] == 1
    run.push_fails = False

    _ = run(capsys)

    assert run.pushes[0] == run.pushes[1]
    assert run.pushes[1][0] == "down"
    assert judge.months == ["2026_8"]


def test_an_accepted_report_that_is_not_live_a_run_later_is_named_once(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST))

    for _ in range(3):
        _ = run(capsys)

    assert run.pushes[1:] == [
        ("down", "manual statistics 2026-08"),
        ("up", "pending statistics 2026-08"),
    ]
    assert judge.months == ["2026_8"]
    assert _request(run)["system"] == "jgp-statistics"


@pytest.mark.parametrize("change", ["rules", "policy"])
def test_a_refused_report_is_judged_again_by_a_new_judge(
    run: Run,
    judge: _Judge,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    _listing(run, _entry(AUGUST))
    judge.faults = [CandidateRejected("regression", "month_total_outside_bound")]
    _ = run(capsys)

    if change == "rules":
        monkeypatch.setattr(processor_statistics, "RULES_VERSION", 99)
    else:
        policies = run.root / "policies"
        policies.mkdir()
        shipped = run.policies / processor_statistics.POLICY
        _ = (policies / shipped.name).write_text(shipped.read_text() + "\n")
        run.policies = policies
    _ = run(capsys)

    assert judge.months == ["2026_8", "2026_8"]


def test_a_captured_report_is_named_at_once_where_nothing_can_be_handed_over(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    run.acceptance = None
    _listing(run, _entry(AUGUST))

    _ = run(capsys)

    assert run.pushes == [("down", "manual statistics 2026-08")]
    assert judge.months == []


def test_a_run_that_refused_an_icd_release_judges_no_report_either(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    beyond = icd9._generation(start=icd9.BEYOND_BOUND)  # pyright: ignore[reportPrivateUsage]
    digest = hashlib.sha256(beyond).hexdigest()
    run.r2.blobs[digest] = beyond
    czs = _icd9_entry().model_copy(update={"sha256": digest})
    _listing(run, _entry(AUGUST), czs)

    _ = run(capsys)
    first = list(judge.months)
    _ = run(capsys)

    assert (first, judge.months) == ([], ["2026_8"])
    assert run.pushes[0][1].startswith("rejected icd9-pl history/")


class _Killed(BaseException):
    """Leaves the process at once, as a kill does."""


def test_a_killed_judgment_is_reported_and_tried_at_most_twice(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST))
    judge.faults = [_Killed(), _Killed()]

    for _ in range(2):
        with pytest.raises(_Killed):
            _ = run(capsys)
        _ = run(capsys)
    _ = run(capsys)

    assert run.pushes == [
        ("down", "failed statistics 2026-08 killed"),
        ("down", "rejected jgp-statistics 2026-08 build/judgment_not_finished"),
        ("up", "pending statistics 2026-08"),
    ]
    assert judge.months == ["2026_8", "2026_8"]


@pytest.mark.parametrize(
    ("fault", "step"),
    [
        (AcceptanceUnavailable("acceptance answers are unavailable"), "acceptance"),
        (TimeZoneUnavailable("missing"), "acceptance"),
        (SourceError("damaged"), "build"),
        (OSError("full"), "build"),
    ],
    ids=["acceptance", "clock", "build", "disk"],
)
def test_a_judgment_without_a_verdict_is_reported_and_tried_at_most_twice(
    run: Run,
    judge: _Judge,
    capsys: pytest.CaptureFixture[str],
    fault: Exception,
    step: str,
) -> None:
    _listing(run, _entry(AUGUST))
    judge.faults = [fault, fault]

    codes = [run(capsys)[0] for _ in range(3)]

    assert codes == [0, 0, 0]
    assert run.pushes == [
        ("down", f"failed statistics 2026-08 {step}"),
        ("down", "rejected jgp-statistics 2026-08 build/judgment_not_finished"),
        ("up", "pending statistics 2026-08"),
    ]
    assert judge.months == ["2026_8", "2026_8"]


def test_a_missing_download_costs_no_attempt(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST))
    digest = hashlib.sha256(AUGUST.content).hexdigest()
    content = run.r2.blobs.pop(digest)

    codes = [run(capsys)[0] for _ in range(4)]
    run.r2.blobs[digest] = content
    _ = run(capsys)

    waiting = ("up", "pending statistics 2026-08")
    assert codes == [0, 0, 0, 0]
    assert run.pushes[:4] == [
        ("down", "failed statistics 2026-08 fetch"),
        waiting,
        waiting,
        waiting,
    ]
    assert judge.months == ["2026_8"]
    assert run.pushes[4][1].startswith("would_activate jgp-statistics-")


def test_a_report_that_was_refused_is_judged_again_once_its_file_changes(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST))
    judge.faults = [CandidateRejected("regression", "month_total_outside_bound")]
    _ = run(capsys)
    again = replace(AUGUST, resource_id=1005, empty_rows=21)
    run.r2.blobs[hashlib.sha256(again.content).hexdigest()] = again.content
    _listing(run, _entry(again), revision=8)

    _ = run(capsys)

    assert judge.months == ["2026_8", "2026_8"]
    assert run.pushes[1][1].startswith("would_activate")


def test_a_report_waits_without_a_judgment_until_it_is_captured(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST, captured=False))
    _ = run(capsys)
    _ = run(capsys)
    assert (judge.months, list(run.accepted.iterdir())) == ([], [])
    _listing(run, _entry(AUGUST), revision=8)

    _ = run(capsys)

    assert run.pushes[:2] == [
        ("down", "manual statistics 2026-08"),
        ("up", "pending statistics 2026-08"),
    ]
    assert judge.months == ["2026_8"]


def test_two_reports_are_judged_oldest_first_and_never_past_a_refused_month(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST), _entry(SEPTEMBER))
    judge.faults = [CandidateRejected("regression", "group_rows_outside_bound")]

    for _ in range(3):
        _ = run(capsys)

    refused = "rejected jgp-statistics 2026-08 regression/group_rows_outside_bound"
    assert judge.months == ["2026_8"]
    assert run.pushes == [
        ("down", f"{refused}; pending statistics 2026-09"),
        ("down", "manual statistics 2026-09; pending statistics 2026-08"),
        ("up", "pending statistics 2026-08; pending statistics 2026-09"),
    ]


def test_a_refused_newer_file_for_the_newest_month_lets_the_next_month_through(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(JULY_AGAIN), _entry(AUGUST))
    judge.faults = [CandidateRejected("regression", "group_rows_outside_bound")]

    _ = run(capsys)
    assert judge.months == ["2026_7"]
    _ = run(capsys)

    _ = run(capsys)

    # Why: the accepted August bundle must not void the verdict on July's file.
    assert judge.months == ["2026_7", "2026_8"]
    assert "; would_activate jgp-statistics-" in run.pushes[1][1]


def test_an_accepted_report_that_waits_is_never_replaced_by_the_next_month(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(JULY_AGAIN), _entry(AUGUST))

    _ = run(capsys)
    database = _request(run)["database_sha256"]
    _ = run(capsys)

    assert judge.months == ["2026_7"]
    assert _request(run)["database_sha256"] == database


def test_a_report_that_is_captured_later_keeps_its_told_alert(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    judge.faults = [CandidateRejected("regression", "group_rows_outside_bound")]
    _listing(run, _entry(AUGUST), _entry(SEPTEMBER, captured=False))
    _ = run(capsys)
    _listing(run, _entry(AUGUST), _entry(SEPTEMBER), revision=8)
    _ = run(capsys)
    _ = run(capsys)

    waiting = ("up", "pending statistics 2026-08; pending statistics 2026-09")
    assert run.pushes[0][1].endswith("; manual statistics 2026-09")
    assert run.pushes[1:] == [waiting, waiting]


def test_a_report_with_the_bytes_of_a_live_one_is_live_under_any_resource(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    july = past_reports(1, "2026-07", _CODES)[0]
    _listing(run, _entry(replace(july, resource_id=77)))

    assert run(capsys)[1] == {"version": 1, "verdicts": []}
    assert (judge.months, run.pushes) == ([], [("up", "idle")])


def test_an_empty_listing_keeps_a_waiting_report_and_its_told_alert(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST))
    judge.faults = [CandidateRejected("regression", "month_total_outside_bound")]
    _ = run(capsys)
    _listing(run, _icd9_live(run), revision=8)
    _ = run(capsys)
    _listing(run, _entry(AUGUST), revision=9)
    _ = run(capsys)

    waiting = ("up", "pending statistics 2026-08")
    assert run.pushes[1:] == [waiting, waiting]
    assert judge.months == ["2026_8"]


def _icd9_live(run: Run) -> Czs:
    dataset = read_artifact_manifest(run.bundle).dataset
    digest = next(item.sha256 for item in dataset.sources if item.system == "icd9-pl")
    return _icd9_entry().model_copy(update={"sha256": digest})


def test_two_listed_files_for_one_month_fail_the_projection(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST), _entry(replace(AUGUST, published_day=11)))

    assert run(capsys) == (1, {"version": 1, "failed": "projection"})
    assert judge.months == []


def test_an_accepted_bundle_that_disappeared_is_judged_again(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST))
    _ = run(capsys)
    (run.accepted / "request.json").unlink()

    _ = run(capsys)

    assert judge.months == ["2026_8", "2026_8"]
    assert _request(run)["system"] == "jgp-statistics"


def test_an_accepted_report_that_left_the_listing_is_dropped(
    run: Run, judge: _Judge, capsys: pytest.CaptureFixture[str]
) -> None:
    _listing(run, _entry(AUGUST))
    _ = run(capsys)
    _listing(run, _entry(past_reports(1, "2026-07", _CODES)[0]), revision=8)

    _ = run(capsys)

    assert judge.months == ["2026_8"]
    assert list(run.accepted.iterdir()) == []


def _damage(name: str) -> Callable[[Path], None]:
    def write(root: Path) -> None:
        _ = (root / name).write_text("not json")

    return write


def _unreadable_policy(root: Path) -> None:
    (root / "policies").mkdir()
    _ = (root / "policies" / processor_statistics.POLICY).write_text("{}")


@pytest.mark.parametrize(
    ("damage", "failure"),
    [(_damage("statistics-state.json"), "state"), (_unreadable_policy, "policy")],
    ids=["state", "policy"],
)
def test_an_unreadable_state_or_policy_fails_the_run(
    run: Run,
    judge: _Judge,
    capsys: pytest.CaptureFixture[str],
    damage: Callable[[Path], None],
    failure: str,
) -> None:
    _listing(run, _entry(AUGUST))
    damage(run.root)
    if (run.root / "policies").exists():
        run.policies = run.root / "policies"

    assert run(capsys) == (1, {"version": 1, "failed": failure})
    assert judge.months == []


def test_only_a_monthly_report_may_be_larger_than_an_icd_file(
    run: Run,
    judge: _Judge,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bounds: dict[str, int] = {}
    pin = R2BlobReader.pin

    def record(reader: R2BlobReader, sha256: str, *, max_bytes: int) -> object:
        bounds[sha256] = max_bytes
        return pin(reader, sha256, max_bytes=max_bytes)

    monkeypatch.setattr(R2BlobReader, "pin", record)
    _listing(run, _entry(AUGUST))
    _ = run(capsys)
    _listing(run, _entry(AUGUST), _icd9_entry(), revision=8)
    _ = run(capsys)

    assert judge.months == ["2026_8"]
    assert bounds == {
        hashlib.sha256(AUGUST.content).hexdigest(): 128 * 1024 * 1024,
        _icd9_entry().sha256: 64 * 1024 * 1024,
    }


def test_the_shipped_image_holds_every_case_file_the_acceptance_reads() -> None:
    shipped = (_ROOT / "packaging/api/Dockerfile").read_text()
    [line] = [row for row in shipped.splitlines() if row.endswith("/app/acceptance/")]
    allowed = (_ROOT / ".dockerignore").read_text().splitlines()
    sources = line.split()[1:-1]
    assert sorted(os.path.basename(item) for item in sources) == [
        "grouping-cases.json",
        "name-to-points-v1.json",
        "search-gold-v1.json",
    ]
    assert all((_ROOT / item).is_file() and f"!{item}" in allowed for item in sources)


@pytest.mark.parametrize(
    ("mode", "expected_reason"),
    [
        ("disappeared", "regression/disappeared_groups_exceed_bound"),
        ("misplaced", "parse/report_rejected_by_parser"),
    ],
)
def test_missing_rows_refuse_and_reach_the_owner_through_statistics_messages(
    run: host._Run,  # pyright: ignore[reportPrivateUsage]
    capsys: pytest.CaptureFixture[str],
    mode: str,
    expected_reason: str,
) -> None:
    if mode == "disappeared":
        candidate = replace(
            AUGUST,
            codes=_CODES[1:],
            stays=("100", "120", "100"),
            points=("1000", "1200", "1000"),
            empty_rows=21,
            resource_id=1010,
        )
        raw = candidate.content
        url = candidate.source_url
        resource_id = candidate.resource_id
        published_on = candidate.published_on
    else:
        raw = AUGUST.content
        t4_marker = b'</ss:Table></ss:Worksheet><ss:Worksheet ss:Name="Tabela 4">'
        end2 = raw.index(t4_marker)
        start2 = raw.rindex(b"<ss:Row>", 0, end2)
        row2 = raw[start2:end2]
        extra = b"<ss:Worksheet><ss:Table>" + row2 + b"</ss:Table></ss:Worksheet>"
        raw = (raw[:start2] + raw[end2:]).replace(
            b"</ss:Workbook>", extra + b"</ss:Workbook>", 1
        )
        url = AUGUST.source_url
        resource_id = AUGUST.resource_id
        published_on = AUGUST.published_on
    digest = hashlib.sha256(raw).hexdigest()
    run.r2.blobs[digest] = raw
    entry = Statistics(
        channel="statistics",
        title="Raport dot. hospitalizacji JGP",
        source_url=url,
        sha256="e" * 64,
        observed_at=_SEEN,
        month="2026-08",
        resource_id=resource_id,
        published_date=published_on,
        size_bytes=len(raw),
        capture=Capture(sha256=digest, captured_at=_SEEN),
    )
    _listing(run, entry)

    code, _ = run(capsys)

    assert code == 0
    assert run.pushes == [
        ("down", f"rejected jgp-statistics 2026-08 {expected_reason}")
    ]
    assert list(run.accepted.iterdir()) == []
