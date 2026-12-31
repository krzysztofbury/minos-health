"""Render every public page from one layout so header, footer and styles match.

The maintenance edge (Ansible) receives the API-free subset, committed under
infra/ansible/files and verified with --check. The validation edge adds the
search, dictionary and error pages that need the reference API.
"""

import argparse
import html
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, final
from urllib.parse import quote

from minos.domain.wards import WARDS
from minos.http.pages import DATA_VERSIONS, SEARCH_ICON, not_found_content
from minos.http.source_flow_view import render_source_flow, render_source_state

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps/web"
SITE = WEB / "site"
MAINTENANCE_OUTPUT = ROOT / "infra/ansible/files"
PAGE_SHELL = ROOT / "src/minos/http/page_shell.html"
JGP_PAGE_SHELL = ROOT / "src/minos/http/page_shell_jgp.html"
SOURCES_PAGE_SHELL = ROOT / "src/minos/http/page_shell_sources.html"
SOURCES_CONTENT = ROOT / "src/minos/http/source_catalog.html"
type Mode = Literal["maintenance", "validation"]
PLAUSIBLE = (
    '    <script defer src="/plausible-init.js"></script>\n'
    + '    <script async src="https://plausible.io/js/pa-NFvtUdLPyyrZ5D9U4M1M9.js"></script>\n'
)
SITE_SCRIPTS = (
    '    <script defer src="/opinion.js"></script>\n'
    + '    <script defer src="/site.js"></script>\n'
)
OPINION_MAILTO = html.escape(
    "mailto:kontakt@minoshealth.pl?subject="
    + quote("Opinia o Minos Health")
    + "&body="
    + quote(
        "Czego brakuje?\r\n\r\n\r\nDo czego tego używasz?\r\n\r\n\r\n"
        + "Nie wpisuj danych pacjentów."
    )
)
DICTIONARIES = (("icd-10", "ICD-10"), ("icd-9", "ICD-9"), ("icd-11", "ICD-11"))
# Why: the field stays disabled until site.js runs, so no browser sends a query in a URL.
HEADER_SEARCH = (
    '        <button class="find-toggle" id="find-toggle" type="button"'
    + ' aria-expanded="false" aria-controls="header-find" aria-label="Szukaj" hidden>'
    + f"{SEARCH_ICON}</button>\n"
    + '        <form class="header-find" id="header-find" role="search"'
    + ' aria-label="Szukaj w całym serwisie" autocomplete="off" novalidate data-home-search>\n'
    + '          <div class="header-find-box">\n'
    + '            <label class="visually-hidden" for="header-query">Kod lub nazwa</label>\n'
    + '            <input id="header-query" name="q" type="search" maxlength="120"'
    + ' spellcheck="false" enterkeyhint="search" autocapitalize="none" autocorrect="off"'
    + ' placeholder="Kod lub nazwa" aria-keyshortcuts="/" disabled>\n'
    + '            <button type="submit" aria-label="Szukaj" disabled>'
    + f"{SEARCH_ICON}</button>\n"
    + '            <kbd class="search-key" aria-hidden="true">/</kbd>\n'
    + "          </div>\n"
    + "        </form>\n"
)
FONT_PRELOAD = (
    '    <link rel="preload" href="/fonts/atkinson-next-400.woff2" as="font"'
    + ' type="font/woff2" crossorigin>\n'
)
SOCIAL_IMAGE = """    <meta property="og:image" content="https://minoshealth.pl/social-preview-v2.jpg">
    <meta property="og:image:type" content="image/jpeg">
    <meta property="og:image:width" content="1200">
    <meta property="og:image:height" content="630">
    <meta property="og:image:alt" content="Minos Health - rozpoznania ICD-10, procedury ICD-9 i grupy JGP">
    <meta name="twitter:image" content="https://minoshealth.pl/social-preview-v2.jpg">
    <meta name="twitter:image:alt" content="Minos Health - rozpoznania ICD-10, procedury ICD-9 i grupy JGP">
"""
FONTS = (
    "atkinson-next-400.woff2",
    "atkinson-next-600.woff2",
    "atkinson-next-700.woff2",
    "atkinson-mono-400.woff2",
    "atkinson-mono-600.woff2",
)
RETIRED_STYLESHEET = (
    b"/* Retired: every page uses /site.css. Kept only because the Ansible\n"
    + b"   runtime inventory still deploys this file name. */\n"
)
UNAVAILABLE_HELP = (
    "Wyszukiwarka jest chwilowo niedostępna. Słowniki i zarządzenia znajdziesz"
    + ' w <a href="/zrodla">Źródłach danych</a>.'
)


