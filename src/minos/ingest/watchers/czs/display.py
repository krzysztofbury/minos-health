"""Validate CZS MODTAR's published label against its machine generation."""

import hashlib
import re
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from html.parser import HTMLParser
from typing import cast, final, override

import httpx

from minos.ingest.watchers.czs.client import (
    CzsEvidence,
    CzsSourceError,
    CzsVersion,
    fetch_czs_page,
)
from minos.ingest.watchers.failure import note_rejected_response

_BASE = "https://slowniki.nfz.gov.pl"
_ENTRY = _BASE + "/WersjeSlownikow/MainDictionary?kodSlownika=MODTAR"
_VERSION_PATH = re.compile(
    r"/ModyfikatoryTaryfyJgp/SlownikModyfikatorowTaryfJgp/([1-9][0-9]{0,9})"
)
_MENU_TITLE = re.compile(
    r"(20[0-9]{2}) - ([A-Z][A-Z-]{1,15}) - [^()]+ \((20[0-9]{3,6})\)"
)


@dataclass(frozen=True, slots=True)
class ModtarDisplay:
    page_id: int
    label: str
    technical_generation: int
    published_date: str
    effective_from: str


@dataclass(frozen=True, slots=True)
class _ListedVersion:
    page_id: int
    year: int
    grouper_type: str
    label: str


