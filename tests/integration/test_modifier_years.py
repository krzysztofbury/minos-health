"""One catalog in force over a New Year holds a modifier set for each year (#527)."""

import hashlib
import json
from dataclasses import asdict
from datetime import date
from io import BytesIO
from pathlib import Path
from typing import cast

import pytest

from minos.cli.grouping_output import grouping_answer
from minos.domain.grouper_rules import ModifierBindingUnbound
from minos.domain.grouping_request import GroupingOutcome, GroupingRequest
from minos.domain.jgp_modifiers import LegalMapping, LegalOverlay, mappings
from minos.domain.reference import ArtifactError, SourceError
from minos.grouper.pipeline import PreparedSources, final_points
from minos.ingest.jgp_modifier_binding_manifest import LegalOverlayInput
from minos.ingest.jgp_modifiers import parse_modifiers
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.artifact import canonical_json
from minos.store.jgp_ruleset import resolve_ruleset
from minos.store.reference import open_reference_bundle
from tests.fixtures.grouper import encounter
from tests.fixtures.jgp_catalog import (
    ROWS_1A,
    ROWS_1AE,
    Row,
    catalog_workbook,
    stage_catalog,
)
from tests.integration.test_conditions_receipt import reseal
from tests.integration.test_grouper_bundle import (
    _valid_a01,  # pyright: ignore[reportPrivateUsage]
)
from tests.integration.test_jgp_modifier_binding import binding_dataset

NEXT_YEAR = "modtar-synthetic-2027"
SUCCESSOR = "jgp-catalog-successor"
NEXT_KNOWN = date(2026, 12, 31)
NEXT_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<komunikat typ="CZS-PUB" wersja="1.1" kod_slow="MODTAR" rok="2027" nr-gen="106"
 data_pub="2026-12-31T11:33:34" data_gen="2026-12-31T12:04:16">
 <gruper typ_grupera="SZP">
  <modyfikatory symbol="M1" opis="Synthetic section 17(3) in 2027" status="A">
   <okres mies_od="1" mies_do="12" wart_wsp="1.3"><grupy_jgp kod_jgp="A01"/></okres>
  </modyfikatory>
 </gruper>
