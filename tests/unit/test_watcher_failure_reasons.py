import json
import socket
import sqlite3
import ssl
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, cast, final
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from loguru import logger

from minos.cli.watcher_status import read_watcher_status
from minos.ingest.watchers.archive import (
    BlobArchiveError,
    BlobStagingArea,
    FilesystemBlobArchive,
)
from minos.ingest.watchers.config import WATCHER_SOURCE_CONFIGURATION_CODECS
from minos.ingest.watchers.control import (
    CommittedRun,
    ControlStore,
    ControlStoreError,
    RecoveryReceipt,
    RetryPolicy,
    SourceConfiguration,
)
from minos.ingest.watchers.czs.client import (
    CzsSourceError,
    CzsVersion,
    create_czs_client,
)
from minos.ingest.watchers.czs.display import fetch_display_version
from minos.ingest.watchers.dane_gov.client import (
    DaneGovSourceError,
    create_dane_gov_client,
    fetch_newest_report,
)
from minos.ingest.watchers.failure import (
    StepTraceScope,
    classify_failure,
    mark_step,
    note_rejected_response,
    transport_failure_details,
)
from minos.ingest.watchers.nfz.collector import NfzSourceCollector
from minos.ingest.watchers.nfz.discovery import create_nfz_client
from minos.ingest.watchers.orchestrator import WatcherOrchestrator
from minos.ingest.watchers.protocols import (
    CollectorRegistry,
    FailureReason,
    WatcherRuntimeError,
)
from minos.ingest.watchers.recovery import PublishedRecoveryImage, RecoveryClass
from minos.ingest.watchers.rsk.client import RskRefusedError
from minos.ingest.watchers.uptime_kuma import UptimeKumaClient, UptimeKumaTargets

if TYPE_CHECKING:
    from loguru import Message

_TOKEN = "A" * 32
_PRIVATE = ("szukaj", "?", "http:", "https:", ".pl/", "cookie", "secret", "zarzadzenia")


@final
class _Recovery:
    def publish_run(self, store: ControlStore, run: CommittedRun) -> RecoveryReceipt:
        _ = store, run
        raise AssertionError("a failed run publishes no recovery image")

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
class _Harness:
    def __init__(
        self,
        tmp_path: Path,
        listing: Callable[[httpx.Request], httpx.Response],
    ) -> None:
        self.kuma_messages: list[tuple[str, str]] = []
        self.logs: list[dict[str, object]] = []
        self.lines: list[str] = []
        self.database = tmp_path / "control.sqlite3"
        self.store = ControlStore.open(
            self.database,
            source_configuration_codecs=WATCHER_SOURCE_CONFIGURATION_CODECS,
        )
        _ = self.store.configure_source(SourceConfiguration("nfz", "nfz", {}, True))
        collectors = CollectorRegistry()
        collectors.register(
            "nfz",
            NfzSourceCollector(
                BlobStagingArea(tmp_path / "staging", maximum_size_bytes=1 << 20),
                nfz_client_factory=lambda: create_nfz_client(
                    transport=httpx.MockTransport(listing)
                ),
            ),
        )

        def kuma(request: httpx.Request) -> httpx.Response:
            query = parse_qs(urlsplit(str(request.url)).query)
            self.kuma_messages.append((query["status"][0], query["msg"][0]))
            return httpx.Response(200, json={"ok": True})

        self.kuma = UptimeKumaClient(
            UptimeKumaTargets({"nfz": _TOKEN}),
            transport=httpx.MockTransport(kuma),
        )
        self.orchestrator = WatcherOrchestrator(
            store=self.store,
            archive=FilesystemBlobArchive(tmp_path / "archive"),
            collectors=collectors,
            recovery_publisher=_Recovery(),
            heartbeat=self.kuma,
            sleep=lambda _seconds: None,
        )

    def run_failing(self) -> None:
        claim = self.store.claim_manual("nfz")

        def capture(message: Message) -> None:
            self.logs.append(dict(message.record["extra"]))
            self.lines.append(str(message).removesuffix("\n"))

        sink = logger.add(capture, level="ERROR")
        try:
            with pytest.raises(WatcherRuntimeError):
                _ = self.orchestrator.run_claim(claim, RetryPolicy(2, 0.01, 0.01))
        finally:
            logger.remove(sink)

    def incident_details(self) -> list[dict[str, object]]:
        with closing(sqlite3.connect(self.database)) as connection:
            rows = cast(
                list[tuple[str]],
                connection.execute(
                    "SELECT details_json FROM incidents ORDER BY created_at_ms, rowid"
                ).fetchall(),
            )
        return [cast(dict[str, object], json.loads(row[0])) for row in rows]

    def close(self) -> None:
        self.kuma.close()
        self.store.close()