def _json_ld(value: object) -> str:
    # JSON-LD is a data block, not executed script; escape "<" for HTML safety.
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (
        '    <script type="application/ld+json">'
        + text.replace("<", "\\u003c")
        + "</script>\n"
    )


SITE_JSON_LD = _json_ld(
    {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": "Minos Health",
        "url": "https://minoshealth.pl/",
        "inLanguage": "pl",
        "description": "Bezpłatna wyszukiwarka rozpoznań ICD-10 PL, procedur ICD-9 PL"
        + " i grup JGP. Sprawdź warunki grupowania, punkty bazowe i źródła NFZ.",
        "publisher": {
            "@type": "Organization",
            "name": "Data Craze Krzysztof Bury",
            "email": "kontakt@minoshealth.pl",
        },
    }
)
LIVE_HELP = (
    "Nie wpisuj danych pacjentów. Wyniki pokazują treść słownika"
    + " i nie przesądzają o rozliczeniu świadczenia."
)


@dataclass(frozen=True)
class Page:
    output: str
    source: str
    path: str
    title: str
    description: str
    robots: str
    nav: str | None
    modes: tuple[Mode, ...]
    script: str | None = None
    body_class: str = ""
    head_extra: str = ""
    values: dict[str, str] = field(default_factory=dict[str, str])
    computed: Callable[[], dict[str, str]] | None = None


def _dictionary_tabs(current: str) -> str:
    tabs: list[str] = []
    for path, label in (
        ("/slowniki/icd-10", "ICD-10"),
        ("/slowniki/icd-9", "ICD-9"),
        ("/slowniki/icd-11", "ICD-11"),
    ):
        state = ' aria-current="page"' if path == current else ""
        tabs.append(
            f'          <a class="dictionary-tab" role="listitem" href="{path}"{state}>{label}</a>'
        )
    return "\n".join(tabs)


# Why: the maintenance edge has no search, so it has no ward picker either.
WARD_PICKER = (
    '            <div class="ward">\n'
    + '              <label class="ward-label" for="ward-select">Mój oddział <span>(tylko JGP)</span></label>\n'
    + '              <select id="ward-select" name="ward" aria-describedby="ward-hint">\n'
    + '                <option value="">Wszystkie oddziały</option>\n'
    + "".join(
        f'                <option value="{ward.slug}">{html.escape(ward.name)}</option>\n'
        for ward in WARDS
    )
    + "              </select>\n"
    + '              <button class="ward-clear" id="ward-clear" type="button"'
    + ' aria-label="Wyczyść oddział" title="Wyczyść oddział" hidden>'
    + '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    + '<path d="M6 6l12 12M18 6 6 18"/></svg></button>\n'
    + '              <p class="visually-hidden" id="ward-hint">Zawęża tylko grupy JGP'
    + " do zakresu świadczeń oddziału w katalogu.</p>\n"
    + '              <p class="visually-hidden" id="ward-status" role="status"></p>\n'
    + "            </div>\n"
)

JGP_SHORTCUT = (
    '          <li><a class="start-link" href="/jgp"><strong>Grupy JGP</strong>'
    + "<span>Punkty bazowe grup na wybrany dzień</span></a></li>\n"
)

