"""Server-rendered dictionary code pages and sitemaps for crawlers and agents.

Pages reuse the site layout rendered by scripts/build_site.py into
page_shell.html, so header, footer and styles stay identical to static pages.
Every source value is HTML-escaped; JSON-LD escapes "<" to stay a data block.
"""

import html
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from importlib.resources import files
from textwrap import shorten
from typing import Final, NamedTuple, cast

SITE: Final = "https://minoshealth.pl"
CODE_PATTERN: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-]{0,15}")
NOTE_TITLES: Final = {
    "includes": "Obejmuje",
    "excludes": "Nie obejmuje",
    "term": "Terminy w źródle",
    "note": "Uwagi",
    "modifier": "Podział dodatkowy",
}


@dataclass(frozen=True)
class Dictionary:
    slug: str
    system: str
    name: str
    coding_system: str
    source: str


DICTIONARIES: Final = {
    "icd-10": Dictionary(
        "icd-10",
        "icd10-pl",
        "ICD-10",
        "ICD-10",
        "Treść i układ: Rejestr Systemów Kodowania (RSK) i Biuro Światowej"
        + " Organizacji Zdrowia w Polsce, licencja CC BY-NC-SA 3.0 IGO."
        + " Tłumaczenie polskie nie pochodzi od WHO.",
    ),
    "icd-9": Dictionary(
        "icd-9",
        "icd9-pl",
        "ICD-9",
        "ICD-9-PL",
        "Nazwa, status i daty: Centralne Zasoby Słownikowe NFZ. Miejsce w"
        + " hierarchii i uwagi oznaczone jako skoroszyt: skoroszyt ICD-9 PL NFZ"
        + " tej samej wersji.",
    ),
    "icd-11": Dictionary(
        "icd-11",
        "icd11-pl",
        "ICD-11",
        "ICD-11",
        "Treść: polska wersja językowa ICD-11 (MMS) z Rejestru Systemów Kodowania"
        + " (RSK), wersja przedostateczna, licencja CC BY-ND 4.0. Tłumaczenie nie"
        + " zostało dokonane przez WHO i WHO nie ponosi za nie odpowiedzialności;"
        + " wiążąca jest oryginalna wersja angielska (https://icd.who.int). ICD-11"
        + " nie obowiązuje jeszcze w Polsce i nie służy do rozliczeń NFZ.",
    ),
}


# Why: before anyone fills in the versions the footer link names none, so none is stale.
DATA_VERSIONS: Final = (
    '<a id="data-versions" href="/zrodla">Wersje słowników i data danych JGP</a>'
)
CHEVRON_MARK: Final = '<span class="chevron" aria-hidden="true"></span>'


class JgpPanel(NamedTuple):
    """The rendered JGP answer of a code page, placed by `code_page`."""

    date_bar: str
    day_link: str
    lead: str
    groups: str
    sources: str
    shared: str
    has_groups: bool
    summaries: tuple[str, ...]


def fold(
    title: str, body: str, *, opened: bool = False, name: str = "", level: int = 2
) -> str:
    """Supporting detail, one click away. `title` is trusted, `body` is markup.

    The title is a heading, so heading navigation reaches a closed fold.
    """
    return (
        f'<details class="fold{f" {name}" if name else ""}"{" open" if opened else ""}>'
        + f'<summary><h{level} class="fold-title">{title}</h{level}></summary>'
        + f'<div class="fold-body">{body}</div></details>'
    )


def _shell(name: str = "page_shell.html") -> str:
    return files("minos.http").joinpath(name).read_text(encoding="utf-8")


def _e(value: object) -> str:
    return html.escape(" ".join(str(value).split()))


DATE_ATTRIBUTES = frozenset({"data_od", "data_do"})


def plural_pl(count: int, one: str, few: str, many: str) -> str:
    """Polish count agreement: 1 grupa, 2 grupy, 5 grup, 22 grupy, 12 grup."""
    if count == 1:
        return one
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return few
    return many


