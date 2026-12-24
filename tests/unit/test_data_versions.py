"""The footer names versions only when the API knows them."""

from datetime import date

import pytest
from fastapi import FastAPI

from minos.domain.jgp_ruleset import TimeZoneUnavailable
from minos.http.data_versions import data_versions, with_data_versions
from minos.http.pages import DATA_VERSIONS
from minos.ingest.reference_manifest import DatasetManifest


def test_a_page_answered_without_a_dataset_keeps_the_plain_link() -> None:
    page = f"<footer>{DATA_VERSIONS}</footer>"

    assert with_data_versions(FastAPI(), page) == page


def test_the_jgp_date_follows_the_dictionary_versions() -> None:
    dataset = DatasetManifest.model_construct(
        sources=(), characteristics_knowledge_as_of=date(2026, 10, 13)
    )

    assert data_versions(dataset) == "JGP: sprawdzone do 13.10.2026"


def test_no_version_is_named_when_the_polish_day_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable() -> object:
        raise TimeZoneUnavailable("no tzdata")

    monkeypatch.setattr("minos.http.data_versions.today_in_poland", unavailable)

    assert data_versions(DatasetManifest.model_construct()) is None
