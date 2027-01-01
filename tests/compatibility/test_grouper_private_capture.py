"""Opt-in real pinned grouper sources; no eligibility or settlement claim."""

import json
import os
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import cast

import pytest

from minos.cli.grouping_output import grouping_answer
from minos.domain.encounter import (
    Diagnosis,
    Encounter,
    Procedure,
    SettlementProduct,
    WardStay,
)
from minos.domain.grouper_rules import FinalPoints, ModifierBindingUnbound
from minos.domain.grouping_request import GroupingOutcome, GroupingRequest
from minos.domain.jgp_ruleset import NoRulesetForDate
from minos.grouper.pipeline import (
    derive_candidates,
    evaluate_candidates,
    final_points,
    group_request,
)
from minos.grouper.registry import EngineBinding, EngineRegistry
from minos.ingest.grouper_algorithm import load_algorithm
from minos.ingest.komunikat_manifest import KomunikatManifest
from minos.store.artifact import dataset_identity
from minos.store.reference import open_reference_bundle
from tests.fixtures.grouper import encounter, key

ROOT = Path(__file__).parents[2]


@pytest.mark.jgp_live
def test_pinned_szp_algorithm_qualifies_excludes_and_ranks_without_cross_scope_fallback(
    tmp_path: Path,
) -> None:
    archive = os.environ.get("MINOS_GROUPER_PRIVATE_ARCHIVE")
    if not archive:
        pytest.skip("private pinned grouper-source archive opt-in is not configured")
    selection = cast(
        dict[str, list[dict[str, object]]],
        json.loads(
            (
                ROOT / "manifests/sources/reference-ranks-public-validation.json"
            ).read_bytes()
        ),
    )
    manifest = KomunikatManifest.model_validate_json(
        json.dumps(selection["komunikaty"][0])
    )
    data = load_algorithm(manifest, Path(archive), staging_directory=tmp_path)
    binding_key = replace(
        key(data.identity), ruleset_id="komunikat-54-szp-preparation-validation"
    )
    engine = EngineRegistry((EngineBinding(binding_key, data),))
    original = encounter()
    icu = replace(
        original.stays[0],
        identifier="icu",
        department="4260",
        admitted_on=date(2026, 10, 3),
        discharged_on=date(2026, 10, 5),
    )
    facts = replace(
        original,
        stays=(*original.stays, icu),
        procedures=(
            Procedure("00.121", date(2026, 10, 2), "main"),
            Procedure("00.121", date(2026, 10, 4), "icu"),
            Procedure("L91", date(2026, 10, 2), "main"),
        ),
        settlement_products=(
            SettlementProduct("5.52.01.0001363", date(2026, 10, 3), date(2026, 10, 5)),
            SettlementProduct("5.52.01.0001363", date(2026, 10, 3), date(2026, 10, 5)),
        ),
        product_reporting="complete",
    )
    result = engine.execute(binding_key, facts)
    assert result.scope == "algorithm_preparation_only"
    assert result.sources == binding_key.sources == data.identity
    assert result.settlement_products == facts.settlement_products
    assert result.product_reporting == "complete"
    assert result.product_binding == "unbound"
    assert result.principal_diagnosis.outcome == "retained"
    assert [(p.outcome, p.rank) for p in result.procedures] == [
        ("retained", 3),
        ("excluded", None),
        ("unresolved", None),
    ]
    assert result.ward_adjusted_days == 7
    assert result.completed_years == 17
    assert (
        next(d for d in result.trace if d.reason == "rank_once_only")
        .evidence[0]
        .position
        == 4047
    )
    assert (
        next(d for d in result.trace if d.reason == "all_codes_excluded")
        .evidence[-1]
        .position
        == 352
    )
    assert result.trace[-1].outcome == "unresolved"
    assert (
        engine.execute(
            binding_key,
            replace(
                facts,
                procedures=tuple(reversed(facts.procedures)),
                stays=tuple(reversed(facts.stays)),
            ),
        )
        == result
    )


def _real_bundle() -> Path:
    bundle = os.environ.get("MINOS_GROUPER_BUNDLE")
    if not bundle:
        pytest.skip("real pinned conditions bundle opt-in is not configured")
    return Path(bundle)