def display_date(value: object) -> str:
    """Visible ISO dates and months in the Polish DD.MM.RRRR / MM.RRRR form.

    URLs, attributes and machine-readable values keep ISO; anything that is
    not exactly an ISO date or month is returned unchanged.
    """
    text = str(value)
    if match := re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text):
        return f"{match[3]}.{match[2]}.{match[1]}"
    if match := re.fullmatch(r"(\d{4})-(\d{2})", text):
        return f"{match[2]}.{match[1]}"
    return text


CALENDAR_ICON: Final = (
    '<svg viewBox="0 0 20 20" aria-hidden="true" focusable="false">'
    + '<rect x="2.5" y="4" width="15" height="13.5" rx="2" fill="none"'
    + ' stroke="currentColor" stroke-width="1.6"/>'
    + '<path d="M2.5 8h15M6.5 2v4M13.5 2v4" fill="none" stroke="currentColor"'
    + ' stroke-width="1.6" stroke-linecap="round"/></svg>'
)


def polish_date_input(
    input_id: str, day: str, label: str, attributes: str = "", *, input_class: str = ""
) -> str:
    """A DD.MM.RRRR text field with the Polish calendar of datepicker.js.

    A native date input follows the browser locale (10/26/2026 in an en-US
    browser), so the visible value is Polish and scripts read it as ISO.
    """
    return (
        '<div class="control control-picker">'
        + f'<input id="{_e(input_id)}" class="{_e(("date-pl " + input_class).strip())}"'
        + ' type="text" inputmode="numeric"'
        + f' maxlength="10" placeholder="DD.MM.RRRR" value="{_e(display_date(day))}"'
        + f' data-iso="{_e(day)}"{attributes}>'
        + '<button class="picker-button" type="button" data-picker="date"'
        + f' aria-label="{_e(label)}: wybierz z kalendarza">{CALENDAR_ICON}</button></div>'
    )


