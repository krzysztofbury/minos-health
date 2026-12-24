import gzip
import json
import time
from pathlib import Path
from typing import cast

import httpx
import pytest

from minos.ingest.watchers.dane_gov.client import (
    LISTING_URL,
    DaneGovRetryableError,
    DaneGovSourceError,
    ReportsResponse,
    create_dane_gov_client,
    fetch_newest_report,
)
from minos.ingest.watchers.worker_proxy import WorkerProxy

# The live answer captured on 2026-11-01.
CAPTURED = (
    Path(__file__).parents[1] / "fixtures/dane_gov/resources-2581.json"
).read_bytes()
SEARCH_FAILED = (
    Path(__file__).parents[1] / "fixtures/dane_gov/search-failed-400.json"
).read_bytes()
MEDIA = {"content-type": "application/vnd.api+json"}
RENAMED = "https://api.dane.gov.pl/media/resources/20261120/raport_JGP_2026_9.xml"

type Resources = list[dict[str, dict[str, object]]]


def _no_sleep(_seconds: float) -> None:
    return None


def _fetch(response: httpx.Response) -> ReportsResponse:
    transport = httpx.MockTransport(lambda _request: response)
    with create_dane_gov_client(transport=transport) as client:
        return fetch_newest_report(client)


def _answer(body: bytes) -> ReportsResponse:
    return _fetch(httpx.Response(200, content=body, headers=MEDIA))


def _listing(count: int | None = None) -> dict[str, object]:
    payload = cast(dict[str, object], json.loads(CAPTURED))
    if count is not None:
        cast(dict[str, object], payload["meta"])["count"] = count
    return payload


def _data(listing: dict[str, object]) -> Resources:
    return cast(Resources, listing["data"])


def test_the_newest_report_comes_from_the_listing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    answer = _answer(CAPTURED)
    assert (answer.report.month, answer.report.resource_id) == ("2026-08", 2834329)
    assert answer.report.published_date == "2026-10-20"
    assert answer.report.size_bytes == 57567445
    assert answer.report.source_url.endswith("raport_SZP_i_kardiologia_2026_8.xml")
    assert answer.unrecognized == ()
    assert answer.body == CAPTURED


def test_republished_old_reports_do_not_hide_the_newest_month() -> None:
    listing = _listing(count=20)
    data = _data(listing)
    data.reverse()
    for resource in data[:-1]:
        resource["attributes"]["data_date"] = "2026-10-31"
    answer = _answer(json.dumps(listing).encode())
    assert answer.report.month == "2026-08"


def test_newest_report_pushed_off_page_1_is_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    page1 = _listing(count=21)
    for resource in _data(page1):
        resource["attributes"]["data_date"] = "2026-10-31"
    page2 = _listing(count=21)
    report = cast(dict[str, object], _data(page2)[0])
    report["id"] = "9999001"
    attributes = cast(dict[str, object], report["attributes"])
    attributes["data_date"] = "2026-10-20"
    attributes["link"] = (
        "https://api.dane.gov.pl/media/resources/20261020/"
        "raport_SZP_i_kardiologia_2026_9.xml"
    )
    page2["data"] = [report]
    bodies = {
        LISTING_URL: json.dumps(page1).encode(),
        f"{LISTING_URL}&page=2": json.dumps(page2).encode(),
    }
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=bodies[str(request.url)], headers=MEDIA)

    with create_dane_gov_client(transport=httpx.MockTransport(handler)) as client:
        answer = fetch_newest_report(client)

    assert seen == [LISTING_URL, f"{LISTING_URL}&page=2"]
    assert (answer.report.month, answer.report.resource_id) == ("2026-09", 9999001)
    assert answer.body == bodies[f"{LISTING_URL}&page=2"]


def test_listing_page_limit_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    page = json.dumps(_listing(count=400)).encode()
    seen: list[httpx.Request] = []
    answer = _proxied(httpx.Response(200, content=page, headers=WORKER_MEDIA), seen)
    assert len(seen) == 20
    assert str(seen[-1].url) == (
        WORKER + "/1.4/datasets/2581/resources?per_page=20&sort=-data_date&page=20"
    )
    assert answer.report.month == "2026-08"

    with pytest.raises(DaneGovSourceError):
        _ = _answer(json.dumps(_listing(count=401)).encode())


