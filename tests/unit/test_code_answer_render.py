import json
import re
from typing import cast

import pytest

from minos.http.jgp_condition_pages import (
    conditions_section,
    membership_panel,
    points_pl,
)
from minos.http.mcp import MAX_JGP_LIST_BYTES, compact_jgp_lists
from minos.http.pages import JgpPanel

NBSP = " "
Json = dict[str, object]


def _group(code: str, points: int | None, *, procedural: bool = True) -> Json:
    return {
        "code": code,
        "source_title": f"{code} Tytuł źródłowy",
        "fully_interpreted": True,
        "name": None if points is None else f"Nazwa {code} *",
        "procedural": None if points is None else procedural,
        "base_values": []
        if points is None
        else [
            {
                "measure": "hospitalization",
                "unit": "points_hundredths",
                "amount": points,
            },
            {
                "measure": "planned_hospitalization",
                "unit": "points_hundredths",
                "amount": 200000,
            },
        ],
        "catalog_notes": None,
        "conditions": [
            {"text": f"wymagane wskazanie procedury z listy {code}", "connector": None}
        ],
    }


def _answer(
    groups: list[Json], *, catalog: str = "1a", total: int | None = None
) -> Json:
    return {
        "status": "covered",
        "page": 1,
        "total": len(groups) if total is None else total,
        "groups": groups,
        "source": {
            "catalog": catalog,
            "act_number": "46/2026/DSOZ",
            "worksheet": "Charakterystyka",
            "source_url": "https://baw.nfz.gov.pl/api/file/4/1",
            "release_id": "r",
            "sha256": "a" * 64,
            "publisher": "NFZ",
            "license": "L",
            "notices": [],
            "service_date_after_knowledge": False,
            "knowledge_as_of": "2026-10-13",
        },
    }


def _panel(answers: list[Json], *, slug: str = "icd-9") -> JgpPanel:
    return membership_panel(
        answers, slug=slug, code="52.191", day="2026-10-31", date_bar="", shared=""
    )


def test_points_keep_a_real_fraction_and_drop_an_empty_one() -> None:
    assert points_pl(317700) == f"3{NBSP}177"
    assert points_pl(317750) == f"3{NBSP}177,50"


def test_a_few_groups_open_with_points_condition_and_the_value_range() -> None:
    panel = _panel([_answer([_group("G35", 317700), _group("Z01", 354000)])])

    assert (
        f"hospitalizacja <strong>od 3{NBSP}177 do 3{NBSP}540{NBSP}pkt</strong>"
        in panel.lead
    )
    assert "2 grupach JGP" in panel.lead
    assert panel.groups.count('class="answer-group" open') == 2
    # The condition travels with the points: the bare number would mislead.
    assert "wymagane wskazanie procedury z listy G35" in panel.groups
    assert 'href="/jgp/2026-10-31/G35"' in panel.groups
    assert "Nazwa G35 *" not in panel.groups
    assert "Brak pozycji nie dowodzi wykluczenia" in panel.sources


@pytest.mark.parametrize(("second", "qualifier"), [(None, "w 1 z nich "), (317700, "")])
def test_the_description_counts_the_priced_groups_like_the_lead(
    second: int | None, qualifier: str
) -> None:
    panel = _panel([_answer([_group("G35", 317700), _group("N09", second)])])

    assert panel.summaries == (
        f"2 grupy JGP (G35, N09), {qualifier}hospitalizacja 3 177 pkt bazowych",
        "2 grupy JGP (G35, N09)",
    )
    assert f"2 grupach JGP</strong>: {qualifier}hospitalizacja" in panel.lead


def test_a_long_list_closes_its_groups_and_splits_them_by_kind() -> None:
    groups = [_group(f"A{index:02}", 100000) for index in range(5)]
    groups += [_group(f"B{index:02}", 100000, procedural=False) for index in range(4)]
    panel = _panel([_answer(groups)])

    assert 'class="answer-group" open' not in panel.groups
    assert panel.groups.count('class="answer-group"') == 9
    assert "Grupy zabiegowe <span>5</span>" in panel.groups
    assert "Grupy zachowawcze <span>4</span>" in panel.groups
    assert "9 grupach JGP" in panel.lead
    # A span across this many groups says nothing.
    assert "hospitalizacja" not in panel.lead