def _json_ld(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (
        '    <script type="application/ld+json">'
        + text.replace("<", "\\u003c")
        + "</script>\n"
    )


def _page(
    *,
    title: str,
    description: str,
    path: str,
    content: str,
    head: str,
    robots: str,
    template: str = "page_shell.html",
) -> str:
    values = {
        "title": html.escape(title),
        "description": html.escape(description[:300]),
        "robots": robots,
        "path": html.escape(path),
        "head_extra": head,
        "content": content,
    }
    return re.sub(
        r"\{\{([a-z_]+)\}\}", lambda match: values[match.group(1)], _shell(template)
    )


def until_polish_midnight() -> str:
    """Undated ICD and JGP pages show JGP data for today, which changes at midnight in
    Poland; cache them until then (at most an hour), never across the change."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        now = datetime.now(ZoneInfo("Europe/Warsaw"))
    except ZoneInfoNotFoundError:
        return "no-store"
    midnight = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    seconds = int((midnight - now).total_seconds())
    return f"public, max-age={min(3600, seconds)}" if seconds > 0 else "no-store"


def code_path(dictionary: Dictionary, code: str) -> str:
    return f"/slowniki/{dictionary.slug}/{code}"


def _item(dictionary: Dictionary, code: str | None, label: str) -> str:
    text = (f'<span class="code-chip">{_e(code)}</span> ' if code else "") + (
        f'<span class="result-label">{_e(label)}</span>'
    )
    if not code:
        return f"<li>{text}</li>"
    return f'<li><a class="code-link" href="{_e(code_path(dictionary, code))}">{text}</a></li>'


def _block(
    dictionary: Dictionary,
    child: dict[str, object],
    blocks: dict[int, list[dict[str, object]]],
    cut_blocks: frozenset[int],
) -> str:
    """A coded child, or an uncoded ICD-11 block titled over its own children.

    A block in `cut_blocks` misses entries and says so under its title.

    `block_members` bounds the nesting depth.
    """
    code, label = cast(str | None, child["code"]), cast(str, child["label"])
    ordinal = cast(int, child["ordinal"])
    members, cut = blocks.get(ordinal, []), ordinal in cut_blocks
    if code or not (members or cut):
        return _item(dictionary, code, label)
    notice = (
        '<p class="detail-source">Lista skrócona. Użyj wyszukiwania,'
        + " aby znaleźć pozostałe kody.</p>"
        if cut
        else ""
    )
    nested = "".join(_block(dictionary, item, blocks, cut_blocks) for item in members)
    listing = f'<ul class="code-list">{nested}</ul>' if members else ""
    return (
        f'<li class="code-block"><span class="result-label">{_e(label)}</span>'
        + f"{notice}{listing}</li>"
    )


def _rank_summary(evidence: dict[str, object]) -> str:
    if evidence["status"] == "recorded":
        return f"Ranga {_e(evidence['rank'])} w wykazie {_e(evidence['worksheet'])}"
    if evidence["status"] == "not_selected":
        return "Nie wybrano wykazu rang"
    return "Brak w wykazie rang SZP"


def _rank_fold(evidence: dict[str, object]) -> str:
    title = f"{_rank_summary(evidence)}: rola w JGP (SZP)"
    if evidence["status"] == "not_selected":
        body = "<p>Nie wybrano wykazu rang dla tego wydania słownika. Brak danych nie oznacza rangi 0.</p>"
        return fold(title, body, name="procedure-rank")
    parts: list[str] = []
    if evidence["status"] == "recorded":
        parts.append(
            f"<p><strong>Ranga {_e(evidence['rank'])}</strong> w wybranym wykazie NFZ.</p>"
        )
        parts.append(f"<p>Nazwa w wykazie rang: {_e(evidence['source_title'])}</p>")
    else:
        parts.append(
            "<p>Brak pozycji w wybranym wykazie rang SZP. Nie oznacza to rangi 0 ani braku znaczenia w grupowaniu.</p>"
        )
    values = [
        ("Algorytm", evidence["algorithm_version"]),
        (
            "Pierwszy okres sprawozdawczy wersji",
            display_date(evidence["first_reporting_month"]),
        ),
        ("Wydanie dowodu", evidence["algorithm_release_id"]),
    ]
    if evidence["status"] == "recorded":
        values.append(
            (
                "Pozycja źródłowa",
                f"{evidence['worksheet']}, wiersz {evidence['source_row']}",
            )
        )
    rank_source = cast(dict[str, object], evidence["rank_source"])
    algorithm_source = cast(dict[str, object], evidence["algorithm_source"])
    values.append(("SHA-256 wykazu", rank_source["sha256"]))
    parts.append(
        '<dl class="detail-facts">'
        + "".join(
            f"<div><dt>{_e(name)}</dt><dd>{_e(value)}</dd></div>"
            for name, value in values
        )
        + "</dl>"
    )
    parts.append(
        "<p>Dowód referencyjny powiązany po dokładnym kodzie, nie dobór rulesetu dla daty świadczenia. Ranga opisuje rolę w algorytmie, nie priorytet kliniczny ani możliwość rozliczenia.</p>"
    )
    parts.append(
        f'<p class="detail-source">{_e(evidence["publisher"])}. {_e(evidence["license"])}</p>'
    )
    parts.append(
        f'<p><a href="{_e(rank_source["source_url"])}">Oficjalny wykaz rang NFZ</a> · <a href="{_e(algorithm_source["source_url"])}">Opis algorytmu NFZ</a></p>'
    )
    return fold(title, "".join(parts), name="procedure-rank")


MAP_TABLES: Final = {
    "10to11_one": "ICD-10 do ICD-11, jedna kategoria",
    "10to11_many": "ICD-10 do ICD-11, wiele kategorii",
    "11to10_one": "ICD-11 do ICD-10, jedna kategoria",
}


def icd11_map_section(
    system: str, rows: list[dict[str, object]], linked: frozenset[str]
) -> str:
    """WHO map rows as published: codes, titles and URIs, no match type added.

    Only the codes in ``linked`` have a page to link to.
    """
    if not rows:
        return ""
    target, field, title_field = (
        ("icd-11", "icd11_code", "icd11_title")
        if system == "icd10-pl"
        else ("icd-10", "icd10_code", "icd10_title")
    )
    parts: list[str] = []
    for table, label in MAP_TABLES.items():
        group = [row for row in rows if row["table"] == table]
        if not group:
            continue
        items: list[str] = []
        for row in group:
            code = cast(str | None, row[field])
            title = cast(str | None, row[title_field])
            chip = ""
            if code is not None:
                chip = (
                    f'<a class="code-chip" href="/slowniki/{target}/{_e(code)}">{_e(code)}</a> '
                    if code in linked
                    else f'<span class="code-chip">{_e(code)}</span> '
                )
            uri = cast(str | None, row["icd11_uri"])
            items.append(
                "<li>"
                + chip
                + _e(title or "")
                + (f' <span class="map-uri">{_e(uri)}</span>' if uri else "")
                + "</li>"
            )
        parts.append(f"<h3>Tabela WHO: {label}</h3><ul>{''.join(items)}</ul>")
    parts.append(
        '<p class="detail-source">Wiersze tabel WHO z zasobu ICD-11 PL w RSK (wydanie'
        + " 2026-01) bez zmian. Strona ICD-10 tabel to ICD-10 WHO 2019, nie polskie"
        + " wydanie 2008. Tabele nie określają rodzaju odpowiedniości i nie służą do"
        + " rozliczeń NFZ.</p>"
    )
    return "".join(parts)


def map_title(system: str) -> str:
    return "Odpowiedniki w ICD-11" if system == "icd10-pl" else "Odpowiedniki w ICD-10"


DESCRIPTION_LENGTH: Final = 200
EXCERPT_LENGTH: Final = 80


def _excerpt(text: str) -> str:
    """A note whole, or cut at a word and marked as cut; empty when no word fits."""
    whole = " ".join(text.split()).rstrip(" ;,:")
    cut = shorten(whole, EXCERPT_LENGTH, placeholder="...")
    if cut == whole:
        return whole
    kept = cut.removesuffix("...").rstrip(" .,;:(")
    return f"{kept}..." if kept else ""


def _sentence(text: str) -> str:
    return text if text.endswith(".") else f"{text}."


def _description(
    dictionary: Dictionary,
    code: str,
    label: str,
    path: list[dict[str, object]],
    notes: list[dict[str, str]],
    attributes: list[dict[str, str]],
    children: list[dict[str, object]],
    groups: tuple[str, ...],
) -> str:
    """What only this code has, best fact first; a fact that does not fit is left out.

    `groups` words one fact from the longest form to the shortest.
    """
    facts: list[str] = []
    # Why: ICD-9 keeps canonical inclusions in an attribute, not in a note.
    inclusions = [item["value"] for item in attributes if item["key"] == "wlaczenia"]
    for kind, kept in (("includes", inclusions), ("term", [])):
        texts = [note["text"] for note in notes if note["kind"] == kind] + kept
        excerpt = _excerpt(texts[0]) if texts else ""
        if excerpt:
            facts.append(f"{NOTE_TITLES[kind]}: {excerpt}")
    coded = [cast(str, child["code"]) for child in children if child["code"]]
    if coded:
        facts.append(
            f"Kody podrzędne: {', '.join(coded[:3])}{' i dalsze' if len(coded) > 3 else ''}"
        )
    if path:
        above = path[-1]
        facts.append(
            "Miejsce w słowniku: "
            + " ".join(f"{above.get('code') or ''} {above['label']}".split())
        )
    description = _sentence(f"Kod {dictionary.name} {code}: {label}")
    for forms in (groups, *((fact,) for fact in facts)):
        room = DESCRIPTION_LENGTH - len(description) - 1
        fitting = (form for form in map(_sentence, forms) if len(form) <= room)
        if fact := next(fitting, ""):
            description += f" {fact}"
    return description


def code_page(
    dictionary: Dictionary,
    node: dict[str, object],
    children: list[dict[str, object]],
    version: str,
    supporting: bool,
    rank_evidence: dict[str, object] | None = None,
    jgp: JgpPanel | None = None,
    dated_path: str | None = None,
    map_section: str = "",
    children_truncated: bool = False,
    blocks: dict[int, list[dict[str, object]]] | None = None,
    siblings: list[dict[str, object]] | None = None,
    cut_blocks: frozenset[int] | None = None,
) -> str:
    """The answer first; everything else one click away, nothing removed."""
    code = cast(str, node["code"])
    label = " ".join(cast(str, node["label"]).split())
    path = cast(list[dict[str, object]], node.get("path", []))
    attributes = cast(list[dict[str, str]], node.get("attributes", []))
    notes = cast(list[dict[str, str]], node.get("notes", []))
    crumbs = [
        '<a href="/slowniki">Słowniki</a>',
        f'<a href="/slowniki/{dictionary.slug}">{_e(dictionary.name)}</a>',
    ]
    for step in path:
        step_code = cast(str | None, step.get("code"))
        if step_code:
            crumbs.append(
                f'<a href="{_e(code_path(dictionary, step_code))}">{_e(step_code)}</a>'
            )
    meta = [f"{_e(dictionary.name)}, wersja {_e(version)}"]
    if rank_evidence is not None:
        meta.append(_rank_summary(rank_evidence))
    parts = [
        '      <div class="shell answer-head">',
        '        <nav class="breadcrumbs" aria-label="Okruszki">'
        + '<span aria-hidden="true">/</span>'.join(crumbs)
        + "</nav>",
        f'        <div class="detail-code answer-title"><span class="code-chip">{_e(code)}</span>'
        + f"<h1>{_e(label)}</h1></div>",
        f'        <p class="answer-meta">{" · ".join(meta)}{jgp.day_link if jgp else ""}</p>',
    ]
    status = next(
        (item["value"] for item in attributes if item["key"] == "status"), None
    )
    if status and status != "A":
        parts.append(
            f'        <p class="badge badge-warn">Status {_e(status)} w CZS</p>'
        )
    if dictionary.system == "icd11-pl":
        parts.append(
            '        <p class="badge badge-warn">Wersja przedostateczna ICD-11:'
            + " nie obowiązuje i nie służy do rozliczeń NFZ</p>"
        )
    if node.get("canonical") is False:
        parts.append(
            '        <p class="badge badge-muted">Pozycja tylko w skoroszycie NFZ,'
            + " bez odpowiednika w CZS</p>"
        )
    parts.append("      </div>")
    parts.append('      <div class="shell answer-page">')
    if jgp is not None:
        parts.append(f'        <div class="answer-lead">{jgp.lead}</div>')
    # With no group to show, the source notes are the answer, so they stay open.
    detail_open = jgp is None or not jgp.has_groups
    main: list[str] = [jgp.groups] if jgp is not None else []
    for kind in ("includes", "excludes", "term", "modifier", "note"):
        group = [note for note in notes if note["kind"] == kind]
        if not group:
            continue
        suffix = " (skoroszyt NFZ)" if supporting and kind != "modifier" else ""
        items = "".join(
            "<li>"
            + (
                f'<span class="code-chip">{_e(note["code"])}</span> '
                if note["code"]
                else ""
            )
            + _e(note["text"])
            + "</li>"
            for note in group
        )
        main.append(
            fold(
                f"{NOTE_TITLES[kind]}{suffix}",
                f"<ul>{items}</ul>",
                opened=detail_open,
            )
        )
    if children:
        items = "".join(
            _block(dictionary, child, blocks or {}, cut_blocks or frozenset())
            for child in children
        )
        more = (
            '<p class="detail-source">Pokazano pierwsze pozycje. Użyj wyszukiwania,'
            + " aby znaleźć pozostałe.</p>"
            if children_truncated
            else ""
        )
        main.append(
            fold(
                f"Kody podrzędne ({len(children)}{'+' if children_truncated else ''})",
                f'<ul class="code-list">{items}</ul>{more}',
                opened=detail_open,
            )
        )
    if map_section:
        main.append(
            fold(
                map_title(dictionary.system),
                map_section,
                opened=detail_open,
                name="icd11-map",
            )
        )
    if jgp is not None and jgp.shared:
        main.append(
            fold(
                "Procedury współdzielące jawne grupy JGP",
                jgp.shared,
                name="shared-procedures",
            )
        )
    # ICD-10 and ICD-11 carry licence and WHO translation terms, which stay in
    # view; the ICD-9 line only says which source gave which field.
    if dictionary.slug != "icd-9":
        main.append(f'<p class="detail-source">{_e(dictionary.source)}</p>')
    parts.append(f'        <div class="answer-main">{"".join(main)}</div>')
    if jgp is not None:
        parts.append(f'        <div class="answer-date">{jgp.date_bar}</div>')
    facts = [
        f"<div><dt>{_e(item['name'])}</dt><dd>{_e(display_date(item['value']) if item['key'] in DATE_ATTRIBUTES else item['value'])}</dd></div>"
        for item in attributes
        if item["key"] != "evidence_kind"
        and item["value"].strip()
        # The usual status says nothing; any other shows as a badge in the head.
        and (item["key"], item["value"]) != ("status", "A")
    ]
    rail: list[str] = []
    if facts:
        rail.append(f'<dl class="detail-facts">{"".join(facts)}</dl>')
    if rank_evidence is not None:
        rail.append(_rank_fold(rank_evidence))
    if path:
        items = "".join(
            _item(
                dictionary, cast(str | None, step.get("code")), cast(str, step["label"])
            )
            for step in path
        )
        rail.append(
            f'<div class="answer-place"><h2>Miejsce w słowniku</h2><ul class="code-list">{items}</ul></div>'
        )
    if siblings:
        items = "".join(
            _item(dictionary, cast(str, item["code"]), cast(str, item["label"]))
            for item in siblings
        )
        rail.append(
            f'<div class="answer-place"><h2>Sąsiednie kody</h2><ul class="code-list">{items}</ul></div>'
        )
    if jgp is not None:
        rail.append(jgp.sources)
    if dictionary.slug == "icd-9":
        rail.append(
            f'<details class="fold"><summary>Źródła: słownik {_e(dictionary.name)}</summary>'
            + f'<div class="fold-body"><p>{_e(dictionary.source)}</p></div></details>'
        )
    rail.append(
        '<p class="code-actions">'
        + f'<a href="/slowniki/{dictionary.slug}#kod={_e(code)}">Pokaż w drzewie słownika</a></p>'
    )
    parts.append(f'        <aside class="answer-rail">{"".join(rail)}</aside>')
    parts.append("      </div>")
    url = SITE + code_path(dictionary, code)
    breadcrumb = [
        {
            "@type": "ListItem",
            "position": 1,
            "name": "Słowniki",
            "item": SITE + "/slowniki",
        },
        {
            "@type": "ListItem",
            "position": 2,
            "name": dictionary.name,
            "item": f"{SITE}/slowniki/{dictionary.slug}",
        },
    ]
    for position, step in enumerate(
        [step for step in path if step.get("code")], start=3
    ):
        breadcrumb.append(
            {
                "@type": "ListItem",
                "position": position,
                "name": f"{step['code']} {' '.join(cast(str, step['label']).split())}",
                "item": SITE + code_path(dictionary, cast(str, step["code"])),
            }
        )
    head = _json_ld(
        [
            {
                "@context": "https://schema.org",
                "@type": "MedicalCode",
                "codeValue": code,
                "codingSystem": dictionary.coding_system,
                "name": label,
                "url": url,
                "inLanguage": "pl",
            },
            {
                "@context": "https://schema.org",
                "@type": "BreadcrumbList",
                "itemListElement": breadcrumb,
            },
        ]
    )
    if jgp is not None:
        head += '    <script src="/datepicker.js" defer></script>\n'
        head += '    <script src="/jgp.js" defer></script>\n'
    description = _description(
        dictionary,
        code,
        label,
        path,
        notes,
        attributes,
        children,
        jgp.summaries if jgp else (),
    )
    return _page(
        title=f"{code} {label} - {dictionary.name} - Minos Health",
        description=description,
        path=dated_path or code_path(dictionary, code),
        content="\n".join(parts),
        head=head,
        robots="noindex, follow" if dated_path else "index, follow",
    )


NOT_FOUND_HEAD: Final = '    <script src="/not-found.js" defer></script>\n'
NOT_FOUND_LEAD: Final = (
    "Adres mógł się zmienić albo zawierać literówkę. Wyszukaj kod lub opis tutaj:"
)
SEARCH_ICON: Final = (
    '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">'
    + '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m15.5 15.5 5 5"/></svg>'
)
SECTIONS: Final = (
    ("/slowniki/icd-10", "Słownik ICD-10", "Rozpoznania rozdziałami"),
    ("/slowniki/icd-9", "Słownik ICD-9", "Procedury według działów"),
    ("/jgp", "Grupy JGP", "Katalog grup i punkty"),
    ("/gruper", "Gruper JGP", "Rozpoznanie i procedury do grupy"),
)


NOT_FOUND_PATH: Final = "/404"
UNAVAILABLE_PATH: Final = "/unavailable"


def error_path(status: int) -> str:
    # Why: analytics records the canonical path, so an error names no typed address.
    return NOT_FOUND_PATH if status == 404 else UNAVAILABLE_PATH


def not_found_content(
    heading: str = "Nie ma takiej strony", lead: str = NOT_FOUND_LEAD
) -> str:
    """The one not-found page (#411): the search box first, then the sections.

    The static edge 404 and every API page route share it. The box stays
    disabled until not-found.js runs, so no browser sends a query in a URL.
    """
    sections = "".join(
        f'<li><a class="start-link" href="{href}"><strong>{name}</strong>'
        + f"<span>{hint}</span></a></li>"
        for href, name, hint in SECTIONS
    )
    return (
        '      <section class="shell not-found-page" aria-labelledby="not-found-title">\n'
        + '        <p class="not-found-label">Błąd 404</p>\n'
        + f'        <h1 id="not-found-title">{_e(heading)}</h1>\n'
        + f'        <p class="page-lead">{_e(lead)}</p>\n'
        + '        <form class="not-found-search" id="not-found-search" role="search" autocomplete="off" novalidate>\n'
        + '          <div class="search-box">\n'
        + '            <label class="visually-hidden" for="not-found-query">Kod lub opis</label>\n'
        + '            <input class="search-input" id="not-found-query" name="q" type="search"'
        + ' maxlength="120" spellcheck="false" enterkeyhint="search" autocapitalize="none"'
        + ' autocorrect="off" placeholder="np. J18 lub cukrzyca" disabled>\n'
        + '            <button class="search-submit" type="submit" aria-label="Szukaj" disabled>'
        + f"{SEARCH_ICON}</button>\n"
        + "          </div>\n"
        + "        </form>\n"
        + '        <section class="start" aria-labelledby="not-found-sections">\n'
        + '          <h2 class="start-title" id="not-found-sections">Albo przejdź do działu</h2>\n'
        + f'          <ul class="start-list">{sections}</ul>\n'
        + "        </section>\n"
        + "      </section>"
    )


def not_found_page(
    heading: str = "Nie ma takiej strony",
    lead: str = NOT_FOUND_LEAD,
    *,
    title: str = "Nie znaleziono strony - Minos Health",
    description: str = "Nie ma takiej strony w serwisie Minos Health.",
    path: str = NOT_FOUND_PATH,
    robots: str = "noindex, nofollow",
    template: str = "page_shell.html",
) -> str:
    return _page(
        title=title,
        description=description,
        path=path,
        content=not_found_content(heading, lead),
        head=NOT_FOUND_HEAD,
        robots=robots,
        template=template,
    )


def missing_page(dictionary: Dictionary, code: str) -> str:
    return not_found_page(
        f"Nie ma kodu {code} w słowniku {dictionary.name}",
        "Sprawdź pisownię kodu albo wyszukaj go po opisie:",
        title=f"Nie znaleziono kodu - {dictionary.name} - Minos Health",
        description=f"Kodu {code} nie ma w słowniku {dictionary.name}.",
        path=f"/slowniki/{dictionary.slug}",
        robots="noindex, follow",
    )


# A short wait clears a busy service, so these pages try again by themselves.
RETRY_HEAD: Final = '    <script src="/retry.js" defer></script>\n'
# Both pass by themselves: a timed-out read has warmed the cache for the retry.
RETRIED: Final = frozenset(("busy", "query_timeout"))


def busy_page(retry_path: str) -> str:
    """Any page while the API sheds load; never the server's bare text answer."""
    content = (
        '<section class="shell page-head not-found" aria-live="polite">'
        + "<h1>Dużo osób korzysta teraz z serwisu</h1>"
        + '<p class="page-lead">Spróbujemy ponownie za chwilę. To nie oznacza braku kodu ani danych.</p>'
        + '<p class="not-found-actions">'
        + f'<a class="button" href="{_e(retry_path)}">Spróbuj ponownie</a>'
        + '<a class="button button-quiet" href="/">Wróć do wyszukiwarki</a>'
        + "</p></section>"
    )
    return _page(
        title="Chwila cierpliwości - Minos Health",
        description="Serwis jest chwilowo zajęty.",
        path=UNAVAILABLE_PATH,
        content=content,
        head=RETRY_HEAD,
        robots="noindex, follow",
    )


def recovery_page(slug: str, code: str, reason: str, retry_path: str) -> str:
    dictionary = DICTIONARIES[slug]
    message = {
        "busy": "Wszystkie stanowiska wyszukiwania są chwilowo zajęte. Spróbuj ponownie za chwilę.",
        "query_timeout": "Przygotowanie opisu przekroczyło czas oczekiwania. To nie oznacza, że kodu nie ma w słowniku.",
        "limit_exceeded": "Opis przekroczył bezpieczny limit przetwarzania. Możesz wrócić do wyszukiwarki lub przeglądać słownik.",
    }.get(reason, "Nie udało się teraz odczytać słownika. Spróbuj ponownie za chwilę.")
    content = (
        '<section class="shell page-head not-found" aria-live="polite">'
        f"<h1>Nie udało się wczytać opisu {_e(code)}</h1>"
        f'<p class="page-lead">{_e(message)}</p>'
        '<p class="not-found-actions">'
        f'<a class="button" href="{_e(retry_path)}">Spróbuj ponownie</a>'
        '<a class="button button-quiet" href="/">Wróć do wyszukiwarki</a>'
        f'<a class="button button-quiet" href="/slowniki/{dictionary.slug}">Przeglądaj słownik</a>'
        "</p></section>"
    )
    return _page(
        title=f"Ponów odczyt - {dictionary.name} - Minos Health",
        description=message,
        path=UNAVAILABLE_PATH,
        content=content,
        head=RETRY_HEAD if reason in RETRIED else "",
        robots="noindex, follow",
    )


def hub_page(dictionary: Dictionary, roots: dict[str, object] | None) -> bytes:
    """The dictionary hub with plain links to its top level (#342).

    The tree itself loads with JavaScript from /api/, which robots.txt keeps
    crawlers off, so without these links no code page is reachable from the
    hub. Codes outside the workbook hierarchy have no other link at all.
    ``roots`` is None when the bundle lacks the dictionary (ICD-11 is optional).
    """
    sections: list[str] = []
    for key, title in (
        (
            "children",
            "Spis działów" if dictionary.slug == "icd-9" else "Spis rozdziałów",
        ),
        # The tree shows these under its own heading once JavaScript runs.
        ("unplaced", "Spis kodów spoza hierarchii"),
    ):
        items = [
            item
            for item in cast(list[dict[str, object]], (roots or {}).get(key, []))
            if item.get("code")
        ]
        if items:
            links = "".join(
                _item(dictionary, cast(str, item["code"]), cast(str, item["label"]))
                for item in items
            )
            sections.append(
                '        <details class="source-note chapter-index">'
                + f"<summary>{title} ({len(items)})</summary>"
                + f'<ul class="code-list">{links}</ul></details>\n'
            )
    slot = "{{chapter_index}}\n"
    template = _shell(f"hub_{dictionary.slug}.html")
    if template.count(slot) != 1:
        raise RuntimeError("dictionary hub template lacks its chapter index slot")
    return template.replace(slot, "".join(sections)).encode()


def sitemap(dictionary: Dictionary, codes: list[str]) -> bytes:
    return url_sitemap(code_path(dictionary, code) for code in codes)


def url_sitemap(paths: Iterable[str]) -> bytes:
    entries = "".join(
        f"  <url><loc>{html.escape(SITE + path)}</loc></url>\n" for path in paths
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        + '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + entries
        + "</urlset>\n"
    ).encode()
