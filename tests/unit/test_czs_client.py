from pathlib import Path

import httpx
import pytest

from minos.ingest.watchers.czs.client import (
    CzsSourceError,
    CzsVersion,
    create_czs_client,
    discover_version,
    fetch_pinned_xml,
)
from minos.ingest.watchers.czs.display import (
    ModtarDisplay,
    fetch_display_version,
    parse_display_page,
)


def test_pinned_modtar_rejects_wrong_grouper_and_no_content() -> None:
    version = CzsVersion("MODTAR", 102, "2026-09-24T10:58:10", 2026, "SZP")
    incorrect = (
        b'<komunikat typ="CZS-PUB" kod_slow="MODTAR" rok="2026" nr-gen="102" '
        b'data_gen="2026-09-24T10:58:10"><gruper typ_grupera="AOS">'
        b"<modyfikatory/></gruper></komunikat>"
    )

    def wrong_grouper(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=incorrect, headers={"content-type": "text/xml"}
        )

    with create_czs_client(transport=httpx.MockTransport(wrong_grouper)) as client:
        with pytest.raises(CzsSourceError, match="grouper"):
            _ = fetch_pinned_xml(client, version)

    def no_content(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=incorrect,
            headers={"content-type": "text/xml", "XML_STATUS": "NO_CONTENT"},
        )

    with create_czs_client(transport=httpx.MockTransport(no_content)) as client:
        with pytest.raises(CzsSourceError, match="NO_CONTENT"):
            _ = fetch_pinned_xml(client, version)


def test_pinned_icd9_rejects_html_truncation_and_wrong_generation() -> None:
    version = CzsVersion("ICD9", 93, "2026-09-24T08:58:10", None, None)
    wrong = b'<komunikat typ="ICD9" symbol="5.90" nr_gen="92" czas_gen="2026-09-24T08:58:10"><pozycja/></komunikat>'
    for body, media, expected in (
        (b"<html>challenge</html>", "text/html", "not XML"),
        (b"<komunikat", "text/xml", "invalid"),
        (wrong, "text/xml", "version"),
    ):
        with create_czs_client(
            transport=httpx.MockTransport(
                lambda _request, b=body, m=media: httpx.Response(
                    200, content=b, headers={"content-type": m}
                )
            )
        ) as client:
            with pytest.raises(CzsSourceError, match=expected):
                _ = fetch_pinned_xml(client, version)


def test_soap_failure_does_not_supply_version() -> None:
    with create_czs_client(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                content=b"<html>unexpected</html>",
                headers={"content-type": "text/html"},
            )
        )
    ) as client:
        with pytest.raises(CzsSourceError, match="SOAP multipart"):
            _ = discover_version(client, "ICD9")


def test_czs_rejects_wrong_host_without_network_call() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        raise AssertionError("network call should be blocked")

    with create_czs_client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(CzsSourceError, match="allowlisted"):
            _ = client.get("https://example.net/unsafe")


def test_modtar_display_requires_explicit_link_to_pinned_generation() -> None:
    version = CzsVersion("MODTAR", 102, "2026-09-24T10:58:10", 2026, "SZP")

    def page(generation: str, *, xml_link: bool = True) -> bytes:
        fields = {
            "Kod słownika": "MODTAR",
            "Data publikacji": "2026-09-24",
            "Nr wersji": "202664",
            "Nr wersji technicznej": generation,
            "Obowiązuje od": "2026-09-24",
        }
        html = '<a href="/ModyfikatoryTaryfyJgp/SlownikModyfikatorowTaryfJgp/7364">current</a>'
        for label, value in fields.items():
            html += (
                '<div class="filter-name hidden-sm"><strong>'
                + label
                + ': </strong></div><div class="filter-val">'
                + value
                + "</div>"
            )
        if xml_link:
            html += '<a href="/WersjeSlownikow/PobierzXml?nrGen=102&amp;kodSlownika=MODTAR&amp;idWersji=7364">XML</a>'
        return html.encode()

    display = parse_display_page(page("102"), 7364, version)
    assert (display.label, display.technical_generation, display.effective_from) == (
        "202664",
        102,
        "2026-09-24",
    )
    with pytest.raises(CzsSourceError, match="SOAP generation"):
        _ = parse_display_page(page("100"), 7364, version)
    with pytest.raises(CzsSourceError, match="pinned XML"):
        _ = parse_display_page(page("102", xml_link=False), 7364, version)


