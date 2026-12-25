"""The watcher archives each monthly JGP report without risking its run (#365)."""

import hashlib
import json
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import httpx
import pytest

from minos.ingest.watchers.archive import BlobArchiveStorageError, StagedBlob
from minos.ingest.watchers.archive.filesystem import FilesystemBlobArchive
from minos.ingest.watchers.control import (
    BlobReceipt,
    ControlStore,
    SourceConfiguration,
)
from minos.ingest.watchers.dane_gov.client import (
    NewestReport,
    ReportFile,
    fetch_report,
)
from minos.ingest.watchers.orchestrator import WatcherOrchestrator
from minos.ingest.watchers.protocols import RetryableWatcherError
from tests.integration.test_baw_collection import (
    _nfz_articles,  # pyright: ignore[reportPrivateUsage]
    _nfz_site,  # pyright: ignore[reportPrivateUsage]
    _query,  # pyright: ignore[reportPrivateUsage]
    _setup,  # pyright: ignore[reportPrivateUsage]
)

DAY_MS = 86_400_000
LISTING = "/1.4/datasets/2581/resources"
type Answer = Callable[[bytes], httpx.Response]


def _content(month: str, version: str = "") -> bytes:
    return f"<report month={month!r} version={version!r}/>".encode()


def _path(month: str, day: str) -> str:
    year, number = month.split("-")
    return f"/media/resources/{day}/raport_SZP_i_kardiologia_{year}_{int(number)}.xml"


def _served(content: bytes) -> httpx.Response:
    return httpx.Response(200, content=content, headers={"content-type": "text/xml"})


@dataclass
class _Publisher:
    """dane.gov.pl with its reports; ``answers`` replaces the answer for a month."""

    reports: dict[str, bytes]
    modified: dict[str, str] = field(default_factory=dict)
    days: dict[str, str] = field(default_factory=dict)
    resource_ids: dict[str, str] = field(default_factory=dict)
    answers: dict[str, Answer] = field(default_factory=dict)
    downloads: list[str] = field(default_factory=list)
    listing_fails: bool = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == LISTING:
            if self.listing_fails:
                raise httpx.ConnectTimeout("timed out", request=request)
            return httpx.Response(
                200,
                json={
                    "meta": {"count": len(self.reports)},
                    "data": [
                        {
                            "id": self.resource_ids.get(month, month.replace("-", "")),
                            "attributes": {
                                "title": f"Raport {month}",
                                "data_date": "2026-12-01",
                                "modified": self.modified.get(month, "first"),
                                "link": "https://api.dane.gov.pl" + self.path(month),
                                "file_size": len(content),
                            },
                        }
                        for month, content in self.reports.items()
                    ],
                },
                headers={"content-type": "application/vnd.api+json"},
            )
        month = next(
            month for month in self.reports if request.url.path == self.path(month)
        )
        self.downloads.append(month)
        return self.answers.get(month, _served)(self.reports[month])

    def path(self, month: str) -> str:
        return _path(month, self.days.get(month, "20261201"))