def _hernia(day: date) -> Encounter:
    return Encounter(
        day - timedelta(days=2),
        day,
        "hospitalization",
        Diagnosis("K40.9", hospitalization_level=True),
        (WardStay("surgery", "4500", day - timedelta(days=2), day),),
        procedures=(Procedure("53.03", day - timedelta(days=1), "surgery"),),
        birth_date=date(1975, 3, 3),
    )


@pytest.mark.jgp_live
def test_real_pinned_ruleset_prepares_and_derives_dated_candidates() -> None:
    """#34 acceptance on the reviewed conditions selector, hand-checked cases.

    Attachment 9 (46/2026 after 102): A01 needs a procedure from list A01 and a
    principal diagnosis from list A01 (S06.x); F72 needs a procedure from list
    F72 (row 7991). Candidates are directional only; #35 evaluates conditions.
    """
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        dataset = dataset_identity(manifest.dataset)
        trauma = Encounter(
            date(2026, 9, 20),
            date(2026, 10, 2),
            "hospitalization",
            Diagnosis("S06.0", hospitalization_level=True),
            (
                WardStay("neuro", "4570", date(2026, 9, 20), date(2026, 9, 22)),
                WardStay("icu", "4260", date(2026, 9, 22), date(2026, 9, 27)),
                WardStay("neuro-2", "4570", date(2026, 9, 27), date(2026, 10, 2)),
            ),
            procedures=(Procedure("01.01", date(2026, 9, 23), "icu"),),
            birth_date=date(1975, 3, 3),
        )
        result = derive_candidates(
            connection,
            dataset,
            trauma,
            service_date=date(2026, 10, 2),
            reporting_month=date(2026, 10, 1),
        )
        assert result.sources.catalog_release_id.startswith(
            "jgp-catalog-46-2026-after-102"
        )
        assert result.sources.characteristics_release_id.startswith(
            "jgp-conditions-46-2026-after-102"
        )
        assert result.sources.algorithm_release_id.startswith("jgp-algorithm-1-1-2026")
        # The ICU procedure is excluded (specialty 4260), so A01 is reached only
        # through its principal-diagnosis list; 12 days minus 5 ICU days is 7.
        assert [(p.fact.code, p.outcome) for p in result.preparation.procedures] == [
            ("01.01", "excluded")
        ]
        assert result.preparation.ward_adjusted_days == 7
        a01 = next(c for c in result.candidates if c.group == "A01")
        assert (a01.basis, a01.matched_nodes, a01.fully_interpreted) == (
            "retained_fact",
            (2,),
            True,
        )
        reordered = replace(trauma, stays=tuple(reversed(trauma.stays)))
        again = derive_candidates(
            connection,
            dataset,
            reordered,
            service_date=date(2026, 10, 2),
            reporting_month=date(2026, 10, 1),
        )
        assert again.candidates == result.candidates
        assert again.preparation.trace == result.preparation.trace

        october = derive_candidates(
            connection,
            dataset,
            _hernia(date(2026, 10, 2)),
            service_date=date(2026, 10, 2),
            reporting_month=date(2026, 10, 1),
        )
        f72 = next(c for c in october.candidates if c.group == "F72")
        assert (f72.basis, f72.fully_interpreted) == ("retained_fact", True)
        assert 7991 in f72.evidence_rows
        assert october.preparation.procedures[0].rank == 3
        june = derive_candidates(
            connection,
            dataset,
            _hernia(date(2026, 6, 12)),
            service_date=date(2026, 6, 12),
            reporting_month=date(2026, 6, 1),
        )
        assert june.sources.catalog_release_id.startswith(
            "jgp-catalog-46-2026-original"
        )
        assert june.sources.characteristics_release_id.startswith(
            "jgp-conditions-46-2026-original"
        )
        assert "F72" in {c.group for c in june.candidates}
        # Attachment 9 coverage starts on 2026-05-01; earlier dates have none.
        with pytest.raises(NoRulesetForDate):
            _ = derive_candidates(
                connection,
                dataset,
                _hernia(date(2026, 4, 20)),
                service_date=date(2026, 4, 20),
                reporting_month=date(2026, 4, 1),
            )