_LIVE_PAGE = (
    Path(__file__).parents[1] / "fixtures" / "czs_modtar_version_7418.html"
).read_bytes()
_LIVE_VERSION = CzsVersion("MODTAR", 104, "2026-11-02T12:35:12", 2026, "SZP")


def test_modtar_display_reads_the_month_first_slash_dates_of_the_live_page() -> None:
    display = parse_display_page(_LIVE_PAGE, 7418, _LIVE_VERSION)

    assert display == ModtarDisplay(7418, "202666", 104, "2026-11-02", "2026-11-02")


@pytest.mark.parametrize(
    ("published", "effective", "reason"),
    [
        ("02/11/2026", "02/11/2026", "conflicts with generation"),
        ("11/02/2026", "13/02/2026", "date is invalid"),
        ("13/02/2026", "11/02/2026", "date is invalid"),
        ("11/31/2026", "11/02/2026", "date is invalid"),
        ("11/02/2026", "2026-11-02", "date is invalid"),
        ("1/2/2026", "11/02/2026", "date is invalid"),
        ("11/02/26", "11/02/2026", "date is invalid"),
        ("11-02-2026", "11/02/2026", "date is invalid"),
    ],
)
def test_modtar_display_rejects_slash_dates_that_do_not_read_as_the_soap_date(
    published: str, effective: str, reason: str
) -> None:
    page = _LIVE_PAGE.decode().split("11/02/2026")
    assert len(page) == 3
    body = (page[0] + published + page[1] + effective + page[2]).encode()

    with pytest.raises(CzsSourceError, match=reason):
        _ = parse_display_page(body, 7418, _LIVE_VERSION)


def _redirect_client(response: httpx.Response) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/WersjeSlownikow/MainDictionary":
            return response
        assert request.url.path == "/WersjeSlownikow/Index/7418"
        return httpx.Response(
            200,
            content=_LIVE_PAGE,
            headers={"content-type": "text/html; charset=utf-8"},
        )

    return create_czs_client(transport=httpx.MockTransport(handler))


_LIVE_LOCATION = "/ModyfikatoryTaryfyJgp/SlownikModyfikatorowTaryfJgp/7418"


def test_modtar_redirect_with_an_empty_body_keeps_only_its_location() -> None:
    response = httpx.Response(
        302, content=b"", headers={"content-length": "0", "location": _LIVE_LOCATION}
    )
    with _redirect_client(response) as client:
        display, redirect, _, current = fetch_display_version(client, _LIVE_VERSION)

    assert current is None
    assert display.page_id == 7418
    assert (redirect.body, redirect.headers) == (b"", {"location": _LIVE_LOCATION})


@pytest.mark.parametrize(
    ("status", "location", "body", "reason"),
    [
        (200, _LIVE_LOCATION, b"", "redirect changed"),
        (301, _LIVE_LOCATION, b"", "redirect changed"),
        (302, "https://example.net" + _LIVE_LOCATION, b"", "not allowlisted"),
        (302, _LIVE_LOCATION + "?x=1", b"", "not allowlisted"),
        (302, _LIVE_LOCATION, b"x" * 4097, "exceeds its bound"),
    ],
)
def test_modtar_redirect_still_rejects_other_status_target_or_size(
    status: int, location: str, body: bytes, reason: str
) -> None:
    response = httpx.Response(status, content=body, headers={"location": location})
    with _redirect_client(response) as client:
        with pytest.raises(CzsSourceError, match=reason):
            _ = fetch_display_version(client, _LIVE_VERSION)


