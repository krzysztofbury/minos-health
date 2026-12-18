import gzip
import re

import httpx
import pytest

from minos.ingest.watchers.baw.models import BawResponse
from minos.ingest.watchers.nfz.discovery import (
    NfzListingError,
    create_nfz_client,
    fetch_hospital_listing,
    fetch_order_detail,
    parse_hospital_listing,
    resolve_baw_document_id,
    verify_baw_candidate,
)


def _item(number: str, path: str, subject: str) -> str:
    return (
        '<div class="news row collapse"><div><div>'
        f'<h3 class="title"><a href="{path}">Zarządzenie nr {number}</a></h3>'
        '<div class="date">23.09.2026</div>'
        f'<div class="desc">{subject}</div>'
        "</div></div></div>"
    )


_HOSPITAL = (
    "zmieniające zarządzenie w sprawie określenia warunków zawierania "
    "i realizacji umów w rodzaju leczenie szpitalne oraz leczenie szpitalne "
    "- świadczenia wysokospecjalistyczne"
)


def test_listing_filters_exact_hospital_subject_and_non_dsoz_orders() -> None:
    html = "".join(
        (
            _item(
                "104/2026/DSOZ",
                "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1042026dsoz,7984.html",
                "zmieniające zarządzenie w rodzaju leczenie szpitalne - świadczenia kompleksowe",
            ),
            _item(
                "102/2026/DSOZ",
                "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
                _HOSPITAL,
            ),
            _item(
                "97/2026/DGL",
                "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-972026dgl,7976.html",
                _HOSPITAL,
            ),
        )
    )
    candidates = parse_hospital_listing(html.encode())
    assert [
        (item.act_number, item.listing_id, item.published_date) for item in candidates
    ] == [("102/2026/DSOZ", 7982, "2026-09-23")]
    assert candidates[0].url == (
        "https://www.nfz.gov.pl/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/"
        "zarzadzenie-nr-1022026dsoz,7982.html"
    )


@pytest.mark.parametrize(
    "html",
    [
        "<html><body>Brak wyników</body></html>",
        _item(
            "102/2026/DSOZ",
            "https://other.example/zarzadzenie-nr-1022026dsoz,7982.html",
            _HOSPITAL,
        ),
        _item(
            "102/2026/DSOZ",
            "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-9992026dsoz,7982.html",
            _HOSPITAL,
        ),
        _item(
            "102/2026/DSOZ",
            "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
            _HOSPITAL,
        ).replace("23.09.2026", "31.02.2026"),
    ],
)
def test_listing_rejects_empty_drifted_or_conflicting_source(html: str) -> None:
    with pytest.raises(NfzListingError):
        _ = parse_hospital_listing(html.encode())


def test_listing_rejects_duplicate_id_and_oversized_body() -> None:
    item = _item(
        "102/2026/DSOZ",
        "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
        _HOSPITAL,
    )
    with pytest.raises(NfzListingError):
        _ = parse_hospital_listing((item + item).encode())
    with pytest.raises(NfzListingError):
        _ = parse_hospital_listing(b"x" * (256 * 1024 + 1))


def test_a_valid_page_without_the_hospital_subject_has_no_candidates() -> None:
    unrelated = _item(
        "104/2026/DSOZ",
        "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1042026dsoz,7984.html",
        "zmieniające zarządzenie w rodzaju leczenie szpitalne - świadczenia kompleksowe",
    ) + _item(
        "117/2026/DGL",
        "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1172026dgl,7994.html",
        _HOSPITAL,
    )
    assert parse_hospital_listing(unrelated.encode()) == ()


def test_a_page_without_hospital_orders_still_rejects_a_broken_card() -> None:
    unrelated = _item(
        "117/2026/DGL",
        "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1172026dgl,7994.html",
        _HOSPITAL,
    )
    for broken in (
        unrelated.replace("Zarządzenie nr 117/2026/DGL", "Zarządzenie 117/2026/DGL"),
        unrelated.replace("zarzadzenie-nr-1172026dgl", "zarzadzenie-nr-1182026dgl"),
        unrelated.replace("23.09.2026", "31.02.2026"),
    ):
        with pytest.raises(NfzListingError):
            _ = parse_hospital_listing(broken.encode())


