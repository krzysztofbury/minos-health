import json
import re
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from minos.http.app import MAX_IN_FLIGHT, create_app, render_code
from minos.http.jgp_pages import error_page
from minos.http.pages import DICTIONARIES, JgpPanel, code_page, recovery_page
from minos.ingest.reference_artifact import build_reference_artifact
from tests.integration.test_canonical_reference import canonical_manifest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    root = tmp_path_factory.mktemp("pages")
    bundle = root / "bundle"
    _ = build_reference_artifact(canonical_manifest(root), root, bundle)
    with TestClient(create_app(bundle)) as started:
        yield started


def assert_designed_not_found(response: Response) -> None:
    """The branded not-found page of #411, never JSON or the bare generic page."""
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-store"
    page = response.text
    assert '<p class="not-found-label">Błąd 404</p>' in page
    assert '<form class="not-found-search" id="not-found-search" role="search"' in page
    assert page.count(" data-home-search>") == 2
    assert '<script defer src="/site.js"></script>' in page
    shortcuts = re.findall(r'<a class="start-link" href="([^"]+)"', page)
    assert shortcuts == ["/slowniki/icd-10", "/slowniki/icd-9", "/jgp", "/gruper"]
    assert "noindex" in page


def recorded_path(page: str) -> str:
    """The path analytics trusts: an error page must not echo a typed address."""
    canonical = re.search(
        r'<link rel="canonical" href="https://minoshealth.pl([^"]*)">', page
    )
    assert canonical is not None
    return canonical.group(1)


def structured_data(page: str) -> list[dict[str, object]]:
    blocks: list[str] = re.findall(
        r'<script type="application/ld\+json">(.*?)</script>', page
    )
    assert len(blocks) == 1
    return cast(list[dict[str, object]], json.loads(blocks[0]))


def test_code_page_is_crawlable_html_with_hierarchy_and_structured_data(
    client: TestClient,
) -> None:
    response = client.get("/slowniki/icd-10/E11.0")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "public, max-age=3600"
    page = response.text
    assert "<title>E11.0 Wariant zerowy - ICD-10 - Minos Health</title>" in page
    assert (
        '<meta name="twitter:title" content="E11.0 Wariant zerowy - ICD-10 - Minos Health">'
        in page
    )
    assert (
        '<meta property="og:image" content="https://minoshealth.pl/social-preview-v2.jpg">'
        in page
    )
    assert '<meta name="robots" content="index, follow">' in page
    assert 'href="https://minoshealth.pl/slowniki/icd-10/E11.0"' in page
    assert 'href="/slowniki/icd-10/E00-E99"' in page
    assert 'href="/slowniki/icd-10/E11"' in page
    assert "Przykład opisowy" in page
    code, breadcrumb = structured_data(page)
    assert code["@type"] == "MedicalCode"
    assert code["codeValue"] == "E11.0"
    assert breadcrumb["@type"] == "BreadcrumbList"
    parent = client.get("/slowniki/icd-10/E11").text
    assert 'href="/slowniki/icd-10/E11.0"' in parent


@pytest.mark.parametrize("path", ["/slowniki/icd-10/E11.0", "/slowniki/icd-9"])
def test_an_answered_page_names_the_versions_it_was_answered_from(
    client: TestClient, path: str
) -> None:
    lines = re.findall(
        r'<a id="data-versions" href="/zrodla">([^<]*)</a>', client.get(path).text
    )
    listed = cast(
        dict[str, list[dict[str, str]]], client.get("/api/v1/releases").json()
    )["releases"]
    versions = {item["system"]: item["source_version"] for item in reversed(listed)}

    assert lines == [
        "Wersje danych: "
        + f"ICD-10\u00a0{versions['icd10-pl']}, ICD-9\u00a0{versions['icd9-pl']}"
    ]


def test_an_error_page_links_the_versions_without_naming_one(
    client: TestClient,
) -> None:
    page = client.get(f"/slowniki/icd-10/{'A' * 20}").text

    assert ">Wersje słowników i data danych JGP</a>" in page


def test_unplaced_icd9_code_has_a_canonical_page(client: TestClient) -> None:
    response = client.get("/slowniki/icd-9/00.00001")
    assert "Źródła: słownik ICD-9" in response.text
    assert "detail-source" not in response.text.split("Źródła: słownik ICD-9")[0]
    assert response.status_code == 200
    assert "Synthetic numeric procedure" in response.text
    assert "Obowiązuje od" in response.text