_FIXTURES = Path(__file__).parents[1] / "fixtures"
_OUTPATIENT_PAGE = (_FIXTURES / "czs_modtar_version_7549.html").read_text("utf-8")
_HOSPITAL_PAGE = (_FIXTURES / "czs_modtar_version_7543.html").read_text("utf-8")
_HOSPITAL_VERSION = CzsVersion("MODTAR", 106, "2026-12-31T12:04:16", 2027, "SZP")


def _fetch_from_site(
    version: CzsVersion, current: int, pages: dict[int, str]
) -> tuple[ModtarDisplay, str, bytes, bytes | None]:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/WersjeSlownikow/MainDictionary":
            location = f"{_LIVE_LOCATION.rsplit('/', 1)[0]}/{current}"
            return httpx.Response(302, content=b"", headers={"location": location})
        return httpx.Response(
            200,
            content=pages[int(request.url.path.rsplit("/", 1)[1])].encode(),
            headers={"content-type": "text/html; charset=utf-8"},
        )

    with create_czs_client(transport=httpx.MockTransport(handler)) as client:
        display, redirect, info, listing = fetch_display_version(client, version)
    return (
        display,
        redirect.headers["location"],
        info.body,
        None if listing is None else listing.body,
    )


def test_modtar_display_finds_the_hospital_page_behind_a_newer_outpatient_one() -> None:
    display, location, info, listing = _fetch_from_site(
        _HOSPITAL_VERSION, 7549, {7549: _OUTPATIENT_PAGE, 7543: _HOSPITAL_PAGE}
    )

    assert display == ModtarDisplay(7543, "202768", 106, "2026-12-31", "2026-12-31")
    assert location.endswith("/7549")
    assert info == _HOSPITAL_PAGE.encode()
    assert listing == _OUTPATIENT_PAGE.encode()


def test_modtar_display_reads_the_current_hospital_page_without_another_one() -> None:
    display, _, info, listing = _fetch_from_site(
        _HOSPITAL_VERSION, 7543, {7543: _HOSPITAL_PAGE}
    )

    assert (display.page_id, display.label) == (7543, "202768")
    assert (info, listing) == (_HOSPITAL_PAGE.encode(), None)


def test_modtar_display_skips_a_late_correction_of_the_previous_year() -> None:
    corrected = _HOSPITAL_PAGE.replace("7549", "7560").replace(
        "2027 - AOS - Kody modyfikator&#xF3;w taryfy jgp (202770)",
        "2026 - SZP - Kody modyfikator&#xF3;w taryfy jgp (202671)",
    )
    display, _, _, listing = _fetch_from_site(
        _HOSPITAL_VERSION, 7560, {7560: corrected, 7543: _HOSPITAL_PAGE}
    )

    assert (display.page_id, display.label) == (7543, "202768")
    assert listing == corrected.encode()


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        (">202768</div>", ">202668</div>", "display label is invalid"),
        (">202768</div>", ">202769</div>", "menu label conflicts"),
        (">106</div>", ">107</div>", "SOAP generation"),
        (">12/31/2026</div>", ">12/30/2026</div>", "conflicts with generation"),
        ("PobierzXml?nrGen=106", "PobierzXml?nrGen=107", "pinned XML"),
    ],
)
def test_modtar_display_refuses_a_contradiction_on_the_listed_hospital_page(
    old: str, new: str, reason: str
) -> None:
    assert old in _HOSPITAL_PAGE
    with pytest.raises(CzsSourceError, match=reason):
        _ = _fetch_from_site(
            _HOSPITAL_VERSION,
            7549,
            {7549: _OUTPATIENT_PAGE, 7543: _HOSPITAL_PAGE.replace(old, new)},
        )


def test_modtar_display_refuses_a_newer_hospital_version_than_the_service() -> None:
    newer = _OUTPATIENT_PAGE.replace("2027 - AOS -", "2027 - SZP -")
    assert newer != _OUTPATIENT_PAGE
    with pytest.raises(CzsSourceError, match="SOAP generation"):
        _ = _fetch_from_site(
            _HOSPITAL_VERSION, 7549, {7549: newer, 7543: _HOSPITAL_PAGE}
        )


