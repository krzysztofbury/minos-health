"""One missing list is offered only when one more code completes the whole group."""

from dataclasses import replace
from datetime import date

import pytest
from hypothesis import given
from hypothesis import strategies as st

from minos.domain import jgp_conditions as c
from minos.domain.grouper_candidates import Basis, Candidate
from minos.domain.grouper_rules import GroupRules, ProcedurePlace, SelectorCodes
from minos.grouper.conditions import Facts, evaluate_group
from minos.grouper.missing_codes import missing_codes, stay_missing_codes
from tests.unit.test_grouper_conditions import (
    PRINCIPAL,
    PROCEDURE_A,
    PROCEDURE_B,
    facts,
    node,
    rules,
)

RANKS = {"10.1": 3, "10.2": 3, "20.1": 3}
SECONDARY = node(4, "diagnosis_presence", c.Presence(3, "secondary"))
HIP = rules(
    10, PROCEDURE_A, PROCEDURE_B, PRINCIPAL, node(10, "all", c.Expression((1, 2, 3)))
)
OPERATED = facts(("10.1", "retained", 3))
ANYWHERE = ProcedurePlace()


def hints(
    selected: GroupRules,
    reported: Facts,
    ranks: dict[str, int] = RANKS,
    place: ProcedurePlace | None = ANYWHERE,
) -> list[tuple[tuple[int, ...], str, tuple[str, ...]]]:
    result = evaluate_group(selected, reported)
    found = missing_codes(selected, reported, result, ranks, place)
    assert {(m.catalog, m.group) for m in found} <= {(selected.catalog, selected.code)}
    return [(m.nodes, m.kind, m.codes) for m in found]


def test_the_one_missing_procedure_list_is_offered_in_code_order() -> None:
    assert hints(HIP, OPERATED) == [((2,), "procedure", ("10.2", "20.1"))]


def test_two_missing_parts_give_no_hint() -> None:
    assert hints(HIP, facts()) == []
    assert hints(HIP, replace(OPERATED, principal=("Z00.0", "retained"))) == []
    young = node(5, "patient_age", c.Age("lt", 18, "completed_years"))
    both = rules(10, PROCEDURE_A, young, node(10, "all", c.Expression((1, 5))))
    assert hints(both, facts()) == []
    assert hints(both, facts(years=None)) == []


def test_a_group_that_already_qualifies_or_is_not_in_the_catalog_gives_no_hint() -> (
    None
):
    complete = facts(("10.1", "retained", 3), ("20.1", "retained", 3))
    assert hints(HIP, complete) == []
    either = node(6, "any", c.Expression((1, 2)))
    assert hints(rules(6, PROCEDURE_A, PROCEDURE_B, either), OPERATED) == []
    unread = facts(("10.1", "unresolved", None))
    assert hints(rules(6, PROCEDURE_A, PROCEDURE_B, either), unread) == []
    assert hints(replace(HIP, catalog_rows=0), OPERATED) == []
    assert hints(replace(HIP, catalog_rows=2), OPERATED) == []


def test_a_principal_diagnosis_is_never_offered_but_a_secondary_one_is() -> None:
    other = replace(OPERATED, principal=("Z00.0", "retained"))
    principal = rules(10, PROCEDURE_A, PRINCIPAL, node(10, "all", c.Expression((1, 3))))
    assert hints(principal, other) == []
    secondary = rules(10, PROCEDURE_A, SECONDARY, node(10, "all", c.Expression((1, 4))))
    assert hints(secondary, other) == [((4,), "diagnosis", ("S06.0",))]
    variants = replace(
        rules(
            10,
            PROCEDURE_A,
            PRINCIPAL,
            SECONDARY,
            node(10, "all", c.Expression((1, 3))),
            node(11, "all", c.Expression((1, 4))),
        ),
        roots=(10, 11),
    )
    assert hints(variants, other) == [((4,), "diagnosis", ("S06.0",))]


def test_codes_that_cannot_complete_the_group_are_left_out() -> None:
    ranks = {"10.2": 3, "20.1": 1}
    assert hints(HIP, OPERATED, ranks) == [((2,), "procedure", ("10.2",))]
    assert hints(HIP, OPERATED, {"10.2": 0}) == []
    minor = {"10.2": 2, "20.1": 2}
    assert hints(HIP, replace(OPERATED, days=2), minor) == []
    assert hints(HIP, replace(OPERATED, days=1), minor) == [
        ((2,), "procedure", ("10.2", "20.1"))
    ]