def _statuses(encounter: Encounter, day: date) -> dict[str, str]:
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        result = evaluate_candidates(
            connection,
            dataset_identity(manifest.dataset),
            encounter,
            service_date=day,
            reporting_month=day.replace(day=1),
        )
    return {item.group: item.status for item in result.evaluations}


@pytest.mark.jgp_live
def test_real_pinned_ruleset_evaluates_the_approved_condition_subset() -> None:
    """#35 paths hand-checked against attachment 9 46/2026 after 102 labels.

    F72: procedure from list F72. PZF09: age below 18 and a list procedure.
    A01: procedure and principal diagnosis from lists A01. T07 ("Leczenie
    zachowawcze urazów"): principal diagnosis from list T07. A49 ("Udar mózgu
    - leczenie > 3 dni"): principal from list A50, three procedures from list
    A49 (distinct codes on distinct days) and a stay over 3 days.
    """
    day = date(2026, 10, 2)
    adult = replace(_hernia(day), product_reporting="complete")
    child = replace(adult, birth_date=date(2021, 3, 3))
    assert _statuses(adult, day)["F72"] == "valid"
    assert _statuses(adult, day)["PZF09"] == "invalid"
    assert _statuses(child, day)["PZF09"] == "valid"
    trauma = Encounter(
        date(2026, 9, 20),
        day,
        "hospitalization",
        Diagnosis("S06.0", hospitalization_level=True),
        (
            WardStay("neuro", "4570", date(2026, 9, 20), date(2026, 9, 22)),
            WardStay("icu", "4260", date(2026, 9, 22), date(2026, 9, 27)),
            WardStay("neuro-2", "4570", date(2026, 9, 27), day),
        ),
        procedures=(Procedure("01.01", date(2026, 9, 23), "icu"),),
        birth_date=date(1975, 3, 3),
    )
    statuses = _statuses(trauma, day)
    assert (statuses["A01"], statuses["T07"]) == ("invalid", "valid")
    imaging = ("88.900", "88.911", "87.033")  # list A49, SZP rank 3
    for days, procedures, status in (
        (2, imaging, "invalid"),  # stay not over 3 days
        (10, (), "invalid"),  # fewer than three procedures
        (10, imaging, "valid"),
        (10, ("88.900", "88.900", "88.900"), "invalid"),  # one code, counted once
    ):
        admitted = day - timedelta(days=days)
        stroke = Encounter(
            admitted,
            day,
            "hospitalization",
            Diagnosis("I63.9", hospitalization_level=True),
            (WardStay("neuro", "4220", admitted, day),),
            procedures=tuple(
                Procedure(code, admitted + timedelta(days=offset), "neuro")
                for offset, code in enumerate(procedures)
            ),
            birth_date=date(1950, 1, 1),
            product_reporting="complete",
        )
        assert _statuses(stroke, day)["A49"] == status


@pytest.mark.jgp_live
def test_real_pinned_ruleset_ranks_valid_groups_by_catalog_base_points() -> None:
    """Catalog 1a, 46/2026 after 102: F72 K (2-day) 3959.00, PZF09 E 3598.00
    with no 2-day column. Paragraph 113: both valid, highest value first."""
    day = date(2026, 10, 2)
    child = replace(
        _hernia(day), product_reporting="complete", birth_date=date(2021, 3, 3)
    )
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        result = evaluate_candidates(
            connection,
            dataset_identity(manifest.dataset),
            child,
            service_date=day,
            reporting_month=day.replace(day=1),
        )
        points = {
            c.group: p
            for c, p in zip(result.candidates.candidates, result.points, strict=True)
        }
        assert result.ranking == (("1a", "F72"), ("1a", "PZF09"))
        assert (points["F72"].measure, points["F72"].total_hundredths) == (
            "two_day_stay",
            395900,
        )
        assert (
            points["PZF09"].reason,
            points["PZF09"].total_hundredths,
        ) == ("short_stay_column_blank", 359800)
        if not manifest.dataset.modifier_bindings:
            with pytest.raises(ModifierBindingUnbound):
                _ = final_points(connection, manifest.dataset, result, frozenset())


