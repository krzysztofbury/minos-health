"""Final points (#35) under the owner rules of 2026-10-07, synthetic mappings."""

from datetime import date

import pytest

from minos.domain.grouper_rules import BasePoints, FinalPoints
from minos.grouper.modifier_conditions import ModifierFacts
from minos.grouper.tariff import final_group_points, unapplied_declarations

OCTOBER = date(2026, 10, 2)


def facts(years: int | None = 40) -> ModifierFacts:
    return ModifierFacts(years, ("K57.3", "retained"), (), False)


def base(hundredths: int = 400000) -> BasePoints:
    return BasePoints(True, "standard_value", "hospitalization", hundredths)


def mapping(
    symbol: str, coefficient: str, citation: str | None = None
) -> dict[str, object]:
    whole, _, fraction = coefficient.partition(".")
    return {
        "symbol": symbol,
        "source_citation": citation or f"clause {symbol}",
        "coefficient_millionths": int(whole) * 1_000_000 + int(fraction.ljust(6, "0")),
        "provenance": "manual_legal_overlay"
        if symbol.startswith("manual")
        else "MODTAR",
    }


def points(
    mappings: list[dict[str, object]],
    declared: set[str],
    *,
    amount: int = 400000,
    years: int | None = 40,
    day: date = OCTOBER,
    group: str = "G01",
) -> FinalPoints:
    return final_group_points(
        "1a", group, base(amount), mappings, frozenset(declared), facts(years), day
    )


@pytest.mark.parametrize(
    ("amount", "coefficients", "total"),
    [
        pytest.param(400000, ("1.2",), 480000, id="one"),
        pytest.param(400000, ("1.2", "1.1"), 520000, id="two, not 528000"),
        pytest.param(1460000, ("1.2", "1.2"), 2044000, id="PZF13, not 2102400"),
        pytest.param(400000, ("1.2", "0.96"), 464000, id="one below 1, not 460800"),
        pytest.param(400000, ("0.96", "0.9"), 344000, id="both below 1, not 345600"),
        pytest.param(400000, ("1.2", "1.17", "1.06"), 572000, id="three"),
        pytest.param(100001, ("1.025",), 102501, id="102501.025 rounds down"),
        pytest.param(100001, ("1.5",), 150002, id="150001.5 rounds half-up"),
        pytest.param(3, ("1.5", "1.5"), 6, id="rounded once"),
    ],
)
def test_declared_coefficients_add_up_and_round_half_up_once(
    amount: int, coefficients: tuple[str, ...], total: int
) -> None:
    mappings = [mapping(f"S{i}", value) for i, value in enumerate(coefficients)]
    declared = {f"S{i}" for i in range(len(coefficients))}
    result = points(mappings, declared, amount=amount)
    assert result.total_hundredths == total


def test_days_above_the_limit_are_inside_the_bracket() -> None:
    stay = BasePoints(True, "standard_value", "hospitalization", 400000, 3, 60000)
    mappings = [mapping("17.10", "1.2"), mapping("17.18", "1.17")]
    result = final_group_points(
        "1a", "G01", stay, mappings, frozenset({"17.10", "17.18"}), facts(2), OCTOBER
    )
    assert result.total_hundredths == 4600 * 137


@pytest.mark.parametrize("amount", [1460000, 100001, 3])
@pytest.mark.parametrize(
    ("ticked", "offered"),
    [("1.2", "1.17"), ("1.2", "0.96"), ("0.82", "1.025"), ("1.5", "1.5")],
)
def test_a_possible_modifier_shows_what_declaring_it_adds_to_the_total(
    amount: int, ticked: str, offered: str
) -> None:
    mappings = [mapping("S0", ticked), mapping("S1", offered)]
    before = points(mappings, {"S0"}, amount=amount)
    after = points(mappings, {"S0", "S1"}, amount=amount)
    assert before.total_hundredths is not None
    assert after.total_hundredths is not None
    gains = {d.symbol: d.would_add_hundredths for d in before.decisions}
    assert gains == {
        "S0": None,
        "S1": after.total_hundredths - before.total_hundredths,
    }


def test_undeclared_modifier_is_possible_with_its_own_gain_never_applied() -> None:
    result = points([mapping("17.18", "1.17")], set())
    assert result.total_hundredths == 400000
    (decision,) = result.decisions
    assert (decision.outcome, decision.would_add_hundredths) == ("possible", 68000)