def test_empty_first_page_is_refused_and_empty_later_page_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    empty_first = _listing(count=21)
    empty_first["data"] = []
    valid_second = _listing(count=21)
    first_bodies = {
        LISTING_URL: json.dumps(empty_first).encode(),
        f"{LISTING_URL}&page=2": json.dumps(valid_second).encode(),
    }
    with (
        create_dane_gov_client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(
                    200, content=first_bodies[str(request.url)], headers=MEDIA
                )
            )
        ) as client,
        pytest.raises(DaneGovSourceError),
    ):
        _ = fetch_newest_report(client)

    full_first = _listing(count=41)
    empty_second = _listing(count=41)
    empty_second["data"] = []
    seen: list[str] = []

    def stop_handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if str(request.url) == LISTING_URL:
            return httpx.Response(
                200, content=json.dumps(full_first).encode(), headers=MEDIA
            )
        if str(request.url) == f"{LISTING_URL}&page=2":
            return httpx.Response(
                200, content=json.dumps(empty_second).encode(), headers=MEDIA
            )
        return httpx.Response(404)

    with create_dane_gov_client(transport=httpx.MockTransport(stop_handler)) as client:
        answer = fetch_newest_report(client)

    assert seen == [LISTING_URL, f"{LISTING_URL}&page=2"]
    assert answer.report.month == "2026-08"


def test_unrecognized_resources_are_collected_and_deduplicated_across_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    page1 = _listing(count=21)
    shared = dict(_data(page1)[0])
    shared_attrs = dict(shared["attributes"])
    shared_attrs["link"] = RENAMED
    shared["attributes"] = shared_attrs
    shared_copy = cast(dict[str, object], dict(shared))
    shared_copy["id"] = "9999002"
    _data(page1)[-1] = cast(dict[str, dict[str, object]], shared_copy)

    page2 = _listing(count=21)
    page2_only = cast(dict[str, object], dict(shared))
    page2_only["id"] = "9999003"
    page2["data"] = [shared_copy, page2_only]
    bodies = {
        LISTING_URL: json.dumps(page1).encode(),
        f"{LISTING_URL}&page=2": json.dumps(page2).encode(),
    }

    with create_dane_gov_client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, content=bodies[str(request.url)], headers=MEDIA
            )
        )
    ) as client:
        answer = fetch_newest_report(client)

    assert answer.report.month == "2026-08"
    assert answer.unrecognized == (9999002, 9999003)


@pytest.mark.parametrize(
    ("status", "error"),
    [(503, DaneGovRetryableError), (404, DaneGovSourceError)],
)
def test_later_page_failure_does_not_return_partial_listing(
    monkeypatch: pytest.MonkeyPatch, status: int, error: type[Exception]
) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    page1 = json.dumps(_listing(count=21)).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == LISTING_URL:
            return httpx.Response(200, content=page1, headers=MEDIA)
        return httpx.Response(status)

    with (
        create_dane_gov_client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(error),
    ):
        _ = fetch_newest_report(client)


def test_a_renamed_newest_resource_is_reported_without_a_failure() -> None:
    listing = _listing(count=20)
    _data(listing)[0]["attributes"]["link"] = RENAMED
    answer = _answer(json.dumps(listing).encode())
    assert answer.report.month == "2026-07"
    assert answer.unrecognized == (2834329,)


def test_older_resources_with_other_names_are_history() -> None:
    listing = _listing(count=20)
    _data(listing)[-1]["attributes"]["link"] = RENAMED
    assert _answer(json.dumps(listing).encode()).unrecognized == ()


def _invalid(edit: str, value: object) -> bytes:
    listing = _listing(count=20)
    _data(listing)[0]["attributes"][edit] = value
    return json.dumps(listing).encode()


