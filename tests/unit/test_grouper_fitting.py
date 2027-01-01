"""The other half of a stay is ordered by how narrow a condition names it."""

import sqlite3
from collections.abc import Collection, Sequence
from contextlib import closing

import pytest
from hypothesis import given
from hypothesis import strategies as st

from minos.domain import jgp_conditions as c
from minos.grouper import fitting
from minos.grouper.fitting import (
    FittingCode,
    FittingSources,
    JoinedLists,
    counted_first,
    joined_lists,
    often_together,
    rank_fitting,
)
from minos.grouper.pipeline import PreparedSources
from minos.store.coded_together import CodedTogether, CountsSource
from minos.store.grouper_bundle import CharacteristicsGraph, index_from_graph


def node(identity: int, kind: c.Kind, payload: c.Payload) -> c.Condition:
    return c.Condition(identity, "G01", kind, payload, (1,), "proposed", None)


OPERATION = node(1, "procedure_presence", c.Presence(1, None))
PRINCIPAL = node(2, "diagnosis_presence", c.Presence(2, "principal"))
SECONDARY = node(3, "diagnosis_presence", c.Presence(3, "secondary"))


def joined(root: int, *nodes: c.Condition) -> list[tuple[list[str], list[str]]]:
    graph = CharacteristicsGraph(
        "synthetic",
        "1a",
        (("G01", 1, (root,)),),
        {item.identity: item for item in nodes},
        {
            1: c.Selector(1, c.CodeSelector(("10.1",), "icd9-pl"), (1,)),
            2: c.Selector(2, c.CodeSelector(("M16.0", "M16.1"), "icd10-pl"), (1,)),
            3: c.Selector(3, c.CodeSelector(("I10",), "icd10-pl"), (1,)),
        },
        {},
    )
    return [
        (sorted(item.diagnoses), sorted(item.procedures))
        for item in joined_lists(graph, index_from_graph(graph))
    ]


PAIR = [(["M16.0", "M16.1"], ["10.1"])]


def test_lists_are_joined_only_where_one_condition_asks_for_both() -> None:
    both = node(9, "all", c.Expression((1, 2)))
    assert joined(9, OPERATION, PRINCIPAL, both) == PAIR
    either = node(9, "any", c.Expression((1, 2)))
    assert joined(9, OPERATION, PRINCIPAL, either) == []
    nested = node(8, "any", c.Expression((2, 4)))
    age = node(4, "patient_age", c.Age("lt", 18, "completed_years"))
    outer = node(9, "all", c.Expression((1, 8)))
    assert joined(9, OPERATION, PRINCIPAL, age, nested, outer) == PAIR


@pytest.mark.parametrize("kind", ["not", "when"])
def test_a_list_the_condition_does_not_ask_for_joins_nothing(kind: c.Kind) -> None:
    denied = node(8, kind, c.Expression((2,) if kind == "not" else (2, 2)))
    outer = node(9, "all", c.Expression((1, 8)))
    assert joined(9, OPERATION, PRINCIPAL, denied, outer) == []


def test_a_list_of_secondary_diagnoses_says_nothing_about_the_principal_one() -> None:
    outer = node(9, "all", c.Expression((1, 2, 3)))
    assert joined(9, OPERATION, PRINCIPAL, SECONDARY, outer) == PAIR


def lists(group: str, diagnoses: Sequence[str], *procedures: str) -> JoinedLists:
    return JoinedLists(group, frozenset(diagnoses), frozenset(procedures))


def order(*sheet: JoinedLists, known: Sequence[str] = ("10.1",)) -> list[str]:
    return [item.code for item in rank_fitting([sheet], "diagnosis", known)]


def test_a_narrower_condition_leads_whichever_side_makes_it_narrow() -> None:
    wide = lists("A01", ["A00.0", "B00.0", "C00.0"], "10.1")
    many = lists("B01", ["D00.0"], "10.1", "10.2", "10.3", "10.4")
    narrow = lists("C01", ["E00.0"], "10.1", "10.2")
    assert order(wide, many, narrow) == ["E00.0", "A00.0", "B00.0", "C00.0", "D00.0"]


def test_lists_of_one_group_that_name_the_code_count_as_one_list() -> None:
    split = [lists("A01", [code], "10.1") for code in ("A00.0", "B00.0", "C00.0")]
    assert order(*split, lists("B01", ["D00.0", "E00.0"], "10.1"))[:2] == [
        "D00.0",
        "E00.0",
    ]


def test_equal_conditions_keep_the_order_of_the_source_then_the_number() -> None:
    first = lists("Z01", ["B00.0", "C00.0"], "10.1")
    second = lists("A01", ["A00.0", "D00.0"], "10.1")
    assert order(first, second) == ["B00.0", "C00.0", "A00.0", "D00.0"]


def test_one_disease_gives_way_after_two_codes() -> None:
    sheet = lists("A01", ["M16.0", "M16.1", "M16.2", "S72.0", "S72.1"], "10.1")
    assert order(sheet) == ["M16.0", "M16.1", "S72.0", "S72.1", "M16.2"]


def test_a_category_gives_way_to_its_subcodes_and_stays_without_them() -> None:
    assert order(lists("A01", ["M16", "M16.0", "I10"], "10.1")) == ["I10", "M16.0"]


def test_codes_that_fit_both_procedures_come_first() -> None:
    narrow = lists("A01", ["A00.0"], "10.1")
    shared = lists("B01", ["B00.0", "C00.0", "D00.0"], "10.1", "20.2")
    found = rank_fitting([[narrow, shared]], "diagnosis", ("10.1", "20.2"))
    assert [(item.code, item.matches) for item in found] == [
        ("B00.0", 2),
        ("C00.0", 2),
        ("D00.0", 2),
        ("A00.0", 1),
    ]


