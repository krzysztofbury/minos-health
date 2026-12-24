from pathlib import Path

import pytest

from minos.ingest.watchers.nfz.article import ContentBudget, NfzArticle, parse_article
from minos.ingest.watchers.nfz.discovery import NfzListingError

_PAGES = Path(__file__).parents[1] / "fixtures" / "nfz_pages"
_MAY = (_PAGES / "jgp-54-2026-05-19.html").read_text()
_DECEMBER = (_PAGES / "jgp-54-2026-12-24.html").read_text()
_URL = (
    "https://www.nfz.gov.pl/dla-swiadczeniodawcy/jednorodne-grupy-pacjentow/"
    "komunikaty-jgp/informacja-dotyczaca-publikacji-opisu-algorytmu-jgp,54.html"
)
_FILES = "https://www.nfz.gov.pl/download/gfx/nfz/pl/defaultaktualnosci/354/54/1/"
_REGISTER = (
    '<div class="public-register"><h2>Metryka</h2><table><tr><td>Edycja</td>'
    "<td>17.12.2026 07:48</td></tr></table></div>"
)


def _parse(html: str) -> NfzArticle:
    return parse_article(html.encode(), _URL)


def _page(article: str) -> str:
    return f'<html><body><div class="menu">Menu</div>{article}</body></html>'


def _article(
    body: str = "<p>Treść.</p>", title: str = "Tytuł", date: str = "22-04-2026"
) -> str:
    return (
        f'<div class="news-module"><h3 class="title">{title}</h3>'
        f'<div class="date">{date}</div>{body}</div>'
    )


def test_two_captures_of_one_notice_with_a_new_template_have_the_same_content() -> None:
    may, december = _parse(_MAY), _parse(_DECEMBER)

    assert _MAY != _DECEMBER
    assert may.sha256 == december.sha256
    assert (december.title, december.published) == (
        "Informacja dotycząca publikacji opisu algorytmu JGP",
        "22-04-2026",
    )
    assert december.text.startswith("Zgodnie z § 10 pkt 8 Zarządzenia Nr 101/2025/DSOZ")
    assert december.text.endswith("oraz rang procedur medycznych.")
    assert december.files == tuple(
        (name, _FILES + name)
        for name in (
            "opis_algorytmu_grupera_2026.docx",
            "tabela_1_wykaz_specjalnosci_komorek_2026.xlsx",
            "tabela_2_wykaz_rang_procedur_medycznych_2026.xlsx",
        )
    )


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("publikacji opisu algorytmu JGP\t</h3>", "zmiany opisu algorytmu JGP</h3>"),
        ("22-04-2026", "23-04-2026"),
        ("w wersji 1.1.2026 w celu przedstawienia", "w wersji 1.2.2026 w celu"),
        ("/54/1/opis_algorytmu", "/54/2/opis_algorytmu"),
        ("\topis_algorytmu_grupera_2026.docx\t", "\topis_algorytmu_2.docx\t"),
        ('<li class="files-item">', '<li class="files-item">Uwaga: errata'),
        ("rang procedur", '<a href="/gfx/rangi.xlsx">rang</a> procedur'),
    ],
    ids=["title", "date", "body", "file-url", "file-name", "file-note", "body-link"],
)
def test_an_edited_article_has_new_content(old: str, new: str) -> None:
    article = _DECEMBER.index('<div class="news-module">')
    edited = _DECEMBER[:article] + _DECEMBER[article:].replace(old, new)

    assert edited != _DECEMBER
    assert _parse(edited).sha256 != _parse(_DECEMBER).sha256


@pytest.mark.parametrize(
    "noisy",
    [
        _page(_article("<p>Pierwsze zdanie.</p><p>Drugie.</p>") + _REGISTER),
        _page(
            _article(
                "<p>Pierwsze <strong>zd</strong>anie.<br/>\n Drugie.</p>"
                + '<script type="application/ld+json">{"dateModified":"x"}</script>'
                + "<style>p{color:red}</style><!-- 7 -->"
            )
        ),
        _page(_article("<div>Pierwsze&nbsp;zdanie.</div><div><p>Drugie.</div>")),
        '<div class="alert">Przerwa techniczna</div>'
        + _page(_article("<ul><li>Pierwsze zdanie.<li>Drugie.</ul>")),
    ],
    ids=["revision-table", "metadata-script", "markup", "banner"],
)
def test_what_surrounds_or_formats_the_text_is_not_content(noisy: str) -> None:
    plain = _page(_article("<p>Pierwsze zdanie.</p><p>Drugie.</p>"))

    assert _parse(noisy).sha256 == _parse(plain).sha256


