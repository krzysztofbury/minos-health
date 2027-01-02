import html
import json
import re
import shutil
import struct
import subprocess
from dataclasses import replace
from html.parser import HTMLParser
from pathlib import Path
from typing import cast, override
from urllib.parse import parse_qs, urlsplit

import pytest

from scripts.build_site import (
    HUB_PAGES,
    PAGES,
    SITEMAP_PATHS,
    Mode,
    render_page,
    render_page_shell,
    render_site,
)

ROOT = Path(__file__).resolve().parents[2]
ANALYTICS_SCRIPT = '<script type="module" src="/plausible-init.js"></script>'


class Metadata(HTMLParser):
    def __init__(self, page: str) -> None:
        super().__init__()
        self.values: dict[str, str | None] = {}
        self.feed(page)

    @override
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "meta":
            values = dict(attrs)
            key = values.get("property") or values.get("name")
            if key:
                self.values[key] = values.get("content")


@pytest.mark.parametrize("mode", ["maintenance", "validation"])
def test_social_metadata_matches_the_served_site_artifact(mode: Mode) -> None:
    files = render_site(mode)
    for name, content in files.items():
        if not name.endswith(".html"):
            continue
        metadata = Metadata(content.decode()).values
        assert metadata["twitter:title"] == metadata["og:title"]
        assert metadata["twitter:description"] == metadata["description"]
        assert metadata["og:description"] == metadata["description"]
        if mode == "maintenance":
            assert metadata["twitter:card"] == "summary"
            assert "og:image" not in metadata
        else:
            assert metadata["twitter:card"] == "summary_large_image"
            assert (
                metadata["og:image"] == "https://minoshealth.pl/social-preview-v2.jpg"
            )
            assert metadata["twitter:image"] == metadata["og:image"]
            assert metadata["og:image:type"] == "image/jpeg"
            assert metadata["og:image:width"] == "1200"
            assert metadata["og:image:height"] == "630"
            assert metadata["twitter:image:alt"] == metadata["og:image:alt"]
    if mode == "validation":
        image = files["social-preview-v2.jpg"]
        assert image[:3] == b"\xff\xd8\xff"
        # Baseline frame header: precision, then height and width.
        assert b"\xff\xc0\x00\x11\x08" + struct.pack(">HH", 630, 1200) in image
        assert len(image) < 500 * 1024


def test_no_public_page_calls_minos_or_its_use_noncommercial() -> None:
    pages = {
        f"{mode}/{name}": content.decode()
        for mode in ("maintenance", "validation")
        for name, content in render_site(mode).items()
        if name.endswith((".html", ".txt"))
    }
    pages |= {page.path: render_page(page, "validation") for page in HUB_PAGES}
    wording = re.compile(r"niekomerc|non.?commercial", re.IGNORECASE)

    assert {"validation/llms.txt", "maintenance/terms.html"} <= set(pages)
    assert sorted(name for name, page in pages.items() if wording.search(page)) == []


@pytest.mark.parametrize("mode", ["maintenance", "validation"])
def test_the_privacy_policy_gives_mcp_counts_their_own_retention(mode: Mode) -> None:
    page = " ".join(render_site(mode)["privacy-policy.html"].decode().split())
    retention = page.split("9. Okres przechowywania</h2>")[1].split("</section>")[0]

    assert "Zagregowane statystyki Plausible przechowujemy" in retention
    assert (
        "Dzienne liczby sesji i wywołań serwera MCP przechowujemy na serwerze Minos"
        " bez ustalonego terminu usunięcia; nie zawierają danych osobowych."
    ) in retention


@pytest.mark.parametrize("mode", ["maintenance", "validation"])
def test_the_privacy_policy_names_every_opinion_event_group(mode: Mode) -> None:
    page = " ".join(render_site(mode)["privacy-policy.html"].decode().split())
    analytics = page.split("4. Analityka Plausible</h2>")[1].split("</section>")[0]

    for told in (
        "otwarcie ramki",
        "wybraną rolę",
        "Napisz e-mail",
        "Do Not Track",
        "Global Privacy Control",
    ):
        assert told in analytics, told


