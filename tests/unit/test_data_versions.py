"""The footer names versions only when the API knows them."""

from datetime import date

import pytest
from fastapi import FastAPI

from minos.domain.jgp_ruleset import TimeZoneUnavailable
from minos.http.data_versions import data_versions, with_data_versions
from minos.http.pages import DATA_VERSIONS
from minos.ingest.jgp_catalog_manifest import CatalogManifest
from minos.ingest.reference_manifest import DatasetManifest


def test_a_page_answered_without_a_dataset_keeps_the_plain_link() -> None:
    page = f"<footer>{DATA_VERSIONS}</footer>"

    assert with_data_versions(FastAPI(), page) == page


START = date(2026, 1, 1)


def release(identity: str, service_from: date = START) -> CatalogManifest:
    return CatalogManifest.model_construct(
        release_id=identity,
        act_number="101/2025/DSOZ",
        automatic_type=1,
        service_from=service_from,
        published_on=date(2025, 12, 23),
        supersedes=None,
    )


def with_catalogs(*catalogs: CatalogManifest) -> DatasetManifest:
    return DatasetManifest.model_construct(
        sources=(), catalogs=catalogs, catalog_knowledge_as_of=date(2026, 10, 13)
    )


def test_the_jgp_order_follows_the_dictionary_versions() -> None:
    dataset = with_catalogs(release("catalog"))

    assert data_versions(dataset) == "JGP: zarządzenie\u00a0101/2025"


@pytest.mark.parametrize(
    "catalogs",
    [
        (release("later", service_from=date(9999, 1, 1)),),
        (release("first"), release("rival")),
    ],
    ids=["no release covers today", "two releases claim today"],
)
def test_no_jgp_order_is_named_without_one_governing_release(
    catalogs: tuple[CatalogManifest, ...],
) -> None:
    assert data_versions(with_catalogs(*catalogs)) is None


def test_no_version_is_named_when_the_polish_day_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable() -> object:
        raise TimeZoneUnavailable("no tzdata")

    monkeypatch.setattr("minos.http.data_versions.today_in_poland", unavailable)

    assert data_versions(DatasetManifest.model_construct()) is None
