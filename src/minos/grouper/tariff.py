"""Final points from base points and reviewed modifiers (#35, owner rules).

Owner decisions 2026-10-07: MODTAR as published; provider and encounter facts
the encounter lacks are declared by the caller; one half-up rounding to 0.01
point at the end. Several coefficients combine by the formula of 46/2026/DSOZ,
section 26(22): [sum(Wi) - (n - 1)] x (Wg + Wopl) (#563).
"""

from dataclasses import replace
from datetime import date
from fractions import Fraction
from typing import Literal

from minos.domain.grouper_candidates import Catalog
from minos.domain.grouper_rules import (
    BasePoints,
    FinalPoints,
    ModifierDecision,
    ModifierOutcome,
)
from minos.domain.jgp_modifiers import current_symbol

# Patient conditions stated by the clause itself (46/2026 section 17).
AGE_BOUNDS: dict[str, tuple[int, int]] = {
    "17.1": (0, 17),  # 17(1): "poniżej 18 r.ż."
    "17.10": (0, 2),  # 17(10): "do ukończenia 3 r.ż."
    "17.11": (3, 8),  # 17(11): "od rozpoczęcia 4. r.ż. do ukończenia 9. r.ż."
}
# #129 differences answered by assumption; shown next to affected answers.
KNOWN_RISKS: dict[tuple[str, str], str] = {
    **{("M5", g): "#129: M5 for this group follows MODTAR, not the act" for g in ("DU58", "Q16E")},
    **{("17.1", g): "#129: 17.1 for this group follows MODTAR" for g in ("S21", "S22", "S23")},
    **{("17.18", g): "#129: 17.18 for this group follows MODTAR" for g in ("F45R", "L31R", "M22R")},
    **{(s, g): f"#129: {s} for this group follows MODTAR" for s in ("17.10", "17.11") for g in ("PZA04", "PZF13", "PZD04A")},
}  # fmt: skip
ONE_MILLIONTHS = 1_000_000
# Why: annex 3a of 130/2024/DSOZ (footnote on items 9 and 10, D02 and PZD01) bars summing them with items 7 and 18 of annex 3.
NOT_SUMMED = (
    frozenset({"PSZ_ONK_9", "PSZ_2D02"}),
    frozenset({"PSZ_ONK_10", "PSZ_2PZD01"}),
)
FOOD_RATIO_END = date(2026, 8, 31)
FOOD_RATIO_NOTE = (
    "14/2026 section 2 food-standard ratio may apply to January-August services; "
    + "not computed (owner decision 2026-10-07)"
)


def _rounded(value: Fraction) -> int:
    return int(value + Fraction(1, 2)) if value >= 0 else -int(-value + Fraction(1, 2))


def _conflict(applied: list[ModifierDecision]) -> str | None:
    """Why the applied modifiers have no common total, if they have none."""
    citations = {d.source_citation for d in applied}
    if len(citations) != len(applied):
        return "declared alternatives from one clause"
    symbols = {d.symbol for d in applied}
    if any(pair <= symbols for pair in NOT_SUMMED):
        return "declared coefficients the order does not sum"
    return None


def _total(amount: int, applied: list[ModifierDecision]) -> int | None:
    if _conflict(applied) is not None:
        return None
    factor = ONE_MILLIONTHS + sum(
        d.coefficient_millionths - ONE_MILLIONTHS for d in applied
    )
    return _rounded(Fraction(amount * factor, ONE_MILLIONTHS))


def _with_gain(
    decision: ModifierDecision, amount: int, applied: list[ModifierDecision]
) -> ModifierDecision:
    if decision.outcome != "possible":
        return decision
    before = _total(amount, applied)
    after = _total(amount, [*applied, decision])
    if before is None or after is None:
        return decision
    return replace(decision, would_add_hundredths=after - before)


def _decide(
    mapping: dict[str, object], declared: frozenset[str], years: int | None
) -> ModifierDecision:
    symbol = str(mapping["symbol"])
    coefficient = int(str(mapping["coefficient_millionths"]))
    provenance: Literal["MODTAR", "manual_legal_overlay"] = (
        "MODTAR" if mapping["provenance"] == "MODTAR" else "manual_legal_overlay"
    )
    citation = str(mapping["source_citation"])

    def decision(outcome: ModifierOutcome, reason: str) -> ModifierDecision:
        return ModifierDecision(
            symbol, provenance, citation, coefficient, outcome, reason
        )

    bounds = AGE_BOUNDS.get(symbol)
    if bounds is not None:
        if years is None:
            return decision("undetermined", "patient_age_unknown")
        if not bounds[0] <= years <= bounds[1]:
            return decision("rejected", "patient_age_outside_clause")
    if symbol in declared:
        return decision("applied", "declared")
    return decision("possible", "not_declared")


def unapplied_declarations(
    declared: frozenset[str], final: FinalPoints | None
) -> list[str]:
    applied = (
        {d.symbol for d in final.decisions if d.outcome == "applied"}
        if final is not None
        else set[str]()
    )
    return sorted(s for s in declared if current_symbol(s, applied) not in applied)


def final_group_points(
    catalog: Catalog,
    group: str,
    base: BasePoints,
    mappings: list[dict[str, object]],
    declared: frozenset[str],
    years: int | None,
    service_date: date,
) -> FinalPoints:
    notes: list[str] = []
    if service_date <= FOOD_RATIO_END:
        notes.append(FOOD_RATIO_NOTE)
    if not base.determined or base.base_hundredths is None:
        return FinalPoints(
            catalog, group, base, (), None, (*notes, "base points undetermined")
        )
    amount = base.total_hundredths or 0
    mapped = {str(m["symbol"]) for m in mappings}
    declared = frozenset(current_symbol(symbol, mapped) for symbol in declared)
    decided = [_decide(m, declared, years) for m in mappings]
    for symbol in sorted(declared - mapped):
        notes.append(f"declared {symbol} is not mapped to {group} on this date")
    applied = [d for d in decided if d.outcome == "applied"]
    decisions = [_with_gain(d, amount, applied) for d in decided]
    conflict = _conflict(applied)
    if conflict is not None:
        return FinalPoints(
            catalog, group, base, tuple(decisions), None, (*notes, conflict)
        )
    for decision in decisions:
        risk = KNOWN_RISKS.get((decision.symbol, group))
        if risk is not None:
            notes.append(risk)
    return FinalPoints(
        catalog,
        group,
        base,
        tuple(sorted(decisions, key=lambda d: (d.outcome, d.symbol))),
        _total(amount, applied),
        tuple(notes),
    )