</komunikat>"""


def _archive(root: Path, content: bytes) -> dict[str, object]:
    digest = hashlib.sha256(content).hexdigest()
    _ = (root / "blobs/sha256" / digest).write_bytes(content)
    return {"sha256": digest, "size_bytes": len(content)}


def _two_years(root: Path, governing: str | None = None) -> dict[str, object]:
    """The 2026 fixture and, for the same catalog, a reviewed set for 2027.

    `governing` names another catalog in the 2027 overlay.
    """
    base = binding_dataset(root)
    catalog = base.catalogs[0].release_id
    release = parse_modifiers(BytesIO(NEXT_XML), year=2027, generation=106)
    overlay = LegalOverlay(
        2027,
        106,
        "SZP",
        (governing or catalog,),
        NEXT_KNOWN,
        ("Synthetic review for 2027",),
        tuple(
            LegalMapping(row, date(2027, 1, 1), date(2027, 12, 31), "Synthetic year")
            for row in mappings(release)
        ),
    )
    content = canonical_json(
        LegalOverlayInput.model_validate_json(json.dumps(asdict(overlay), default=str))
    )
    data = base.model_dump(mode="json")
    data["catalog_knowledge_as_of"] = NEXT_KNOWN.isoformat()
    first = cast(list[dict[str, object]], data["modifiers"])[0]
    data["modifiers"] = [
        first,
        {
            **first,
            "release_id": NEXT_YEAR,
            "year": 2027,
            "generation": 106,
            "xml": {
                **_archive(root, NEXT_XML),
                "source_url": "https://slowniki.nfz.gov.pl/WersjeSlownikow/PobierzXml?kodSlownika=MODTAR&nrGen=106",
                "fetched_at": "2026-12-31T13:00:00Z",
            },
            "expected_modifiers": 1,
            "expected_periods": 1,
            "expected_group_mappings": 1,
            "expected_inactive_empty": 0,
        },
    ]
    bound = cast(list[dict[str, object]], data["modifier_bindings"])[0]
    data["modifier_bindings"] = [
        bound,
        {
            **bound,
            "modifier_release_id": NEXT_YEAR,
            "overlay": _archive(root, content),
            "reviewed_on": NEXT_KNOWN.isoformat(),
            "knowledge_from": NEXT_KNOWN.isoformat(),
        },
    ]
    return data


def _dataset(data: dict[str, object]) -> DatasetManifest:
    return DatasetManifest.model_validate_json(json.dumps(data))


@pytest.fixture(scope="module")
def years(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("years")
    _ = build_reference_artifact(_dataset(_two_years(root)), root, root / "bundle")
    return root / "bundle"


@pytest.mark.parametrize(
    ("day", "known_on", "release"),
    [
        (date(2026, 12, 31), None, "modtar-synthetic-100"),
        (date(2027, 1, 1), None, NEXT_YEAR),
        (date(2027, 12, 31), None, NEXT_YEAR),
        (date(2028, 1, 1), None, None),
        (date(2026, 12, 31), date(2026, 12, 30), "modtar-synthetic-100"),
        (date(2027, 1, 1), date(2026, 12, 30), None),
    ],
)
def test_the_service_date_picks_the_modifier_set_of_its_year(
    years: Path, day: date, known_on: date | None, release: str | None
) -> None:
    with open_reference_bundle(years) as (connection, _):
        modifiers = resolve_ruleset(connection, day, known_on)["modifiers"]
    found = cast(dict[str, object], modifiers)
    assert found["binding"] == ("unbound" if release is None else "reviewed")
    assert found.get("release_id") == release


def test_final_points_switch_coefficients_at_new_year(years: Path) -> None:
    declared = frozenset({"M1"})
    totals: dict[str, int | None] = {}
    with open_reference_bundle(years) as (connection, opened):
        catalog = opened.dataset.catalogs[0].release_id
        shared = PreparedSources()
        for day in (date(2026, 12, 31), date(2027, 1, 1), date(2026, 12, 31)):
            result = _valid_a01(day, catalog)
            (alone,) = final_points(connection, opened.dataset, result, declared)
            (again,) = final_points(
                connection, opened.dataset, result, declared, shared
            )
            assert again == alone
            totals[day.isoformat()] = alone.total_hundredths
        later = _valid_a01(date(2028, 1, 1), catalog)
        with pytest.raises(ModifierBindingUnbound):
            _ = final_points(connection, opened.dataset, later, declared, shared)
    assert totals == {"2026-12-31": 120000, "2027-01-01": 130000}


@pytest.mark.parametrize(
    ("day", "named"),
    [
        (date(2026, 12, 31), ["modtar-synthetic-100"]),
        (date(2027, 1, 1), [NEXT_YEAR]),
        (date(2028, 1, 1), []),
    ],
)
def test_an_answer_names_only_the_modifier_set_of_its_service_date(
    years: Path, day: date, named: list[str]
) -> None:
    with open_reference_bundle(years) as (_, opened):
        result = _valid_a01(day, opened.dataset.catalogs[0].release_id)
        answer = grouping_answer(
            opened,
            GroupingRequest(encounter(), day, day.replace(day=1), frozenset()),
            GroupingOutcome(result, (), bool(named), {}, {}),
        )
    sources = cast(dict[str, object], answer["sources"])
    bindings = cast(list[dict[str, object]], sources["tariff_bindings"])
    assert [item["modifier_release_id"] for item in bindings] == named
    assert (answer["tariff_notice"] is None) is bool(named)


def test_an_answer_leaves_out_the_modifier_sets_of_other_catalogs(years: Path) -> None:
    day = date(2026, 12, 31)
    with open_reference_bundle(years) as (_, opened):
        result = _valid_a01(day, "another-catalog")
        answer = grouping_answer(
            opened,
            GroupingRequest(encounter(), day, day.replace(day=1), frozenset()),
            GroupingOutcome(result, (), True, {}, {}),
        )
    assert cast(dict[str, object], answer["sources"])["tariff_bindings"] == []


def test_the_review_summary_counts_catalogs_and_names_both_sets(years: Path) -> None:
    review = (years / "review.txt").read_text()
    assert ": 1 catalog releases have explicit reviewed overlays" in review
    for release in ("modtar-synthetic-100", NEXT_YEAR):
        assert f"-> {release}: overlay" in review


def test_one_catalog_cannot_hold_two_sets_for_one_year(tmp_path: Path) -> None:
    data = _two_years(tmp_path)
    releases = cast(list[dict[str, object]], data["modifiers"])
    bindings = cast(list[dict[str, object]], data["modifier_bindings"])
    first, xml = releases[0], cast(dict[str, object], releases[0]["xml"])
    url = str(xml["source_url"]).replace("nrGen=100", "nrGen=101")
    releases.append(
        {
            **first,
            "release_id": "modtar-synthetic-101",
            "generation": 101,
            "xml": {**xml, "source_url": url},
        }
    )
    bindings.append({**bindings[0], "modifier_release_id": "modtar-synthetic-101"})
    with pytest.raises(ValueError, match="duplicate or pending MODTAR binding"):
        _ = _dataset(data)


def test_a_bound_catalog_cannot_also_wait_for_a_review(tmp_path: Path) -> None:
    data = _two_years(tmp_path)
    bound = cast(list[dict[str, object]], data["modifier_bindings"]).pop(0)
    data["modifier_candidates"] = [
        {
            "catalog_release_id": bound["catalog_release_id"],
            "modifier_release_id": bound["modifier_release_id"],
            "status": "pending_legal_review",
            "evidence": "Synthetic pending review",
        }
    ]
    with pytest.raises(ValueError, match="duplicate or pending MODTAR binding"):
        _ = _dataset(data)


def test_a_catalog_cannot_hold_modifiers_of_a_year_before_it(tmp_path: Path) -> None:
    data = _two_years(tmp_path)
    cast(list[dict[str, object]], data["modifiers"])[0]["year"] = 2025
    with pytest.raises(ValueError, match="incompatible year"):
        _ = _dataset(data)


def test_a_catalog_cannot_hold_modifiers_of_a_year_it_does_not_govern(
    tmp_path: Path,
) -> None:
    data = _two_years(tmp_path, governing=SUCCESSOR)
    catalogs = cast(list[dict[str, object]], data["catalogs"])
    sheets: dict[str, tuple[Row, ...]] = {
        "nfz-1a-74-2026": ROWS_1A[:2],
        "nfz-1ae-74-2026": ROWS_1AE,
    }
    successor = stage_catalog(
        tmp_path,
        catalog_workbook(sheets),
        sheets=sheets,
        release={
            "release_id": SUCCESSOR,
            "baw_document_id": 45000,
            "document_url": "https://baw.nfz.gov.pl/NFZ/document/45000/Synthetic",
            "act_date": date(2026, 12, 1),
            "entry_into_force": date(2026, 12, 2),
            "published_on": date(2026, 12, 1),
            "service_from": date(2027, 1, 1),
            "supersedes": catalogs[0]["release_id"],
        },
    )
    catalogs.append(successor.model_dump(mode="json"))
    with pytest.raises(SourceError, match="does not cover the selected catalog"):
        _ = build_reference_artifact(_dataset(data), tmp_path, tmp_path / "bundle")


@pytest.mark.parametrize(
    ("catalog", "release"),
    [
        ("'another-catalog'", "modifier_release_id"),
        ("catalog_release_id", "'another-release'"),
    ],
)
def test_a_window_without_its_binding_is_refused(
    tmp_path: Path, catalog: str, release: str
) -> None:
    bundle = tmp_path / "bundle"
    _ = build_reference_artifact(_dataset(_two_years(tmp_path)), tmp_path, bundle)
    reseal(
        bundle,
        "INSERT INTO modifier_binding_window"
        + f" SELECT {catalog},{release},'2028-01-01','2028-12-31'"
        + f" FROM modifier_binding WHERE modifier_release_id='{NEXT_YEAR}'",
    )
    with pytest.raises(ArtifactError, match="window has no reviewed binding"):
        with open_reference_bundle(bundle):
            pytest.fail("a window without a binding was opened")


@pytest.mark.parametrize(
    "tamper",
    [
        f"DELETE FROM modifier_binding_window WHERE modifier_release_id='{NEXT_YEAR}'",
        "UPDATE modifier_binding_window SET service_to='2028-12-31'"
        + f" WHERE modifier_release_id='{NEXT_YEAR}'",
        f"UPDATE modifier_binding SET reviewer='other' WHERE modifier_release_id='{NEXT_YEAR}'",
    ],
)
def test_a_changed_second_year_is_refused(tmp_path: Path, tamper: str) -> None:
    bundle = tmp_path / "bundle"
    _ = build_reference_artifact(_dataset(_two_years(tmp_path)), tmp_path, bundle)
    reseal(bundle, tamper)
    with pytest.raises(ArtifactError, match="MODTAR"):
        with open_reference_bundle(bundle):
            pytest.fail("a changed binding was opened")