def _timeout(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("read timed out", request=request)


def _refused(request: httpx.Request) -> httpx.Response:
    try:
        raise ConnectionRefusedError(111, "Connection refused")
    except ConnectionRefusedError as error:
        raise httpx.ConnectError("connection failed", request=request) from error


def _tls(request: httpx.Request) -> httpx.Response:
    try:
        raise ssl.SSLCertVerificationError(1, "certificate verify failed")
    except ssl.SSLError as error:
        raise httpx.ConnectError("connection failed", request=request) from error


def _status(code: int) -> Callable[[httpx.Request], httpx.Response]:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(code, content=b"secret body")

    return handler


def _malformed(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200, content=b'{"secret": true}', headers={"content-type": "application/json"}
    )


@pytest.mark.parametrize(
    ("listing", "error_class", "http_status", "attempts", "description"),
    [
        (_timeout, "timeout", None, 2, "timeout"),
        (_refused, "connection_refused", None, 2, "connection refused"),
        (_tls, "tls", None, 2, "TLS"),
        (_status(503), "http_status", 503, 2, "HTTP 503"),
        (_status(404), "http_status", 404, 1, "HTTP 404"),
        (_malformed, "parse_error", None, 1, "parse error"),
    ],
    ids=["timeout", "refused", "tls", "http_503", "http_404", "malformed"],
)
def test_failed_run_names_step_class_and_attempt_everywhere(
    tmp_path: Path,
    listing: Callable[[httpx.Request], httpx.Response],
    error_class: str,
    http_status: int | None,
    attempts: int,
    description: str,
) -> None:
    harness = _Harness(tmp_path, listing)
    try:
        harness.run_failing()

        host = None if error_class == "parse_error" else "www.nfz.gov.pl"
        reason = {
            "phase": "collect",
            "step": "nfz:listing",
            "error_class": error_class,
            "http_status": http_status,
            "host": host,
            "attempt": attempts,
            "max_attempts": 2,
        }
        assert harness.incident_details() == [reason]
        failed_logs = [
            log for log in harness.logs if log["event"] == "watcher_run_failed"
        ]
        assert len(failed_logs) == 1
        assert {key: failed_logs[0][key] for key in reason} == reason
        [line] = harness.lines
        assert line.endswith(
            f" - Watcher run failed: source_id=nfz run_id={failed_logs[0]['run_id']} "
            + f"phase=collect step=nfz:listing error_class={error_class} "
            + f"http_status={http_status or '-'} host={host or '-'} "
            + f"attempt={attempts}/2"
        )
        assert len(line) <= 400
        assert str(tmp_path) not in line
        message = f"collect failed: nfz:listing {description}, attempt {attempts}/2"
        assert harness.kuma_messages == [("down", message)]
        snapshot = read_watcher_status(harness.database, "nfz")
        source = cast(list[dict[str, object]], snapshot["sources"])[0]
        failure = cast(dict[str, object], source["latest_failure"])
        assert {key: failure[key] for key in reason} == reason
        assert failure["error_category"] in ("collection_failure", "source_drift")
        assert cast(dict[str, object], source["open_outage"])["failed_runs"] == 1
        serialized = json.dumps(
            [harness.lines, harness.logs, harness.kuma_messages, failure]
        )
        for private in _PRIVATE:
            assert private not in serialized
    finally:
        harness.close()


def test_open_outage_counts_failed_runs_since_the_first_failure(
    tmp_path: Path,
) -> None:
    harness = _Harness(tmp_path, _status(503))
    try:
        harness.run_failing()
        first = read_watcher_status(harness.database, "nfz")
        first_source = cast(list[dict[str, object]], first["sources"])[0]
        began_at = cast(dict[str, object], first_source["latest_failure"])["started_at"]
        harness.run_failing()

        snapshot = read_watcher_status(harness.database, "nfz")
        source = cast(list[dict[str, object]], snapshot["sources"])[0]
        assert source["open_outage"] == {"began_at": began_at, "failed_runs": 2}
        assert source["latest_successful_run"] is None
    finally:
        harness.close()


def test_status_has_no_outage_before_any_failure(tmp_path: Path) -> None:
    harness = _Harness(tmp_path, _status(503))
    try:
        snapshot = read_watcher_status(harness.database, "nfz")
        source = cast(list[dict[str, object]], snapshot["sources"])[0]
        assert source["latest_failure"] is None
        assert source["open_outage"] is None
    finally:
        harness.close()


@pytest.fixture
def closed_port() -> Iterator[int]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    port = cast(tuple[str, int], listener.getsockname())[1]
    listener.close()
    yield port


@pytest.fixture
def plain_tcp_port() -> Iterator[int]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = cast(tuple[str, int], listener.getsockname())[1]

    def answer_in_plain_text() -> None:
        try:
            connection = listener.accept()[0]
        except OSError:
            return
        with connection:
            _ = connection.recv(4096)
            connection.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")

    worker = threading.Thread(target=answer_in_plain_text, daemon=True)
    worker.start()
    yield port
    listener.close()
    worker.join(timeout=5)


def _real_failure(url: str) -> BaseException:
    trace = StepTraceScope()
    try:
        mark_step("nfz:listing")
        with httpx.Client(trust_env=False, timeout=5.0) as client:
            try:
                _ = client.get(url)
            except httpx.TransportError as error:
                try:
                    raise WatcherRuntimeError("transient failure") from None
                except WatcherRuntimeError as wrapped:
                    return wrapped
                finally:
                    _ = error
        raise AssertionError("the request was expected to fail")
    finally:
        trace.close()


def _reason_for(error: BaseException) -> FailureReason:
    return classify_failure(
        error,
        phase="collect",
        trace=None,
        source_id="nfz",
        attempt=1,
        max_attempts=1,
    )


def test_real_refused_connection_is_named_through_a_suppressed_context(
    closed_port: int,
) -> None:
    reason = _reason_for(_real_failure(f"http://127.0.0.1:{closed_port}/x?k=v"))

    assert (reason.error_class, reason.host) == ("connection_refused", "127.0.0.1")


def test_real_tls_handshake_failure_is_named_tls(plain_tcp_port: int) -> None:
    reason = _reason_for(_real_failure(f"https://127.0.0.1:{plain_tcp_port}/x"))

    assert reason.error_class == "tls"


@pytest.mark.parametrize(
    "step",
    ["", "nfz", "nfz:", "NFZ:listing", "nfz:list ing", "nfz:a/b", "x" * 33 + ":a"],
)
def test_step_labels_outside_the_fixed_shape_are_rejected(step: str) -> None:
    with pytest.raises(ValueError, match="step label"):
        mark_step(step)


def test_kuma_falls_back_to_the_category_for_a_summary_outside_the_fixed_shape() -> (
    None
):
    sent: list[str] = []

    def kuma(request: httpx.Request) -> httpx.Response:
        sent.append(parse_qs(urlsplit(str(request.url)).query)["msg"][0])
        return httpx.Response(200, json={"ok": True})

    reason = FailureReason(
        "collect", "nfz:listing", "http_status", 503, "evil.example", 1, 1
    )
    hostile = FailureReason(
        "collect\nToken: x", "nfz:listing", "timeout", None, None, 1, 1
    )
    with UptimeKumaClient(
        UptimeKumaTargets({"nfz": _TOKEN}), transport=httpx.MockTransport(kuma)
    ) as client:
        client.failure("nfz", "collection_failure", reason)
        client.failure("nfz", "collection_failure", hostile)

    assert sent == [
        "collect failed: nfz:listing HTTP 503, attempt 1/1",
        "failed: collection_failure",
    ]


_DANE_GOV_LISTING = (
    Path(__file__).parents[1] / "fixtures/dane_gov/resources-2581.json"
).read_bytes()


def _no_sleep(_seconds: float) -> None:
    return None


def _dane_gov_after_a_503(
    monkeypatch: pytest.MonkeyPatch, retry: httpx.Response
) -> tuple[StepTraceScope, BaseException | None]:
    monkeypatch.setattr("minos.ingest.watchers.dane_gov.client.time.sleep", _no_sleep)
    answers = iter([httpx.Response(503)])

    def answer(_request: httpx.Request) -> httpx.Response:
        return next(answers, retry)

    trace = StepTraceScope()
    mark_step("nfz:dane_gov_listing")
    try:
        with create_dane_gov_client(transport=httpx.MockTransport(answer)) as client:
            _ = fetch_newest_report(client)
    except DaneGovSourceError as error:
        return trace, error
    return trace, None


def _classify(error: BaseException, phase: str, trace: StepTraceScope) -> FailureReason:
    return classify_failure(
        error, phase=phase, trace=trace, source_id="nfz", attempt=1, max_attempts=3
    )


def test_an_html_page_is_reported_as_a_refusal_and_names_only_the_host() -> None:
    trace = StepTraceScope()
    try:
        mark_step("rsk:role_catalog")
        reason = _classify(RskRefusedError("an HTML page"), "collect", trace)
        details = transport_failure_details(RskRefusedError("an HTML page"))
    finally:
        trace.close()

    assert reason.summary() == (
        "collect failed: rsk:role_catalog refused (HTML page), attempt 1/3"
    )
    assert details == {
        "error_class": "source_refused",
        "http_status": None,
        "host": "rsk3.ezdrowie.gov.pl",
    }


def test_a_retried_503_does_not_name_the_later_parse_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trace, error = _dane_gov_after_a_503(
        monkeypatch,
        httpx.Response(200, content=b"<html/>", headers={"content-type": "text/html"}),
    )
    try:
        assert error is not None
        reason = _classify(error, "collect", trace)
        details = transport_failure_details(error)
    finally:
        trace.close()

    assert (reason.step, reason.error_class, reason.http_status) == (
        "nfz:dane_gov_listing",
        "parse_error",
        None,
    )
    assert (details["error_class"], details["http_status"]) == ("parse_error", None)


@pytest.mark.parametrize(
    ("phase", "error", "expected"),
    [
        ("commit", ControlStoreError("x"), "state"),
        ("archive", BlobArchiveError("x"), "archive"),
    ],
)
def test_a_retried_503_does_not_name_a_later_state_or_archive_failure(
    monkeypatch: pytest.MonkeyPatch,
    phase: str,
    error: BaseException,
    expected: str,
) -> None:
    listing = httpx.Response(
        200,
        content=_DANE_GOV_LISTING,
        headers={"content-type": "application/vnd.api+json"},
    )
    trace, collect_error = _dane_gov_after_a_503(monkeypatch, listing)
    try:
        assert collect_error is None
        reason = _classify(error, phase, trace)
    finally:
        trace.close()

    assert (reason.error_class, reason.http_status) == (expected, None)


def test_a_tolerated_rejection_still_in_the_trace_does_not_rename_a_commit_failure() -> (
    None
):
    trace = StepTraceScope()
    try:
        mark_step("nfz:jgp_file")
        note_rejected_response(
            httpx.Response(404, request=httpx.Request("GET", "https://x.example/"))
        )
        reason = _classify(ControlStoreError("x"), "commit", trace)
    finally:
        trace.close()

    assert (reason.error_class, reason.http_status, reason.host) == (
        "state",
        None,
        None,
    )


@pytest.mark.parametrize("status", [503, 404])
def test_a_rejected_modtar_display_redirect_is_named_by_its_http_status(
    status: int,
) -> None:
    version = CzsVersion("MODTAR", 104, "2026-11-02T12:35:12", 2026, "SZP")

    def answer(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    trace = StepTraceScope()
    try:
        mark_step("nfz:czs_display")
        with create_czs_client(transport=httpx.MockTransport(answer)) as client:
            with pytest.raises(CzsSourceError) as raised:
                _ = fetch_display_version(client, version)
        reason = _classify(raised.value, "collect", trace)
    finally:
        trace.close()

    assert (reason.step, reason.error_class, reason.http_status, reason.host) == (
        "nfz:czs_display",
        "http_status",
        status,
        "slowniki.nfz.gov.pl",
    )