@pytest.mark.parametrize(
    ("replacements", "newer_id"),
    [
        ([("2027 - KOS-Z -", "2027 - SZP -")], 7544),
        (
            [
                ('/7530"', '/7545"'),
                ("2026 - SZP - Kody modyfikator&#xF3;w", "2027 - SZP - Kody"),
            ],
            7545,
        ),
    ],
    ids=["listed-above", "listed-below"],
)
def test_modtar_display_takes_only_the_newest_listed_hospital_version(
    replacements: list[tuple[str, str]], newer_id: int
) -> None:
    newer = _OUTPATIENT_PAGE
    for old, new in replacements:
        assert old in newer
        newer = newer.replace(old, new, 1)
    page_107 = _HOSPITAL_PAGE.replace("106", "107").replace("7543", str(newer_id))
    with pytest.raises(CzsSourceError, match="SOAP generation"):
        _ = _fetch_from_site(
            _HOSPITAL_VERSION,
            7549,
            {7549: newer, newer_id: page_107, 7543: _HOSPITAL_PAGE},
        )


@pytest.mark.parametrize(
    ("old", "new", "reason"),
    [
        ("2027 - AOS -", "AOS -", "SOAP generation"),
        ("2027 - SZP -", "SZP -", "lists no page"),
        (
            "</ul>",
            '<a href="/ModyfikatoryTaryfyJgp/SlownikModyfikatorowTaryfJgp/7543">'
            + "2027 - AOS - Kody (202768)</a></ul>",
            "in two ways",
        ),
        ("2027 - KOS-Z -", "2027 - KOS-Z - " + "x" * 257, "exceeds its bound"),
    ],
)
def test_modtar_display_refuses_a_menu_that_does_not_name_both_versions(
    old: str, new: str, reason: str
) -> None:
    assert _OUTPATIENT_PAGE.count(old) == 1
    with pytest.raises(CzsSourceError, match=reason):
        _ = _fetch_from_site(
            _HOSPITAL_VERSION,
            7549,
            {7549: _OUTPATIENT_PAGE.replace(old, new), 7543: _HOSPITAL_PAGE},
        )


def test_modtar_display_ignores_menu_links_of_other_dictionaries() -> None:
    other = (
        '<a href="/ICD9/SlownikPrimary/7999">2027 - SZP - Kody (202799)</a>'
        '<a href="https://example.net/SlownikModyfikatorowTaryfJgp/7998">'
        "2027 - SZP - Kody (202798)</a>"
    )
    display, _, _, _ = _fetch_from_site(
        _HOSPITAL_VERSION, 7549, {7549: other + _OUTPATIENT_PAGE, 7543: _HOSPITAL_PAGE}
    )

    assert display.page_id == 7543


@pytest.mark.parametrize("rejected", [7549, 7543])
def test_modtar_display_requires_html_from_both_version_pages(rejected: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/WersjeSlownikow/MainDictionary":
            location = _LIVE_LOCATION.replace("7418", "7549")
            return httpx.Response(302, content=b"", headers={"location": location})
        page = int(request.url.path.rsplit("/", 1)[1])
        return httpx.Response(
            200,
            content={7549: _OUTPATIENT_PAGE, 7543: _HOSPITAL_PAGE}[page].encode(),
            headers={"content-type": "text/plain" if page == rejected else "text/html"},
        )

    with create_czs_client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(CzsSourceError, match="not HTML"):
            _ = fetch_display_version(client, _HOSPITAL_VERSION)


@pytest.mark.parametrize(
    ("extra_bytes", "page_id"), [(256 * 1024, 7543), (0, 2_147_483_648)]
)
def test_modtar_display_refuses_a_page_outside_its_size_or_number_bound(
    extra_bytes: int, page_id: int
) -> None:
    body = _HOSPITAL_PAGE.replace("7543", str(page_id)).encode() + b" " * extra_bytes
    with pytest.raises(CzsSourceError, match="outside its bound"):
        _ = parse_display_page(body, page_id, _HOSPITAL_VERSION)