@dataclass
class _Watcher:
    root: Path
    store: ControlStore
    orchestrator: WatcherOrchestrator
    database: Path
    publisher: _Publisher
    clock: list[int]

    def run(self) -> str:
        claim = self.store.claim_manual("nfz")
        _ = self.orchestrator.run_claim(claim, claim.retry_policy)
        return claim.identity.run_id

    def captures(self) -> dict[str, tuple[str, str] | None]:
        """Each listed month with the archived copy the public projection names."""
        projection = cast(
            dict[str, list[dict[str, object]]],
            json.loads(
                (
                    self.root / "public/nfz/current/api/v1/provenance/nfz.json"
                ).read_bytes()
            ),
        )
        found: dict[str, tuple[str, str] | None] = {}
        for entry in projection["entries"]:
            if entry["channel"] == "statistics":
                copy = cast(dict[str, str] | None, entry.get("capture"))
                found[cast(str, entry["month"])] = (
                    None if copy is None else (copy["sha256"], copy["captured_at"])
                )
        return found

    def archived(self, content: bytes) -> bool:
        digest = hashlib.sha256(content).hexdigest()
        path = self.root / "archive/blobs/sha256" / digest
        return path.exists() and path.read_bytes() == content

    def files(self) -> dict[str, str]:
        cursor = self.store.load_source_state("nfz").cursor
        return cast(dict[str, str], cursor.get("statistics_files", {}))

    def incidents(self) -> list[dict[str, object]]:
        return [
            cast(dict[str, object], json.loads(cast(str, details)))
            for (details,) in _query(
                self.database,
                "SELECT details_json FROM incidents WHERE incident_category = "
                + "'jgp_statistics_file_unavailable' ORDER BY rowid",
            )
        ]

    def kinds(self, run_id: str) -> set[object]:
        return {
            kind
            for (kind,) in _query(
                self.database,
                f"SELECT observation_kind FROM observations WHERE run_id = '{run_id}'",
            )
        }


@contextmanager
def _watcher(tmp_path: Path, *months: str) -> Generator[_Watcher]:
    publisher = _Publisher({month: _content(month) for month in months})
    clock = [0]
    store, orchestrator, _calls, database = _setup(
        tmp_path,
        nfz_transport=_nfz_site(_nfz_articles(), [""]),
        dane_gov_transport=httpx.MockTransport(publisher),
        nfz_now_ms=lambda: time.time_ns() // 1_000_000 + clock[0],
    )
    with store:
        yield _Watcher(tmp_path, store, orchestrator, database, publisher, clock)


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("minos.ingest.watchers.dane_gov.client.time.sleep", no_sleep)


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def test_the_two_newest_reports_are_archived_one_per_run_and_then_kept(
    tmp_path: Path,
) -> None:
    with _watcher(tmp_path, "2026-10", "2026-09", "2026-08") as watcher:
        first = watcher.run()
        assert watcher.publisher.downloads == ["2026-09"]
        assert "jgp_statistics_file" in watcher.kinds(first)
        assert watcher.captures()["2026-10"] is None

        _ = watcher.run()
        captured = watcher.captures()
        assert {month: copy and copy[0] for month, copy in captured.items()} == {
            "2026-09": _sha(_content("2026-09")),
            "2026-10": _sha(_content("2026-10")),
        }
        assert all(map(watcher.archived, map(_content, ("2026-09", "2026-10"))))
        assert not watcher.archived(_content("2026-08"))

        third = watcher.run()
        assert watcher.publisher.downloads == ["2026-09", "2026-10"]
        assert watcher.captures() == captured
        assert "jgp_statistics_file" not in watcher.kinds(third)
        assert watcher.incidents() == []
        assert _query(
            watcher.database,
            "SELECT source_identity, response_sha256 FROM observations "
            + "WHERE observation_kind = 'jgp_statistics_file' ORDER BY rowid",
        ) == [
            (
                "https://api.dane.gov.pl" + _path(month, "20261201"),
                _sha(_content(month)),
            )
            for month in ("2026-09", "2026-10")
        ]

        reports = watcher.publisher.reports
        watcher.publisher.reports = {"2026-11": _content("2026-11"), **reports}
        _ = watcher.run()
        assert watcher.publisher.downloads[2:] == ["2026-11"]
        assert set(watcher.files()) == {"2026-10", "2026-11"}
        assert watcher.captures()["2026-10"] == captured["2026-10"]