_LIVE_NOTICE_CARD = (
    '\t\t\t\t\t\t<div class="news row collapse ">\n'
    '\t\t\t\t\t\t\t<div class="large-12 column collapse">\n'
    '\t\t\t\t<div class="">\n'
    '\t\t\t\t\t<h3 class="title">\n'
    '\t\t\t\t\t\t<a href="{path}">\n'
    "\t\t\t\t\t\t\t{title}\t\t\t\t\t\t</a>\n"
    "\t\t\t\t\t</h3>\n"
    '\t\t\t\t\t\t<div class="date">\n'
    "\t\t\t\t\t\t10.12.2026\t\t\t\t\t</div>\n"
    '\t\t\t\t\t<div class="desc">\n'
    "\t\t\t\t\t\tw sprawie ogłoszenia jednolitego tekstu zarządzenia w sprawie "
    "określenia warunków zawierania i realizacji umów w rodzaju leczenie "
    "szpitalne w zakresie programy lekowe.\t\t\t\t\t</div>\n"
    "\t\t\t\t</div>\n"
    "\t\t\t</div>\n"
    "\t\t</div>\n"
)
_NOTICE_PATH = (
    "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/obwieszczenie-prezesa-nfz,7993.html"
)
_ORDER_102 = _item(
    "102/2026/DSOZ",
    "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
    _HOSPITAL,
)


def test_listing_skips_a_president_notice_card_and_keeps_the_hospital_order() -> None:
    notice = _LIVE_NOTICE_CARD.format(
        path=_NOTICE_PATH, title="Obwieszczenie Prezesa NFZ"
    )
    candidates = parse_hospital_listing((notice + _ORDER_102).encode())
    assert [item.act_number for item in candidates] == ["102/2026/DSOZ"]


@pytest.mark.parametrize(
    ("path", "title"),
    [
        (
            "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
            "Obwieszczenie Prezesa NFZ",
        ),
        (
            "https://other.example/obwieszczenie-prezesa-nfz,7993.html",
            "Obwieszczenie Prezesa NFZ",
        ),
        (_NOTICE_PATH.replace(",7993", ",0"), "Obwieszczenie Prezesa NFZ"),
        (_NOTICE_PATH, "Komunikat Prezesa NFZ"),
        (_NOTICE_PATH, "Obwieszczenie Prezesa NFZ nr 1"),
    ],
)
def test_listing_still_rejects_notice_cards_that_disagree_or_are_unknown(
    path: str, title: str
) -> None:
    card = _LIVE_NOTICE_CARD.format(path=path, title=title)
    with pytest.raises(NfzListingError):
        _ = parse_hospital_listing((card + _ORDER_102).encode())


def test_listing_skips_two_notice_cards_and_still_yields_the_order() -> None:
    first = _LIVE_NOTICE_CARD.format(
        path=_NOTICE_PATH, title="Obwieszczenie Prezesa NFZ"
    )
    second = _LIVE_NOTICE_CARD.format(
        path=_NOTICE_PATH.replace(",7993", ",7994"),
        title="Obwieszczenie Prezesa NFZ",
    )
    candidates = parse_hospital_listing((first + second + _ORDER_102).encode())
    assert [item.act_number for item in candidates] == ["102/2026/DSOZ"]


@pytest.mark.parametrize(
    "date_block",
    [
        "10.12.26",
        "31.02.2026",
        "2026-12-10",
        "",
    ],
)
def test_listing_rejects_a_notice_card_with_an_invalid_or_empty_date(
    date_block: str,
) -> None:
    card = _LIVE_NOTICE_CARD.format(
        path=_NOTICE_PATH, title="Obwieszczenie Prezesa NFZ"
    ).replace("10.12.2026", date_block)
    with pytest.raises(NfzListingError, match="date is invalid|calendar date"):
        _ = parse_hospital_listing((card + _ORDER_102).encode())


def test_listing_rejects_a_notice_card_without_a_date_element() -> None:
    card = _LIVE_NOTICE_CARD.format(
        path=_NOTICE_PATH, title="Obwieszczenie Prezesa NFZ"
    )
    card = re.sub(r'\t*<div class="date">.*?</div>\n', "", card, flags=re.DOTALL)
    assert 'class="date"' not in card
    with pytest.raises(NfzListingError, match="date is invalid"):
        _ = parse_hospital_listing((card + _ORDER_102).encode())