ICD10_NOTE = (
    "<p>Źródłem jest Rejestr Systemów Kodowania (RSK, Centrum e-Zdrowia) i Biuro"
    + " Światowej Organizacji Zdrowia w Polsce. Treść i jej przekształcenia są"
    + ' objęte licencją <a href="https://creativecommons.org/licenses/by-nc-sa/3.0/igo/"'
    + ' rel="noopener noreferrer">CC BY-NC-SA 3.0 IGO</a>.</p>'
    + "<p>Tłumaczenie polskie nie zostało przygotowane przez WHO; WHO nie odpowiada"
    + " za jego treść ani poprawność. Wiążące jest angielskie wydanie WHO 2019."
    + " Minos zachowuje tekst i układ źródła; żaden wydawca nie popiera Minos.</p>"
)
# The WHO translation agreement (TR/24/013, clause 7) fixes this disclaimer.
ICD11_NOTE = (
    "<p>Źródłem jest polska wersja językowa ICD-11 (MMS, wydanie WHO 2026-01)"
    + " z Rejestru Systemów Kodowania (RSK, Centrum e-Zdrowia). Jest to wersja"
    + " przedostateczna (pre-released), opublikowana do konsultacji. Jej"
    + " udostępnienie nie oznacza, że ICD-11 wchodzi w życie: nie służy do"
    + " rozliczeń NFZ, które nadal opierają się na ICD-10.</p>"
    + "<p>Tłumaczenie nie zostało dokonane przez Światową Organizację Zdrowia"
    + " (WHO) i WHO nie ponosi za nie odpowiedzialności. W przypadku jakichkolwiek"
    + " rozbieżności między wersją angielską a tłumaczeniem wersją wiążącą i"
    + " autentyczną jest oryginalna wersja angielska. Oryginalna wersja angielska"
    + ' i tłumaczenie są dostępne na platformie <a href="https://icd.who.int"'
    + ' rel="noopener noreferrer">WHO ICD-11</a>. Tłumaczenie jest dostępne na'
    + ' warunkach licencji <a href="https://creativecommons.org/licenses/by-nd/4.0/"'
    + ' rel="noopener noreferrer">CC BY-ND 4.0</a>; Minos pokazuje kody, nazwy,'
    + " identyfikatory WHO (URI) i teksty bez zmian. Żaden wydawca nie popiera"
    + " Minos.</p>"
    + "<p>International Classification of Diseases, Eleventh Revision (ICD-11),"
    + " World Health Organization (WHO) 2019 https://icd.who.int/browse11."
    + " Licensed under the Creative Commons Attribution-NoDerivatives 3.0 IGO"
    + " licence (CC BY-ND 3.0 IGO).</p>"
)
ICD9_NOTE = (
    "<p>Kody, nazwy, statusy i daty pochodzą z Centralnych Zasobów Słownikowych"
    + " NFZ (CZS). CZS nie podaje hierarchii, dlatego układ działów pochodzi ze"
    + " skoroszytu ICD-9 PL tej samej wersji opublikowanego przez NFZ i jest"
    + " powiązany z CZS wyłącznie po dokładnym kodzie.</p>"
    + "<p>Źródła nie podają licencji; Minos udostępnia je do"
    + " celów referencyjnych. Żaden wydawca nie popiera Minos.</p>"
)

PAGES = (
    Page(
        "grouper.html",
        "grouper.html",
        "/gruper",
        "Gruper JGP - Minos Health",
        "Sprawdź kwalifikację i prześledź warunki grupowania zgłoszonego przypadku.",
        "noindex, nofollow",
        "/gruper",
        ("validation",),
        script="/grouper.js",
        body_class="page-grouper",
    ),
    Page(
        "maintenance-index.html",
        "home.html",
        "/",
        "Minos Health - przerwa techniczna",
        "Wyszukiwarka jest chwilowo niedostępna. Sprawdź oficjalne słowniki"
        + " i zarządzenia NFZ na stronie Źródła danych.",
        "noindex, nofollow",
        "/",
        ("maintenance",),
        body_class="page-home",
        values={
            "search_disabled": " disabled",
            "search_help": UNAVAILABLE_HELP,
            "ward_picker": "",
            # The maintenance edge has no reference API, so no JGP pages.
            "jgp_shortcut": "",
        },
    ),
    Page(
        "index.html",
        "home.html",
        "/",
        "Minos Health - wyszukiwarka ICD-10, ICD-9 i grup JGP",
        "Bezpłatna wyszukiwarka rozpoznań ICD-10 PL, procedur ICD-9 PL i grup JGP."
        + " Sprawdź warunki grupowania, punkty bazowe i źródła NFZ.",
        "index, follow",
        "/",
        ("validation",),
        script="/search.js",
        body_class="page-home",
        head_extra=SITE_JSON_LD,
        values={
            "search_disabled": "",
            "search_help": LIVE_HELP,
            "ward_picker": WARD_PICKER,
            "jgp_shortcut": JGP_SHORTCUT,
        },
    ),
    Page(
        "dictionaries.html",
        "dictionaries.html",
        "/slowniki",
        "Słowniki - Minos Health",
        "Przeglądaj pełne słowniki ICD-10, ICD-9 i ICD-11 w układzie źródła.",
        "index, follow",
        "/slowniki",
        ("validation",),
    ),
    Page(
        "sources.html",
        "sources.html",
        "/zrodla",
        "Źródła danych medycznych - Minos Health",
        "Przejrzyj słowniki medyczne i zarządzenia NFZ. Sprawdź wersję, historię zmian"
        + " i daty dokumentów oraz otwórz pliki w oficjalnym źródle.",
        "index, follow",
        "/zrodla",
        ("maintenance", "validation"),
        script="/sources.js",
        values={
            "initial_catalog": "<p>Katalog online jest dostępny po włączeniu JavaScript. Oficjalne źródła są podlinkowane poniżej.</p>",
            "source_state": render_source_state(None, live=False),
            "source_flow": render_source_flow(None, live=False),
        },
    ),
    Page(
        "privacy-policy.html",
        "privacy.html",
        "/polityka-prywatnosci",
        "Polityka prywatności - Minos Health",
        "Jakie dane przetwarza minoshealth.pl i w jakim celu.",
        "noindex, follow",
        None,
        ("maintenance", "validation"),
    ),
    Page(
        "agents.html",
        "agents.html",
        "/dla-agentow",
        "Minos Health dla agentów AI (MCP) - Minos Health",
        "Serwer MCP dla agentów AI: wyszukiwanie ICD-10, ICD-9, ICD-11 i JGP, karty"
        + " kodów, mapy WHO i Gruper. Bezpłatnie, bez klucza, tylko do odczytu.",
        "index, follow",
        None,
        ("validation",),
        script="/copy.js",
        body_class="page-agents",
        computed=lambda: _mcp_values(),
    ),
    Page(
        "terms.html",
        "terms.html",
        "/regulamin",
        "Regulamin - Minos Health",
        "Zasady korzystania z minoshealth.pl.",
        "noindex, follow",
        None,
        ("maintenance", "validation"),
    ),
    Page(
        "404.html",
        "not-found.html",
        "/404",
        "Nie znaleziono strony - Minos Health",
        "Nie ma takiej strony w serwisie Minos Health.",
        "noindex, nofollow",
        None,
        ("validation",),
        values={"not_found": not_found_content()},
    ),
    Page(
        "unavailable.html",
        "unavailable.html",
        "/unavailable",
        "Ponów odczyt - Minos Health",
        "Serwis jest chwilowo niedostępny. Spróbuj ponownie.",
        "noindex, nofollow",
        None,
        ("validation",),
    ),
)


