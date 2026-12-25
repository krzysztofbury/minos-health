"""Read-only bounded dane.gov.pl reads of NFZ's monthly JGP reports (#283, #365).

Every page of the listing is read, because NFZ republication rewrites
`data_date` on old reports and sorts them first, which can push a new month off
page 1 (#369). A report is only copied, never parsed: its bytes go to the
caller as they arrive and must have exactly the listed size.

Since 2026-11-10 dane.gov.pl answers only Polish source addresses (#344). In
production it is read through the `minos-dane-gov` Cloudflare Worker (#349),
which answers only these listing pages and report files from a Polish location.
"""

import re
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from typing import ClassVar, Literal, cast, final, override

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from minos.ingest.jgp_statistics_manifest import MAX_REPORT_BYTES, report_month
from minos.ingest.watchers.failure import note_rejected_response
from minos.ingest.watchers.nfz.public_models import Day, Text
from minos.ingest.watchers.worker_proxy import PROXY_KEY_HEADER, WorkerProxy

_HOST = "api.dane.gov.pl"
# Why: 400 resources gives ~25 years of monthly reports; the Worker allows the same pages.
_PAGE = 20
MAX_PAGES = 20
LISTING_URL = (
    f"https://{_HOST}/1.4/datasets/2581/resources?per_page={_PAGE}&sort=-data_date"
)
_MAX_BYTES = 256 * 1024
_MAX_ERROR_BYTES = 4096
PROXY_COLO_HEADER = "x-minos-colo"
# The Worker aborts its upstream call after 20 s and answers 504; the client
# waits longer so that answer, not a client timeout, ends a slow call.
_READ_TIMEOUT_S = 30.0
_RETRYABLE_STATUSES = frozenset((408, 429, 500, 502, 503, 504, 522, 524))
_RETRY_DELAYS_SECONDS: tuple[float, ...] = (0.5, 1.5)
_PAGE_DELAY_SECONDS = 0.5
_JSON_MEDIA_TYPES = frozenset(("application/json", "application/vnd.api+json"))
_REPORT_MEDIA_TYPES = frozenset(("text/xml", "application/xml"))
_COLO = re.compile(r"[A-Z]{3}")
_COLO_EXTENSION = "minos_dane_gov_colo"


class DaneGovSourceError(ValueError):
    """The dane.gov.pl answer is not the expected report listing."""


class DaneGovRetryableError(RuntimeError):
    """The dane.gov.pl API is temporarily unavailable."""