@pytest.mark.parametrize(
    ("symbol", "years", "outcome"),
    [
        ("17.10", 2, "applied"),
        ("17.10", 3, "rejected"),  # "do ukończenia 3 r.ż."
        ("17.11", 3, "applied"),  # "od rozpoczęcia 4. r.ż."
        ("17.11", 8, "applied"),
        ("17.11", 9, "rejected"),  # "do ukończenia 9. r.ż."
        ("17.1", 17, "applied"),
        ("17.1", 18, "rejected"),  # "poniżej 18 r.ż."
        ("17.1", None, "undetermined"),
        ("M5", 90, "applied"),  # no patient condition in the clause
    ],
)
def test_clause_age_conditions_are_checked_from_the_encounter(
    symbol: str, years: int | None, outcome: str
) -> None:
    result = points([mapping(symbol, "1.2")], {symbol}, years=years)
    assert result.decisions[0].outcome == outcome
    assert result.decisions[0].would_add_hundredths is None
    assert unapplied_declarations(frozenset({symbol}), result) == (
        [] if outcome == "applied" else [symbol]
    )
    assert result.total_hundredths == (480000 if outcome == "applied" else 400000)


def test_a_modifier_outside_its_clause_adds_nothing_when_declared() -> None:
    mappings = [mapping("17.16Q33", "1.2"), mapping("M_po_11", "1.25")]
    declared = {"17.16Q33", "M_po_11"}
    result = points(mappings, declared, years=66, group="Q33")
    assert result.total_hundredths == 400000
    assert [
        (d.outcome, d.reason, d.would_add_hundredths) for d in result.decisions
    ] == [
        ("rejected", "patient_age_outside_clause", None),
        ("rejected", "principal_diagnosis_outside_clause", None),
    ]
    assert unapplied_declarations(frozenset(declared), result) == sorted(declared)
    child = points(mappings, {"17.16Q33"}, years=17, group="Q33")
    assert child.total_hundredths == 480000


def test_declared_alternatives_from_one_clause_give_no_total() -> None:
    tiers = [
        mapping("N01-N02_1", "0.9", "§ 17 ust. 19"),
        mapping("N01-N02_4", "1.1", "§ 17 ust. 19"),
    ]
    result = points(tiers, {"N01-N02_1", "N01-N02_4"})
    assert result.total_hundredths is None
    assert result.notes == (
        "Dwa z zadeklarowanych modyfikatorów to warianty z jednego przepisu i nie "
        + "łączą się, więc punktów nie ustalono.",
    )


NETWORK_ORDER = [
    mapping("PSZ_ONK_9", "1.1", "§7 ust. 8a"),
    mapping("PSZ_2D02", "1.06", "§7 ust.8"),
    mapping("17.18", "1.17"),
]


def test_coefficients_the_network_order_does_not_sum_give_no_total() -> None:
    result = points(NETWORK_ORDER, {"PSZ_ONK_9", "PSZ_2D02"}, group="D02")
    assert result.total_hundredths is None
    assert result.notes == (
        "Zarządzenie nie pozwala sumować dwóch z zadeklarowanych modyfikatorów, "
        + "więc punktów nie ustalono.",
    )
    child = [
        mapping("PSZ_ONK_10", "1.15", "§7 ust. 8a"),
        mapping("PSZ_2PZD01", "1.06", "§7 ust.8"),
    ]
    both = points(child, {"PSZ_ONK_10", "PSZ_2PZD01"}, group="PZD01")
    assert both.total_hundredths is None


def test_a_stay_with_no_total_still_lists_declared_modifiers_first() -> None:
    mappings = [
        mapping("17.18", "1.17"),
        mapping("N01-N02_4", "1.1", "§ 17 ust. 19"),
        mapping("N01-N02_1", "0.9", "§ 17 ust. 19"),
    ]
    result = points(mappings, {"N01-N02_1", "N01-N02_4"})
    listed = [d.symbol for d in result.decisions]
    assert listed == ["N01-N02_1", "N01-N02_4", "17.18"]


def test_other_coefficients_of_the_network_order_add_up() -> None:
    result = points(NETWORK_ORDER, {"PSZ_ONK_9", "17.18"}, group="D02")
    assert result.total_hundredths == 508000


def test_a_modifier_that_cannot_join_the_declared_one_shows_no_value() -> None:
    offered = points(NETWORK_ORDER, {"PSZ_ONK_9"}, group="D02")
    assert {d.symbol: d.would_add_hundredths for d in offered.decisions} == {
        "PSZ_ONK_9": None,
        "PSZ_2D02": None,
        "17.18": 68000,
    }
    tiers = [
        mapping("N01-N02_1", "0.9", "§ 17 ust. 19"),
        mapping("N01-N02_4", "1.1", "§ 17 ust. 19"),
    ]
    alone = points(tiers, set())
    assert {d.symbol: d.would_add_hundredths for d in alone.decisions} == {
        "N01-N02_1": -40000,
        "N01-N02_4": 40000,
    }
    tier = points(tiers, {"N01-N02_1"})
    assert {d.symbol: d.would_add_hundredths for d in tier.decisions} == {
        "N01-N02_1": None,
        "N01-N02_4": None,
    }