def test_a_reported_but_excluded_code_is_not_offered_again() -> None:
    reported = facts(("10.1", "retained", 3), ("20.1", "excluded", 3))
    assert hints(HIP, reported) == [((2,), "procedure", ("10.2",))]
    secondary = rules(10, PROCEDURE_A, SECONDARY, node(10, "all", c.Expression((1, 4))))
    listed = replace(
        OPERATED,
        principal=("Z00.0", "retained"),
        secondary=(("S06.0", "excluded"),),
    )
    assert hints(secondary, listed) == []
    assert hints(secondary, OPERATED) == []


def test_a_count_one_short_needs_a_code_that_counts_on_its_own_day() -> None:
    pair = c.Count(1, 2, "minimum", "distinct_codes", None)
    counted = rules(1, node(1, "procedure_count", pair))
    dated = replace(OPERATED, procedure_dates=(date(2026, 10, 2),))
    assert hints(counted, dated) == [((1,), "procedure", ("10.2",))]
    assert hints(counted, OPERATED) == []


def test_routing_is_reevaluated_with_the_added_procedure() -> None:
    wide = SelectorCodes(1, frozenset({"10.1", "10.2"}), ())
    group = GroupRules("1a", "G01", 1, False, (1,), (PROCEDURE_A,), (wide,))
    assert hints(group, facts(days=1), {"10.1": 3, "10.2": 2}) == [
        ((1,), "procedure", ("10.1",))
    ]


def test_a_code_that_could_also_serve_a_counted_requirement_is_left_out() -> None:
    pair = node(5, "procedure_count", c.Count(1, 2, "minimum", "distinct_codes", None))
    group = replace(
        rules(10, pair, PROCEDURE_B, node(10, "all", c.Expression((5, 2)))),
        selectors=(
            SelectorCodes(1, frozenset({"10.1", "10.2", "10.3"}), ()),
            SelectorCodes(2, frozenset({"10.2", "20.1"}), ()),
        ),
    )
    counted = replace(
        facts(("10.1", "retained", 3), ("10.3", "retained", 3)),
        procedure_dates=(date(2026, 10, 2), date(2026, 10, 3)),
    )
    assert hints(group, counted) == [((2,), "procedure", ("20.1",))]


def test_variants_that_repeat_a_list_give_one_hint() -> None:
    repeated = node(6, "procedure_presence", c.Presence(2, None))
    first = node(10, "all", c.Expression((1, 2)))
    second = node(11, "all", c.Expression((1, 3, 6)))
    group = GroupRules(
        "1a", "G01", 1, True, (10, 11),
        (PROCEDURE_A, PROCEDURE_B, PRINCIPAL, repeated, first, second),
        HIP.selectors,
    )  # fmt: skip
    assert hints(group, OPERATED) == [((2,), "procedure", ("10.2", "20.1"))]


def test_one_code_on_both_lists_still_needs_a_second_one() -> None:
    shared = facts(("10.2", "retained", 3))
    assert hints(HIP, shared) == [((1, 2), "procedure", ("10.1", "20.1"))]


def test_a_procedure_or_a_secondary_diagnosis_that_would_each_do_are_two_hints() -> (
    None
):
    first = node(10, "all", c.Expression((1, 2)))
    second = node(11, "all", c.Expression((1, 4)))
    group = replace(
        rules(10, PROCEDURE_A, PROCEDURE_B, SECONDARY, first, second), roots=(10, 11)
    )
    reported = replace(OPERATED, principal=("Z00.0", "retained"))
    assert hints(group, reported) == [
        ((2,), "procedure", ("10.2", "20.1")),
        ((4,), "diagnosis", ("S06.0",)),
    ]


def test_a_hint_names_each_list_of_the_missing_requirement_once() -> None:
    either = SelectorCodes(
        2, frozenset({"20.1"}), (), (7, 8, 9), (), ("H1", "H2", "H1")
    )
    main = replace(HIP.selectors[0], list_ids=(1,), list_labels=("H13",))
    group = replace(HIP, selectors=(main, either, HIP.selectors[2]))
    found = missing_codes(
        group, OPERATED, evaluate_group(group, OPERATED), RANKS, ANYWHERE
    )
    assert [m.lists for m in found] == [("H1", "H2")]


@pytest.mark.parametrize(
    "labels", [("poniższa lista",), ("H8", "poniższa lista"), ("H8", "")]
)
def test_a_list_the_source_leaves_unnamed_leaves_the_hint_without_a_list_name(
    labels: tuple[str, ...],
) -> None:
    """A56: its secondary diagnosis list has no name, and naming only H8 would claim its codes."""
    unnamed = SelectorCodes(
        3, frozenset({"G53.0"}), (), tuple(range(len(labels))), (), labels
    )
    group = replace(
        rules(10, PROCEDURE_A, SECONDARY, node(10, "all", c.Expression((1, 4)))),
        selectors=(HIP.selectors[0], unnamed),
    )
    found = missing_codes(
        group, OPERATED, evaluate_group(group, OPERATED), RANKS, ANYWHERE
    )
    assert [(m.lists, m.codes) for m in found] == [((), ("G53.0",))]


