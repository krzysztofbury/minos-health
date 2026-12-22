import sqlite3
from types import SimpleNamespace
from typing import cast

import pytest

from minos.domain.reference import ArtifactError
from minos.ingest.jgp_conditions_manifest import ConditionsManifest
from minos.store.name_dictionary import Candidate, titles
from minos.store.name_search import (
    Catalog,
    CatalogGroup,
    Day,
    Evidence,
    GroupLists,
    asks_for_children,
    billable_children,
    group_scores,
    lead_groups,
    non_hospital,
    operative,
    ordered_groups,
    procedure_answer,
    procedure_groups,
    procedure_options,
)
from minos.store.word_index import WordIndex


def lists(
    *,
    procedures: dict[str, tuple[str, ...]] | None = None,
    defining: dict[str, tuple[str, ...]] | None = None,
    under_18: frozenset[str] | None = None,
) -> GroupLists:
    procedures = procedures or {}
    defining = defining or {}
    return GroupLists(
        procedures,
        {},
        defining,
        tuple(sorted(procedures)),
        tuple(sorted(defining)),
        under_18 or frozenset(),
    )


def candidate(code: str, score: float, matched: int) -> Candidate:
    return Candidate(0, 0, code, score, matched, "partial_tokens")


def day(codes: tuple[str, ...], under_18: frozenset[str]) -> Day:
    groups = tuple(
        CatalogGroup(code, code, "1a", "2026-01-01", None, True, 100, ())
        for code in codes
    )
    return Day(
        "2026-10-04",
        "46/2026/DSOZ",
        Catalog(WordIndex.build([], {}), groups),
        {group.code: group for group in groups},
        frozenset(codes),
        {},
        None,
        lists(under_18=under_18),
    )


def evidence(scores: dict[str, float]) -> Evidence:
    return Evidence((), (), scores, dict.fromkeys(scores, "procedure_list"), False)


def codes(found: list[dict[str, object]]) -> list[object]:
    return [item["code"] for item in found]


def test_an_adult_group_leads_an_under_18_group_with_a_stronger_score() -> None:
    today = day(("A01", "PZA01"), frozenset({"PZA01"}))
    found = ordered_groups(today, [], evidence({"PZA01": 2.0, "A01": 1.0}), False)
    assert codes(found) == ["A01", "PZA01"]


def test_a_name_that_asks_for_children_puts_under_18_groups_first() -> None:
    today = day(("A01", "PZA01"), frozenset({"PZA01"}))
    scores = evidence({"PZA01": 1.0, "A01": 2.0})
    assert asks_for_children(("operacja", "dzieci"))
    assert not asks_for_children(("operacja", "dorośli"))
    found = ordered_groups(today, [], scores, False, children=True)
    assert codes(found) == ["PZA01", "A01"]


def test_groups_of_the_leading_procedures_come_before_secondary_ones() -> None:
    today = day(("A01", "B01", "PZA01"), frozenset({"PZA01"}))
    scores = evidence({"B01": 3.0, "A01": 1.0, "PZA01": 2.0})
    found = ordered_groups(today, [], scores, False, listed=frozenset({"A01", "PZA01"}))
    assert codes(found) == ["A01", "PZA01", "B01"]
    assert [item["secondary"] for item in found] == [False, False, True]


def test_a_whole_name_match_is_never_secondary() -> None:
    today = day(("A01", "B01"), frozenset())
    strict: list[dict[str, object]] = [{"code": "B01", "match_type": "prefix_tokens"}]
    found = ordered_groups(
        today, strict, evidence({"A01": 1.0}), False, listed=frozenset()
    )
    assert codes(found) == ["B01", "A01"]
    assert [item["secondary"] for item in found] == [False, True]