def test_unmapped_declaration_is_noted_and_never_applied() -> None:
    result = points([mapping("M5", "1.1")], {"M14"})
    assert result.total_hundredths == 400000
    assert result.notes == (
        "Nie doliczono modyfikatora M14: nie dotyczy grupy G01 w tym dniu.",
    )


@pytest.mark.parametrize(
    ("declared", "mapped", "applied", "noted"),
    [
        ({"manual-17-6a"}, "M17", ["M17"], []),
        ({"manual-17-6a", "M17"}, "M17", ["M17"], []),
        ({"manual-17-6a"}, "manual-17-6a", ["manual-17-6a"], []),
        ({"M17"}, "manual-17-6a", [], ["M17"]),
        ({"manual-17-6a"}, "M5", [], ["manual-17-6a"]),
    ],
)
def test_the_former_bilateral_hernia_symbol_counts_as_its_published_one_once(
    declared: set[str], mapped: str, applied: list[str], noted: list[str]
) -> None:
    result = points([mapping(mapped, "1.4")], declared, amount=406700)
    assert [d.symbol for d in result.decisions if d.outcome == "applied"] == applied
    assert result.total_hundredths == (569380 if applied else 406700)
    assert list(result.notes) == [
        f"Nie doliczono modyfikatora {symbol}: nie dotyczy grupy G01 w tym dniu."
        for symbol in noted
    ]
    assert unapplied_declarations(frozenset(declared), result) == noted


def test_without_a_binding_every_declaration_stays_unapplied() -> None:
    declared = frozenset({"manual-17-6a", "M17"})
    assert unapplied_declarations(declared, None) == ["M17", "manual-17-6a"]


FOOD_NOTE = (
    "Punkty nie uwzględniają korekty dla szpitala, który nie spełniał standardu "
    + "żywienia (zarządzenie 14/2026, świadczenia od stycznia do sierpnia 2026)."
)


@pytest.mark.parametrize(
    ("day", "notes"),
    [
        pytest.param(date(2026, 8, 31), (FOOD_NOTE,), id="August"),
        pytest.param(date(2026, 9, 1), (), id="September"),
    ],
)
def test_the_food_standard_correction_is_named_until_august(
    day: date, notes: tuple[str, ...]
) -> None:
    assert points([], set(), day=day).notes == notes


@pytest.mark.parametrize("ticked", [False, True], ids=["offered", "declared"])
@pytest.mark.parametrize(
    ("symbol", "group"),
    [("M5", "Q16E"), ("17.1", "S21"), ("17.1", "S22"), ("17.1", "S23")],
)
def test_a_pair_only_the_dictionary_gives_is_named(
    symbol: str, group: str, ticked: bool
) -> None:
    result = points(
        [mapping(symbol, "1.1")],
        {symbol} if ticked else set(),
        years=10,
        group=group,
    )
    assert result.notes == (
        f"Modyfikator {symbol} dla grupy {group} wynika ze słownika NFZ (MODTAR), "
        + "a nie wprost z zarządzenia.",
    )


@pytest.mark.parametrize("years", [18, None], ids=["adult", "unknown age"])
def test_a_pair_the_stay_cannot_use_is_not_named(years: int | None) -> None:
    result = points([mapping("17.1", "1.2")], set(), years=years, group="S21")
    assert result.notes == ()


@pytest.mark.parametrize(
    ("symbol", "group"),
    [
        ("17.10", "PZF13"),
        ("17.11", "PZA04"),
        ("17.10", "PZD04A"),
        ("M5", "DU58"),
        ("17.18", "F45R"),
    ],
)
def test_a_pair_the_dictionary_and_the_order_no_longer_differ_on_is_not_named(
    symbol: str, group: str
) -> None:
    result = points([mapping(symbol, "1.2")], {symbol}, years=2, group=group)
    assert result.notes == ()


def test_undetermined_base_points_give_no_final_total() -> None:
    result = final_group_points(
        "1a",
        "G01",
        BasePoints(False, "duration_unresolved"),
        [mapping("M5", "1.1")],
        frozenset({"M5"}),
        facts(),
        date(2026, 8, 31),
    )
    assert result.total_hundredths is None
    assert result.notes == ()