@pytest.mark.parametrize(
    ("days", "discharge_mode", "status"),
    [(3, 9, "valid"), (3, 1, "invalid"), (10, 1, "valid"), (3, None, "undetermined")],
)
@pytest.mark.jgp_live
def test_real_pinned_death_discharge_path_follows_the_label_grammar(
    days: int, discharge_mode: int | None, status: str
) -> None:
    """D45 (owner grammar 2026-10-07): principal from list D45 (J96.0), secondary
    from list D3 (D86.0), procedure from list D45 (93.921, rank 3), age over 17,
    and a stay over 7 days or discharge mode 9 (death)."""
    day = date(2026, 10, 2)
    admitted = day - timedelta(days=days)
    episode = Encounter(
        admitted,
        day,
        "hospitalization",
        Diagnosis("J96.0", hospitalization_level=True),
        (WardStay("ward", "4000", admitted, day),),
        (Diagnosis("D86.0", hospitalization_level=True),),
        (Procedure("93.921", admitted + timedelta(days=1), "ward"),),
        birth_date=date(1950, 1, 1),
        discharge_mode=discharge_mode,
        product_reporting="complete",
    )
    assert _statuses(episode, day)["D45"] == status


@pytest.mark.parametrize(
    ("codes", "ranking"),
    [
        (("81.512",), []),
        (("81.512", "00.781"), [("H13", 1123400)]),
        (("81.512", "81.513"), [("H14", 1401500)]),
        (("81.512", "00.781", "81.513"), [("H14", 1401500), ("H13", 1123400)]),
    ],
)
@pytest.mark.jgp_live
def test_real_pinned_hip_replacement_takes_its_second_procedure_from_h1_or_h2(
    codes: tuple[str, ...], ranking: list[tuple[str, int]]
) -> None:
    """Attachment 9 row 9527 and catalog 1a column E, 46/2026 after 102 (#564)."""
    day = date(2026, 12, 28)
    admitted = day - timedelta(days=5)
    hip = Encounter(
        admitted,
        day,
        "hospitalization",
        Diagnosis("M16.1", hospitalization_level=True),
        (WardStay("ortho", "4580", admitted, day),),
        procedures=tuple(Procedure(code, admitted, "ortho") for code in codes),
        birth_date=date(1961, 3, 3),
        product_reporting="complete",
    )
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        result = evaluate_candidates(
            connection,
            dataset_identity(manifest.dataset),
            hip,
            service_date=day,
            reporting_month=day.replace(day=1),
        )
        finals = final_points(connection, manifest.dataset, result, frozenset())
    assert [(item.group, item.total_hundredths) for item in finals] == ranking
    hinted = {item.group: (item.lists, item.codes) for item in result.missing_codes}
    fixation = tuple(f"00.78{digit}" for digit in range(1, 6))
    assert hinted.get("H13") == (
        None if "00.781" in codes else (("H1", "H2"), fixation)
    )


@pytest.mark.parametrize(
    ("wards", "product", "needs"),
    [
        (("4580",), None, ()),
        (("4580", "4260"), None, ("ward",)),
        (("4580",), (0, 1), ("date",)),
    ],
)
@pytest.mark.jgp_live
def test_real_pinned_hip_hint_offers_only_a_procedure_that_can_count(
    wards: tuple[str, ...],
    product: tuple[int, int] | None,
    needs: tuple[str, ...],
) -> None:
    """An intensive care ward and a type W product (1w) beside H13's list."""
    added = "00.781"
    day = date(2026, 12, 28)
    admitted = day - timedelta(days=5)
    hip = Encounter(
        admitted,
        day,
        "hospitalization",
        Diagnosis("M16.1", hospitalization_level=True),
        tuple(
            WardStay(f"w{at}", ward, day - timedelta(days=at) if at else admitted, day)
            for at, ward in enumerate(wards)
        ),
        procedures=(Procedure("81.512", day - timedelta(days=2), "w0"),),
        birth_date=date(1961, 3, 3),
        product_reporting="complete",
        settlement_products=()
        if product is None
        else (
            SettlementProduct(
                "5.54.01.0000001",
                admitted + timedelta(days=product[0]),
                admitted + timedelta(days=product[1]),
            ),
        ),
    )
    with open_reference_bundle(_real_bundle()) as (connection, manifest):

        def group(stay: Encounter) -> GroupingOutcome:
            answer = group_request(
                connection,
                manifest.dataset,
                GroupingRequest(stay, day, day.replace(day=1), frozenset()),
            )
            assert isinstance(answer, GroupingOutcome)
            return answer

        outcome = group(hip)
        hinted = {
            item.group: item.needs
            for item in outcome.result.missing_codes
            if added in item.codes
        }
        assert hinted.get("H13") == needs
        title = outcome.missing_code_titles["procedure"][added]
        assert title.startswith("Operacje stawu biodrowego")
        completed = group(
            replace(
                hip,
                procedures=(
                    *hip.procedures,
                    Procedure(
                        added,
                        day - timedelta(days=2) if "date" in needs else None,
                        "w0" if "ward" in needs or len(wards) == 1 else None,
                    ),
                ),
            )
        )
        assert "H13" in {code for _, code in completed.result.ranking}