def test_only_procedures_near_the_best_score_lead() -> None:
    today = day(("A01", "B01", "C01", "D01"), frozenset())
    today = Day(
        today.date_text,
        today.act,
        today.catalog,
        today.in_force,
        today.hospital,
        today.settled,
        today.conditions,
        lists(
            procedures={
                "10.1": ("A01",),
                "20.1": ("B01",),
                "30.11": ("C01",),
                "40.1": ("D01",),
            }
        ),
    )
    found = lead_groups(
        today,
        (
            candidate("10.1", 1.0, 2),
            candidate("20.1", 0.6, 1),
            candidate("30.1", 0.85, 1),
            candidate("40.1", 0.59, 1),
        ),
    )
    assert found == frozenset({"A01", "B01"})
    assert lead_groups(today, (candidate("30.1", 0.9, 1),)) == frozenset({"C01"})
    close = (candidate("10.1", 1.0, 2), candidate("30.1", 0.92, 1))
    assert lead_groups(today, close) == frozenset({"A01", "C01"})


def test_a_day_without_procedure_lists_marks_no_group_secondary() -> None:
    base = day(("A01", "B01"), frozenset())
    today = Day(
        base.date_text,
        base.act,
        base.catalog,
        base.in_force,
        base.hospital,
        base.settled,
        base.conditions,
        None,
    )
    listed = lead_groups(today, (candidate("10.1", 1.0, 2),))
    found = ordered_groups(
        today, [], evidence({"A01": 2.0, "B01": 1.0}), False, listed=listed
    )
    assert codes(found) == ["A01", "B01"]
    assert [item["secondary"] for item in found] == [False, False]


def test_a_whole_name_match_precedes_a_leading_procedure_group() -> None:
    today = day(("A01", "B01"), frozenset())
    strict: list[dict[str, object]] = [{"code": "B01", "match_type": "prefix_tokens"}]
    found = ordered_groups(
        today, strict, evidence({"A01": 2.0}), False, listed=frozenset({"A01"})
    )
    assert codes(found) == ["B01", "A01"]
    assert [item["secondary"] for item in found] == [False, False]


def test_a_listed_group_outside_hospital_care_never_leads() -> None:
    base = day(("A01", "X01"), frozenset())
    today = Day(
        base.date_text,
        base.act,
        base.catalog,
        base.in_force,
        frozenset({"A01"}),
        base.settled,
        base.conditions,
        lists(procedures={"10.1": ("A01", "X01")}),
    )
    listed = lead_groups(today, (candidate("10.1", 1.0, 2),))
    assert listed == frozenset({"A01"})
    found = ordered_groups(
        today, [], evidence({"X01": 2.0, "A01": 1.0}), False, listed=listed
    )
    assert codes(found) == ["A01", "X01"]


def test_a_commonly_settled_group_leads_an_equally_reached_rare_one() -> None:
    scores, reached = group_scores(
        {"A01": 0.5, "B01": 0.5}, {}, {}, {"A01": 3, "B01": 30_000}
    )
    assert scores["B01"] > scores["A01"]
    assert reached == {"A01": "procedure_list", "B01": "procedure_list"}


def test_settlements_never_outweigh_much_stronger_evidence() -> None:
    scores, _ = group_scores({"A01": 1.0, "B01": 0.4}, {}, {}, {"B01": 30_000})
    assert scores["A01"] > scores["B01"]


def test_a_group_name_match_is_reported_as_partial_words() -> None:
    _, reached = group_scores({"A01": 0.2}, {}, {"A01": 0.9}, {})
    assert reached == {"A01": "partial_tokens"}


def test_a_diagnosis_list_adds_weight_but_never_reaches_a_group_alone() -> None:
    scores, _ = group_scores({"A01": 0.5}, {"A01": 0.4, "B01": 0.9}, {}, {})
    assert set(scores) == {"A01"}
    assert scores["A01"] == pytest.approx(0.7)


def test_a_code_without_its_own_list_inherits_its_listed_descendants() -> None:
    found = lists(procedures={"45.231": ("F62",), "45.24": ("F63",)})
    assert procedure_groups(found, "45.23") == (frozenset({"F62"}), True)
    assert procedure_groups(found, "45.231") == (frozenset({"F62"}), False)
    assert procedure_groups(found, "45.2") == (frozenset({"F62", "F63"}), True)
    assert procedure_groups(found, "45.3") == (frozenset(), True)


def test_a_category_does_not_inherit_a_longer_number_that_merely_starts_alike() -> None:
    found = lists(procedures={"450.1": ("X01",)})
    assert procedure_groups(found, "45") == (frozenset(), True)