@pytest.mark.parametrize("mode", ["maintenance", "validation"])
def test_the_privacy_policy_names_grouper_sets_storage_and_links(mode: Mode) -> None:
    page = " ".join(render_site(mode)["privacy-policy.html"].decode().split())
    storage = page.split("7. Cookies i podobne technologie</h2>")[1].split(
        "</section>"
    )[0]
    grouper = page.split("5. Wyszukiwarka, słowniki, Gruper i serwer MCP</h2>")[
        1
    ].split("</section>")[0]

    assert "minos.grouper.sets.v1" in storage
    assert "współczynnika Twojego szpitala" in grouper
    assert "nie wysyła fragmentu adresu do serwera" in grouper


def test_the_agents_page_states_the_counts_as_the_only_thing_kept_beside_logs() -> None:
    page = " ".join(render_site("validation")["agents.html"].decode().split())

    assert (
        "Poza logami zapisujemy tylko dzienne liczby sesji oraz wywołań i błędów"
        " każdego narzędzia, bez argumentów, adresów IP i danych o kliencie."
    ) in page


def test_home_metadata_covers_reference_jgp_without_claiming_a_grouper() -> None:
    page = render_site("validation")["index.html"].decode()
    metadata = Metadata(page).values
    assert (
        metadata["og:title"] == "Minos Health - wyszukiwarka ICD-10, ICD-9 i grup JGP"
    )
    assert metadata["description"] == (
        "Bezpłatna wyszukiwarka rozpoznań ICD-10 PL, procedur ICD-9 PL i grup JGP."
        + " Sprawdź warunki grupowania, punkty bazowe i źródła NFZ."
    )
    structured = page.split('<script type="application/ld+json">')[1].split(
        "</script>"
    )[0]
    assert json.loads(structured)["description"] == metadata["description"]


def test_social_title_and_description_escape_untrusted_metadata() -> None:
    hostile = '"><img src=x onerror="alert(1)"> & opis'
    home = next(page for page in PAGES if page.output == "index.html")
    page = render_page(replace(home, title=hostile, description=hostile), "validation")
    assert "<img" not in page
    metadata = Metadata(page).values
    assert metadata["twitter:title"] == hostile
    assert metadata["og:description"] == hostile


def _allowed(robots: str, path: str) -> bool:
    """RFC 9309 matching: the longest rule wins, and `*` matches any characters."""
    best = (0, True)
    for line in robots.splitlines():
        field, _, value = line.partition(": ")
        if field in ("Allow", "Disallow") and re.match(
            ".*".join(map(re.escape, value.split("*"))), path
        ):
            best = max(best, (len(value), field == "Allow"))
    return best[1]


def test_robots_keep_crawlers_on_the_indexable_pages() -> None:
    robots = render_site("validation")["robots.txt"].decode()
    for path in (
        *SITEMAP_PATHS,
        "/jgp",
        "/jgp/G35",
        "/jgp/D53A",
        "/jgp/a01",
        "/sitemap-jgp.xml",
        "/slowniki/icd-9/52.191",
        "/sitemap.xml",
    ):
        assert _allowed(robots, path), path
    for path in (
        "/api/v1/releases",
        "/jgp/2026-10-31",
        "/jgp/2026-10-31/G35",
        "/jgp/2026-10-31/zakres/48",
        "/jgp/2026-10-31/listy/1a/448/1",
        "/jgp/porownaj/a/b",
        "/slowniki/icd-9/52.191/jgp/2026-10-31",
    ):
        assert not _allowed(robots, path), path


def test_the_edge_404_is_the_designed_page_with_a_working_search() -> None:
    page = render_site("validation")["404.html"].decode()
    assert '<p class="not-found-label">Błąd 404</p>' in page
    assert '<form class="not-found-search" id="not-found-search" role="search"' in page
    search = page.split('id="not-found-search"')[1].split("</form>")[0]
    assert search.count(" disabled>") == 2 and " data-home-search>" in search
    shortcuts = re.findall(r'<a class="start-link" href="([^"]+)"', page)
    assert shortcuts == ["/slowniki/icd-10", "/slowniki/icd-9", "/jgp", "/gruper"]


def _every_page() -> dict[str, str]:
    pages = {
        f"{mode} {name}": content.decode()
        for mode in ("maintenance", "validation")
        for name, content in render_site(mode).items()
        if name.endswith(".html")
    }
    pages |= {page.path: render_page(page, "validation") for page in HUB_PAGES}
    pages |= {
        shell.name: shell.read_text(encoding="utf-8")
        for shell in (ROOT / "src/minos/http").glob("page_shell*.html")
    }
    pages["generated shell"] = render_page_shell()
    return pages