@pytest.mark.parametrize(
    ("written", "named", "offered"),
    [
        ("08.34", (), ("08.34", "10.2", "20.1")),
        ("20.1", ("B31",), ("10.2", "20.1")),
    ],
)
def test_a_hint_names_a_list_only_when_every_offered_code_is_on_it(
    written: str, named: tuple[str, ...], offered: tuple[str, ...]
) -> None:
    """B31: one way is its list, the other a code the source writes out."""
    bare = node(5, "procedure_presence", c.Presence(5, None))
    first = node(10, "all", c.Expression((1, 2)))
    second = node(11, "all", c.Expression((1, 5)))
    group = rules(10, PROCEDURE_A, PROCEDURE_B, bare, first, second)
    group = replace(
        group,
        roots=(10, 11),
        selectors=(
            group.selectors[0],
            replace(group.selectors[1], list_ids=(7,), list_labels=("B31",)),
            SelectorCodes(5, frozenset({written}), ()),
        ),
    )
    ranks = {**RANKS, written: 3}
    found = missing_codes(
        group, OPERATED, evaluate_group(group, OPERATED), ranks, ANYWHERE
    )
    assert [(m.lists, m.codes) for m in found] == [(named, offered)]


def stay(
    *groups: tuple[str, tuple[int, ...], Basis], reported: Facts = OPERATED
) -> tuple[list[str], int]:
    """Hints for copies of one group, each matched by its own nodes."""
    selected = [replace(HIP, code=code) for code, _, _ in groups]
    found, total = stay_missing_codes(
        [Candidate("1a", code, basis, at, (), (), True) for code, at, basis in groups],
        selected,
        [evaluate_group(item, reported) for item in selected],
        reported,
        RANKS,
        ANYWHERE,
    )
    return [item.group for item in found], total


def test_a_reported_operation_leaves_out_groups_of_the_diagnosis_alone() -> None:
    diagnosis: tuple[str, tuple[int, ...], Basis] = ("H02", (3,), "retained_fact")
    assert stay(diagnosis, ("H13", (1, 3), "retained_fact")) == (["H13"], 1)
    assert stay(diagnosis, ("H13", (1,), "unresolved_fact")) == (["H02"], 1)


def test_an_operation_gives_the_first_three_hints_and_says_how_many_there_are() -> None:
    groups: list[tuple[str, tuple[int, ...], Basis]] = [
        (f"H{n}", (1,), "retained_fact") for n in range(10, 15)
    ]
    assert stay(*groups[:3]) == (["H10", "H11", "H12"], 3)
    assert stay(*groups) == (["H10", "H11", "H12"], 5)


def either_way(count: int, matched: int) -> tuple[list[tuple[str, str]], int]:
    """Hints for groups that a procedure or a secondary diagnosis would each complete."""
    group = replace(
        rules(
            10,
            PROCEDURE_A,
            PROCEDURE_B,
            SECONDARY,
            node(10, "all", c.Expression((1, 2))),
            node(11, "all", c.Expression((1, 4))),
        ),
        roots=(10, 11),
    )
    reported = replace(OPERATED, principal=("Z00.0", "retained"))
    selected = [replace(group, code=f"H{n}") for n in range(10, 10 + count)]
    found, total = stay_missing_codes(
        [
            Candidate("1a", item.code, "retained_fact", (matched,), (), (), True)
            for item in selected
        ],
        selected,
        [evaluate_group(item, reported) for item in selected],
        reported,
        RANKS,
        ANYWHERE,
    )
    return [(item.group, item.kind) for item in found], total


def test_a_group_with_two_ways_counts_once_and_keeps_both() -> None:
    three = [
        (code, kind)
        for code in ("H10", "H11", "H12")
        for kind in ("procedure", "diagnosis")
    ]
    assert either_way(3, matched=1) == (three, 3)
    assert either_way(4, matched=1) == (three, 4)


def test_without_an_operation_three_groups_with_two_ways_still_give_hints() -> None:
    found, total = either_way(3, matched=4)
    assert (len(found), total) == (6, 3)
    assert either_way(4, matched=4) == ([], 0)


def test_a_stay_with_more_than_fifty_procedures_gives_no_hint() -> None:
    many = replace(OPERATED, procedures=OPERATED.procedures * 50)
    group: tuple[str, tuple[int, ...], Basis] = ("H13", (1,), "retained_fact")
    assert stay(group, reported=many) == (["H13"], 1)
    more = replace(OPERATED, procedures=OPERATED.procedures * 51)
    assert stay(group, reported=more) == ([], 0)