def _nav(mode: Mode, current: str | None) -> str:
    items = [("/", "Wyszukiwarka")]
    if mode == "validation":
        items.append(("/slowniki", "Słowniki"))
        items.append(("/jgp", "Grupy JGP"))
        items.append(("/gruper", "Gruper"))
    items.append(("/zrodla", "Źródła danych"))
    links: list[str] = []
    for path, label in items:
        state = ' aria-current="page"' if path == current else ""
        link = f'<a href="{path}"{state}>{label}</a>'
        if path == "/slowniki":
            entries = "".join(
                f'<li><a href="/slowniki/{slug}">{name}</a></li>'
                for slug, name in DICTIONARIES
            )
            link = f'<div class="nav-group">{link}<ul>{entries}</ul></div>'
        links.append(f"            {link}")
    return "\n".join(links)


def _mcp_values() -> dict[str, str]:
    from minos.http.mcp_docs import ENDPOINT, catalog, reference_html

    tools = catalog()
    return {
        "mcp_endpoint": ENDPOINT,
        "tool_count": str(len(tools)),
        "tool_reference": reference_html(tools),
    }


def _footer_nav(mode: Mode) -> str:
    links = (
        ("/zrodla", "Źródła danych"),
        *((("/dla-agentow", "Dla agentów AI (MCP)"),) if mode == "validation" else ()),
        ("/polityka-prywatnosci", "Polityka prywatności"),
        ("/regulamin", "Regulamin"),
        ("mailto:kontakt@minoshealth.pl", "kontakt@minoshealth.pl"),
    )
    return "\n".join(f'          <a href="{href}">{label}</a>' for href, label in links)


def _data_versions(mode: Mode, load: bool = False) -> str:
    """The link /site.js or the API fills with the versions of the live data."""
    if mode == "maintenance":
        return ""
    anchor = DATA_VERSIONS.replace(" href=", " data-load href=", int(load))
    return f'        <p class="footer-data">{anchor}</p>\n'