def test_links_and_files_compare_by_target_and_name_not_by_order_or_form() -> None:
    def page(*links: str) -> NfzArticle:
        return _parse(_page(_article("<p>Pliki</p>" + "".join(links))))

    first = '<a class="files-link" href="/a.docx">A</a>'
    second = '<a class="files-link" href="/b.docx">B</a>'
    absolute = '<a class="files-link" href=" https://www.nfz.gov.pl/a.docx">A</a>'
    swapped = (
        '<a class="files-link" href="/b.docx">A</a>',
        '<a class="files-link" href="/a.docx">B</a>',
    )

    assert page(first, second).sha256 == page(second, absolute).sha256
    assert page(first, second).sha256 != page(*swapped).sha256
    assert page(first).sha256 != page(first, first).sha256
    assert page(first).sha256 != page('<a href="/a.docx">A</a>').sha256
    assert page('<a href="http://[">A</a>').links == (("A", "http://["),)
    named_alike = ('<a href="/a">PDF</a>', '<a href="/b">PDF</a>')
    assert page(*named_alike).sha256 == page(*reversed(named_alike)).sha256


def test_a_page_reads_as_a_browser_shows_it() -> None:
    article = _parse(
        _page(
            _article(
                '<p>Jeden</p>dwa<h3 class="title">Trzy</h3><div class="date">cztery</div>'
                + '<a name="kotwica">pięć</a> <a href="/6" href="/7">sześć'
                + '<a href="/8">osiem',
                date="22-04-2026 <div>godz.</div> 12:00",
            )
        )
    )

    site = "https://www.nfz.gov.pl"
    assert article == NfzArticle(
        title="Tytuł",
        published="22-04-2026 godz. 12:00",
        paragraphs=("Jeden", "dwa", "Trzy", "cztery", "pięć sześćosiem"),
        files=(),
        links=(("sześć", f"{site}/6"), ("osiem", f"{site}/8")),
    )


@pytest.mark.parametrize(
    "html",
    [
        _page("<p>Strona w przebudowie</p>"),
        _page(_article().replace("news-module", "article-module")),
        _page(_article() + _article()),
        _page(_article()).replace("</div></body>", "</body>"),
        _page(_article(title="")),
        _page(_article(date=" ")),
        _page(_article(body=" ")),
        _page(_article(body="<script>render()</script>")),
        _page(_article() + '<a class="files-link" href="/a.docx">A</a>'),
        _page(_article(body='<p>A.</p><h3 class="files-title">Pliki <p>B.</p>')),
        _page(_article()).replace("</h3>", ""),
        "",
        _page(_article("<p>" + "a" * 262_144 + "</p>")),
    ],
    ids=[
        "no-region",
        "renamed-region",
        "two-regions",
        "unclosed-region",
        "no-title",
        "no-date",
        "empty",
        "script-only",
        "files-outside",
        "unclosed-files-heading",
        "unclosed-title",
        "no-bytes",
        "too-many-bytes",
    ],
)
def test_a_page_without_one_complete_article_is_refused(html: str) -> None:
    with pytest.raises(NfzListingError):
        _ = _parse(html)


def test_a_page_in_another_encoding_is_refused() -> None:
    with pytest.raises(NfzListingError, match="encoding"):
        _ = parse_article(_page(_article()).encode("iso-8859-2"), _URL)


@pytest.mark.parametrize(
    "body",
    [
        '<img src="/plakat.png">',
        '<iframe src="https://www.youtube.com/embed/a"></iframe>',
        '<video src="/film.mp4"></video>',
        '<a class="files-link" href="/a.pdf">A</a>',
        '<a href="/a.pdf"></a>',
    ],
)
def test_a_notice_of_only_a_picture_a_video_a_file_or_a_link_is_an_article(
    body: str,
) -> None:
    assert _parse(_page(_article(body))).text == ""


def test_the_recorded_lines_state_every_fact_of_the_article() -> None:
    article = _parse(
        _page(
            _article(
                '<p>Od 1.01.2027 r. nowy\nwzór. Zobacz <a href="/w.xlsx">wzór</a></p>'
                + '<p>bez kropki</p><a class="files-link" href="/a.docx"><i></i> Opis </a>'
            )
        )
    )

    assert ContentBudget().record("news:1", article) == {
        "page": "news:1",
        "sha256": article.sha256,
        "lines": [
            "title: Tytuł",
            "date: 22-04-2026",
            "file: Opis <https://www.nfz.gov.pl/a.docx>",
            "link: wzór <https://www.nfz.gov.pl/w.xlsx>",
            "text: Od 1.01.2027 r. nowy wzór.",
            "text: Zobacz wzór",
            "text: bez kropki",
        ],
        "truncated": False,
    }


def test_recorded_text_stays_within_the_page_and_run_bounds() -> None:
    sentence = "Ż" + "ó" * 1000 + ". "
    article = _parse(_page(_article(f"<p>{sentence * 20}</p>")))
    line_bytes = len('"text: "') + 6 * 1001 + 1 + 1
    heading_bytes = len('"title: Tytu\\u0142"') + 1 + len('"date: 22-04-2026"') + 1

    page = ContentBudget().record("news:1", article)
    assert page["truncated"] is True
    assert page["sha256"] == article.sha256
    assert isinstance(page["lines"], list)
    assert len(page["lines"]) == 2 + (64 * 1024 - heading_bytes) // line_bytes

    run = ContentBudget(heading_bytes + line_bytes)
    first = run.record("news:1", article)
    assert isinstance(first["lines"], list)
    assert len(first["lines"]) == 3
    second = run.record("news:2", article)
    assert (second["lines"], second["truncated"]) == ([], True)