def test_a_diagnosis_alone_gives_up_to_three_hints_or_none() -> None:
    groups: list[tuple[str, tuple[int, ...], Basis]] = [
        (f"H{n}", (3,), "retained_fact") for n in range(10, 14)
    ]
    assert stay(*groups[:3]) == (["H10", "H11", "H12"], 3)
    assert stay(*groups) == ([], 0)


def test_without_a_place_only_diagnoses_are_offered_and_only_procedures_need_one() -> (
    None
):
    first = node(10, "all", c.Expression((1, 2)))
    second = node(11, "all", c.Expression((1, 4)))
    group = replace(
        rules(10, PROCEDURE_A, PROCEDURE_B, SECONDARY, first, second), roots=(10, 11)
    )
    reported = replace(OPERATED, principal=("Z00.0", "retained"))
    result = evaluate_group(group, reported)
    ward = ProcedurePlace(None, ("ward",))
    found = missing_codes(group, reported, result, RANKS, ward)
    assert [(m.kind, m.needs) for m in found] == [
        ("procedure", ("ward",)),
        ("diagnosis", ()),
    ]
    assert hints(group, reported, place=None) == [((4,), "diagnosis", ("S06.0",))]


def test_a_count_uses_the_day_on_which_the_added_procedure_would_count() -> None:
    pair = c.Count(1, 2, "minimum", "distinct_codes", None)
    counted = rules(1, node(1, "procedure_count", pair))
    dated = replace(OPERATED, procedure_dates=(date(2026, 10, 2),))
    same, other = (ProcedurePlace(date(2026, 10, d), ("date",)) for d in (2, 3))
    assert hints(counted, dated, place=other) == [((1,), "procedure", ("10.2",))]
    assert hints(counted, dated, place=same) == []


def test_a_code_known_only_by_its_family_is_not_offered_with_the_listed_ones() -> None:
    """Many names, because a wrong answer would depend on the order of a set."""
    young = node(5, "patient_age", c.Age("lt", 18, "completed_years"))
    for letter in "ABCDEFGHIJKLMNOP":
        wide = [f"{letter}{n}" for n in range(10, 30)]
        group = GroupRules(
            "1a", "G01", 1, True, (10, 11),
            (
                PROCEDURE_A,
                node(2, "diagnosis_presence", c.Presence(2, "secondary")),
                node(3, "diagnosis_presence", c.Presence(3, "secondary")),
                young,
                node(10, "all", c.Expression((1, 2))),
                node(11, "all", c.Expression((3, 5))),
            ),
            (
                SelectorCodes(1, frozenset({"10.1"}), ()),
                SelectorCodes(2, frozenset(wide[:10]), tuple(wide[10:])),
                SelectorCodes(3, frozenset(wide), ()),
            ),
        )  # fmt: skip
        assert hints(group, OPERATED) == [((2,), "diagnosis", tuple(wide[:10]))]


CODES = ("10.1", "10.2", "20.1", "30.1", "30.2")
FAMILIES = st.sets(st.sampled_from(("10", "20", "30.1"))).map(
    lambda f: tuple(sorted(f))
)


@given(
    st.dictionaries(st.sampled_from(CODES), st.integers(0, 4)),
    st.frozensets(st.sampled_from(CODES)),
    st.frozensets(st.sampled_from(CODES)),
    st.frozensets(st.sampled_from(CODES), max_size=3),
    st.sampled_from([None, 1, 5]),
    st.booleans(),
    FAMILIES,
    FAMILIES,
)
def test_offered_codes_are_exactly_those_that_make_the_group_valid(
    ranks: dict[str, int],
    first: frozenset[str],
    second: frozenset[str],
    reported: frozenset[str],
    days: int | None,
    procedural: bool,
    first_families: tuple[str, ...],
    second_families: tuple[str, ...],
) -> None:
    group = replace(
        rules(
            10,
            PROCEDURE_A,
            PROCEDURE_B,
            node(10, "all", c.Expression((1, 2))),
            procedural=procedural,
        ),
        selectors=(
            SelectorCodes(1, first, first_families),
            SelectorCodes(2, second, second_families),
        ),
    )
    case = replace(
        facts(days=days),
        procedures=tuple((k, "retained", ranks.get(k)) for k in sorted(reported)),
    )
    offered = {code for _, _, codes in hints(group, case, ranks) for code in codes}
    completing = {
        code
        for code in (first | second) - reported
        if evaluate_group(
            group,
            replace(
                case,
                procedures=(*case.procedures, (code, "retained", ranks.get(code))),
            ),
        ).status
        == "valid"
    }
    before = evaluate_group(group, case)
    missing = before.status == "invalid" and before.conditions == "not_met"
    assert offered == (completing if missing else set())