def test_every_page_offers_the_opinion_box_closed_above_the_footer_links() -> None:
    for name, page in _every_page().items():
        footer = page.split('<footer class="site-footer">')[1]
        box = footer.split("<details")[1].split("</details>")[0]
        assert page.count('id="opinion"') == 1, name
        assert " open" not in box.split(">")[0], name
        assert footer.index("</details>") < footer.index('class="footer-nav"'), name
        assert "Nie wpisuj danych pacjentów." in box, name
        assert ">kontakt@minoshealth.pl<" in box, name


def test_the_opinion_email_carries_two_questions_and_nothing_about_the_visit() -> None:
    for name, page in _every_page().items():
        box = page.split('id="opinion"')[1].split("</details>")[0]
        link = urlsplit(html.unescape(box.split('href="')[1].split('"')[0]))
        assert (link.scheme, link.path) == ("mailto", "kontakt@minoshealth.pl"), name
        assert "+" not in link.query, name
        assert parse_qs(link.query, strict_parsing=True) == {
            "subject": ["Opinia o Minos Health"],
            "body": [
                "Czego brakuje?\r\n\r\n\r\nDo czego tego używasz?\r\n\r\n\r\n"
                + "Nie wpisuj danych pacjentów."
            ],
        }, name


def test_the_opinion_box_uses_exactly_the_events_analytics_lets_through() -> None:
    script = (ROOT / "apps/web/plausible-init.js").read_text()
    allowed = cast(list[str], re.findall(r'"(Opinia: [^"]+)"', script))
    assert len(allowed) == len(set(allowed)) == 7
    for name, page in _every_page().items():
        used = cast(list[str], re.findall(r'data-event="([^"]+)"', page))
        assert sorted(used) == sorted(allowed), name


def test_each_opinion_control_counts_under_the_event_its_label_names() -> None:
    for name, page in _every_page().items():
        controls = cast(
            list[tuple[str, str]],
            re.findall(
                r'data-event="([^"]+)">\s*(?:<summary><span[^>]*></span>)?([^<]+)<',
                page,
            ),
        )
        assert [(label, event) for event, label in controls] == [
            ("Czego brakuje w Minos Health?", "Opinia: otwarcie"),
            ("Kodowanie", "Opinia: rola kodowanie"),
            ("Lekarz / lekarka", "Opinia: rola lekarz"),
            ("Rozliczenia", "Opinia: rola rozliczenia"),
            ("Programowanie", "Opinia: rola programowanie"),
            ("Inna rola", "Opinia: rola inna"),
            ("Napisz e-mail", "Opinia: e-mail"),
        ], name


def test_only_the_edge_that_serves_the_opinion_script_loads_it() -> None:
    from scripts.build_validation_edge import (
        _routes,  # pyright: ignore[reportPrivateUsage]
    )

    tag = '<script defer src="/opinion.js"></script>'
    for name, page in _every_page().items():
        head = page.split("</head>")[0]
        assert head.count(tag) == (0 if name.startswith("maintenance") else 1), name
        if tag in head:
            assert head.index("/plausible-init.js") < head.index(tag), name
    assert "opinion.js" in render_site("validation")
    assert "location = /opinion.js {" in _routes()


def test_every_page_template_loads_analytics_once_in_the_head() -> None:
    pages = _every_page()
    assert {"page_shell.html", "page_shell_jgp.html", "page_shell_sources.html"} < set(
        pages
    )
    for name, page in pages.items():
        head = page.split("</head>")[0]
        assert page.count("plausible-init.js") == head.count(ANALYTICS_SCRIPT) == 1, (
            name
        )


def test_every_script_comes_from_our_own_site() -> None:
    for name, page in _every_page().items():
        sources = cast(list[str], re.findall(r'<script[^>]* src="([^"]+)"', page))
        assert sources, name
        assert all(re.match(r"/[^/]", source) for source in sources), name
    config = (ROOT / "infra/ansible/files/edge-nginx.conf").read_text()
    policies = cast(
        list[str], re.findall(r'Content-Security-Policy "([^"]+)" always', config)
    )
    assert len(policies) == 1
    directives = dict(item.strip().split(" ", 1) for item in policies[0].split(";"))
    assert directives["script-src"] == "'self'"
    assert directives["connect-src"] == "'self' https://plausible.io"