def test_a_replaced_report_is_captured_again_and_a_relisted_one_keeps_its_time(
    tmp_path: Path,
) -> None:
    with _watcher(tmp_path, "2026-10") as watcher:
        _ = watcher.run()
        first = watcher.captures()["2026-10"]
        assert first is not None

        watcher.publisher.modified["2026-10"] = "relisted"
        _ = watcher.run()
        assert watcher.publisher.downloads == ["2026-10"] * 2
        assert watcher.captures()["2026-10"] == first

        replaced = _content("2026-10", "replaced")
        watcher.publisher.reports["2026-10"] = replaced
        watcher.publisher.answers["2026-10"] = _busy
        _ = watcher.run()
        assert watcher.captures() == {"2026-10": None}
        watcher.publisher.answers.clear()
        _ = watcher.run()
        second = watcher.captures()["2026-10"]
        assert second is not None
        assert second[0] == _sha(replaced)
        assert second[1] > first[1]
        assert watcher.archived(_content("2026-10"))


@pytest.mark.parametrize(
    ("part", "value"),
    [("days", "20261215"), ("resource_ids", "999")],
    ids=["address", "resource ID"],
)
def test_a_report_listed_elsewhere_is_downloaded_again(
    tmp_path: Path, part: str, value: str
) -> None:
    with _watcher(tmp_path, "2026-10") as watcher:
        _ = watcher.run()
        first = watcher.captures()["2026-10"]

        cast(dict[str, str], getattr(watcher.publisher, part))["2026-10"] = value
        _ = watcher.run()

        assert watcher.publisher.downloads == ["2026-10"] * 2
        assert watcher.captures()["2026-10"] == first


def _cut_off(content: bytes) -> httpx.Response:
    def part() -> Iterator[bytes]:
        yield content[:10]
        raise httpx.RemoteProtocolError("peer closed connection")

    return httpx.Response(200, content=part(), headers={"content-type": "text/xml"})


def _too_short(content: bytes) -> httpx.Response:
    return _served(content[:-1])


def _too_long(content: bytes) -> httpx.Response:
    return _served(content + b" ")


def _missing(_content: bytes) -> httpx.Response:
    return httpx.Response(404)


def _busy(_content: bytes) -> httpx.Response:
    return httpx.Response(503)


def _timeout(_content: bytes) -> httpx.Response:
    raise httpx.ReadTimeout("timed out")


@pytest.mark.parametrize(
    ("answer", "error_class"),
    [
        (_too_short, "parse_error"),
        (_too_long, "parse_error"),
        (_cut_off, "connection_failed"),
        (_timeout, "timeout"),
        (_missing, "http_status"),
        (_busy, "http_status"),
    ],
    ids=["too short", "too long", "cut off", "timeout", "refused", "busy"],
)
def test_a_failed_download_changes_no_capture_and_loses_no_order(
    tmp_path: Path, answer: Answer, error_class: str
) -> None:
    with _watcher(tmp_path, "2026-10") as watcher:
        watcher.publisher.answers["2026-10"] = answer
        run_id = watcher.run()

        assert watcher.publisher.downloads == ["2026-10"]
        assert watcher.captures() == {"2026-10": None}
        assert set(watcher.files()) == {"failed", "unreachable_since"}
        assert {"nfz_order_detail", "nfz_signal_detail", "jgp_statistics_report"} <= (
            watcher.kinds(run_id)
        )
        assert "jgp_statistics_file" not in watcher.kinds(run_id)
        assert len(watcher.store.list_pending_baw_dispatches()) == 1
        assert [
            (item["month"], item["error_class"]) for item in watcher.incidents()
        ] == [("2026-10", error_class)]
        assert list((tmp_path / "nfz-staging").iterdir()) == []

        watcher.publisher.answers.clear()
        _ = watcher.run()
        assert watcher.captures()["2026-10"] is not None
        assert set(watcher.files()) == {"2026-10"}


@pytest.mark.parametrize(
    "error",
    [BlobArchiveStorageError("R2 is unavailable"), OSError(28, "No space left")],
    ids=["archive", "disk"],
)
def test_a_report_that_cannot_be_archived_loses_no_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    put = FilesystemBlobArchive.put

    def refuse_reports(archive: FilesystemBlobArchive, blob: StagedBlob) -> BlobReceipt:
        if blob.media_type == "text/xml" and blob.path.read_bytes() == _content(
            "2026-10"
        ):
            raise error
        return put(archive, blob)

    monkeypatch.setattr(FilesystemBlobArchive, "put", refuse_reports)
    with _watcher(tmp_path, "2026-10") as watcher:
        run_id = watcher.run()

        assert watcher.captures() == {"2026-10": None}
        assert "nfz_order_detail" in watcher.kinds(run_id)
        assert len(watcher.incidents()) == 1


