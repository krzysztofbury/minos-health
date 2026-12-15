"""Read-only bounded dane.gov.pl metadata of NFZ's monthly JGP reports (#283).

Only the listing is read, never a report: a new month is a review item, and a
reviewed release pins it. Every page of the listing is read, because NFZ
republication rewrites `data_date` on old reports and sorts them first, which
can push a new month off page 1 (#369).

Since 2026-11-10 dane.gov.pl answers only Polish source addresses (#344). In
production the listing is read through the `minos-dane-gov` Cloudflare Worker
(#349), which answers only these listing pages from a Polish location.
"""

import os
import re
import stat
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, cast, final, override

import httpx
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, ValidationError

from minos.ingest.jgp_statistics_manifest import report_month
from minos.ingest.watchers.failure import note_rejected_response
from minos.ingest.watchers.nfz.public_models import Day, Text

_HOST = "api.dane.gov.pl"
# Why: 400 resources gives ~25 years of monthly reports; the Worker allows the same pages.
_PAGE = 20
MAX_PAGES = 20
LISTING_URL = (
    f"https://{_HOST}/1.4/datasets/2581/resources?per_page={_PAGE}&sort=-data_date"
)
_MAX_BYTES = 256 * 1024
PROXY_KEY_HEADER = "x-minos-proxy-key"
PROXY_COLO_HEADER = "x-minos-colo"
# The Worker aborts its upstream call after 20 s and answers 504; the client
# waits longer so that answer, not a client timeout, ends a slow call.
_READ_TIMEOUT_S = 30.0
_RETRYABLE_STATUSES = frozenset((408, 429, 500, 502, 503, 504, 522, 524))
_RETRY_DELAYS_SECONDS: tuple[float, ...] = (0.5, 1.5)
_PAGE_DELAY_SECONDS = 0.5
_KEY = re.compile(r"[A-Za-z0-9_-]{32,256}")
_KEY_FILE_MAX_BYTES = 512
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
class ReportsResponse:
    body: bytes
    headers: dict[str, str]
    report: NewestReport
    # Resources at least as new as the report that are not named like one: a
    # rename that would otherwise look like a quiet listing.
    unrecognized: tuple[int, ...]
    # The Cloudflare location that ran the Worker, or None for a direct read.
    proxy_colo: str | None = None


class DaneGovProxyError(ValueError):
    """The dane.gov.pl proxy configuration is unusable.

    The message never names the key, its file or the Worker hostname.
    """


@dataclass(frozen=True, slots=True)
class DaneGovProxy:
    origin: str
    key: str

    # Neither the Worker hostname nor the key may reach a log or traceback.
    @override
    def __repr__(self) -> str:
        return "DaneGovProxy(<redacted>)"


def _proxy_origin(value: str) -> str:
    """Accept only a bare HTTPS origin, written in its canonical form."""
    try:
        url = AnyHttpUrl(value)
    except ValidationError:
        raise DaneGovProxyError("dane.gov.pl proxy origin is invalid") from None
    origin = f"https://{url.host}" + ("" if url.port == 443 else f":{url.port}")
    if url.scheme != "https" or value not in (origin, origin + "/"):
        # Also refuses user information, a path, a query and a fragment.
        raise DaneGovProxyError("dane.gov.pl proxy origin is invalid")
    return origin


def load_dane_gov_proxy(origin: str, key_file: Path) -> DaneGovProxy:
    """Validate the Worker origin and read its key from a host secret file."""
    checked = _proxy_origin(origin)
    try:
        descriptor = os.open(key_file, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        raise DaneGovProxyError("dane.gov.pl proxy key is unreadable") from None
    try:
        status = os.fstat(descriptor)
        if (
            not stat.S_ISREG(status.st_mode)
            or status.st_size > _KEY_FILE_MAX_BYTES
            or status.st_mode & 0o007
        ):
            raise DaneGovProxyError("dane.gov.pl proxy key file is unsafe")
        content = os.read(descriptor, _KEY_FILE_MAX_BYTES + 1)
    except OSError:
        raise DaneGovProxyError("dane.gov.pl proxy key is unreadable") from None
    finally:
        os.close(descriptor)
    key = content.removesuffix(b"\n")
    if _KEY.fullmatch(key.decode("ascii", errors="replace")) is None:
        raise DaneGovProxyError("dane.gov.pl proxy key is invalid")
    return DaneGovProxy(checked, key.decode("ascii"))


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
    """Send the canonical listing page requests to the Worker, never elsewhere.

    The caller still names the canonical dane.gov.pl URL; only this transport
    knows the Worker origin and key, so neither can reach another host, a
    redirect or an error message.
    """

    def __init__(self, wrapped: httpx.BaseTransport, proxy: DaneGovProxy) -> None:
        self._wrapped = wrapped
        self._proxy = proxy

    @override
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.method != "GET" or str(request.url) not in _LISTING_URLS:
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
    proxy: DaneGovProxy | None = None,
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
    reports: list[tuple[NewestReport, bytes, dict[str, str], str | None]] = []
    resources: list[_Resource] = []
    for body, headers, colo, listing in pages:
        for resource in listing.data:
            resources.append(resource)
            attributes = resource.attributes
            month = report_month(attributes.link)
            if month is not None and attributes.file_size is not None:
                reports.append(
                    (
                        NewestReport(
                            month,
                            int(resource.id),
                            attributes.link,
                            attributes.data_date,
                            attributes.title,
                            attributes.file_size,
                            attributes.modified,
                        ),
                        body,
                        headers,
                        colo,
                    )
                )
    if not reports:
        raise DaneGovSourceError("dane.gov.pl listing has no monthly report")
    newest, body, headers, colo = max(reports, key=lambda item: item[0].month)
    known = {item[0].resource_id for item in reports}
    unrecognized = tuple(
        dict.fromkeys(
            int(resource.id)
            for resource in resources
            if int(resource.id) not in known
            and resource.attributes.data_date >= newest.published_date
        )
    )
    return ReportsResponse(body, headers, newest, unrecognized, colo)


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
        if response.status_code != 200:
            raise DaneGovSourceError("dane.gov.pl request was rejected")
        media = cast(str, response.headers.get("content-type", ""))
        if media.split(";", 1)[0].strip().lower() not in (
            "application/json",
            "application/vnd.api+json",
        ):
            raise DaneGovSourceError("dane.gov.pl answer is not JSON")
        if (
            cast(str, response.headers.get("content-encoding", "identity")).lower()
            != "identity"
        ):
            raise DaneGovSourceError("dane.gov.pl response encoding is unsupported")
        parts: list[bytes] = []
        size = 0
        for part in response.iter_bytes(65_536):
            size += len(part)
            if size > _MAX_BYTES:
                raise DaneGovSourceError("dane.gov.pl response exceeds its byte limit")
            parts.append(part)
        headers: dict[str, str] = {}
        for key in ("content-type", "content-length", "last-modified", "etag"):
            value = cast(str | None, response.headers.get(key))
            if value is not None:
                if len(value) > 256 or any(
                    ord(char) < 32 or ord(char) == 127 for char in value
                ):
                    raise DaneGovSourceError("dane.gov.pl selected header is invalid")
                headers[key] = value
        colo = cast(str | None, response.extensions.get(_COLO_EXTENSION))
    body = b"".join(parts)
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