def test_code_urls_are_canonical_and_unknown_codes_are_real_404s(
    client: TestClient,
) -> None:
    redirect = client.get("/slowniki/icd-10/e11.0", follow_redirects=False)
    assert redirect.status_code == 301
    assert redirect.headers["location"] == "/slowniki/icd-10/E11.0"
    missing = client.get("/slowniki/icd-10/Z99.9")
    assert_designed_not_found(missing)
    assert '<h1 id="not-found-title">Nie ma kodu Z99.9 w słowniku ICD-10</h1>' in (
        missing.text
    )
    assert '<meta name="robots" content="noindex, follow">' in missing.text
    assert_designed_not_found(client.get("/slowniki/icd-11/A01"))
    assert client.get("/slowniki/icd-10/E11.0?q=cukrzyca").status_code == 400


def test_dictionary_sitemaps_list_every_code_page(client: TestClient) -> None:
    icd10 = client.get("/sitemap-icd-10.xml")
    assert icd10.status_code == 200
    assert icd10.headers["content-type"].startswith("application/xml")
    assert "<loc>https://minoshealth.pl/slowniki/icd-10/E11.0</loc>" in icd10.text
    icd9 = client.get("/sitemap-icd-9.xml").text
    assert "<loc>https://minoshealth.pl/slowniki/icd-9/A01</loc>" in icd9
    assert "<loc>https://minoshealth.pl/slowniki/icd-9/00.00001</loc>" in icd9
    assert client.get("/sitemap-icd-11.xml").status_code == 404


def test_dictionary_hubs_link_their_top_level_without_javascript(
    client: TestClient,
) -> None:
    # The tree loads from /api/, which robots.txt disallows; these links are a
    # crawler's only way from a hub to the code pages (#342).
    hub = client.get("/slowniki/icd-10")
    assert hub.status_code == 200
    assert hub.headers["cache-control"] == "no-cache"
    assert '<meta name="robots" content="index, follow">' in hub.text
    assert '<script defer src="/dictionary.js"></script>' in hub.text
    assert "{{" not in hub.text
    index = hub.text.split('class="source-note chapter-index"')[1].split("</details>")[
        0
    ]
    links = cast(list[str], re.findall(r'href="(/slowniki/icd-10/[^"]+)"', index))
    assert links and all(client.get(link).status_code == 200 for link in links)
    # Codes outside the workbook hierarchy are listed too: no tree row links them.
    icd9 = client.get("/slowniki/icd-9").text
    assert "Spis kodów spoza hierarchii (" in icd9
    assert 'href="/slowniki/icd-9/00.00001"' in icd9
    icd11 = client.get("/slowniki/icd-11")
    assert icd11.status_code == 200 and "chapter-index" not in icd11.text
    assert client.get("/slowniki/icd-10?x=1").status_code == 400


def test_source_text_is_escaped_in_markup_and_structured_data() -> None:
    hostile = '</script><img src=x onerror="alert(1)">'
    page = code_page(
        DICTIONARIES["icd-10"],
        {"code": "A01", "label": hostile, "attributes": [], "notes": [], "path": []},
        [],
        "013",
        supporting=False,
    )
    assert "<img" not in page
    assert hostile not in page
    assert structured_data(page)[0]["name"] == hostile