def test_the_footer_links_the_data_versions_and_never_states_one_itself() -> None:
    for name, page in _every_page().items():
        footer = page.split('<footer class="site-footer">')[1]
        lines = re.findall(r'<a id="data-versions"[^>]*>([^<]*)</a>', footer)
        assert lines == ([] if name.startswith("maintenance") else ["Wersje danych"]), (
            name
        )


def test_only_static_pages_without_their_own_release_read_load_the_versions() -> None:
    loading = {name for name, page in _every_page().items() if "data-load" in page}

    assert loading == {
        f"validation {name}"
        for name in (
            "404.html",
            "agents.html",
            "dictionaries.html",
            "privacy-policy.html",
            "terms.html",
        )
    } | {"validation sources.html"}


def test_the_dictionary_list_leaves_versions_to_the_live_data() -> None:
    page = render_site("validation")["dictionaries.html"].decode()

    assert re.findall(r'<span data-version="([^"]+)"></span>', page) == [
        "icd10-pl",
        "icd9-pl",
        "icd11-pl",
    ]
    assert not re.search(r"wersja \d", page)
    assert re.findall(
        r'<span class="dictionary-meta">([^<]*)<span data-version="[^"]+"></span></span>',
        page,
    ) == ["Rozpoznania", "Procedury", "Rozpoznania, polska wersja przedostateczna"]


@pytest.mark.parametrize(
    ("system", "source"),
    [
        ("icd-10", "Rejestru Systemów Kodowania"),
        ("icd-9", "Centralnych Zasobów Słownikowych NFZ"),
        ("icd-11", "Rejestru Systemów Kodowania"),
    ],
)
def test_each_dictionary_page_names_the_source_the_list_leaves_out(
    system: str, source: str
) -> None:
    page = (ROOT / f"src/minos/http/hub_{system}.html").read_text()

    assert source in page.split("<main")[1].split("</main>")[0]


def test_every_inner_page_has_the_header_search_that_no_browser_submits() -> None:
    without = {"validation index.html", "validation unavailable.html"}
    for name, page in _every_page().items():
        header = page.split('<header class="site-header">')[1].split("</header>")[0]
        fields: list[str] = re.findall(
            r'<(?:input|button) [^>]*(?:id="header-query"|type="submit")[^>]*>', header
        )
        if name in without or name.startswith("maintenance"):
            assert fields == [], name
            continue
        assert len(fields) == 2, name
        assert all(field.endswith(" disabled>") for field in fields), name


def test_both_menus_list_the_dictionaries_under_their_page() -> None:
    dictionaries = [
        "/slowniki",
        "/slowniki/icd-10",
        "/slowniki/icd-9",
        "/slowniki/icd-11",
    ]
    validation = ["/", *dictionaries, "/jgp", "/gruper", "/zrodla"]
    for name, page in _every_page().items():
        header = page.split('<header class="site-header">')[1].split("</header>")[0]
        menus = [
            re.findall(r'href="([^"]+)"', nav) for nav in header.split("<nav ")[1:]
        ]
        expected = ["/", "/zrodla"] if name.startswith("maintenance") else validation
        assert menus == [expected, expected], name


def test_every_validation_page_loads_the_shared_script_from_the_edge() -> None:
    from scripts.build_validation_edge import (
        _routes,  # pyright: ignore[reportPrivateUsage]
    )

    for name, page in _every_page().items():
        assert page.count('src="/site.js"') == (
            0 if name.startswith("maintenance") else 1
        ), name
    assert "site.js" in render_site("validation")
    assert "location = /site.js {" in _routes()


def test_every_script_the_grouper_page_loads_is_built_and_routed() -> None:
    from scripts.build_validation_edge import (
        _routes,  # pyright: ignore[reportPrivateUsage]
    )

    files = render_site("validation")
    page = files["grouper.html"].decode()
    loaded: list[str] = re.findall(r'<script defer src="/([a-z]+\.js)"', page)
    assert loaded.index("hospital.js") < loaded.index("sets.js")
    assert loaded.index("sets.js") < loaded.index("grouper.js")
    for name in loaded:
        assert name in files
        assert f"location = /{name} {{" in _routes(), name


@pytest.mark.parametrize("suite", ["hospital", "plausible", "sets", "site"])
def test_page_script_suite(suite: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for the page script suite")
    completed = subprocess.run(
        [
            node,
            "--experimental-vm-modules",
            "--test",
            f"tests/js/{suite}.test.mjs",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
