"""Conditions a modifier's clause sets for the stay itself (#571).

Only facts the encounter carries are checked; provider facts stay with the
caller's declaration. Sources, read in every 2026 text as listed in
`decisions.md`, Modifier Conditions Checked From The Stay:

- `AGE_BOUNDS`, completed years with both ends included, 46/2026 section 17:
  (1) "poniżej 18 r.ż."; (10) "do ukończenia 3 r.ż."; (11) "od rozpoczęcia
  4. r.ż. do ukończenia 9. r.ż."; (12) not applied "poniżej 18 r. ż.".
- `CHILD_SHARE_*`: section 17(15), "świadczeniobiorcom poniżej 18 r.ż.";
  MODTAR has one `17.16*` symbol per group of annex 3d.
- `LONGER_THAN_ONE_DAY`: section 17(12), "czas hospitalizacji przekroczy jeden
  dzień", where one day is "data wypisu = data przyjęcia".
- `PRINCIPAL_DIAGNOSES`: section 19(7) and 3/2022 section 15(1) with annex 3c,
  "Rozpoznanie zasadnicze ICD-10"; a category covers its subcodes.
- `PROCEDURES`: annex 3c names the ICD-9 codes of F30 and PZF13; section
  17(3)(2) reads "H01 (wyłącznie procedurą 81.541)".
"""

from dataclasses import dataclass
from typing import Literal

from minos.domain.grouper import Outcome, PreparationResult
from minos.domain.grouper_rules import StayFacts, Verdict
from minos.grouper.conditions import in_family

type Coded = tuple[str, Outcome]
type Unmet = tuple[Literal["rejected", "undetermined"], str]

OLDEST = 200
AGE_BOUNDS: dict[str, tuple[int, int]] = {
    "17.1": (0, 17),
    "17.10": (0, 2),
    "17.11": (3, 8),
    "17.12": (18, OLDEST),
}
CHILD_SHARE_PREFIX = "17.16"
CHILD_SHARE_AGE = (0, 17)
LONGER_THAN_ONE_DAY = frozenset({"17.12"})
BREAST = ("C50",)
COLORECTAL = ("C18", "C19", "C20")
PRINCIPAL_DIAGNOSES: dict[str, tuple[str, ...]] = {
    "M_po_8": ("C34", "C78.0"),
    "M_po_9": ("C67",),
    "M_po_10": ("C53", "C54", "C55", "C56"),
    "M_po_11": COLORECTAL,
    "M_po_12": ("C64", "C65"),
    "M_po_13": BREAST,
    "M_po_14": ("C61",),
    "M_po_15": ("C25",),
    "M_po_16": ("C16",),
    "M_po_18": ("C73", "C75.0"),
    "M_po_19": (
        *("C70", "C71", "C75.1", "C75.3", "D32"),
        *("D33.0", "D33.1", "D33.2", "D33.3", "D33.4", "D35.2", "D35.4"),
    ),
    "M_po_20": ("C02", "C04", "C06", "C13", "C31", "C32"),
    "KON-P2": BREAST,
    "KON-JG": COLORECTAL,
}
PROCEDURES: dict[str, tuple[str, ...]] = {
    "M_po_11": (
        *("45.711", "45.732", "45.733", "45.74", "45.75", "45.8", "45.952"),
        *("48.5", "48.61", "48.62", "48.63", "48.64", "48.65"),
    ),
    "M11-H01": ("81.541",),
}


@dataclass(frozen=True, repr=False)
class ModifierFacts:
    years: int | None
    principal: Coded
    procedures: tuple[Coded, ...]
    same_day: bool


def modifier_facts(preparation: PreparationResult, stay: StayFacts) -> ModifierFacts:
    principal = preparation.principal_diagnosis
    return ModifierFacts(
        preparation.completed_years,
        (principal.fact.code, principal.outcome),
        tuple((p.fact.code, p.outcome) for p in preparation.procedures),
        stay.same_day,
    )


def _listed(facts: tuple[Coded, ...], codes: tuple[str, ...]) -> Verdict:
    outcomes = {outcome for code, outcome in facts if in_family(code, codes)}
    if "retained" in outcomes:
        return "met"
    return "undetermined" if "unresolved" in outcomes else "not_met"


def _age(symbol: str, years: int | None) -> Unmet | None:
    bounds = (
        CHILD_SHARE_AGE
        if symbol.startswith(CHILD_SHARE_PREFIX)
        else AGE_BOUNDS.get(symbol)
    )
    if bounds is None:
        return None
    if years is None:
        return "undetermined", "patient_age_unknown"
    if not bounds[0] <= years <= bounds[1]:
        return "rejected", "patient_age_outside_clause"
    return None


def _coded(
    fact: str, facts: tuple[Coded, ...], codes: tuple[str, ...] | None
) -> Unmet | None:
    verdict = "met" if codes is None else _listed(facts, codes)
    if verdict == "met":
        return None
    if verdict == "undetermined":
        return "undetermined", f"{fact}_unresolved_for_clause"
    return "rejected", f"{fact}_outside_clause"


def _length(symbol: str, same_day: bool) -> Unmet | None:
    if symbol in LONGER_THAN_ONE_DAY and same_day:
        return "rejected", "stay_within_one_day"
    return None


def unmet_condition(symbol: str, facts: ModifierFacts) -> Unmet | None:
    """Why the clause does not cover this stay; a certain no beats an unknown."""
    diagnoses = PRINCIPAL_DIAGNOSES.get(symbol)
    found = (
        _age(symbol, facts.years),
        _length(symbol, facts.same_day),
        _coded("principal_diagnosis", (facts.principal,), diagnoses),
        _coded("procedure", facts.procedures, PROCEDURES.get(symbol)),
    )
    unmet = [item for item in found if item is not None]
    return min(unmet, key=lambda item: item[0] != "rejected", default=None)