def _no_reports() -> bytes:
    listing = _listing(count=20)
    for resource in _data(listing):
        resource["attributes"]["link"] = RENAMED
    return json.dumps(listing).encode()


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(
            200, content=b"<html>Rejected</html>", headers={"content-type": "text/html"}
        ),
        httpx.Response(200, content=b"{}", headers=MEDIA),
        httpx.Response(200, content=b"not json", headers=MEDIA),
        httpx.Response(200, content=_no_reports(), headers=MEDIA),
        httpx.Response(200, content=_invalid("title", "a\u00adb"), headers=MEDIA),
        httpx.Response(200, content=_invalid("data_date", "2026-02-31"), headers=MEDIA),
        httpx.Response(200, content=b"x" * (256 * 1024 + 1), headers=MEDIA),
        httpx.Response(404),
    ],
    ids=[
        "html",
        "empty",
        "malformed",
        "no report",
        "control title",
        "impossible date",
        "oversize",
        "missing",
    ],
)
def test_a_listing_that_is_not_the_reviewed_shape_is_refused(
    response: httpx.Response,
) -> None:
    with pytest.raises(DaneGovSourceError):
        _ = _fetch(response)


def test_a_busy_api_is_retried_later(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    with pytest.raises(DaneGovRetryableError):
        _ = _fetch(httpx.Response(503))


@pytest.mark.parametrize("broken_page", [1, 2])
def test_a_broken_publisher_search_is_retried_and_a_recovery_is_read(
    monkeypatch: pytest.MonkeyPatch, broken_page: int
) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    failures = 2

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal failures
        page = cast(str, request.url.params.get("page", "1"))
        if page == str(broken_page) and failures:
            failures -= 1
            return httpx.Response(400, content=SEARCH_FAILED, headers=MEDIA)
        return httpx.Response(200, content=CAPTURED, headers=MEDIA)

    transport = httpx.MockTransport(handler)
    with create_dane_gov_client(transport=transport) as client:
        assert fetch_newest_report(client).report.month == "2026-08"
        failures = 3
        with pytest.raises(DaneGovRetryableError) as caught:
            _ = fetch_newest_report(client)
    assert failures == 0
    assert "shards" not in str(caught.value)


def _search_failed(**changes: object) -> bytes:
    document = cast(dict[str, list[dict[str, object]]], json.loads(SEARCH_FAILED))
    document["errors"][0].update(changes)
    return json.dumps(document).encode()


def _search_failed_times(count: int) -> bytes:
    document = cast(dict[str, list[object]], json.loads(SEARCH_FAILED))
    document["errors"] *= count
    return json.dumps(document).encode()


def test_the_broken_search_document_is_read_up_to_its_byte_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    for size, error in ((4096, DaneGovRetryableError), (4097, DaneGovSourceError)):
        body = SEARCH_FAILED.ljust(size)
        with pytest.raises(error):
            _ = _fetch(httpx.Response(400, content=body, headers=MEDIA))


@pytest.mark.parametrize(
    ("status", "body", "headers"),
    [
        (400, b"", {}),
        (400, b"", MEDIA),
        (400, b"not json", MEDIA),
        (400, b"{}", MEDIA),
        (400, _search_failed_times(0), MEDIA),
        (400, _search_failed_times(2), MEDIA),
        (400, _search_failed(detail="Niepoprawny rozmiar strony."), MEDIA),
        (400, _search_failed(detail="all shards failed: page"), MEDIA),
        (400, _search_failed(code="422_unprocessable_entity"), MEDIA),
        (400, _search_failed(status="422 Unprocessable Entity"), MEDIA),
        (400, SEARCH_FAILED, {"content-type": "text/html"}),
        (400, gzip.compress(SEARCH_FAILED), {**MEDIA, "content-encoding": "gzip"}),
        (403, SEARCH_FAILED, MEDIA),
        (422, SEARCH_FAILED, MEDIA),
        (200, SEARCH_FAILED, MEDIA),
    ],
    ids=[
        "empty",
        "empty json",
        "malformed",
        "no errors key",
        "no error",
        "two errors",
        "other detail",
        "longer detail",
        "other code",
        "other status text",
        "html type",
        "gzip",
        "forbidden",
        "unprocessable",
        "ok status",
    ],
)
def test_any_other_rejected_request_fails_at_once(
    status: int, body: bytes, headers: dict[str, str]
) -> None:
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(status, content=body, headers=headers)

    with (
        create_dane_gov_client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(DaneGovSourceError),
    ):
        _ = fetch_newest_report(client)
    assert attempts == 1


@pytest.mark.parametrize("status", [522, 524])
def test_cloudflare_timeout_statuses_are_retryable(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(status, headers={"x-minos-colo": "HEL"})

    with (
        create_dane_gov_client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(DaneGovRetryableError),
    ):
        _ = fetch_newest_report(client)
    assert attempts == 3
    assert sleeps == [0.5, 1.5]


def test_transient_page_failures_retry_and_succeed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    page1 = json.dumps(_listing(count=21)).encode()
    page2_payload = _listing(count=21)
    report = cast(dict[str, object], _data(page2_payload)[0])
    report["id"] = "9999004"
    attributes = cast(dict[str, object], report["attributes"])
    attributes["link"] = (
        "https://api.dane.gov.pl/media/resources/20261020/"
        "raport_SZP_i_kardiologia_2026_9.xml"
    )
    page2_payload["data"] = [report]
    page2 = json.dumps(page2_payload).encode()
    plan: dict[str, list[httpx.Response]] = {
        LISTING_URL: [
            httpx.Response(522),
            httpx.Response(200, content=page1, headers=MEDIA),
        ],
        f"{LISTING_URL}&page=2": [
            httpx.Response(504),
            httpx.Response(503),
            httpx.Response(200, content=page2, headers=MEDIA),
        ],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return plan[str(request.url)].pop(0)

    with create_dane_gov_client(transport=httpx.MockTransport(handler)) as client:
        answer = fetch_newest_report(client)

    assert (answer.report.month, answer.report.resource_id) == ("2026-09", 9999004)
    assert sleeps == [0.5, 0.5, 0.5, 1.5]


def test_source_error_does_not_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(404)

    with (
        create_dane_gov_client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(DaneGovSourceError),
    ):
        _ = fetch_newest_report(client)
    assert attempts == 1
    assert sleeps == []


def test_transport_error_retries_and_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    page1 = json.dumps(_listing(count=20)).encode()
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, content=page1, headers=MEDIA)

    with create_dane_gov_client(transport=httpx.MockTransport(handler)) as client:
        answer = fetch_newest_report(client)
    assert attempts == 3
    assert sleeps == [0.5, 1.5]
    assert answer.report.month == "2026-08"


def test_transport_error_exhausts_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ConnectTimeout("timed out", request=request)

    with (
        create_dane_gov_client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(httpx.ConnectTimeout),
    ):
        _ = fetch_newest_report(client)
    assert attempts == 3
    assert sleeps == [0.5, 1.5]


def test_inter_page_pacing_sleeps_before_each_later_page_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)
    one_page = json.dumps(_listing(count=20)).encode()
    _ = _answer(one_page)
    assert sleeps == []

    three_pages = json.dumps(_listing(count=41)).encode()
    _ = _answer(three_pages)
    assert sleeps == [0.5, 0.5]


def test_deadline_exhaustion_raises_retryable_without_oversleeping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [100.0]
    sleeps: list[float] = []

    def fake_monotonic() -> float:
        return now[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(time, "monotonic", fake_monotonic)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    page1 = json.dumps(_listing(count=41)).encode()
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        now[0] += 0.6
        return httpx.Response(200, content=page1, headers=MEDIA)

    with (
        create_dane_gov_client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(DaneGovRetryableError, match="deadline"),
    ):
        _ = fetch_newest_report(client, max_seconds=1.0)
    assert attempts == 1
    assert sleeps == []


def test_only_the_dane_gov_host_is_reached() -> None:
    transport = httpx.MockTransport(lambda _request: httpx.Response(200))
    with (
        create_dane_gov_client(transport=transport) as client,
        pytest.raises(DaneGovSourceError),
    ):
        _ = client.get("https://example.org/")


# The proxied mode (#349): the Worker answers the listing page requests from a
# Polish Cloudflare location.
WORKER = "https://dane-gov.worker.test"
KEY = "k" * 43
WORKER_MEDIA = {**MEDIA, "x-minos-colo": "WAW"}


def _proxied(
    response: httpx.Response, seen: list[httpx.Request] | None = None
) -> ReportsResponse:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return response

    transport = httpx.MockTransport(handler)
    with create_dane_gov_client(
        transport=transport, proxy=WorkerProxy(WORKER, KEY)
    ) as client:
        return fetch_newest_report(client)


def test_the_proxied_listing_carries_the_key_only_to_the_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    seen: list[httpx.Request] = []

    answer = _proxied(httpx.Response(200, content=CAPTURED, headers=WORKER_MEDIA), seen)

    assert [str(request.url) for request in seen] == [
        WORKER + "/1.4/datasets/2581/resources?per_page=20&sort=-data_date",
        *(
            WORKER
            + f"/1.4/datasets/2581/resources?per_page=20&sort=-data_date&page={n}"
            for n in range(2, 6)
        ),
    ]
    for request in seen:
        assert request.headers["x-minos-proxy-key"] == KEY
        assert request.headers["accept-encoding"] == "identity"
        assert "cookie" not in request.headers
    assert answer.proxy_colo == "WAW"
    assert answer.report.month == "2026-08"
    assert answer.body == CAPTURED
    assert "x-minos-colo" not in answer.headers
    assert _answer(CAPTURED).proxy_colo is None


@pytest.mark.parametrize(
    ("url", "headers"),
    [
        ("https://example.org/", {}),
        ("https://api.dane.gov.pl/1.4/datasets/2581/resources", {}),
        (WORKER + "/1.4/datasets/2581/resources?per_page=20&sort=-data_date", {}),
        (LISTING_URL.replace("https://", "http://"), {}),
        (LISTING_URL + "&page=0", {}),
        (LISTING_URL + "&page=21", {}),
        (LISTING_URL + "&page=2&x=1", {}),
        (LISTING_URL, {"cookie": "session=1"}),
        (LISTING_URL, {"x-minos-proxy-key": "caller"}),
    ],
    ids=[
        "other host",
        "other query",
        "worker url",
        "plain http",
        "page zero",
        "page past limit",
        "extra query",
        "cookie",
        "key",
    ],
)
def test_the_proxied_client_refuses_any_other_request(
    url: str, headers: dict[str, str]
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200)

    transport = httpx.MockTransport(handler)
    with (
        create_dane_gov_client(
            transport=transport, proxy=WorkerProxy(WORKER, KEY)
        ) as client,
        pytest.raises(DaneGovSourceError),
    ):
        _ = client.get(url, headers=headers)
    assert seen == []


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(504, headers={"x-minos-colo": "WAW"}), DaneGovRetryableError),
        (httpx.Response(522, headers={"x-minos-colo": "HEL"}), DaneGovRetryableError),
        (httpx.Response(522), DaneGovRetryableError),
        (httpx.Response(524, headers={"x-minos-colo": "HEL"}), DaneGovRetryableError),
        (httpx.Response(503, headers={"x-minos-colo": "HEL"}), DaneGovRetryableError),
        (httpx.Response(403), DaneGovSourceError),
        (httpx.Response(404), DaneGovSourceError),
        (httpx.Response(200, content=CAPTURED, headers=MEDIA), DaneGovSourceError),
        (
            httpx.Response(
                200, content=CAPTURED, headers={**MEDIA, "x-minos-colo": "waw\n"}
            ),
            DaneGovSourceError,
        ),
        (
            httpx.Response(
                200,
                content=gzip.compress(CAPTURED),
                headers={**WORKER_MEDIA, "content-encoding": "gzip"},
            ),
            DaneGovSourceError,
        ),
        (
            httpx.Response(
                200,
                content=b"<html>",
                headers={"content-type": "text/html", "x-minos-colo": "WAW"},
            ),
            DaneGovSourceError,
        ),
    ],
    ids=[
        "upstream timeout",
        "cloudflare 522 with colo",
        "cloudflare 522 without colo",
        "cloudflare 524",
        "outside poland",
        "wrong key",
        "wrong path",
        "no colo",
        "invalid colo",
        "gzip",
        "html",
    ],
)
def test_a_worker_answer_maps_to_the_existing_failure_classes(
    monkeypatch: pytest.MonkeyPatch,
    response: httpx.Response,
    error: type[Exception],
) -> None:
    monkeypatch.setattr(time, "sleep", _no_sleep)
    with pytest.raises(error):
        _ = _proxied(response)