@pytest.mark.parametrize(
    ("ward", "product", "groups"),
    [("4220", False, ["A03", "A05"]), ("4220", True, []), ("4260", False, [])],
)
@pytest.mark.jgp_live
def test_real_pinned_stay_with_no_day_left_for_a_procedure_gets_no_hint_for_one(
    ward: str, product: bool, groups: list[str]
) -> None:
    """A type W product on every day, or intensive care as the only ward."""
    day = date(2026, 12, 28)
    admitted = day - timedelta(days=5)
    stay = Encounter(
        admitted,
        day,
        "hospitalization",
        Diagnosis("G21.8", hospitalization_level=True),
        (WardStay("ward", ward, admitted, day),),
        birth_date=date(1961, 3, 3),
        product_reporting="complete",
        settlement_products=(SettlementProduct("5.54.01.0000001", admitted, day),)
        if product
        else (),
    )
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        result = evaluate_candidates(
            connection,
            dataset_identity(manifest.dataset),
            stay,
            service_date=day,
            reporting_month=day.replace(day=1),
        )
    offered = [item.group for item in result.missing_codes if item.kind == "procedure"]
    assert offered == groups


@pytest.mark.jgp_live
def test_real_pinned_final_points_apply_declared_modifiers_only() -> None:
    """Owner rules 2026-10-07 with MODTAR generation 104 bound. Hand-checked:
    F72 4067.00 x 1.4 (M17, section 17(6a), declared) = 5693.80; PZF09 3598.00 x
    1.2 (17.10, age 2, declared) = 4317.60; 17.11 (ages 3-8) is rejected and
    17.18 stays possible (+691.39 on F72)."""
    day = date(2026, 10, 2)
    admitted = day - timedelta(days=5)
    toddler = Encounter(
        admitted,
        day,
        "hospitalization",
        Diagnosis("K40.9", hospitalization_level=True),
        (WardStay("surgery", "4500", admitted, day),),
        procedures=(Procedure("53.03", admitted + timedelta(days=1), "surgery"),),
        birth_date=date(2024, 3, 3),
        product_reporting="complete",
    )
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        if not manifest.dataset.modifier_bindings:
            pytest.skip("bundle carries no reviewed MODTAR binding")
        result = evaluate_candidates(
            connection,
            dataset_identity(manifest.dataset),
            toddler,
            service_date=day,
            reporting_month=day.replace(day=1),
        )
        answers = final_points(
            connection, manifest.dataset, result, frozenset({"17.10", "M17"})
        )
    by_group = {item.group: item for item in answers}
    assert [item.group for item in answers] == ["F72", "PZF09"]
    assert by_group["F72"].total_hundredths == 569380
    assert by_group["PZF09"].total_hundredths == 431760
    outcomes = {d.symbol: d.outcome for d in by_group["PZF09"].decisions}
    assert outcomes["17.11"] == "rejected"
    gain = next(d for d in by_group["F72"].decisions if d.symbol == "17.18")
    assert (gain.outcome, gain.would_add_hundredths) == ("possible", 69139)


