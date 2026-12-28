import json
from pathlib import Path
from typing import cast

import pytest

from minos.domain.reference import ArtifactError
from minos.domain.wards import WARDS, wards_of, wards_of_scope, wards_unlisted
from minos.ingest.jgp_catalog_layout import SCOPE_LABELS

GASTRO = "gastroenterologia / gastroenterologia dla dzieci"
DICTIONARIES = (
    Path(__file__).resolve().parents[2] / "manifests/sources/grouping-dictionaries.json"
)


def test_every_catalog_scope_column_places_every_marker_in_a_ward() -> None:
    covered: dict[str, set[int]] = {}
    for ward in WARDS:
        for label, markers in ward.scopes:
            covered.setdefault(label, set()).update(markers)
    assert covered == {label: {1, 2, 3} for label in SCOPE_LABELS}


def test_a_scope_names_every_ward_that_settles_under_it() -> None:
    assert wards_of_scope(GASTRO) == (
        "gastroenterologia",
        "gastroenterologia-dla-dzieci",
    )
    assert wards_of_scope("chirurgia ogólna") == ("chirurgia-ogolna",)
    assert wards_of_scope("nowy zakres") == ()


def test_a_two_name_column_splits_adults_and_children_by_marker() -> None:
    assert wards_of([(GASTRO, 1)]) == ("gastroenterologia",)
    assert wards_of([(GASTRO, 2)]) == ("gastroenterologia-dla-dzieci",)
    assert wards_of([(GASTRO, 3)]) == (
        "gastroenterologia",
        "gastroenterologia-dla-dzieci",
    )


def test_specialist_and_referral_level_columns_join_the_everyday_ward() -> None:
    assert wards_of([("gastroenterologia specjalistyczna", 1)]) == (
        "gastroenterologia",
    )
    assert wards_of(
        [("neonatologia/neonatologia-drugi p.ref./neonatologia-trzeci p. ref.", 2)]
    ) == ("neonatologia",)
    assert wards_of([("choroby wewnętrzne", 1), ("chirurgia ogólna", 1)]) == (
        "chirurgia-ogolna",
        "interna",
    )


def test_a_scope_label_no_ward_names_fails_instead_of_dropping_the_group() -> None:
    with pytest.raises(ArtifactError):
        _ = wards_of([("gastroenterologia ", 1)])


def test_ward_slugs_are_unique_fragment_safe_words() -> None:
    slugs = [ward.slug for ward in WARDS]
    assert len(set(slugs)) == len(slugs)
    assert len({ward.name for ward in WARDS}) == len(WARDS)
    assert all(
        slug.replace("-", "").isascii()
        and slug.replace("-", "").isalpha()
        and slug.islower()
        for slug in slugs
    )


def test_every_ward_names_a_hospital_ward_code_of_annex_2() -> None:
    table = cast(
        dict[str, dict[str, dict[str, list[dict[str, str]]]]],
        json.loads(DICTIONARIES.read_text(encoding="utf-8")),
    )
    entries = table["grouping_dictionaries"]["specialties"]["entries"]
    hospital = {
        entry["code"]
        for entry in entries
        if entry["section"].startswith("Oddziały szpitalne")
    }
    derived = {f"{int(code) + 1:04d}" for code in hospital if int(code) % 2 == 0}
    assert {
        ward.slug: ward.specialty
        for ward in WARDS
        if ward.specialty not in hospital | derived
    } == {}


def test_a_childrens_ward_takes_the_odd_code_above_its_adult_ward() -> None:
    codes = {ward.slug: ward.specialty for ward in WARDS}
    pairs = {
        slug: (codes[slug.removesuffix("-dla-dzieci")], code)
        for slug, code in codes.items()
        if slug.endswith("-dla-dzieci")
    }
    assert pairs and all(
        int(child) == int(adult) + 1 for adult, child in pairs.values()
    )


def test_every_ward_without_an_adult_pair_names_its_reviewed_code() -> None:
    codes = {
        ward.slug: ward.specialty
        for ward in WARDS
        if not ward.slug.endswith("-dla-dzieci")
    }
    assert codes == {
        "alergologia": "4010",
        "anestezjologia-i-intensywna-terapia": "4260",
        "angiologia": "4120",
        "audiologia-i-foniatria": "4620",
        "chirurgia-dziecieca": "4501",
        "chirurgia-klatki-piersiowej": "4520",
        "chirurgia-naczyniowa": "4530",
        "chirurgia-ogolna": "4500",
        "chirurgia-onkologiczna": "4540",
        "chirurgia-plastyczna": "4550",
        "chirurgia-szczekowo-twarzowa": "4630",
        "choroby-zakazne": "4340",
        "dermatologia-i-wenerologia": "4200",
        "diabetologia": "4020",
        "endokrynologia": "4030",
        "gastroenterologia": "4050",
        "geriatria": "4060",
        "ginekologia-i-poloznictwo": "4450",
        "ginekologia-onkologiczna": "4460",
        "hematologia": "4070",
        "immunologia-kliniczna": "4080",
        "interna": "4000",
        "kardiochirurgia": "4560",
        "kardiologia": "4100",
        "laryngologia": "4610",
        "nefrologia": "4130",
        "neonatologia": "4421",
        "neurochirurgia": "4570",
        "neurologia": "4220",
        "okulistyka": "4600",
        "onkologia-i-hematologia-dziecieca": "4249",
        "onkologia-kliniczna": "4242",
        "ortopedia-i-traumatologia": "4580",
        "pediatria": "4401",
        "pulmonologia": "4272",
        "reumatologia": "4280",
        "toksykologia-kliniczna": "4150",
        "transplantologia-kliniczna": "4650",
        "urologia": "4640",
    }


ORTHOPAEDICS = (
    "ortopedia i traumat narz ruchu/ortopedia i traumat narz ruchu dla dzieci"
)


@pytest.mark.parametrize(
    ("marks", "departments", "unlisted"),
    [
        ([(ORTHOPAEDICS, 1)], ["4500"], ["4500"]),
        ([(ORTHOPAEDICS, 1), ("chirurgia ogólna", 1)], ["4500"], []),
        ([(ORTHOPAEDICS, 1)], ["4581"], ["4581"]),
        ([(ORTHOPAEDICS, 2)], ["4581"], []),
        ([(ORTHOPAEDICS, 1)], ["4500", "4580"], []),
        ([(ORTHOPAEDICS, 1)], ["4000", "4500", "4500"], ["4500", "4000"]),
        ([(ORTHOPAEDICS, 1)], ["4900"], []),
        ([(ORTHOPAEDICS, 1)], ["4900", "4500"], ["4500"]),
        ([], ["4500"], []),
        ([(ORTHOPAEDICS, 1), ("nowy zakres", 1)], ["4500"], []),
    ],
    ids=[
        "scope-missing",
        "scope-listed",
        "children-ward-under-adult-marker",
        "children-ward-under-children-marker",
        "another-ward-listed",
        "each-unlisted-ward-once",
        "unmapped-ward",
        "unmapped-ward-beside-an-unlisted-one",
        "row-without-marks",
        "label-the-table-does-not-know",
    ],
)
def test_reported_wards_are_named_only_when_the_row_provably_lists_none(
    marks: list[tuple[str, int]], departments: list[str], unlisted: list[str]
) -> None:
    named = [ward.specialty for ward in wards_unlisted(marks, departments)]
    assert named == unlisted