def test_inheriting_too_many_groups_reaches_none() -> None:
    found = lists(
        procedures={f"45.{number:02d}": (f"G{number:02d}",) for number in range(40)}
    )
    assert procedure_groups(found, "45") == (frozenset(), True)


def test_procedure_options_follow_any_and_all_of_a_condition_tree() -> None:
    nodes: dict[int, tuple[str, dict[str, object]]] = {
        1: ("all", {"children": [2, 3]}),
        2: ("diagnosis_presence", {}),
        3: ("any", {"children": [4, 5, 6]}),
        4: ("procedure_presence", {"selector_id": 10}),
        5: ("procedure_presence", {"selector_id": 11}),
        6: ("procedure_count", {}),
    }
    assert procedure_options(nodes, 1, 0) == [
        frozenset({10}),
        frozenset({11}),
        frozenset({None}),
    ]


def test_procedure_options_refuse_a_tree_past_their_bound() -> None:
    nodes: dict[int, tuple[str, dict[str, object]]] = {
        1: ("all", {"children": [2, 3]}),
        2: ("any", {"children": list(range(10, 19))}),
        3: ("any", {"children": list(range(20, 29))}),
    }
    for selector in (*range(10, 19), *range(20, 29)):
        nodes[selector] = ("procedure_presence", {"selector_id": selector})
    with pytest.raises(ArtifactError):
        _ = procedure_options(nodes, 1, 0)


def test_operations_are_categories_below_87() -> None:
    assert operative("86.99")
    assert operative("00.01")
    assert not operative("87.03")
    assert not operative("100.01")
    assert not operative("C55")


def test_an_operation_without_its_own_list_is_never_withheld() -> None:
    found = lists(defining={"44.13": ("F62",)})
    ranked = [candidate("44.161", 0.9, 3), candidate("44.13", 0.5, 1)]
    assert not non_hospital(found, ranked, 3, frozenset({"F62"}))


def test_a_test_explained_by_its_full_name_is_withheld() -> None:
    found = lists(defining={"06.2": ("K01",)})
    ranked = [candidate("88.713", 0.9, 2), candidate("06.2", 0.85, 1)]
    assert non_hospital(found, ranked, 2, frozenset({"K01"}))


def test_a_close_defining_procedure_keeps_the_groups() -> None:
    found = lists(defining={"06.2": ("K01",)})
    close = [candidate("88.713", 1.0, 1), candidate("06.2", 0.8, 1)]
    far = [candidate("88.713", 1.0, 1), candidate("06.2", 0.79, 1)]
    assert not non_hospital(found, close, 2, frozenset({"K01"}))
    assert non_hospital(found, far, 2, frozenset({"K01"}))


def test_a_match_on_a_third_of_the_words_says_nothing() -> None:
    found = lists()
    assert not non_hospital(found, [candidate("89.00", 1.0, 1)], 3, frozenset())
    assert non_hospital(found, [candidate("89.00", 1.0, 2)], 3, frozenset())


def test_a_defining_list_is_found_through_a_descendant() -> None:
    found = lists(defining={"88.781": ("N01",)})
    ranked = [candidate("88.78", 1.0, 2)]
    assert not non_hospital(found, ranked, 2, frozenset({"N01"}))
    assert non_hospital(found, ranked, 2, frozenset({"Z99"}))


def test_a_subcategory_title_is_prefixed_by_the_parent_it_refines() -> None:
    connection = sqlite3.connect(":memory:")
    _ = connection.executescript(
        """CREATE TABLE reference_relation (source_release_id, parent_ordinal,
            child_ordinal, relation_type);
        CREATE TABLE concept (source_release_id, node_ordinal, lookup_code);
        INSERT INTO concept VALUES ('r', 1, 'E10'), ('r', 2, 'E10.9'),
            ('r', 3, 'E10.1'), ('r', 4, 'X99');
        INSERT INTO reference_relation VALUES ('r', 1, 2, 'child'),
            ('r', 1, 3, 'child'), ('r', 1, 4, 'child');"""
    )
    own = {
        1: "cukrzyca insulinozależna",
        2: "bez powikłań",
        3: "cukrzyca z kwasicą",
        4: "inne",
    }
    codes = {1: "E10", 2: "E10.9", 3: "E10.1", 4: "X99"}
    assert titles(connection, "r", own, codes) == {
        2: "cukrzyca insulinozależna bez powikłań"
    }