@pytest.mark.parametrize(
    "day",
    [
        date(2026, 5, 1),
        date(2026, 6, 30),
        date(2026, 7, 1),
        date(2026, 12, 14),
        date(2027, 1, 1),
        date(2027, 12, 31),
    ],
)
@pytest.mark.parametrize(
    ("group", "diagnosis", "procedure", "base", "infant", "child"),
    [
        ("PZA04", "S06.0", "01.15", 798800, 958560, 878680),
        ("PZF13", "K57.3", "45.731", 1460000, 1752000, 1606000),
    ],
)
@pytest.mark.jgp_live
def test_real_pinned_child_modifiers_cover_every_month(
    group: str,
    diagnosis: str,
    procedure: str,
    base: int,
    infant: int,
    child: int,
    day: date,
) -> None:
    """MODTAR 105 adds PZA04 and PZF13 to 17.10 (1.2, ages 0-2) and 17.11 (1.1,
    ages 3-8) for months 1-6; months 7-12 have them since generation 103 (#559), and
    generation 106 gives them for 2027 (#527).
    Standard values: PZA04 7988.00, PZF13 14600.00."""
    admitted = day - timedelta(days=5)
    symbols = frozenset({"17.10", "17.11"})
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        for age in (0, 2, 3, 5, 8, 9):
            stay = Encounter(
                admitted,
                day,
                "hospitalization",
                Diagnosis(diagnosis, hospitalization_level=True),
                (WardStay("ward", "4501", admitted, day),),
                procedures=(Procedure(procedure, admitted, "ward"),),
                age_completed_years=age,
                product_reporting="complete",
            )
            finals: list[FinalPoints] = []
            for declared in (symbols, frozenset[str]()):
                outcome = group_request(
                    connection,
                    manifest.dataset,
                    GroupingRequest(stay, day, day.replace(day=1), declared),
                )
                assert isinstance(outcome, GroupingOutcome)
                finals.append(next(f for f in outcome.finals if f.group == group))
            total = infant if age <= 2 else child if age <= 8 else base
            assert [f.total_hundredths for f in finals] == [total, base], age
            offered = {
                d.symbol: d.would_add_hundredths
                for d in finals[1].decisions
                if d.symbol in symbols and d.outcome == "possible"
            }
            symbol = "17.10" if age <= 2 else "17.11"
            assert offered == ({symbol: total - base} if age <= 8 else {}), age


@pytest.mark.parametrize("day", [date(2026, 6, 15), date(2026, 12, 14)])
@pytest.mark.jgp_live
def test_real_pinned_modifiers_add_up_by_the_formula_of_the_order(day: date) -> None:
    """46/2026/DSOZ section 26(22): PZF13 14600.00 at age 2 with 17.10 (1.2) and
    17.16PZF13 (1.2) is 14600.00 x (1.2 + 1.2 - 1) = 20440.00 (#563)."""
    admitted = day - timedelta(days=5)
    stay = Encounter(
        admitted,
        day,
        "hospitalization",
        Diagnosis("K57.3", hospitalization_level=True),
        (WardStay("ward", "4501", admitted, day),),
        procedures=(Procedure("45.731", admitted, "ward"),),
        age_completed_years=2,
        product_reporting="complete",
    )
    totals: list[int | None] = []
    offered: list[int | None] = []
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        for declared in ({"17.10"}, {"17.10", "17.16PZF13"}):
            outcome = group_request(
                connection,
                manifest.dataset,
                GroupingRequest(stay, day, day.replace(day=1), frozenset(declared)),
            )
            assert isinstance(outcome, GroupingOutcome)
            final = next(f for f in outcome.finals if f.group == "PZF13")
            totals.append(final.total_hundredths)
            offered.extend(
                d.would_add_hundredths
                for d in final.decisions
                if d.symbol == "17.16PZF13"
            )
    assert totals == [1752000, 2044000]
    assert offered == [292000, None]


