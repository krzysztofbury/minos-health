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
from minos.grouper.modifier_conditions import ModifierFacts, unmet_condition

# Why: the dictionary gives these pairs and the order does not plainly (#129); its other differences are settled by generation 105 or leave no modifier to warn about.
DICTIONARY_ONLY = frozenset(
    {("M5", "Q16E"), ("17.1", "S21"), ("17.1", "S22"), ("17.1", "S23")}
)
ONE_MILLIONTHS = 1_000_000
# Why: annex 3a of 130/2024/DSOZ (footnote on items 9 and 10, D02 and PZD01) bars summing them with items 7 and 18 of annex 3.
NOT_SUMMED = (
    frozenset({"PSZ_ONK_9", "PSZ_2D02"}),
    frozenset({"PSZ_ONK_10", "PSZ_2PZD01"}),
)
FOOD_RATIO_END = date(2026, 8, 31)
FOOD_RATIO_NOTE = (
    "Punkty nie uwzględniają korekty dla szpitala, który nie spełniał standardu "
    + "żywienia (zarządzenie 14/2026, świadczenia od stycznia do sierpnia 2026)."
)


def _rounded(value: Fraction) -> int:
    return int(value + Fraction(1, 2)) if value >= 0 else -int(-value + Fraction(1, 2))


def _conflict(applied: list[ModifierDecision]) -> str | None:
    """Why the applied modifiers have no common total, if they have none."""
    citations = {d.source_citation for d in applied}
    if len(citations) != len(applied):
        return (
            "Dwa z zadeklarowanych modyfikatorów to warianty z jednego przepisu i nie "
            + "łączą się, więc punktów nie ustalono."
        )
    symbols = {d.symbol for d in applied}
    if any(pair <= symbols for pair in NOT_SUMMED):
        return (
            "Zarządzenie nie pozwala sumować dwóch z zadeklarowanych modyfikatorów, "
            + "więc punktów nie ustalono."
        )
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
    mapping: dict[str, object], declared: frozenset[str], facts: ModifierFacts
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

    unmet = unmet_condition(symbol, facts)
    if unmet is not None:
        return decision(*unmet)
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
    facts: ModifierFacts,
    service_date: date,
) -> FinalPoints:
    if not base.determined or base.base_hundredths is None:
        return FinalPoints(catalog, group, base, (), None, ())
    notes: list[str] = []
    if service_date <= FOOD_RATIO_END:
        notes.append(FOOD_RATIO_NOTE)
    amount = base.total_hundredths or 0
    mapped = {str(m["symbol"]) for m in mappings}
    declared = frozenset(current_symbol(symbol, mapped) for symbol in declared)
    decided = [_decide(m, declared, facts) for m in mappings]
    for symbol in sorted(declared - mapped):
        notes.append(
            f"Nie doliczono modyfikatora {symbol}: nie dotyczy grupy {group} w tym dniu."
        )
    applied = [d for d in decided if d.outcome == "applied"]
    decisions = [_with_gain(d, amount, applied) for d in decided]
    listed = tuple(sorted(decisions, key=lambda d: (d.outcome, d.symbol)))
    conflict = _conflict(applied)
    if conflict is not None:
        return FinalPoints(catalog, group, base, listed, None, (*notes, conflict))
    for decision in decisions:
        usable = decision.outcome in ("possible", "applied")
        if usable and (decision.symbol, group) in DICTIONARY_ONLY:
            notes.append(
                f"Modyfikator {decision.symbol} dla grupy {group} wynika ze słownika "
                + "NFZ (MODTAR), a nie wprost z zarządzenia."
            )
    return FinalPoints(
        catalog, group, base, listed, _total(amount, applied), tuple(notes)
    )