def test_a_lasting_failure_repeats_its_incident_weekly_and_never_fails_the_run(
    tmp_path: Path,
) -> None:
    with _watcher(tmp_path, "2026-10") as watcher:
        watcher.publisher.answers["2026-10"] = _busy
        for days, incidents in ((-20, 1), (-14, 1), (-12, 2), (-6, 2), (-4, 3)):
            watcher.clock[0] = days * DAY_MS
            _ = watcher.run()
            assert len(watcher.incidents()) == incidents


def test_one_broken_report_does_not_keep_the_other_from_its_turn(
    tmp_path: Path,
) -> None:
    with _watcher(tmp_path, "2026-10", "2026-09") as watcher:
        watcher.publisher.answers["2026-09"] = _missing
        for _ in range(3):
            _ = watcher.run()

        assert watcher.publisher.downloads == ["2026-09", "2026-10", "2026-09"]
        assert watcher.captures()["2026-09"] is None
        assert watcher.captures()["2026-10"] is not None


def test_no_report_is_fetched_when_the_claim_is_almost_over(tmp_path: Path) -> None:
    with _watcher(tmp_path, "2026-10") as watcher:
        for deadline_s, downloads in ((205, []), (225, ["2026-10"])):
            _ = watcher.store.configure_source(
                SourceConfiguration(
                    "nfz", "nfz", {"operation_deadline_seconds": deadline_s}, True
                )
            )
            _ = watcher.run()
            assert watcher.publisher.downloads == downloads
            cursor = watcher.store.load_source_state("nfz").cursor
            assert ("statistics_files" in cursor) == bool(downloads)
        assert watcher.incidents() == []


def test_a_download_gets_only_the_time_the_claim_can_spare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[float] = []

    def timed(
        client: httpx.Client,
        report: NewestReport,
        write: Callable[[bytes], object],
        *,
        max_seconds: float,
    ) -> ReportFile:
        given.append(max_seconds)
        return fetch_report(client, report, write, max_seconds=max_seconds)

    monkeypatch.setattr("minos.ingest.watchers.nfz.collector.fetch_report", timed)
    with _watcher(tmp_path, "2026-10", "2026-09") as watcher:
        for claim_s in (600, 225):
            _ = watcher.store.configure_source(
                SourceConfiguration(
                    "nfz", "nfz", {"operation_deadline_seconds": claim_s}, True
                )
            )
            _ = watcher.run()

        roomy, short = given
        assert roomy == 240
        assert 30 <= short <= 45


def test_a_listing_that_went_back_a_month_keeps_the_captures(tmp_path: Path) -> None:
    with _watcher(tmp_path, "2026-10", "2026-09", "2026-08") as watcher:
        _ = watcher.run()
        _ = watcher.run()
        files = watcher.files()
        newest = watcher.publisher.reports.pop("2026-10")
        _ = watcher.run()
        assert watcher.files() == files
        assert watcher.captures()["2026-08"] is None

        watcher.publisher.reports["2026-10"] = newest
        _ = watcher.run()
        assert watcher.publisher.downloads == ["2026-09", "2026-10"]


def test_a_listing_outage_still_fails_the_run_after_its_grace(tmp_path: Path) -> None:
    with _watcher(tmp_path, "2026-10") as watcher:
        _ = watcher.run()
        captured = watcher.files()
        watcher.publisher.listing_fails = True
        watcher.clock[0] = -8 * DAY_MS
        _ = watcher.run()
        assert watcher.files() == captured
        watcher.clock[0] = 0
        with pytest.raises(RetryableWatcherError):
            _ = watcher.run()