@pytest.mark.parametrize("symbol", ["M17", "manual-17-6a"])
@pytest.mark.parametrize(
    ("day", "total", "outcomes"),
    [
        (date(2026, 9, 30), 406700, []),
        (date(2026, 10, 1), 569380, ["applied"]),
        (date(2026, 12, 14), 569380, ["applied"]),
        (date(2027, 1, 1), 569380, ["applied"]),
        (date(2027, 12, 31), 569380, ["applied"]),
    ],
)
@pytest.mark.jgp_live
def test_real_pinned_bilateral_hernia_modifier_comes_from_the_dictionary_once(
    day: date, total: int, outcomes: list[str], symbol: str
) -> None:
    """MODTAR 104 gives M17 (1.4) to F72 for months 10-12 (section 17(6a), from
    2026-10-01 by 102/2026 section 4(4)) and MODTAR 106 for all of 2027. F72 standard value 4067.00 x 1.4 =
    5693.80. The symbol used before generation 104 keeps that result (#537)."""
    adult = replace(_hernia(day), product_reporting="complete")
    adult = replace(
        adult,
        admitted_on=day - timedelta(days=5),
        stays=(replace(adult.stays[0], admitted_on=day - timedelta(days=5)),),
    )
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        if not manifest.dataset.modifier_bindings:
            pytest.skip("bundle carries no reviewed MODTAR binding")
        result = evaluate_candidates(
            connection,
            dataset_identity(manifest.dataset),
            adult,
            service_date=day,
            reporting_month=day.replace(day=1),
        )
        answers = final_points(
            connection, manifest.dataset, result, frozenset({symbol})
        )
    f72 = next(item for item in answers if item.group == "F72")
    assert f72.total_hundredths == total
    bilateral = [d for d in f72.decisions if "17 ust 6a" in d.source_citation]
    assert [d.outcome for d in bilateral] == outcomes
    assert {(d.symbol, d.provenance) for d in bilateral} <= {("M17", "MODTAR")}
    assert not any(d.symbol == "manual-17-6a" for d in f72.decisions)


@pytest.mark.parametrize(
    ("day", "department", "warned"),
    [
        (date(2026, 12, 16), "4500", set[str]()),
        (date(2027, 1, 6), "4580", set[str]()),
        (date(2027, 1, 6), "4500", {"H22", "H23"}),
        (date(2028, 1, 6), "4500", {"H22", "H23"}),
    ],
)
@pytest.mark.jgp_live
def test_real_pinned_2027_rows_warn_general_surgery_and_2028_lacks_modifiers(
    day: date, department: str, warned: set[str]
) -> None:
    """102/2026 section 4(5): from 2027-01-01 rows H22 and H23 drop the scope
    "chirurgia ogólna", H83 keeps it. The bound MODTAR covers 2026 and 2027."""
    admitted = day - timedelta(days=2)
    case = Encounter(
        admitted,
        day,
        "planned",
        Diagnosis("M11.2", hospitalization_level=True),
        (WardStay("ward", department, admitted, day),),
        procedures=tuple(
            Procedure(code, admitted, "ward") for code in ("83.391", "80.26")
        ),
        age_completed_years=40,
        product_reporting="complete",
    )
    request = GroupingRequest(case, day, day.replace(day=1), frozenset())
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        if not manifest.dataset.modifier_bindings:
            pytest.skip("bundle carries no reviewed MODTAR binding")
        outcome = group_request(connection, manifest.dataset, request)
    assert isinstance(outcome, GroupingOutcome)
    notice = grouping_answer(manifest, request, outcome)["tariff_notice"]
    assert (
        notice is None
        if day.year < 2028
        else str(notice).endswith(
            " Według zarządzenia NFZ 102/2026. Nowsze mogą zmienić punkty i zakresy."
        )
    )
    assert {group for _, group in outcome.result.ranking} == {"H83", "H22", "H23"}
    assert {
        group
        for catalog, group in outcome.result.ranking
        if outcome.result.unlisted_wards[(catalog, group)]
    } == warned
    assert outcome.tariff_bound is (day.year < 2028)