def test_a_group_without_a_catalog_row_shows_no_points_not_zero() -> None:
    panel = _panel([_answer([_group("N09", None)])])

    assert "brak wiersza katalogu" in panel.groups
    assert "hospitalizacja" not in panel.lead
    assert "Tytuł źródłowy" in panel.groups
    assert 'class="pts"' not in panel.groups


def test_no_listed_group_is_not_called_an_exclusion_proof() -> None:
    panel = _panel([_answer([])])

    assert "Brak na jawnych listach grup JGP" in panel.lead
    assert "Nie jest to dowód wykluczenia" in panel.lead
    assert panel.has_groups is False


def test_the_count_is_the_total_not_the_page() -> None:
    panel = _panel([_answer([_group("A01", 100000)], total=120)])

    assert "120 grupach JGP" in panel.lead
    assert "/slowniki/icd-9/52.191/jgp/2026-10-31/1a/2" in panel.groups


def test_a_diagnosis_page_points_to_the_procedure_page() -> None:
    panel = _panel([_answer([_group("A01", 100000)])], slug="icd-10")

    assert "To rozpoznanie występuje" in panel.lead
    assert "Sprawdź także stronę wykonanej procedury ICD-9" in panel.lead


def test_an_uncovered_catalog_says_so_beside_the_covered_one() -> None:
    uncovered = cast(Json, {"status": "context_not_covered", "catalog": "1ae"})
    panel = _panel([_answer([_group("A01", 100000)]), uncovered])

    assert "Katalog 1ae: brak zweryfikowanej charakterystyki" in panel.lead


@pytest.mark.parametrize(("count", "opened"), [(6, True), (7, False)])
def test_groups_open_up_to_six(count: int, opened: bool) -> None:
    panel = _panel([_answer([_group(f"A{i:02}", 100000) for i in range(count)])])

    assert ('class="answer-group" open' in panel.groups) is opened
    assert ("po rozwinięciu grupy" in panel.groups) is not opened


@pytest.mark.parametrize(("count", "shown"), [(8, True), (9, False)])
def test_the_value_range_stops_above_eight_groups(count: int, shown: bool) -> None:
    panel = _panel([_answer([_group(f"A{i:02}", 100000) for i in range(count)])])

    assert ("hospitalizacja" in panel.lead) is shown


def test_the_range_says_when_it_covers_only_some_groups() -> None:
    panel = _panel([_answer([_group("A01", 100000), _group("N09", None)])])

    assert f": w 1 z nich hospitalizacja <strong>1{NBSP}000{NBSP}pkt" in panel.lead


def test_a_group_without_a_row_is_neither_procedural_nor_conservative() -> None:
    groups = [_group(f"A{i:02}", 100000, procedural=False) for i in range(7)]
    panel = _panel([_answer([*groups, _group("N09", None)])])

    assert "Grupy zachowawcze <span>7</span>" in panel.groups
    assert "Bez wiersza katalogu na ten dzień <span>1</span>" in panel.groups


def test_the_source_lub_stays_between_its_clauses_and_all_clauses_show() -> None:
    group = _group("A03", 100000)
    group["conditions"] = [
        {"text": "lista A03 i A05", "connector": None},
        {"text": "lista A03A", "connector": "lub"},
        {"text": "NYHA > II", "connector": None},
    ]
    groups = _panel([_answer([group])]).groups

    assert groups.index("lista A03 i A05") < groups.index(">lub<")
    assert groups.index(">lub<") < groups.index("lista A03A")
    assert groups.count(">lub<") == 1
    assert "NYHA &gt; II" in groups


def test_catalog_notes_sit_beside_the_points_and_source_text_is_escaped() -> None:
    group = _group("A01", 100000)
    group["catalog_notes"] = "nie może być rozliczana < 2 dni"
    group["name"] = "Zabiegi <b> *"
    groups = _panel([_answer([group])]).groups

    assert "nie może być rozliczana &lt; 2 dni" in groups
    assert "Zabiegi &lt;b&gt;<" in groups


def test_a_closed_row_still_says_it_is_not_interpreted() -> None:
    group = _group("A01", 100000)
    group["fully_interpreted"] = False
    groups = _panel([_answer([group])]).groups
    summary = groups[: groups.index("</summary>")]

    assert "jeszcze nie zinterpretowano" in summary