class _Attributes(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", strict=True)
    title: Text
    data_date: Day
    modified: str = Field(min_length=1, max_length=64)
    link: str = Field(min_length=1, max_length=1024)
    file_size: int | None = Field(default=None, ge=1, le=1_073_741_824)


class _Resource(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", strict=True)
    id: str = Field(pattern=r"^[1-9][0-9]{0,8}$")
    attributes: _Attributes


class _Meta(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", strict=True)
    count: int = Field(ge=1, le=1_000_000)


class _Listing(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", strict=True)
    meta: _Meta
    data: list[_Resource] = Field(max_length=_PAGE)


class _SearchFailure(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", strict=True)
    status: Literal["400 Bad Request"]
    code: Literal["400_bad_request"]
    detail: Literal["all shards failed"]


class _SearchFailureDocument(BaseModel):
    """The publisher's own answer while the search behind the listing is broken."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="ignore", strict=True)
    errors: tuple[_SearchFailure]


def listing_url(page: int) -> str:
    """Page 1 keeps the URL the watcher has always read; later pages add `page`."""
    if not 1 <= page <= MAX_PAGES:
        raise ValueError("dane.gov.pl listing page is out of range")
    return LISTING_URL if page == 1 else f"{LISTING_URL}&page={page}"


_LISTING_URLS = frozenset(listing_url(page) for page in range(1, MAX_PAGES + 1))


@dataclass(frozen=True, slots=True)
class NewestReport:
    month: str
    resource_id: int
    source_url: str
    published_date: str
    title: str
    size_bytes: int
    modified: str


@dataclass(frozen=True, slots=True)
class ListedReport:
    """One report and the listing page that names it."""

    body: bytes
    headers: dict[str, str]
    report: NewestReport
    # The Cloudflare location that ran the Worker, or None for a direct read.
    proxy_colo: str | None


@dataclass(frozen=True, slots=True)
class ReportsResponse(ListedReport):
    # Resources at least as new as the report that are not named like one: a
    # rename that would otherwise look like a quiet listing.
    unrecognized: tuple[int, ...]
    earlier: ListedReport | None


@dataclass(frozen=True, slots=True)
class ReportFile:
    headers: dict[str, str]
    proxy_colo: str | None


@final
class _AnonymousTransport(httpx.BaseTransport):
    def __init__(self, wrapped: httpx.BaseTransport) -> None:
        self._wrapped = wrapped

    @override
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.url.scheme != "https" or request.url.host != _HOST:
            raise DaneGovSourceError("dane.gov.pl host is not allowlisted")
        if "cookie" in request.headers or "authorization" in request.headers:
            raise DaneGovSourceError("dane.gov.pl request must be anonymous")
        response = self._wrapped.handle_request(request)
        if "set-cookie" in response.headers:
            del response.headers["set-cookie"]
        return response

    @override
    def close(self) -> None:
        self._wrapped.close()


@final
class _ProxiedTransport(httpx.BaseTransport):
    """Send the canonical listing and report requests to the Worker, never elsewhere.

    The caller still names the canonical dane.gov.pl URL; only this transport
    knows the Worker origin and key, so neither can reach another host, a
    redirect or an error message.
    """

    def __init__(self, wrapped: httpx.BaseTransport, proxy: WorkerProxy) -> None:
        self._wrapped = wrapped
        self._proxy = proxy

    @override
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method != "GET" or (
            url not in _LISTING_URLS and report_month(url) is None
        ):
            raise DaneGovSourceError("dane.gov.pl request is not allowlisted")
        if any(
            name in request.headers
            for name in ("cookie", "authorization", PROXY_KEY_HEADER)
        ):
            raise DaneGovSourceError("dane.gov.pl request must be anonymous")
        headers = httpx.Headers(request.headers)
        del headers["host"]
        headers[PROXY_KEY_HEADER] = self._proxy.key
        forwarded = httpx.Request(
            "GET",
            self._proxy.origin + request.url.raw_path.decode("ascii"),
            headers=headers,
            extensions=request.extensions,
        )
        if (
            forwarded.url.scheme != "https"
            or f"https://{forwarded.url.netloc.decode('ascii')}" != self._proxy.origin
        ):
            raise DaneGovSourceError("dane.gov.pl proxy is not allowlisted")
        response = self._wrapped.handle_request(forwarded)
        if "set-cookie" in response.headers:
            del response.headers["set-cookie"]
        colo = cast(str | None, response.headers.get(PROXY_COLO_HEADER))
        if response.status_code == 200:
            if colo is None or _COLO.fullmatch(colo) is None:
                response.close()
                raise DaneGovSourceError("dane.gov.pl proxy location is missing")
            response.extensions[_COLO_EXTENSION] = colo
        return response

    @override
    def close(self) -> None:
        self._wrapped.close()


def create_dane_gov_client(
    *,
    transport: httpx.BaseTransport | None = None,
    proxy: WorkerProxy | None = None,
) -> httpx.Client:
    wrapped = (
        transport if transport is not None else httpx.HTTPTransport(trust_env=False)
    )
    return httpx.Client(
        trust_env=False,
        follow_redirects=False,
        timeout=httpx.Timeout(_READ_TIMEOUT_S, connect=5.0),
        headers={
            "Accept": "application/vnd.api+json",
            "Accept-Encoding": "identity",
            "User-Agent": "minos-health/0.0.1 dane-gov-watcher",
        },
        transport=_AnonymousTransport(wrapped)
        if proxy is None
        else _ProxiedTransport(wrapped, proxy),
    )


def _newest(
    pages: list[tuple[bytes, dict[str, str], str | None, _Listing]],
) -> ReportsResponse:
    months: dict[str, ListedReport] = {}
    known: set[int] = set()
    resources: list[_Resource] = []
    for body, headers, colo, listing in pages:
        for resource in listing.data:
            resources.append(resource)
            attributes = resource.attributes
            month = report_month(attributes.link)
            if month is not None and attributes.file_size is not None:
                known.add(int(resource.id))
                report = NewestReport(
                    month,
                    int(resource.id),
                    attributes.link,
                    attributes.data_date,
                    attributes.title,
                    attributes.file_size,
                    attributes.modified,
                )
                _ = months.setdefault(month, ListedReport(body, headers, report, colo))
    if not months:
        raise DaneGovSourceError("dane.gov.pl listing has no monthly report")
    newest, *older = (months[month] for month in sorted(months, reverse=True))
    unrecognized = tuple(
        dict.fromkeys(
            int(resource.id)
            for resource in resources
            if int(resource.id) not in known
            and resource.attributes.data_date >= newest.report.published_date
        )
    )
    return ReportsResponse(
        newest.body,
        newest.headers,
        newest.report,
        newest.proxy_colo,
        unrecognized,
        older[0] if older else None,
    )


def _remaining(deadline: float | None) -> float | None:
    if deadline is None:
        return None
    left = deadline - time.monotonic()
    if left <= 0:
        raise DaneGovRetryableError("dane.gov.pl request exceeded its deadline")
    return left


def _sleep_within(seconds: float, deadline: float | None) -> None:
    if deadline is not None and time.monotonic() + seconds >= deadline:
        raise DaneGovRetryableError("dane.gov.pl request exceeded its deadline")
    time.sleep(seconds)


def _require_media(
    response: httpx.Response, allowed: frozenset[str], error: str
) -> None:
    media = cast(str, response.headers.get("content-type", ""))
    if media.split(";", 1)[0].strip().lower() not in allowed:
        raise DaneGovSourceError(error)
    if (
        cast(str, response.headers.get("content-encoding", "identity")).lower()
        != "identity"
    ):
        raise DaneGovSourceError("dane.gov.pl response encoding is unsupported")


def _selected_headers(response: httpx.Response) -> dict[str, str]:
    headers: dict[str, str] = {}
    for key in ("content-type", "content-length", "last-modified", "etag"):
        value = cast(str | None, response.headers.get(key))
        if value is not None:
            if len(value) > 256 or any(
                ord(char) < 32 or ord(char) == 127 for char in value
            ):
                raise DaneGovSourceError("dane.gov.pl selected header is invalid")
            headers[key] = value
    return headers


def _read_json(response: httpx.Response, limit: int) -> bytes:
    _require_media(response, _JSON_MEDIA_TYPES, "dane.gov.pl answer is not JSON")
    parts: list[bytes] = []
    size = 0
    for part in response.iter_bytes(65_536):
        size += len(part)
        if size > limit:
            raise DaneGovSourceError("dane.gov.pl response exceeds its byte limit")
        parts.append(part)
    return b"".join(parts)


def _is_search_failure(response: httpx.Response) -> bool:
    body = _read_json(response, _MAX_ERROR_BYTES)
    try:
        _ = _SearchFailureDocument.model_validate_json(body)
    except ValidationError:
        return False
    return True


def _fetch_page_once(
    client: httpx.Client, url: str, *, timeout: float | None = None
) -> tuple[bytes, dict[str, str], str | None, _Listing]:
    request = (
        client.build_request("GET", url)
        if timeout is None
        else client.build_request(
            "GET",
            url,
            timeout=httpx.Timeout(
                min(_READ_TIMEOUT_S, timeout), connect=min(5.0, timeout)
            ),
        )
    )
    with closing(client.send(request, stream=True)) as response:
        note_rejected_response(response)
        if response.status_code in _RETRYABLE_STATUSES:
            raise DaneGovRetryableError("dane.gov.pl request temporarily failed")
        if response.status_code == 400 and _is_search_failure(response):
            raise DaneGovRetryableError("dane.gov.pl search is broken")
        if response.status_code != 200:
            raise DaneGovSourceError("dane.gov.pl request was rejected")
        body = _read_json(response, _MAX_BYTES)
        headers = _selected_headers(response)
        colo = cast(str | None, response.extensions.get(_COLO_EXTENSION))
    try:
        listing = _Listing.model_validate_json(body)
    except ValidationError:
        raise DaneGovSourceError("dane.gov.pl listing is invalid") from None
    return body, headers, colo, listing


def _fetch_page(
    client: httpx.Client, url: str, deadline: float | None
) -> tuple[bytes, dict[str, str], str | None, _Listing]:
    for delay in _RETRY_DELAYS_SECONDS:
        try:
            return _fetch_page_once(client, url, timeout=_remaining(deadline))
        except httpx.TransportError, DaneGovRetryableError:
            _sleep_within(delay, deadline)
    return _fetch_page_once(client, url, timeout=_remaining(deadline))


def fetch_newest_report(
    client: httpx.Client, *, max_seconds: float | None = None
) -> ReportsResponse:
    deadline = None if max_seconds is None else time.monotonic() + max_seconds
    first_body, first_headers, first_colo, first_listing = _fetch_page(
        client, listing_url(1), deadline
    )
    if not first_listing.data:
        raise DaneGovSourceError("dane.gov.pl listing is invalid")
    total_pages = (first_listing.meta.count + _PAGE - 1) // _PAGE
    if total_pages > MAX_PAGES:
        raise DaneGovSourceError("dane.gov.pl listing exceeds page limit")
    pages: list[tuple[bytes, dict[str, str], str | None, _Listing]] = [
        (first_body, first_headers, first_colo, first_listing)
    ]
    for page in range(2, total_pages + 1):
        _sleep_within(_PAGE_DELAY_SECONDS, deadline)
        body, headers, colo, listing = _fetch_page(client, listing_url(page), deadline)
        if not listing.data:
            break
        pages.append((body, headers, colo, listing))
    return _newest(pages)


def fetch_report(
    client: httpx.Client,
    report: NewestReport,
    write: Callable[[bytes], object],
    *,
    max_seconds: float,
) -> ReportFile:
    """Pass one listed report to ``write`` as it arrives, in a single attempt.

    Only a return means that the whole file arrived; after any error the caller
    drops what it wrote.
    """
    if report_month(report.source_url) != report.month:
        raise DaneGovSourceError("dane.gov.pl report address is not allowlisted")
    if report.size_bytes > MAX_REPORT_BYTES:
        raise DaneGovSourceError("dane.gov.pl report exceeds its byte limit")
    deadline = time.monotonic() + max_seconds
    timeout = min(_READ_TIMEOUT_S, max_seconds)
    request = client.build_request(
        "GET",
        report.source_url,
        headers={"Accept": "text/xml"},
        timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
    )
    with closing(client.send(request, stream=True)) as response:
        note_rejected_response(response)
        if response.status_code in _RETRYABLE_STATUSES:
            raise DaneGovRetryableError("dane.gov.pl request temporarily failed")
        if response.status_code != 200:
            raise DaneGovSourceError("dane.gov.pl request was rejected")
        _require_media(
            response, _REPORT_MEDIA_TYPES, "dane.gov.pl report is not an XML file"
        )
        headers = _selected_headers(response)
        received = 0
        # Why: a fixed chunk size would wait for a full chunk, past the deadline.
        for part in response.iter_bytes():
            _ = _remaining(deadline)
            received += len(part)
            if received > report.size_bytes:
                break
            _ = write(part)
        if received != report.size_bytes:
            raise DaneGovSourceError("dane.gov.pl report differs from its listed size")
        colo = cast(str | None, response.extensions.get(_COLO_EXTENSION))
    return ReportFile(headers, colo)