@pytest.mark.parametrize(
    ("day", "generation"),
    [
        (date(2026, 12, 23), 105),
        (date(2026, 12, 31), 105),
        (date(2027, 1, 2), 106),
        (date(2027, 1, 6), 106),
        (date(2027, 12, 31), 106),
    ],
)
@pytest.mark.jgp_live
def test_real_pinned_hernia_keeps_its_points_and_modifiers_over_new_year(
    day: date, generation: int
) -> None:
    """The example of #527: K40.9 with 53.03 gives F72, 4067.00, and two modifiers,
    17.18 (1.17) and M17 (1.4); MODTAR 106 has for 2027 what 105 has for December."""
    admitted = day - timedelta(days=3)
    case = Encounter(
        admitted,
        day,
        "hospitalization",
        Diagnosis("K40.9", hospitalization_level=True),
        (WardStay("ward", "4500", admitted, day),),
        procedures=(Procedure("53.03", admitted, "ward"),),
        age_completed_years=51,
        product_reporting="complete",
    )
    request = GroupingRequest(case, day, day.replace(day=1), frozenset())
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        outcome = group_request(connection, manifest.dataset, request)
    assert isinstance(outcome, GroupingOutcome)
    answer = grouping_answer(manifest, request, outcome)
    (final,) = outcome.finals
    assert (final.group, final.total_hundredths) == ("F72", 406700)
    assert {
        d.symbol: (d.outcome, d.coefficient_millionths) for d in final.decisions
    } == {"17.18": ("possible", 1170000), "M17": ("possible", 1400000)}
    sources = cast(dict[str, object], answer["sources"])
    (named,) = cast(list[dict[str, object]], sources["tariff_bindings"])
    assert f"-gen-{generation}-" in str(named["modifier_release_id"])
    assert answer["tariff_notice"] is None


@pytest.mark.parametrize(
    ("group", "symbol", "diagnosis", "procedures", "age", "days", "month", "applied"),
    [
        ("Q41", "17.16Q41", "I70.2", ("39.500",), 17, 5, 12, True),
        ("Q41", "17.16Q41", "I70.2", ("39.500",), 18, 5, 12, False),
        ("Q41", "17.16Q41", "I70.2", ("39.500",), 66, 5, 12, False),
        ("BU19G", "17.12", "H25.1", ("13.194", "13.713"), 18, 1, 12, True),
        ("BU19G", "17.12", "H25.1", ("13.194", "13.713"), 17, 1, 12, False),
        ("B19G", "17.12", "H25.1", ("13.194", "13.713"), 66, 1, 6, True),
        ("B19G", "17.12", "H25.1", ("13.194", "13.713"), 66, 0, 6, False),
        ("F30", "M_po_11", "C18.7", ("45.74",), 66, 5, 12, True),
        ("F30", "M_po_11", "K57.3", ("45.74",), 66, 5, 12, False),
        ("F30", "M_po_11", "C18.7", ("45.731",), 66, 5, 12, False),
        ("F30", "KON-JG", "C18.7", ("45.731",), 66, 5, 12, True),
        ("F30", "KON-JG", "K57.3", ("45.731",), 66, 5, 12, False),
        ("H01", "M11-H01", "M17.1", ("81.541",), 66, 5, 12, True),
        ("H01", "M11-H01", "M17.1", ("81.56",), 66, 5, 12, False),
        ("F30", "17.18", "K57.3", ("45.731",), 66, 5, 12, True),
    ],
)
@pytest.mark.jgp_live
def test_real_pinned_modifier_applies_only_to_a_stay_its_clause_covers(
    group: str,
    symbol: str,
    diagnosis: str,
    procedures: tuple[str, ...],
    age: int,
    days: int,
    month: int,
    applied: bool,
) -> None:
    """46/2026 section 17(3), (12), (15) and 19(7) with annex 3c, 3/2022 section
    15(1) (#571). A declared modifier outside its clause leaves the base points."""
    day = date(2026, month, 15)
    admitted = day - timedelta(days=days)
    stay = Encounter(
        admitted,
        day,
        "hospitalization",
        Diagnosis(diagnosis, hospitalization_level=True),
        (WardStay("ward", "4500", admitted, day),),
        procedures=tuple(Procedure(code, admitted, "ward") for code in procedures),
        age_completed_years=age,
        product_reporting="complete",
    )
    with open_reference_bundle(_real_bundle()) as (connection, manifest):
        outcome = group_request(
            connection,
            manifest.dataset,
            GroupingRequest(stay, day, day.replace(day=1), frozenset({symbol})),
        )
    assert isinstance(outcome, GroupingOutcome)
    final = next(f for f in outcome.finals if f.group == group)
    [decision] = [d for d in final.decisions if d.symbol == symbol]
    assert decision.outcome == ("applied" if applied else "rejected")
    assert (final.total_hundredths != final.base.total_hundredths) == applied
