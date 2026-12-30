"""Conditions a modifier's clause sets for the stay (#571), read from the orders."""

from dataclasses import replace
from datetime import date

import pytest

from minos.cli.grouping_output import REASONS
from minos.domain.encounter import Diagnosis, Encounter, Procedure, WardStay
from minos.domain.grouper import Outcome
from minos.domain.grouper_rules import StayFacts
from minos.grouper.modifier_conditions import (
    ModifierFacts,
    modifier_facts,
    unmet_condition,
)
from tests.fixtures.grouper import key, registry

ADULT = ModifierFacts(40, ("C18.7", "retained"), (("45.74", "retained"),), False)
AGE = ("rejected", "patient_age_outside_clause")
DIAGNOSIS = ("rejected", "principal_diagnosis_outside_clause")
PROCEDURE = ("rejected", "procedure_outside_clause")


@pytest.mark.parametrize(
    ("symbol", "years", "unmet"),
    [
        ("17.16Q33", 0, None),
        ("17.16Q33", 17, None),
        ("17.16Q33", 18, AGE),
        ("17.16Q33", 66, AGE),
        ("17.16PZF13", 18, AGE),
        ("17.16Q33", None, ("undetermined", "patient_age_unknown")),
        ("17.12", 17, AGE),
        ("17.12", 18, None),
        ("17.12", 200, None),
        ("17.12", None, ("undetermined", "patient_age_unknown")),
    ],
)
def test_the_child_share_is_for_minors_and_the_cataract_cut_for_adults(
    symbol: str, years: int | None, unmet: tuple[str, str] | None
) -> None:
    assert unmet_condition(symbol, replace(ADULT, years=years)) == unmet


def test_the_cataract_cut_needs_a_stay_longer_than_one_day() -> None:
    same_day = replace(ADULT, same_day=True)
    assert unmet_condition("17.12", same_day) == ("rejected", "stay_within_one_day")
    assert unmet_condition("17.7.2", same_day) is None


@pytest.mark.parametrize(
    ("symbols", "covered", "outside"),
    [
        ("M_po_8", "C34.0 C34.9 C78.0", "C33 C35 C78.1 C78"),
        ("M_po_9", "C67.0 C67.9", "C66 C68.0 D09.0"),
        ("M_po_10", "C53.0 C54.1 C55 C56", "C52 C57.0 D25.1"),
        ("M_po_11 KON-JG", "C18.0 C18.9 C19 C20", "C17.0 C21.0 K57.3 D12.6"),
        ("M_po_12", "C64 C65", "C63.0 C66 D41.0"),
        ("M_po_13 KON-P2", "C50.0 C50.9", "C49.0 C51.0 D05.1 N60.1"),
        ("M_po_14", "C61", "C60.0 C62.0 D40.0"),
        ("M_po_15", "C25.0 C25.9", "C24.0 C26.0 K86.1"),
        ("M_po_16", "C16.0 C16.9", "C15.0 C17.0 K25.4"),
        ("M_po_18", "C73 C75.0", "C74.0 C75.1 E04.1 C75"),
        (
            "M_po_19",
            "C70.0 C71.9 C75.1 C75.3 D32.0 D33.0 D33.1 D33.2 D33.3 D33.4 D35.2 D35.4",
            "C69.0 C72.0 C75.0 C75.2 D31.0 D33.7 D33.9 D35.1 D35.3 D35.5 D43.0",
        ),
        (
            "M_po_20",
            "C02.0 C04.1 C06.9 C13.0 C31.0 C32.9",
            "C01 C03.0 C05.0 C12 C14.0 C30.0 C33",
        ),
    ],
)
def test_an_oncology_coefficient_needs_its_listed_principal_diagnosis(
    symbols: str, covered: str, outside: str
) -> None:
    for symbol in symbols.split():
        found = {
            code: unmet_condition(symbol, replace(ADULT, principal=(code, "retained")))
            for code in (covered + " " + outside).split()
        }
        assert found == {
            **dict.fromkeys(covered.split()),
            **dict.fromkeys(outside.split(), DIAGNOSIS),
        }, symbol


F30_ROW = (
    "45.711 45.732 45.733 45.74 45.75 45.8 45.952 48.5 48.61 48.62 48.63 48.64 48.65"
)