def _fill(template: str, values: dict[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            raise SystemExit(f"Unknown template value: {name}")
        return values[name]

    return re.sub(r"\{\{([a-z_]+)\}\}", replace, template)


def _legal_contents(content: str) -> str:
    """A contents list built from the numbered headings; the text stays as written."""
    items: list[str] = []

    def anchor(match: re.Match[str]) -> str:
        number, title = match.group(1), match.group(2)
        items.append(f'<li><a href="#s{number}">{title}</a></li>')
        return f'<h2 id="s{number}">{number}. {title}</h2>'

    numbered = re.sub(r"<h2>(\d+)\. ([^<]+)</h2>", anchor, content)
    contents = (
        '      <div class="shell"><nav class="legal-contents" aria-label="Spis treści">'
        + '<details class="fold"><summary><span class="fold-title">Spis treści</span></summary>'
        + f'<div class="fold-body"><ol>{"".join(items)}</ol></div></details></nav></div>\n'
    )
    return numbered.replace(
        '      <article class="shell prose">',
        contents + '      <article class="shell prose">',
        1,
    )


def render_page(page: Page, mode: Mode) -> str:
    layout = (SITE / "layout.html").read_text(encoding="utf-8")
    content = _fill(
        (SITE / "pages" / page.source).read_text(encoding="utf-8"),
        {**page.values, **(page.computed() if page.computed else {})},
    )
    if page.source in ("privacy.html", "terms.html"):
        content = _legal_contents(content)
    scripts = PLAUSIBLE + (SITE_SCRIPTS if mode == "validation" else "")
    if page.script:
        if page.script in ("/search.js", "/dictionary.js", "/grouper.js"):
            scripts += '    <script defer src="/request.js"></script>\n'
        if page.script == "/grouper.js":
            scripts += '    <script defer src="/datepicker.js"></script>\n'
            scripts += '    <script defer src="/hospital.js"></script>\n'
        scripts += f'    <script defer src="{page.script}"></script>\n'
    rendered = _fill(
        layout,
        {
            "title": html.escape(page.title),
            "description": html.escape(page.description),
            "robots": page.robots,
            "path": page.path,
            "preload": FONT_PRELOAD if mode == "validation" else "",
            "scripts": scripts,
            "body_class": page.body_class,
            "head_extra": page.head_extra,
            "social_image": SOCIAL_IMAGE if mode == "validation" else "",
            "twitter_card": "summary_large_image"
            if mode == "validation"
            else "summary",
            "nav": _nav(mode, page.nav),
            "data_versions": _data_versions(
                mode,
                # Why: search and grouper pass on their own answer; a page shown while the API is away has nobody to ask.
                load=page.script not in ("/search.js", "/grouper.js", "/dictionary.js")
                and page.output != "unavailable.html",
            ),
            "header_search": HEADER_SEARCH
            if mode == "validation"
            and page.path != "/"
            and page.output != "unavailable.html"
            else "",
            "footer_nav": _footer_nav(mode),
            "opinion_mailto": OPINION_MAILTO,
            "content": content.rstrip("\n"),
        },
    )
    lines = [line.rstrip() for line in rendered.splitlines()]
    return "\n".join(lines) + "\n"


# The dictionary hubs are API templates: the API fills {{chapter_index}} with
# plain links to the chapters of the release in force, which the site build
# cannot know, so crawlers reach the code pages without JavaScript (#342).
HUB_PAGES = (
    Page(
        "dictionary-icd-10.html",
        "dictionary.html",
        "/slowniki/icd-10",
        "Słownik ICD-10 - Minos Health",
        "Pełny słownik ICD-10: rozdziały, grupy i kody rozpoznań z uwagami źródła.",
        "index, follow",
        "/slowniki",
        ("validation",),
        script="/dictionary.js",
        body_class="page-dictionary",
        values={
            "system": "icd10-pl",
            "dictionary_short": "ICD-10",
            "dictionary_title": "Słownik ICD-10",
            "dictionary_lead": "Międzynarodowa Statystyczna Klasyfikacja Chorób i"
            + " Problemów Zdrowotnych z Rejestru Systemów Kodowania.",
            "tree_placeholder": "np. J18 albo zapalenie płuc",
            "dictionary_tabs": _dictionary_tabs("/slowniki/icd-10"),
            "source_note": ICD10_NOTE,
            "chapter_index": "{{chapter_index}}",
        },
    ),
    Page(
        "dictionary-icd-9.html",
        "dictionary.html",
        "/slowniki/icd-9",
        "Słownik ICD-9 - Minos Health",
        "Pełny słownik ICD-9: działy i kody procedur medycznych z uwagami źródła.",
        "index, follow",
        "/slowniki",
        ("validation",),
        script="/dictionary.js",
        body_class="page-dictionary",
        values={
            "system": "icd9-pl",
            "dictionary_short": "ICD-9",
            "dictionary_title": "Słownik ICD-9",
            "dictionary_lead": "Międzynarodowa Klasyfikacja Procedur Medycznych"
            + " z Centralnych Zasobów Słownikowych NFZ.",
            "tree_placeholder": "np. 89.00 albo badanie moczu",
            "dictionary_tabs": _dictionary_tabs("/slowniki/icd-9"),
            "source_note": ICD9_NOTE,
            "chapter_index": "{{chapter_index}}",
        },
    ),
    Page(
        "dictionary-icd-11.html",
        "dictionary.html",
        "/slowniki/icd-11",
        "Słownik ICD-11 - Minos Health",
        "Polska wersja przedostateczna ICD-11: rozdziały, bloki i kody z"
        + " włączeniami i terminami indeksu.",
        "index, follow",
        "/slowniki",
        ("validation",),
        script="/dictionary.js",
        body_class="page-dictionary",
        values={
            "system": "icd11-pl",
            "dictionary_short": "ICD-11",
            "dictionary_title": "Słownik ICD-11",
            "dictionary_lead": "Międzynarodowa Statystyczna Klasyfikacja Chorób i"
            + " Problemów Zdrowotnych, 11. rewizja: polska wersja przedostateczna,"
            + " jeszcze nieobowiązująca.",
            "tree_placeholder": "np. BA00 albo nadciśnienie",
            "dictionary_tabs": _dictionary_tabs("/slowniki/icd-11"),
            "source_note": ICD11_NOTE,
            "chapter_index": "{{chapter_index}}",
        },
    ),
)
HUB_TEMPLATES = {
    page.path: ROOT / f"src/minos/http/hub_{page.path.rsplit('/', 1)[1]}.html"
    for page in HUB_PAGES
}


def render_site(mode: Mode) -> dict[str, bytes]:
    """Every file one edge serves from its static root, keyed by file name."""
    files = {
        page.output: render_page(page, mode).encode()
        for page in PAGES
        if mode in page.modes
    }
    stylesheet = (WEB / "site.css").read_bytes()
    if mode == "maintenance":
        # The Ansible runtime inventory still deploys these three names; nginx
        # serves /site.css from legal.css there (try_files fallback). Retire them
        # together with the inventory entries, not separately.
        files["legal.css"] = stylesheet
        for name in ("home.css", "sources.css"):
            files[name] = RETIRED_STYLESHEET
    else:
        files["site.css"] = stylesheet
    if mode == "validation":
        files["social-preview-v2.jpg"] = (
            WEB / "social" / "social-preview-v2.jpg"
        ).read_bytes()
        # The MCP server and its registry listing name this raster icon (#266).
        files["icon-512.png"] = (WEB / "social" / "icon-512.png").read_bytes()
        for name in (
            "request.js",
            "retry.js",
            "copy.js",
            "datepicker.js",
            "search.js",
            "dictionary.js",
            "jgp.js",
            "grouper.js",
            "hospital.js",
            "opinion.js",
            "site.js",
        ):
            files[name] = (WEB / name).read_bytes()
        for name in FONTS:
            files[f"fonts/{name}"] = (WEB / "fonts" / name).read_bytes()
        files["fonts/OFL.txt"] = (WEB / "fonts/OFL.txt").read_bytes()
        files.update(_crawler_files())
    _reject_typography(files)
    return files


SITEMAP_PATHS = (
    "/",
    "/slowniki",
    "/slowniki/icd-10",
    "/slowniki/icd-9",
    "/slowniki/icd-11",
    "/zrodla",
    "/dla-agentow",
)
# The reference API generates one sitemap per dictionary from the verified bundle.
CODE_SITEMAPS = (
    "/sitemap-icd-10.xml",
    "/sitemap-icd-9.xml",
    "/sitemap-icd-11.xml",
    "/sitemap-jgp.xml",
)
LLMS = """# Minos Health

> Bezpłatna wyszukiwarka oficjalnych polskich słowników medycznych: rozpoznania ICD-10, procedury ICD-9 PL, wersja przedostateczna ICD-11 i grupy JGP z warunkami i punktami bazowymi. Do tego Gruper JGP, katalog źródeł oraz serwer MCP i API JSON dla agentów, bez klucza. Treść referencyjna, nie porada medyczna ani decyzja rozliczeniowa NFZ.

Agent z obsługą MCP powinien łączyć się z `https://minoshealth.pl/mcp` (Streamable HTTP, tylko POST, tylko odczyt, bez klucza) zamiast czytać strony HTML. Bez MCP skorzystaj z API albo ze stron o stałych adresach.

### Wyszukiwanie przez API

`POST /api/v1/search` z nagłówkiem `Content-Type: application/json` i treścią `{"system":"icd10-pl","service_date":"RRRR-MM-DD","query":"cukrzyca","limit":10}`. `system` to `"icd10-pl"`, `"icd9-pl"`, `"icd11-pl"` albo `"jgp"`. Zamiast `service_date` można podać `release_id` z `/api/v1/releases`. Dla `"jgp"` pomiń oba: szukanie obejmuje dzisiejszy katalog. `limit` od 1 do 20.

### Adresy stron

- Kod ICD: `https://minoshealth.pl/slowniki/{icd-10|icd-9|icd-11}/{KOD}`, np. [E11.0](https://minoshealth.pl/slowniki/icd-10/E11.0). Strona podaje nazwę, miejsce w hierarchii, kody podrzędne, uwagi i źródło, a dla ICD-10 i ICD-9 także grupy JGP.
- Grupa JGP na dziś: `https://minoshealth.pl/jgp/{KOD}`, np. [A01](https://minoshealth.pl/jgp/A01). Strona podaje punkty bazowe, warunki i miesięczne rozliczenia NFZ. Na wybrany dzień udzielenia świadczenia: `https://minoshealth.pl/jgp/{RRRR-MM-DD}/{KOD}`.
- Adresy kodów, grup JGP i API nie przyjmują parametrów po znaku `?` i zwracają wtedy 404. Szukany tekst wysyłaj tylko w treści żądania do MCP lub API.

### Zasady

- Nie wysyłaj danych pacjentów. Gruper przyjmuje tylko zanonimizowane fakty o pobycie, m.in. wiek, daty, kody i oddziały.
- Punkty grupy JGP to punkty bazowe z katalogu, nie złotówki. Tylko Gruper dolicza modyfikatory. Miesięczne rozliczenia to osobne dane NFZ o punktach rozliczonych. Żaden wynik nie przesądza o rozliczeniu.
- ICD-11 PL to wersja przedostateczna: nie obowiązuje i nie służy do rozliczeń NFZ.
- Licencje: ICD-10 PL CC BY-NC-SA 3.0 IGO, tłumaczenie nie pochodzi od WHO; ICD-11 PL CC BY-ND 4.0; mapy WHO ICD-10/ICD-11 CC BY-ND 3.0 IGO; ICD-9 PL i materiały NFZ bez wskazanej licencji. Przy wykorzystaniu podaj źródło i przestrzegaj jego licencji. Żaden wydawca nie popiera Minos.

## Dla agentów

- [Serwer MCP](https://minoshealth.pl/dla-agentow): jak się połączyć, limity i opis każdego narzędzia: wyszukiwanie, karty kodów i grup, przeglądanie słowników i katalogu, porównanie grupy między datami, mapy WHO ICD-10/ICD-11, Gruper i stan źródeł.
- [Wydania słowników (JSON)](https://minoshealth.pl/api/v1/releases): identyfikatory `release_id` potrzebne w API, wersje, daty obowiązywania, wydawcy i licencje.
- [Opis API](https://raw.githubusercontent.com/krzysztofbury/minos-health/main/docs/api.md): po angielsku, Markdown. Wyszukiwanie `POST /api/v1/search`, drzewo słownika, karta kodu i katalog JGP na dzień, z błędami i limitami.
- [Opis API Grupera](https://raw.githubusercontent.com/krzysztofbury/minos-health/main/docs/v0.0.1/grouping-interface.md): po angielsku, Markdown. Format zanonimizowanego pobytu i wyniku `POST /api/v1/group`.

## Wyszukiwanie i słowniki

- [Wyszukiwarka](https://minoshealth.pl/): kody i opisy ICD-10, ICD-9, ICD-11 i grup JGP. Wymaga JavaScript; agent użyje MCP lub API.
- [Słowniki](https://minoshealth.pl/slowniki): wejście do trzech słowników.
- [Słownik ICD-10](https://minoshealth.pl/slowniki/icd-10): rozpoznania z Rejestru Systemów Kodowania, od rozdziałów do kodów.
- [Słownik ICD-9](https://minoshealth.pl/slowniki/icd-9): procedury z Centralnych Zasobów Słownikowych NFZ, od działów do kodów.
- [Słownik ICD-11](https://minoshealth.pl/slowniki/icd-11): polska wersja przedostateczna ICD-11 (MMS).

## Grupy JGP i Gruper

- [Grupy JGP](https://minoshealth.pl/jgp): katalog na dziś z załączników 1a i 1ae do zarządzenia Prezesa NFZ, z punktami bazowymi.
- [Gruper JGP](https://minoshealth.pl/gruper): grupy, warunki i punkty dla zanonimizowanego pobytu w szpitalu. Obejmuje część reguł NFZ i wymaga JavaScript; agent użyje MCP lub API.

## Źródła

- [Źródła danych](https://minoshealth.pl/zrodla): sprawdzone wersje słowników i zarządzeń NFZ, daty, stan pobierania i linki do oficjalnych plików.
- [Mapa witryny (XML)](https://minoshealth.pl/sitemap.xml): prowadzi do map z adresami stron wszystkich kodów i grup JGP.
- [Regulamin](https://minoshealth.pl/regulamin): zasady korzystania ze strony, API i serwera MCP.
- [Polityka prywatności](https://minoshealth.pl/polityka-prywatnosci): jakie dane przetwarza serwis.
"""


def _crawler_files() -> dict[str, bytes]:
    robots = (
        "User-agent: *\n"
        + "Allow: /\n"
        + "Disallow: /api/\n"
        # Dated and comparison pages are noindex: crawling them gave nothing and
        # cost most of the API's load (#296). The undated /slowniki code pages,
        # /jgp and /jgp/{code} are the indexable ones (#342). Group codes start
        # with a letter, so /jgp/20 matches dated paths only.
        + "Disallow: /jgp/20\n"
        + "Disallow: /jgp/porownaj/\n"
        + "Disallow: /slowniki/*/jgp/\n"
        + "Sitemap: https://minoshealth.pl/sitemap.xml\n"
    )
    pages = "".join(
        f"  <url><loc>https://minoshealth.pl{path}</loc></url>\n"
        for path in SITEMAP_PATHS
    )
    sitemaps = "".join(
        f"  <sitemap><loc>https://minoshealth.pl{path}</loc></sitemap>\n"
        for path in ("/sitemap-pages.xml", *CODE_SITEMAPS)
    )
    header = '<?xml version="1.0" encoding="UTF-8"?>\n'
    namespace = "http://www.sitemaps.org/schemas/sitemap/0.9"
    return {
        "robots.txt": robots.encode(),
        "llms.txt": LLMS.encode(),
        "sitemap.xml": (
            header
            + f'<sitemapindex xmlns="{namespace}">\n'
            + sitemaps
            + "</sitemapindex>\n"
        ).encode(),
        "sitemap-pages.xml": (
            header + f'<urlset xmlns="{namespace}">\n' + pages + "</urlset>\n"
        ).encode(),
    }


def render_page_shell(nav: str = "/slowniki", body_class: str = "page-code") -> str:
    """Layout for API-rendered pages; {{...}} values stay for the API.

    One shell per section keeps the navigation defined only in this script.
    """
    page = Page(
        "page_shell.html",
        "",
        "{{path}}",
        "{{title}}",
        "{{description}}",
        "index, follow",
        nav,
        ("validation",),
        body_class=body_class,
        head_extra="{{head_extra}}",
    )
    layout = (SITE / "layout.html").read_text(encoding="utf-8")
    rendered = _fill(
        layout,
        {
            "title": "{{title}}",
            "description": "{{description}}",
            "robots": "{{robots}}",
            "path": "{{path}}",
            "preload": FONT_PRELOAD,
            "scripts": PLAUSIBLE + SITE_SCRIPTS,
            "body_class": page.body_class,
            "head_extra": "{{head_extra}}",
            "social_image": SOCIAL_IMAGE,
            "twitter_card": "summary_large_image",
            "nav": _nav("validation", page.nav),
            "data_versions": _data_versions("validation"),
            "header_search": HEADER_SEARCH,
            "footer_nav": _footer_nav("validation"),
            "opinion_mailto": OPINION_MAILTO,
            "content": "{{content}}",
        },
    )
    return "\n".join(line.rstrip() for line in rendered.splitlines()) + "\n"


def _reject_typography(files: dict[str, bytes]) -> None:
    # House style: plain hyphens only in authored copy.
    for name, content in files.items():
        if name.endswith((".html", ".css", ".js")) and re.search(
            r"[\u2013\u2014]", content.decode()
        ):
            raise SystemExit(f"{name} contains an en or em dash; use a hyphen.")


@final
class _Arguments(argparse.Namespace):
    check: bool = False


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--check", action="store_true")
    arguments = _Arguments()
    _ = parser.parse_args(namespace=arguments)
    stale: list[str] = []
    outputs = {
        MAINTENANCE_OUTPUT / name: content
        for name, content in render_site("maintenance").items()
    }
    outputs[PAGE_SHELL] = render_page_shell().encode()
    outputs[JGP_PAGE_SHELL] = render_page_shell("/jgp", "page-jgp").encode()
    outputs[SOURCES_PAGE_SHELL] = render_page_shell("/zrodla", "page-sources").encode()
    outputs[SOURCES_CONTENT] = (SITE / "pages/sources.html").read_bytes()
    hubs = {
        HUB_TEMPLATES[page.path].name: render_page(page, "validation").encode()
        for page in HUB_PAGES
    }
    _reject_typography(hubs)
    for page in HUB_PAGES:
        outputs[HUB_TEMPLATES[page.path]] = hubs[HUB_TEMPLATES[page.path].name]
    for target, content in outputs.items():
        name = target.name
        if arguments.check:
            if not target.is_file() or target.read_bytes() != content:
                stale.append(name)
        else:
            _ = target.write_bytes(content)
    if stale:
        raise SystemExit(
            "Rendered pages are stale; run scripts/build_site.py: " + ", ".join(stale)
        )


if __name__ == "__main__":
    main()