def test_a_code_on_no_list_leads_to_the_codes_below_it_a_group_lists_that_day() -> None:
    today = day(("A01", "B02"), frozenset())
    today = Day(
        today.date_text,
        today.act,
        today.catalog,
        today.in_force,
        today.hospital,
        today.settled,
        None,
        lists(
            procedures={
                "45.231": ("A01",),
                "45.2311": ("B02",),
                "45.239": ("B02", "Z99"),
                "45.24": ("A01",),
                "45.235": ("Z99",),
                "45.3": ("A01",),
            }
        ),
    )
    assert billable_children(today, "45.23") == ["45.231", "45.2311", "45.239"]
    assert billable_children(today, "45") == [
        "45.231",
        "45.2311",
        "45.239",
        "45.24",
        "45.3",
    ]
    assert billable_children(today, "45.231") == []
    assert billable_children(today, "45.235") == []
    assert billable_children(today, "45.9") == []


def titled(codes: list[str]) -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    _ = connection.executescript(
        """CREATE TABLE concept (source_release_id TEXT, lookup_code TEXT,
            node_ordinal INTEGER);
        CREATE TABLE concept_description (source_release_id TEXT,
            node_ordinal INTEGER, language TEXT, description_type TEXT,
            source_text TEXT);"""
    )
    for ordinal, code in enumerate(codes):
        _ = connection.execute(
            "INSERT INTO concept VALUES ('icd9', ?, ?)", (code, ordinal)
        )
        _ = connection.execute(
            "INSERT INTO concept_description VALUES ('icd9', ?, 'pl', 'preferred', ?)",
            (ordinal, f"Title {code}"),
        )
    return connection


def listed_day(groups: tuple[str, ...], procedures: dict[str, tuple[str, ...]]) -> Day:
    base = day(groups, frozenset())
    return Day(
        base.date_text,
        base.act,
        base.catalog,
        base.in_force,
        base.hospital,
        base.settled,
        cast(
            ConditionsManifest,
            cast(object, SimpleNamespace(icd9_release_id="icd9", release_id="lists")),
        ),
        lists(procedures=procedures),
    )


def test_a_code_on_no_list_names_ten_listed_children_with_labels_and_counts_all() -> (
    None
):
    children = [f"45.23{number:02d}" for number in range(11)]
    today = listed_day(("A01",), {code: ("A01",) for code in children})
    answer = procedure_answer(
        titled(["45.23", *children]), today, [candidate("45.23", 1.0, 1)]
    )
    (row,) = cast(list[dict[str, object]], answer["results"])
    listed = cast(list[dict[str, str]], row["billable_children"])
    assert (row["billable"], row["billable_child_count"]) == (False, 11)
    assert [child["code"] for child in listed] == children[:10]
    assert listed[9] == {"code": "45.2309", "label": "Title 45.2309"}


def test_a_typed_code_gives_ten_children_twenty_groups_each_and_counts_all() -> None:
    children = [f"45.23{number:02d}" for number in range(11)]
    groups = tuple(f"G{number:02d}" for number in range(21))
    procedures: dict[str, tuple[str, ...]] = {code: ("G00",) for code in children}
    procedures[children[0]] = groups
    typed = Candidate(0, 0, "45.23", 1.0, 1, "exact_code")
    answer = procedure_answer(
        titled(["45.23", *children]), listed_day(groups, procedures), [typed]
    )
    (row,) = cast(list[dict[str, object]], answer["results"])
    listed = cast(list[dict[str, object]], row["billable_children"])
    assert (len(listed), row["billable_child_count"]) == (10, 11)
    first, second = listed[0], listed[1]
    assert (first["group_count"], len(cast(list[object], first["groups"]))) == (21, 20)
    assert (second["group_count"], len(cast(list[object], second["groups"]))) == (1, 1)