def test_a_diagnosis_day_past_the_sources_says_so() -> None:
    answer = _answer([_group("A01", 100000)])
    cast(Json, answer["source"])["service_date_after_knowledge"] = True
    panel = _panel([answer])

    assert "Według zarządzenia NFZ 46/2026. Nowsze mogą to zmienić." in panel.sources
    assert "Według zarządzenia NFZ" not in panel.lead


def test_a_day_within_the_sources_has_no_note_about_newer_orders() -> None:
    panel = _panel([_answer([_group("A01", 100000)])])

    assert "Nowsze mogą to zmienić" not in panel.sources


def test_a_source_that_names_no_order_leaves_no_empty_note() -> None:
    answer = _answer([_group("A01", 100000)])
    cast(Json, answer["source"]).update(
        service_date_after_knowledge=True, act_number="46/2026/DSOZ (tekst jednolity)"
    )
    panel = _panel([answer])

    assert "Nowsze mogą to zmienić" not in panel.sources
    assert "<p></p>" not in panel.sources


def test_a_closed_row_names_an_age_condition_below_18_like_the_search_does() -> None:
    answer = _answer([_group("PZN01", 2977900), _group("F72", 406700)])
    groups = membership_panel(
        [answer],
        slug="icd-10",
        code="K40.9",
        day="2026-10-31",
        date_bar="",
        shared="",
        under_18=frozenset({"PZN01"}),
    ).groups
    neonatal, adult = cast(
        list[str], re.findall(r'<summary class="answer-row">.*?</summary>', groups)
    )

    assert "poniżej 18 r.ż.</span>" in neonatal
    assert "Grupa z warunkiem wieku pacjenta poniżej 18 lat" in neonatal
    assert "18 r.ż." not in adult


def test_nothing_covered_is_not_reported_as_not_listed() -> None:
    uncovered = cast(Json, {"status": "context_not_covered", "catalog": "1a"})
    panel = _panel([uncovered])

    assert panel.lead.count("Brak zweryfikowanej charakterystyki") == 1
    assert "Brak na jawnych listach" not in panel.lead


def test_a_paged_list_counts_its_sections_on_the_page() -> None:
    groups = [_group(f"A{i:02}", 100000) for i in range(7)]
    panel = _panel([_answer(groups, total=120)])

    assert "7 na tej stronie" in panel.groups
    assert "120 grupach JGP" in panel.lead


def test_a_group_page_shows_only_its_own_clauses_as_the_condition() -> None:
    def row(number: int, text: str, category: str, *, own: bool = True) -> Json:
        return {"row": number, "text": text, "category": category, "own": own}

    page = conditions_section(
        {
            "status": "not_yet_interpreted",
            "source": cast(Json, _answer([])["source"])
            | {"service_date": "2026-10-31", "catalog": "1a"},
            "lists": [],
            "source_text": [
                row(1, "cytowana lista C22B", "label", own=False),
                row(2, "lista C22", "label"),
                row(3, "lub", "connector"),
                row(4, "lista C22A", "label"),
            ],
        }
    )
    head = page[: page.index("Zapis źródłowy")]

    assert '<p class="cond-clause">lista C22</p>' in head
    assert '<p class="cond-or">lub</p>' in head
    assert "cytowana lista C22B" not in head
    assert "cytowana lista C22B" in page


def _listing(groups: int) -> Json:
    return {
        "catalogs": [
            {
                "code": "C41.4",
                "groups": [
                    {
                        **_group(f"A{index:03}", 100000),
                        "conditions": [{"text": "x" * 800, "connector": None}],
                        "catalog_notes": "y" * 200,
                    }
                    for index in range(groups)
                ],
            }
        ]
    }


def test_a_long_mcp_listing_keeps_every_group_with_its_headline() -> None:
    compact = compact_jgp_lists(_listing(120))
    groups = cast(list[Json], cast(list[Json], compact["catalogs"])[0]["groups"])

    assert compact["compact"] is True
    assert "get_jgp_group" in cast(str, compact["compact_note"])
    assert len(groups) == 120
    assert "conditions" not in groups[0] and "catalog_notes" not in groups[0]
    assert [v["measure"] for v in cast(list[Json], groups[0]["base_values"])] == [
        "hospitalization"
    ]
    assert len(json.dumps(compact).encode()) < MAX_JGP_LIST_BYTES


@pytest.mark.to_delete(issue=377)
def test_a_short_mcp_listing_is_returned_whole() -> None:
    listing = _listing(3)

    assert compact_jgp_lists(listing) is listing