@pytest.mark.parametrize(("size", "specific"), [(100, True), (101, False)])
def test_a_long_list_only_marks_what_is_searched(size: int, specific: bool) -> None:
    codes = [f"A{number:02}.0" for number in range(size)]
    found = rank_fitting([[lists("A01", codes, "10.1")]], "diagnosis", ("10.1",))
    assert {item.specific for item in found} == {specific}


CODES = st.sampled_from(["A00.0", "A00.1", "A00.2", "B00.0", "B00", "C00"])
PROCEDURES = st.sampled_from(["10.1", "10.2", "20.1"])
SHEETS = st.lists(
    st.builds(
        JoinedLists,
        st.sampled_from(["A01", "B01"]),
        st.frozensets(CODES, min_size=1),
        st.frozensets(PROCEDURES, min_size=1),
    ),
    max_size=5,
)


@given(SHEETS, st.lists(PROCEDURES, min_size=1, max_size=3, unique=True))
def test_every_code_offered_shares_a_condition_with_a_known_one_in_both_directions(
    sheet: list[JoinedLists], known: list[str]
) -> None:
    found = rank_fitting([sheet], "diagnosis", known)
    assert len({item.code for item in found}) == len(found)
    for item in found:
        shared = {
            code
            for joined in sheet
            if item.code in joined.diagnoses
            for code in joined.procedures.intersection(known)
        }
        assert item.matches == len(shared) > 0
        back = rank_fitting([sheet], "procedure", [item.code])
        assert shared <= {other.code for other in back}


@given(SHEETS, st.permutations(["10.1", "10.2", "20.1"]))
def test_the_order_in_which_procedures_were_entered_changes_nothing(
    sheet: list[JoinedLists], known: list[str]
) -> None:
    assert rank_fitting([sheet], "diagnosis", known) == rank_fitting(
        [sheet], "diagnosis", sorted(known)
    )


def test_kept_titles_belong_to_one_act_and_one_dictionary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A later act names codes that the titles kept for an earlier one lack."""
    read: list[str] = []

    def titled(_: object, dictionary: str, codes: Collection[str]) -> dict[str, str]:
        read.append(dictionary)
        return {code: f"{dictionary} {code}" for code in codes}

    monkeypatch.setattr(fitting, "code_titles", titled)
    first = [[lists("A01", ("K50.0",), "10.1")]]
    later = [[lists("A01", ("K50.0",), "10.1")], [lists("A02", ("K51.0",), "10.2")]]
    with closing(sqlite3.connect(":memory:")) as connection:
        kept = FittingSources(PreparedSources())
        for _ in range(2):
            assert kept.titles(connection, "act-1", "icd10", "diagnosis", first) == {
                "K50.0": "icd10 K50.0"
            }
            assert kept.titles(connection, "act-1", "icd9", "procedure", first) == {
                "10.1": "icd9 10.1"
            }
            assert kept.titles(connection, "act-2", "icd10", "diagnosis", later) == {
                "K50.0": "icd10 K50.0",
                "K51.0": "icd10 K51.0",
            }
    assert read == ["icd10", "icd9", "icd10"]


SOURCE = CountsSource("NFZ", "url", "CC0 1.0", "file", 1, "0", "2025-10", "2026-09")
TOGETHER = CodedTogether(
    SOURCE,
    {"K40.9": "53.04 27525 53.05 17727"},
    {
        "53.03": "K40.9 11435 K66.8 268 K40.2 130",
        "54.21": "N73.6 900 K66.8 400 K40.9 7",
    },
)


def test_codes_reported_together_are_ordered_by_patients_in_both_directions() -> None:
    assert list(often_together(TOGETHER, "procedure", ["K40.9"]).items()) == [
        ("53.04", 27525),
        ("53.05", 17727),
    ]
    assert list(often_together(TOGETHER, "diagnosis", ["53.03"]).items()) == [
        ("K40.9", 11435),
        ("K66.8", 268),
        ("K40.2", 130),
    ]
    assert often_together(TOGETHER, "diagnosis", ["99.99"]) == {}


@pytest.mark.parametrize("known", [["53.03", "54.21"], ["54.21", "53.03"]])
def test_a_code_reported_with_both_procedures_leads_with_its_larger_count(
    known: list[str],
) -> None:
    """A sum would count a patient who had both procedures twice."""
    assert list(often_together(TOGETHER, "diagnosis", known).items()) == [
        ("K40.9", 11435),
        ("K66.8", 400),
        ("N73.6", 900),
        ("K40.2", 130),
    ]


def test_counted_codes_lead_keep_their_fit_and_are_not_repeated() -> None:
    ranked = (
        FittingCode("M05.0", 1, specific=True),
        FittingCode("M17.1", 1, specific=True),
    )
    assert counted_first({"M17.0": 709, "M17.1": 262}, ranked) == (
        FittingCode("M17.0", 0, specific=False),
        FittingCode("M17.1", 1, specific=True),
        FittingCode("M05.0", 1, specific=True),
    )


def test_a_code_with_longer_codes_is_left_out_unless_the_hospital_list_has_it() -> None:
    """C64 is a code of its own: the block C64-C68 is no subcode of it."""
    dictionary = [
        "C64",
        "C64-C68",
        "K02",
        "K02.1",
        "86.11",
        "86.111",
        "01.24",
        "01.241",
    ]
    assert fitting.unreportable(dictionary, ["01.24", "47.01"]) >= {"K02", "86.11"}
    assert not fitting.unreportable(dictionary, ["01.24"]) & {
        "C64",
        "K02.1",
        "86.111",
        "01.24",
        "01.241",
    }