def test_a_shedding_api_answers_in_the_visitors_format_and_keeps_monitoring(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Uvicorn's own limit answers bare text, which visitors read as an outage (#296).
    monkeypatch.setattr("minos.http.app.MAX_IN_FLIGHT", 0)

    page = client.get("/slowniki/icd-10/E11.0")
    assert page.status_code == 429
    assert page.headers["content-type"].startswith("text/html")
    assert page.headers["retry-after"] == "1"
    assert '<script src="/retry.js" defer></script>' in page.text
    assert 'href="/slowniki/icd-10/E11.0"' in page.text
    assert recorded_path(page.text) == "/unavailable"

    api = client.get("/api/v1/releases")
    assert (api.status_code, api.json()["error"]["code"]) == (429, "busy")

    assert client.get("/readyz").status_code == 200
    assert client.get("/healthz").status_code == 200
    assert client.get("/sitemap-icd-10.xml").status_code == 200
    assert client.get("/slowniki/icd-10").status_code == 200


def test_mcp_is_not_shed_at_the_door_and_reports_busy_from_its_tools(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A tool spends a slot only for the API route it calls; counting the outer
    # call too let eight agents shut out the website.
    monkeypatch.setattr("minos.http.app.MAX_IN_FLIGHT", 0)
    answer = client.post(
        "/mcp",
        headers={
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-11-25",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "search_codes",
                "arguments": {"query": "cukrzyca", "systems": ["icd10-pl"]},
            },
        },
    )
    assert answer.status_code == 200
    systems = cast(
        list[dict[str, object]],
        answer.json()["result"]["structuredContent"]["systems"],
    )
    assert [item["status"] for item in systems] == ["BUSY"]


def test_a_shed_page_escapes_the_path_it_echoes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("minos.http.app.MAX_IN_FLIGHT", 0)
    page = client.get("/%22%3E%3Cscript%3Ealert(1)%3C/script%3E")
    assert page.status_code == 429
    assert "<script>alert(1)" not in page.text


def test_the_slot_returns_after_success_and_after_a_failure(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A leaked slot would answer 429 to every visitor while health stays green.
    monkeypatch.setattr("minos.http.app.MAX_IN_FLIGHT", 1)
    entered, release = threading.Event(), threading.Event()
    real: Callable[..., tuple[int, str]] = render_code

    def held(*arguments: object) -> tuple[int, str]:
        entered.set()
        assert release.wait(5)
        return real(*arguments)

    monkeypatch.setattr("minos.http.app.render_code", held)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(client.get, "/slowniki/icd-10/E11.0")
        assert entered.wait(5)
        assert client.get("/slowniki/icd-10/E11.0").status_code == 429
        release.set()
        assert first.result(5).status_code == 200
    monkeypatch.setattr("minos.http.app.render_code", real)
    assert client.get("/slowniki/icd-10/E11.0").status_code == 200

    def broken(*_arguments: object) -> tuple[int, str]:
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr("minos.http.app.render_code", broken)
    assert client.get("/slowniki/icd-10/E11.0").status_code == 503
    monkeypatch.setattr("minos.http.app.render_code", real)
    assert client.get("/slowniki/icd-10/E11.0").status_code == 200


@pytest.mark.parametrize(
    ("reason", "retries"),
    [("busy", True), ("query_timeout", True), ("limit_exceeded", False)],
)
def test_only_a_passing_failure_retries_by_itself(
    reason: str, *, retries: bool
) -> None:
    page = recovery_page("icd-10", "E11.0", reason, "/x")
    assert ("/retry.js" in page) is retries
    assert recorded_path(page) == "/unavailable"


@pytest.mark.parametrize(
    ("reason", "retries"),
    [("busy", True), ("query_timeout", True), ("limit_exceeded", False)],
)
def test_a_jgp_page_retries_only_a_passing_failure(
    reason: str, *, retries: bool
) -> None:
    page = error_page(504, reason, None, None)
    assert ("/retry.js" in page) is retries
    assert recorded_path(page) == "/unavailable"


def test_uvicorn_stays_a_backstop_above_the_guard() -> None:
    entrypoint = (ROOT / "packaging/api/Dockerfile").read_text()
    limit = re.search(r'"--limit-concurrency", "(\d+)"', entrypoint)
    assert limit is not None and int(limit[1]) > MAX_IN_FLIGHT
    # Each proxied request holds two edge connections. The most the edge can send
    # must reach the guard: past uvicorn's limit a visitor gets its bare text.
    edge = (ROOT / "infra/ansible/files/edge-nginx.conf").read_text()
    connections = re.search(r"worker_connections (\d+);", edge)
    assert connections is not None and int(limit[1]) >= int(connections[1]) // 2


# Why: a dataset id that is not 64 hex digits fails COMPARISON_ROUTE.
INVALID_COMPARISON = (
    f"/jgp/porownaj/{'x' * 64}/2026-09-30/catalog-before"
    + "/2026-10-01/catalog-after/wszystkie/A01"
)


@pytest.mark.parametrize(
    ("path", "section"),
    [
        # Why: these page routes answered the API's JSON envelope before #411.
        ("/slowniki/icd-10/E11.0/jgp/2026-02-30", "/slowniki"),
        ("/slowniki/icd-11/A01/jgp/2026-07-01", "/slowniki"),
        ("/slowniki/icd-10/E11.0/jgp/2026-07-01/1b/1", "/slowniki"),
        ("/slowniki/icd-12/A01", "/slowniki"),
        ("/jgp/2026-02-30", "/jgp"),
        ("/jgp/2026-07-01/zakres/0", "/jgp"),
        pytest.param(INVALID_COMPARISON, "/jgp", id="invalid-comparison"),
    ],
)
def test_every_page_route_404_is_the_designed_page(
    client: TestClient, path: str, section: str
) -> None:
    answer = client.get(path)
    assert_designed_not_found(answer)
    current = re.findall(r'<a href="([^"]+)" aria-current="page">', answer.text)
    assert current and set(current) == {section}


def test_api_routes_keep_their_json_404(client: TestClient) -> None:
    for path in (
        "/api/v1/tree/no-such-release/0",
        "/api/v1/procedure-ranks/no-such-release/A01",
    ):
        answer = client.get(path)
        assert answer.status_code == 404
        assert answer.json()["error"]["code"] == "not_found"


def described(
    label: str,
    notes: list[dict[str, str]],
    attributes: list[dict[str, str]] | None = None,
    summaries: tuple[str, ...] = (),
) -> str:
    page = code_page(
        DICTIONARIES["icd-10"],
        {
            "code": "A01",
            "label": label,
            "attributes": attributes or [],
            "notes": notes,
            "path": [],
        },
        [{"ordinal": n, "code": f"A01.{n}", "label": "x"} for n in range(4)],
        "013",
        supporting=False,
        jgp=JgpPanel("", "", "", "", "", "", bool(summaries), summaries),
    )
    found = re.search(r'<meta name="description" content="([^"]*)">', page)
    assert found is not None
    return found[1]


CHILD_CODES = "Kody podrzędne: A01.0, A01.1, A01.2 i dalsze."


@pytest.mark.parametrize(
    ("kind", "text", "sentence"),
    [
        ("includes", "dur " * 60, f"Obejmuje: {' '.join(['dur'] * 19)}..."),
        ("includes", f"{'x' * 70} itp. dalszy ciąg", f"Obejmuje: {'x' * 70} itp..."),
        ("includes", "Dur rzekomy itp.", "Obejmuje: Dur rzekomy itp."),
        ("includes", "Dur rzekomy;", "Obejmuje: Dur rzekomy."),
        ("term", f"https://example.test/{'x' * 80} dalej", ""),
        ("term", "   ", ""),
    ],
)
def test_a_description_note_is_whole_visibly_cut_or_left_out(
    kind: str, text: str, sentence: str
) -> None:
    found = described("Dur brzuszny", [{"kind": kind, "code": "", "text": text}])

    expected = ["Kod ICD-10 A01: Dur brzuszny.", sentence, CHILD_CODES]
    assert found == " ".join(part for part in expected if part)


def test_a_description_names_inclusions_kept_as_a_source_attribute() -> None:
    attribute = {"name": "Obejmuje", "key": "wlaczenia", "value": "Dur rzekomy"}

    found = described("Dur brzuszny", [], [attribute])

    assert (
        found == f"Kod ICD-10 A01: Dur brzuszny. Obejmuje: Dur rzekomy. {CHILD_CODES}"
    )


def test_a_description_leaves_out_a_fact_that_does_not_fit() -> None:
    name = "n" * 190
    note = {"kind": "includes", "code": "", "text": "Dur rzekomy"}

    assert described(name, [note]) == f"Kod ICD-10 A01: {name}."


@pytest.mark.parametrize(
    ("length", "kept"),
    [
        (100, "2 grupy JGP (A01, A02), hospitalizacja 6 543 pkt bazowych."),
        (150, "2 grupy JGP (A01, A02)."),
    ],
)
def test_a_description_keeps_the_groups_when_the_points_do_not_fit(
    length: int, kept: str
) -> None:
    name = "n" * length
    short = "2 grupy JGP (A01, A02)"

    found = described(
        name, [], summaries=(f"{short}, hospitalizacja 6 543 pkt bazowych", short)
    )

    assert found.startswith(f"Kod ICD-10 A01: {name}. {kept}")


def test_a_description_adds_no_second_period_after_a_name() -> None:
    found = described("Dur, paradur itd.", [])

    assert found == f"Kod ICD-10 A01: Dur, paradur itd. {CHILD_CODES}"