def test_listing_item_bound_counts_skipped_notice_cards() -> None:
    notice = _LIVE_NOTICE_CARD.format(
        path=_NOTICE_PATH, title="Obwieszczenie Prezesa NFZ"
    )
    with pytest.raises(NfzListingError, match="item bound"):
        _ = parse_hospital_listing((notice * 128 + _ORDER_102).encode())


def test_listing_of_only_notice_cards_has_no_hospital_orders() -> None:
    notice = _LIVE_NOTICE_CARD.format(
        path=_NOTICE_PATH, title="Obwieszczenie Prezesa NFZ"
    )
    assert parse_hospital_listing(notice.encode()) == ()


@pytest.mark.parametrize("page", [0, -1, 6])
def test_listing_page_outside_its_bound_is_rejected_before_any_request(
    page: int,
) -> None:
    def respond(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("an out-of-bound page must not be requested")

    with create_nfz_client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(NfzListingError, match="page"):
            _ = fetch_hospital_listing(client, page=page)


def test_fetch_listing_reads_the_requested_search_page() -> None:
    html = _item(
        "102/2026/DSOZ",
        "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
        _HOSPITAL,
    ).encode()
    urls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, headers={"Content-Type": "text/html"}, content=html)

    with create_nfz_client(transport=httpx.MockTransport(respond)) as client:
        _, candidates = fetch_hospital_listing(client, page=5)
    assert urls == [
        "https://www.nfz.gov.pl/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/"
        + "5,strona.html?szukaj=szpitaln"
    ]
    assert [item.act_number for item in candidates] == ["102/2026/DSOZ"]


def test_listing_rejects_one_act_number_with_conflicting_listing_ids() -> None:
    first = _item(
        "102/2026/DSOZ",
        "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
        _HOSPITAL,
    )
    second = first.replace(",7982.html", ",7999.html")
    with pytest.raises(NfzListingError, match="duplicate"):
        _ = parse_hospital_listing((first + second).encode())


