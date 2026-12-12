import pytest

from minos.domain.reference import ArtifactError
from minos.domain.wards import WARDS, wards_of
from minos.ingest.jgp_catalog_layout import SCOPE_LABELS

GASTRO = "gastroenterologia / gastroenterologia dla dzieci"


def test_every_catalog_scope_column_places_every_marker_in_a_ward() -> None:
    covered: dict[str, set[int]] = {}
    for ward in WARDS:
        for label, markers in ward.scopes:
            covered.setdefault(label, set()).update(markers)
    assert covered == {label: {1, 2, 3} for label in SCOPE_LABELS}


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