@pytest.mark.parametrize(
    ("symbol", "codes", "unmet"),
    [
        *(("M_po_11", code, None) for code in F30_ROW.split()),
        ("M_po_11", "45.731", PROCEDURE),
        ("M_po_11", "48.691", PROCEDURE),
        ("M_po_11", "45.731 45.74", None),
        ("M_po_11", "", PROCEDURE),
        ("KON-JG", "45.731", None),
        ("M11-H01", "81.541", None),
        ("M11-H01", "81.56", PROCEDURE),
        ("M7", "81.56", None),
    ],
)
def test_a_clause_that_names_procedures_needs_one_of_them(
    symbol: str, codes: str, unmet: tuple[str, str] | None
) -> None:
    done: tuple[tuple[str, Outcome], ...] = tuple(
        (code, "retained") for code in codes.split()
    )
    assert unmet_condition(symbol, replace(ADULT, procedures=done)) == unmet


@pytest.mark.parametrize(
    ("outcome", "diagnosis", "procedure"),
    [
        (
            "unresolved",
            ("undetermined", "principal_diagnosis_unresolved_for_clause"),
            ("undetermined", "procedure_unresolved_for_clause"),
        ),
        ("excluded", DIAGNOSIS, PROCEDURE),
    ],
)
def test_a_listed_code_counts_only_when_grouping_retains_it(
    outcome: Outcome, diagnosis: tuple[str, str], procedure: tuple[str, str]
) -> None:
    unsure = replace(ADULT, principal=("C18.7", outcome))
    assert unmet_condition("M_po_11", unsure) == diagnosis
    unsure = replace(ADULT, procedures=(("45.74", outcome),))
    assert unmet_condition("M_po_11", unsure) == procedure
    assert {diagnosis[1], procedure[1]} <= REASONS.keys()


@pytest.mark.parametrize("order", [1, -1], ids=["retained_first", "retained_last"])
@pytest.mark.parametrize("outcome", ["unresolved", "excluded"])
def test_one_retained_listed_procedure_is_enough(outcome: Outcome, order: int) -> None:
    done: tuple[tuple[str, Outcome], ...] = (("45.74", "retained"), ("45.8", outcome))
    facts = replace(ADULT, procedures=done[::order])
    assert unmet_condition("M_po_11", facts) is None


def test_a_certain_no_beats_an_unknown_fact() -> None:
    facts = replace(
        ADULT, principal=("K57.3", "retained"), procedures=(("45.74", "unresolved"),)
    )
    assert unmet_condition("M_po_11", facts) == DIAGNOSIS
    facts = replace(
        ADULT, principal=("C18.7", "unresolved"), procedures=(("45.731", "retained"),)
    )
    assert unmet_condition("M_po_11", facts) == PROCEDURE


@pytest.mark.parametrize(
    "symbol",
    [
        *("M5", "M6", "M7", "M8", "M9", "M10", "M13", "M14", "M15", "M16", "M17"),
        *("17.18", "17.3N01", "17.7.2", "KON-P", "KON_1", "KOS_3", "M12_K", "INT_1"),
        *("AOT_2", "N01-N02_1", "PSZ", "PSZ_2", "PSZ_ONK_3", "PSZ_R", "manual-17-6a"),
    ],
)
def test_a_clause_without_a_condition_on_the_stay_never_refuses_it(symbol: str) -> None:
    unknown = ModifierFacts(None, ("Z00.0", "unresolved"), (), True)
    assert unmet_condition(symbol, unknown) is None


def test_facts_come_from_the_prepared_stay() -> None:
    day = date(2026, 10, 2)
    stay = Encounter(
        day,
        day,
        "hospitalization",
        Diagnosis("C18.7", hospitalization_level=True),
        (WardStay("ward", "4000", day, day),),
        (Diagnosis("C50.1", hospitalization_level=True),),
        (Procedure("00.121", day, "ward"), Procedure("00.3", day, "ward")),
        age_completed_years=17,
        product_reporting="complete",
    )
    prepared = registry().execute(key(), stay)
    for same_day in (True, False):
        facts = modifier_facts(prepared, StayFacts("hospitalization", same_day, 1))
        assert facts == ModifierFacts(
            17,
            ("C18.7", "retained"),
            (("00.121", "unresolved"), ("00.3", "retained")),
            same_day,
        )