@final
class _VersionMenu(HTMLParser):
    """Collect the site menu's links that name a version's year and grouper type."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.page_id: int | None = None
        self.title = ""
        self.versions: dict[int, _ListedVersion] = {}

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        match = _VERSION_PATH.fullmatch(dict(attrs).get("href") or "")
        self.page_id = None if match is None else int(match[1])
        self.title = ""

    @override
    def handle_data(self, data: str) -> None:
        if self.page_id is not None:
            self.title += data
            if len(self.title) > 256:
                raise CzsSourceError("CZS version menu title exceeds its bound")

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag != "a" or self.page_id is None:
            return
        page_id, self.page_id = self.page_id, None
        title = _MENU_TITLE.fullmatch(" ".join(self.title.split()))
        if title is None:
            return
        listed = _ListedVersion(page_id, int(title[1]), title[2], title[3])
        if self.versions.setdefault(page_id, listed) != listed:
            raise CzsSourceError("CZS version menu names one page in two ways")


@final
class _VersionFields(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.field_depth = 0
        self.value_depth = 0
        self.label = ""
        self.value = ""
        self.fields: dict[str, str] = {}
        self.pending = ""

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if len(attributes) != len(attrs) and (self.field_depth or self.value_depth):
            raise CzsSourceError("CZS version field has conflicting attributes")
        if tag != "div":
            return
        classes = set((attributes.get("class") or "").split())
        if self.field_depth:
            self.field_depth += 1
        elif self.value_depth:
            self.value_depth += 1
        elif "filter-name" in classes and "hidden-sm" in classes:
            self.field_depth = 1
            self.label = ""
        elif "filter-val" in classes and self.pending:
            self.value_depth = 1
            self.value = ""

    @override
    def handle_data(self, data: str) -> None:
        if self.field_depth:
            self.label += data
            if len(self.label) > 96:
                raise CzsSourceError("CZS version label exceeds its bound")
        elif self.value_depth:
            self.value += data
            if len(self.value) > 128:
                raise CzsSourceError("CZS version field value exceeds its bound")

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag != "div":
            return
        if self.field_depth:
            self.field_depth -= 1
            if not self.field_depth:
                self.pending = " ".join(self.label.split()).rstrip(":")
        elif self.value_depth:
            self.value_depth -= 1
            if not self.value_depth:
                if self.pending in self.fields:
                    raise CzsSourceError("CZS version field is duplicated")
                self.fields[self.pending] = " ".join(self.value.split())
                self.pending = ""


def _iso_dates(*values: str) -> tuple[str, ...]:
    for pattern, order in (
        (r"(20[0-9]{2})-([0-9]{2})-([0-9]{2})", (1, 2, 3)),
        (r"([0-9]{2})/([0-9]{2})/(20[0-9]{2})", (3, 1, 2)),
    ):
        matches = [re.fullmatch(pattern, value) for value in values]
        if all(match is not None for match in matches):
            try:
                return tuple(
                    date(*(int(match[index]) for index in order)).isoformat()
                    for match in matches
                    if match is not None
                )
            except ValueError:
                break
    raise CzsSourceError("CZS display date is invalid")


def _page_text(body: bytes) -> str:
    if not 1 <= len(body) <= 256 * 1024:
        raise CzsSourceError("CZS display version page is outside its bound")
    try:
        return body.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise CzsSourceError("CZS display version encoding is invalid") from None


def _newest_listed(
    body: bytes, current_page_id: int, version: CzsVersion
) -> _ListedVersion | None:
    """Return the selected dictionary's newest page when the current one is another's.

    None means that the menu does not say so, and the current page itself is checked.
    """
    menu = _VersionMenu()
    menu.feed(_page_text(body))
    menu.close()
    selection = (version.year, version.grouper_type)
    current = menu.versions.get(current_page_id)
    if current is None or (current.year, current.grouper_type) == selection:
        return None
    candidates = [
        listed
        for listed in menu.versions.values()
        if (listed.year, listed.grouper_type) == selection
    ]
    if not candidates:
        raise CzsSourceError("CZS version menu lists no page for the selection")
    return max(candidates, key=lambda listed: listed.page_id)


def parse_display_page(body: bytes, page_id: int, version: CzsVersion) -> ModtarDisplay:
    text = _page_text(body)
    if not 1 <= page_id <= 2_147_483_647:
        raise CzsSourceError("CZS display version page is outside its bound")
    if f"/WersjeSlownikow/Index/{page_id}?kod=MODTAR" not in text:
        # The version info page links back to the exact dictionary page.
        if f"/ModyfikatoryTaryfyJgp/SlownikModyfikatorowTaryfJgp/{page_id}" not in text:
            raise CzsSourceError("CZS version-info page identity is missing")
    parser = _VersionFields()
    parser.feed(text)
    parser.close()
    fields = parser.fields
    if fields.get("Kod słownika") != "MODTAR":
        raise CzsSourceError("CZS display page dictionary code conflicts")
    raw_label = fields.get("Nr wersji", "")
    raw_generation = fields.get("Nr wersji technicznej", "")
    published = fields.get("Data publikacji", "")
    effective = fields.get("Obowiązuje od", "")
    if re.fullmatch(r"20[0-9]{2}[0-9]{1,4}", raw_label) is None or (
        version.year is None or not raw_label.startswith(str(version.year))
    ):
        raise CzsSourceError("CZS MODTAR display label is invalid")
    if (
        not raw_generation.isascii()
        or not raw_generation.isdecimal()
        or int(raw_generation) != version.generation
    ):
        raise CzsSourceError("CZS display label conflicts with SOAP generation")
    published, effective = _iso_dates(published, effective)
    if published != version.generated_at[:10]:
        raise CzsSourceError("CZS display publication date conflicts with generation")
    expected_link = f"/WersjeSlownikow/PobierzXml?nrGen={version.generation}&amp;kodSlownika=MODTAR&amp;idWersji={page_id}"
    if expected_link not in text:
        raise CzsSourceError("CZS display page does not link the pinned XML")
    return ModtarDisplay(page_id, raw_label, version.generation, published, effective)


def fetch_display_version(
    client: httpx.Client, version: CzsVersion
) -> tuple[ModtarDisplay, CzsEvidence, CzsEvidence, CzsEvidence | None]:
    """Return the display, the redirect, its page and the other page that listed it.

    The site's current version is the newest of any grouper type and year, so the last
    item is that page when it belongs to another dictionary, and None otherwise.
    """
    if (
        version.code != "MODTAR"
        or version.year is None
        or version.grouper_type != "SZP"
    ):
        raise CzsSourceError("CZS MODTAR display requires a year and SZP selection")
    request = client.build_request("GET", _ENTRY)
    if "cookie" in request.headers or "authorization" in request.headers:
        raise CzsSourceError("CZS display request contains credentials")
    with closing(client.send(request, stream=True)) as response:
        note_rejected_response(response)
        if response.status_code != 302:
            raise CzsSourceError("CZS MODTAR current version redirect changed")
        location = cast(str, response.headers.get("location", ""))
        match = _VERSION_PATH.fullmatch(location)
        if match is None:
            raise CzsSourceError("CZS MODTAR redirect target is not allowlisted")
        parts: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes(4096):
            size += len(chunk)
            if size > 4096:
                raise CzsSourceError("CZS MODTAR redirect exceeds its bound")
            parts.append(chunk)
        body = b"".join(parts)
        redirect = CzsEvidence(
            body, "text/html", {"location": location}, hashlib.sha256(body).hexdigest()
        )
    page_id = int(match[1])
    page = _fetch_version_page(client, page_id)
    listed = _newest_listed(page.body, page_id, version)
    if listed is None:
        return parse_display_page(page.body, page_id, version), redirect, page, None
    listed_page = _fetch_version_page(client, listed.page_id)
    display = parse_display_page(listed_page.body, listed.page_id, version)
    if display.label != listed.label:
        raise CzsSourceError("CZS version menu label conflicts with its page")
    return display, redirect, listed_page, page


def _fetch_version_page(client: httpx.Client, page_id: int) -> CzsEvidence:
    page = fetch_czs_page(client, f"{_BASE}/WersjeSlownikow/Index/{page_id}?kod=MODTAR")
    if page.media_type != "text/html":
        raise CzsSourceError("CZS version-info response is not HTML")
    return page