def test_fetch_listing_rejects_html_challenge_and_external_redirect() -> None:
    def challenge(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"Content-Type": "text/html"}, text="<html>challenge</html>"
        )

    with httpx.Client(transport=httpx.MockTransport(challenge)) as client:
        with pytest.raises(NfzListingError):
            _ = fetch_hospital_listing(client)

    def redirect(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://attacker.example"})

    with httpx.Client(transport=httpx.MockTransport(redirect)) as client:
        with pytest.raises(NfzListingError):
            _ = fetch_hospital_listing(client)

    def compressed(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html", "Content-Encoding": "gzip"},
            content=gzip.compress(b"<html>compressed</html>"),
        )

    with create_nfz_client(transport=httpx.MockTransport(compressed)) as client:
        with pytest.raises(NfzListingError, match="encoding"):
            _ = fetch_hospital_listing(client)


def test_fetch_listing_returns_exact_bytes_and_candidates() -> None:
    html = _item(
        "102/2026/DSOZ",
        "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
        _HOSPITAL,
    ).encode()

    def respond(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "www.nfz.gov.pl"
        assert request.url.path.endswith("/1,strona.html")
        assert request.url.params.get("szukaj") == "szpitaln"
        return httpx.Response(
            200, headers={"Content-Type": "text/html; charset=utf-8"}, content=html
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        body, candidates = fetch_hospital_listing(client)
    assert body == html
    assert [item.act_number for item in candidates] == ["102/2026/DSOZ"]


def test_nfz_client_never_replays_publisher_cookies() -> None:
    html = _item(
        "102/2026/DSOZ",
        "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
        _HOSPITAL,
    ).encode()
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/html", "Set-Cookie": "CMS=session-value"},
            content=html,
        )

    with create_nfz_client(transport=httpx.MockTransport(respond)) as client:
        _ = fetch_hospital_listing(client)
        _ = fetch_hospital_listing(client)
    assert len(requests) == 2
    assert all("cookie" not in request.headers for request in requests)


def test_listing_rejects_ambiguous_link_attributes() -> None:
    item = _item(
        "102/2026/DSOZ",
        "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
        _HOSPITAL,
    )
    ambiguous = item.replace(
        '<a href="/zarzadzenia-prezesa/',
        '<a href="https://attacker.example" href="/zarzadzenia-prezesa/',
    )
    with pytest.raises(NfzListingError):
        _ = parse_hospital_listing(ambiguous.encode())


def test_detail_resolves_only_the_matching_canonical_baw_document() -> None:
    candidate = parse_hospital_listing(
        _item(
            "102/2026/DSOZ",
            "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
            _HOSPITAL,
        ).encode()
    )[0]
    page = (
        '<a href="https://baw.nfz.gov.pl/NFZ/tabBrowser/mainPage">BAW</a>'
        '<a href="https://baw.nfz.gov.pl/NFZ/document/44041/Zarzadzenie-102_2026_DSOZ">'
        "Zarządzenie Prezesa NFZ nr 102/2026/DSOZ</a>"
    ).encode()
    assert resolve_baw_document_id(page, candidate) == 44041
    with pytest.raises(NfzListingError):
        _ = resolve_baw_document_id(page + page, candidate)
    with pytest.raises(NfzListingError):
        _ = resolve_baw_document_id(page.replace(b"44041", b"0"), candidate)
    with pytest.raises(NfzListingError):
        _ = resolve_baw_document_id(
            page.replace(b"102_2026_DSOZ", b"104_2026_DSOZ"), candidate
        )
    with pytest.raises(NfzListingError):
        _ = resolve_baw_document_id(
            page.replace(b"/44041/Zarzadzenie-102_2026_DSOZ", b"/44041"),
            candidate,
        )


def test_candidate_requires_matching_issued_baw_metadata() -> None:
    import json

    candidate = parse_hospital_listing(
        _item(
            "102/2026/DSOZ",
            "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
            _HOSPITAL,
        ).encode()
    )[0]
    metadata: dict[str, object] = {
        "Id": 44041,
        "InstitutionId": 4,
        "IsPrivate": False,
        "IsRemoved": False,
        "WasEverPublished": True,
        "ActNumber": "102/2026/DSOZ",
        "LegalActTypeDescription": "Zarządzenie",
        "PublishedDate": "2026-09-23T00:00:00",
        "LegalActStatus": {"Name": "Obowiązujący"},
        "Files": [],
    }

    def response() -> BawResponse:
        return BawResponse(json.dumps(metadata).encode(), "application/json")

    assert verify_baw_candidate(response(), candidate, 44041).Id == 44041
    for field, wrong in (
        ("ActNumber", "104/2026/DSOZ"),
        ("PublishedDate", "2026-09-24T00:00:00"),
        ("LegalActTypeDescription", "Projekt"),
        ("WasEverPublished", False),
    ):
        metadata[field] = wrong
        with pytest.raises(NfzListingError):
            _ = verify_baw_candidate(response(), candidate, 44041)
        metadata[field] = {
            "ActNumber": "102/2026/DSOZ",
            "PublishedDate": "2026-09-23T00:00:00",
            "LegalActTypeDescription": "Zarządzenie",
            "WasEverPublished": True,
        }[field]


def test_detail_fetch_preserves_bytes_and_rejects_redirects() -> None:
    candidate = parse_hospital_listing(
        _item(
            "102/2026/DSOZ",
            "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-1022026dsoz,7982.html",
            _HOSPITAL,
        ).encode()
    )[0]
    body = (
        '<a href="https://baw.nfz.gov.pl/NFZ/document/44041/'
        'Zarzadzenie-102_2026_DSOZ">Zarządzenie 102/2026/DSOZ</a>'
    ).encode()

    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == candidate.url
        return httpx.Response(200, headers={"Content-Type": "text/html"}, content=body)

    with create_nfz_client(transport=httpx.MockTransport(respond)) as client:
        observed, document_id = fetch_order_detail(client, candidate)
    assert observed == body
    assert document_id == 44041

    def redirect(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://attacker.example"})

    with create_nfz_client(transport=httpx.MockTransport(redirect)) as client:
        with pytest.raises(NfzListingError):
            _ = fetch_order_detail(client, candidate)
