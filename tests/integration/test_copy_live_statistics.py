"""A reviewed release keeps the monthly reports the processor activated (#365)."""

import json
import shutil
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from typing import cast

import httpx
import pytest

from minos.ingest.jgp_statistics_manifest import JgpStatistics, MonthlyReport
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.artifact import canonical_json
from minos.store.reference import read_artifact_manifest
from scripts import copy_live_statistics as script
from scripts import deploy_validation, extract_jgp_statistics
from scripts.copy_live_statistics import CopyError
from scripts.deploy_validation import DeployError, require_live_reports
from tests.fixtures.monthly_report import Report, archive, past_reports, with_reports
from tests.integration.test_icd11_reference import icd11_bundle

type Json = dict[str, object]

_PAST = past_reports(3, "2026-08")
_NEXT = Report("2026-09", resource_id=1001)
_REPLACED = replace(
    _PAST[-1], stays=("101", "100", "100"), resource_id=1001, published_day=20
)


@pytest.fixture(scope="module")
def base(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """An archive with its sources, and a bundle without monthly reports."""
    root = tmp_path_factory.mktemp("base")
    return root, icd11_bundle(root)


def _statistics(root: Path, reports: tuple[Report, ...]) -> JgpStatistics:
    (root / "blobs/sha256").mkdir(parents=True, exist_ok=True)
    value = with_reports(root, {}, reports)["jgp_statistics"]
    return JgpStatistics.model_validate_json(json.dumps(value))


def _bundle(
    base: tuple[Path, Path], root: Path, reports: tuple[Report, ...]
) -> tuple[Path, JgpStatistics]:
    """The base bundle, with a manifest that names ``reports``."""
    statistics = _statistics(root, reports)
    manifest = read_artifact_manifest(base[1])
    dataset = manifest.dataset.model_copy(update={"jgp_statistics": statistics})
    bundle = root / "bundle"
    bundle.mkdir()
    _ = shutil.copy(base[1] / "review.txt", bundle)
    changed = manifest.model_copy(update={"dataset": dataset})
    _ = (bundle / "manifest.json").write_bytes(canonical_json(changed))
    return bundle, statistics


def test_plan_names_each_live_month_the_bundle_lacks(
    base: tuple[Path, Path], tmp_path: Path
) -> None:
    bundle, planned = _bundle(base, tmp_path, _PAST)

    require_live_reports(bundle, planned)
    require_live_reports(bundle, _statistics(tmp_path, _PAST[:-1]))
    require_live_reports(base[1], None)
    with pytest.raises(DeployError, match=r"drops live .*: 2026-09$"):
        require_live_reports(bundle, _statistics(tmp_path, (*_PAST, _NEXT)))
    with pytest.raises(DeployError, match=r": 2026-06, 2026-07, 2026-08$"):
        require_live_reports(base[1], planned)


def test_plan_takes_another_file_for_a_live_month_only_when_it_is_named(
    base: tuple[Path, Path], tmp_path: Path
) -> None:
    bundle, planned = _bundle(base, tmp_path, _PAST)
    live = _statistics(tmp_path, (*_PAST[:-1], _REPLACED))

    with pytest.raises(DeployError, match=r"another monthly .*: 2026-08$"):
        require_live_reports(bundle, live)
    require_live_reports(bundle, live, ["2026-08"])
    with pytest.raises(DeployError, match=r"does not replace: 2026-07$"):
        require_live_reports(bundle, live, ["2026-07", "2026-08"])
    with pytest.raises(DeployError, match=r"does not replace: 2026-08$"):
        require_live_reports(bundle, planned, ["2026-08"])
    july = replace(_PAST[1], stays=("101", "100", "100"))
    both = _statistics(tmp_path, (_PAST[0], july, _REPLACED))
    with pytest.raises(DeployError, match=r"another monthly .*: 2026-07$"):
        require_live_reports(bundle, both, ["2026-08"])


@pytest.mark.parametrize(
    ("live", "planned", "dropped"),
    [
        (slice(0, 36), slice(1, 37), None),
        (slice(0, 36), slice(1, 36), "2023-10"),
        (slice(0, 36), slice(2, 37), "2023-10, 2023-11"),
        (slice(1, 36), slice(2, 37), "2023-11"),
    ],
)
def test_only_the_oldest_of_a_full_set_may_leave_for_a_newer_month(
    base: tuple[Path, Path],
    tmp_path: Path,
    live: slice,
    planned: slice,
    dropped: str | None,
) -> None:
    months = past_reports(37, "2026-10")
    bundle, _ = _bundle(base, tmp_path, months[planned])
    served = _statistics(tmp_path, months[live])

    if dropped is None:
        require_live_reports(bundle, served)
    else:
        with pytest.raises(DeployError, match=f": {dropped}$"):
            require_live_reports(bundle, served)


def test_no_other_month_may_leave_a_full_set(
    base: tuple[Path, Path], tmp_path: Path
) -> None:
    months = past_reports(37, "2026-10")
    bundle, _ = _bundle(base, tmp_path, (*months[:1], *months[2:]))

    with pytest.raises(DeployError, match=": 2023-11$"):
        require_live_reports(bundle, _statistics(tmp_path, months[:36]))


@pytest.mark.parametrize("command", ["plan", "deploy"])
@pytest.mark.parametrize("lost", [None, "2026-09"])
def test_a_release_without_replace_month_is_judged_by_the_live_reports(
    base: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    lost: str | None,
) -> None:
    bundle, planned = _bundle(base, tmp_path, _PAST)
    live = planned if lost is None else _statistics(tmp_path, (*_PAST, _NEXT))
    revision, database = "2" * 40, "3" * 64
    images = "ghcr.io/krzysztofbury/minos-health-"
    release = deploy_validation.Release(
        api_image=f"{images}reference-api@sha256:{'c' * 64}",
        edge_image=f"{images}validation-edge@sha256:{'d' * 64}",
        source_revision=revision,
        run_id=1,
        run_attempt=1,
    )
    state: Json = {
        "live": {
            "api_image": f"{images}reference-api@sha256:{'a' * 64}",
            "edge_image": f"{images}validation-edge@sha256:{'b' * 64}",
            "database_sha256": database,
        },
        "live_revision": "1" * 40,
        "live_sources": [],
        "live_statistics": live.model_dump(mode="json"),
        "compose_sha256": "0" * 64,
        "available_mib": 900,
        "free_bytes": 10 * 1024**3,
    }

    def answer(result: object) -> Callable[..., object]:
        return lambda *_arguments: result

    monkeypatch.setattr(deploy_validation, "WORK_ROOT", tmp_path / "work")
    monkeypatch.setattr(deploy_validation, "reviewed_source", answer([revision]))
    monkeypatch.setattr(deploy_validation, "resolve_release", answer(release))
    monkeypatch.setattr(
        deploy_validation, "verify_bundle", answer((database, "0" * 64, None))
    )
    monkeypatch.setattr(deploy_validation.Host, "__init__", answer(None))
    monkeypatch.setattr(deploy_validation.Host, "call", answer(state))
    steps = ("jgp_sample", "conditions_sample", "stage", "activate", "verify")
    for step in (*steps, "write_receipt"):
        monkeypatch.setattr(deploy_validation, step, answer(None))
    arguments = deploy_validation.parser().parse_args(
        [command, "--revision", revision, "--run-id", "1", "--bundle", str(bundle)],
        namespace=deploy_validation.Arguments(),
    )
    planned_file = tmp_path / "work" / revision / "plan.json"

    if lost is None:
        deploy_validation.main(arguments)
        assert planned_file.is_file()
    else:
        with pytest.raises(DeployError, match=f"drops live .*: {lost}$"):
            deploy_validation.main(arguments)
        assert not planned_file.exists()


@pytest.fixture
def repository(
    base: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A checkout whose manifests pin ``_PAST`` and whose archive holds them."""
    root = tmp_path / "repository"
    _ = shutil.copytree(base[0] / "blobs", root / "data/archive/blobs")
    (root / "manifests/sources").mkdir(parents=True)
    monkeypatch.chdir(root)
    _pin(base, root, _PAST)
    for report in _PAST:
        _ = archive(root / "data/archive", report.content)
    return root


def _pin(base: tuple[Path, Path], root: Path, reports: tuple[Report, ...]) -> None:
    dataset = read_artifact_manifest(base[1]).dataset.model_dump(mode="json")
    pinned = with_reports(root / "data/archive", dataset, reports)
    for path, value in (
        (extract_jgp_statistics.STATISTICS, pinned["jgp_statistics"]),
        (extract_jgp_statistics.DATASET, pinned),
    ):
        text = json.dumps(value, ensure_ascii=False, indent=2) + "\n"
        _ = (root / path).write_text(text)


def _files(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def _publisher(
    *reports: Report, answer: Callable[[bytes], httpx.Response] | None = None
) -> tuple[httpx.Client, list[str]]:
    """dane.gov.pl with ``reports``, and the addresses it was asked for."""
    asked: list[str] = []
    served = {report.source_url: report.content for report in reports}

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        content = served[str(request.url)]
        return httpx.Response(200, content=content) if not answer else answer(content)

    return httpx.Client(transport=httpx.MockTransport(handle)), asked


def _dataset() -> DatasetManifest:
    return DatasetManifest.model_validate_json(
        extract_jgp_statistics.DATASET.read_bytes()
    )


@pytest.mark.parametrize("added", [_NEXT, _REPLACED])
def test_the_copied_pins_build_a_bundle_that_plan_accepts(
    repository: Path, tmp_path: Path, added: Report
) -> None:
    kept = _PAST if added is _NEXT else _PAST[:-1]
    live = _statistics(tmp_path / "host", (*kept, added)).model_copy(
        update={"release_id": "jgp-statistics-activated"}
    )
    before = _files(repository)
    client, asked = _publisher(added)
    archive_root = repository / "data/archive"

    result = script.copy_live_statistics(live, archive_root, client)

    assert result == {
        "release_id": "jgp-statistics-activated",
        "copied": [added.month],
        "dropped": [],
        "not_live": [],
    }
    assert asked == [added.source_url]
    dataset = _dataset()
    assert dataset.jgp_statistics == live
    after = _files(repository)
    assert {name for name in after if after[name] != before.get(name)} == {
        str(extract_jgp_statistics.STATISTICS),
        str(extract_jgp_statistics.DATASET),
        f"data/archive/blobs/sha256/{live.reports[-1].sha256}",
        f"data/archive/blobs/sha256/{live.reports[-1].extract.sha256}",
    }
    assert before.keys() <= after.keys()
    bundle = tmp_path / "rebuilt"
    _ = build_reference_artifact(dataset, archive_root, bundle)
    require_live_reports(bundle, live)

    _ = script.copy_live_statistics(live, archive_root, client)
    assert _files(repository) == after
    assert len(asked) == 1


def test_a_reviewed_month_that_is_not_live_yet_stays(
    base: tuple[Path, Path], repository: Path, tmp_path: Path
) -> None:
    october = Report("2026-10", resource_id=1002)
    _pin(base, repository, (*_PAST, _NEXT, october))
    live = _statistics(tmp_path / "host", (*_PAST[:-1], _REPLACED, _NEXT))
    client, _ = _publisher(_REPLACED, _NEXT)

    result = script.copy_live_statistics(live, repository / "data/archive", client)

    statistics = _dataset().jgp_statistics
    assert statistics is not None
    assert statistics.reports[:-1] == live.reports
    newest = statistics.reports[-1]
    assert result["not_live"] == [newest.month] == ["2026-10"]
    assert result["copied"] == ["2026-08"]
    assert (
        statistics.release_id
        == f"jgp-statistics-2581-2026-06-2026-10-{newest.sha256[:12]}"
    )


def test_the_month_that_left_a_full_live_set_leaves_the_manifest(
    tmp_path: Path,
) -> None:
    months = past_reports(37, "2026-10")
    pinned = _statistics(tmp_path, months[:36])
    live = _statistics(tmp_path, months[1:])

    assert script.merged_statistics(pinned, live).reports == live.reports


@pytest.mark.parametrize(
    ("waiting", "captured_later"),
    [
        (_REPLACED, timedelta()),
        (replace(_REPLACED, published_day=10), timedelta(seconds=1)),
    ],
    ids=["published later", "captured later on the same day"],
)
def test_a_later_reviewed_file_for_a_live_month_is_not_overwritten(
    base: tuple[Path, Path],
    repository: Path,
    tmp_path: Path,
    waiting: Report,
    captured_later: timedelta,
) -> None:
    live = _statistics(tmp_path / "host", _PAST)
    served = live.reports[-1].model_copy(
        update={"fetched_at": live.reports[-1].fetched_at - captured_later}
    )
    live = live.model_copy(update={"reports": (*live.reports[:-1], served)})
    _pin(base, repository, (*_PAST[:-1], waiting))
    before = _files(repository)
    client, asked = _publisher()

    with pytest.raises(CopyError, match=r"later file than the live one for 2026-08;"):
        _ = script.copy_live_statistics(live, repository / "data/archive", client)

    assert _files(repository) == before
    assert not asked


def test_a_waiting_replacement_yields_to_a_live_month_and_is_pinned_again(
    base: tuple[Path, Path], repository: Path, tmp_path: Path
) -> None:
    live = _statistics(tmp_path / "host", (*_PAST, _NEXT))
    _pin(base, repository, (*_PAST[:-1], _REPLACED))
    client, _ = _publisher(_NEXT)
    archive_root = repository / "data/archive"
    advice = "remove that pin, run this script, then pin the replacement again"

    with pytest.raises(CopyError, match=advice):
        _ = script.copy_live_statistics(live, archive_root, client)

    _pin(base, repository, _PAST[:-1])
    _ = script.copy_live_statistics(live, archive_root, client)
    _pin(base, repository, (*_PAST[:-1], _REPLACED, _NEXT))
    bundle = tmp_path / "rebuilt"
    _ = build_reference_artifact(_dataset(), archive_root, bundle)
    require_live_reports(bundle, live, ["2026-08"])


@pytest.mark.parametrize(
    "pinned",
    [
        replace(_PAST[-1], stays=("99", "100", "100")),
        _REPLACED,
    ],
    ids=["another-file-of-the-same-day", "same-bytes-listed-later"],
)
def test_the_live_pin_wins_unless_the_repository_holds_a_later_file(
    tmp_path: Path, pinned: Report
) -> None:
    live = _statistics(tmp_path, _PAST)
    held = _statistics(tmp_path, (*_PAST[:-1], pinned))
    if pinned is _REPLACED:
        relisted = held.reports[-1].model_copy(
            update={"sha256": live.reports[-1].sha256}
        )
        held = held.model_copy(update={"reports": (*held.reports[:-1], relisted)})

    held = held.model_copy(update={"release_id": "jgp-statistics-reviewed"})
    assert script.merged_statistics(held, live) == live
    same = live.model_copy(update={"release_id": "jgp-statistics-reviewed"})
    assert script.merged_statistics(same, live) == live
    longer = _statistics(tmp_path, (*_PAST, _NEXT))
    assert script.merged_statistics(longer, live) == longer


def _redirect(_content: bytes) -> httpx.Response:
    return httpx.Response(302, headers={"Location": "https://example.invalid/r.xml"})


def _cut_off(_content: bytes) -> httpx.Response:
    raise httpx.ReadTimeout("synthetic")


def _longer(content: bytes) -> httpx.Response:
    def endless() -> Iterator[bytes]:
        yield content + bytes(128 * 1024)
        raise AssertionError("read past the pinned size")

    return httpx.Response(200, content=endless())


def _shorter(content: bytes) -> httpx.Response:
    return httpx.Response(200, content=content[:-1])


def _other(content: bytes) -> httpx.Response:
    return httpx.Response(200, content=content.swapcase())


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (_redirect, "answered 302 for 2026-09"),
        (_cut_off, "2026-09 cannot be downloaded"),
        (_longer, "another file"),
        (_shorter, "another file"),
        (_other, "another file"),
    ],
)
def test_a_report_that_cannot_be_fetched_changes_nothing(
    repository: Path,
    tmp_path: Path,
    answer: Callable[[bytes], httpx.Response],
    message: str,
) -> None:
    live = _statistics(tmp_path / "host", (*_PAST, _NEXT))
    before = _files(repository)
    client, _ = _publisher(_NEXT, answer=answer)

    with pytest.raises(CopyError, match=message):
        _ = script.copy_live_statistics(live, repository / "data/archive", client)

    assert _files(repository) == before


@pytest.mark.parametrize("changed", ["extract", "rows"])
def test_a_live_pin_this_code_cannot_repeat_leaves_the_manifests_alone(
    repository: Path, tmp_path: Path, changed: str
) -> None:
    live = _statistics(tmp_path / "host", (*_PAST, _NEXT))
    newest = live.reports[-1]
    other: MonthlyReport = (
        newest.model_copy(
            update={"extract": newest.extract.model_copy(update={"sha256": "e" * 64})}
        )
        if changed == "extract"
        else newest.model_copy(update={"group_rows": newest.group_rows + 1})
    )
    live = live.model_copy(update={"reports": (*live.reports[:-1], other)})
    before = _files(repository / "manifests")
    client, _ = _publisher(_NEXT)

    message = "differs from the live one" if changed == "extract" else "is refused"
    with pytest.raises(CopyError, match=f"2026-09 {message}"):
        _ = script.copy_live_statistics(live, repository / "data/archive", client)

    assert _files(repository / "manifests") == before


def test_a_damaged_local_report_is_refused(repository: Path, tmp_path: Path) -> None:
    live = _statistics(tmp_path / "host", _PAST)
    path = repository / "data/archive/blobs/sha256" / live.reports[0].sha256
    _ = path.write_bytes(path.read_bytes().swapcase())
    client, _ = _publisher()

    with pytest.raises(CopyError, match="2026-06 is refused"):
        _ = script.copy_live_statistics(live, repository / "data/archive", client)


@pytest.mark.parametrize("statistics", [None, {"reports": []}])
def test_the_script_only_inspects_the_host_and_stops_without_live_reports(
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    statistics: Json | None,
) -> None:
    calls: list[str] = []

    class Host:
        def call(self, command: str, _params: Json) -> Json:
            calls.append(command)
            return {"live_statistics": statistics}

    monkeypatch.setattr(script, "Host", Host)
    monkeypatch.setattr("sys.argv", ["copy_live_statistics"])
    before = _files(repository)

    with pytest.raises(SystemExit) as stopped:
        script.main()

    assert stopped.value.code == 1
    assert "monthly JGP reports" in capsys.readouterr().err
    assert calls == ["inspect"]
    assert _files(repository) == before


def test_inspect_prints_each_live_report_as_its_month_and_digest(
    tmp_path: Path,
) -> None:
    live = _statistics(tmp_path, _PAST)
    state: Json = {
        "live": {},
        "live_statistics": cast(Json, live.model_dump(mode="json")),
    }

    printed = deploy_validation.inspected(state)

    assert printed == {
        "live": {},
        "live_statistics": {
            "release_id": live.release_id,
            "reports": {pin.month: pin.sha256 for pin in live.reports},
        },
    }
    nothing: Json = {"live": {}, "live_statistics": None}
    assert deploy_validation.inspected(nothing) == nothing
    damaged: Json = {"live": {}, "live_statistics": {"reports": "damaged"}}
    assert deploy_validation.inspected(damaged) == damaged
