"""Every JGP text names the NFZ order its answer comes from (#535)."""

from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from minos.http.app import create_app
from tests.fixtures.jgp_acts import acts_dataset, build_acts

type Json = dict[str, object]

BASE = "46/2026/DSOZ"
AFTER_HORIZON = "2099-12-31"
PAGES = (
    f"/jgp/{AFTER_HORIZON}",
    f"/jgp/{AFTER_HORIZON}/A01",
    f"/slowniki/icd-10/E11.0/jgp/{AFTER_HORIZON}",
)


def published(root: Path, latest: str) -> Json:
    """The reviewed shape: a consolidated catalog keeps the base act's number, and
    only its characteristics record the amendment."""
    dataset = acts_dataset(root)
    catalogs = [
        item | {"act_number": BASE} for item in cast(list[Json], dataset["catalogs"])
    ]
    catalogs[0] |= {
        "automatic_type": 1,
        "source_document_id": None,
        "introductory_document_id": None,
    }
    named = (BASE, f"{BASE} (tekst po zmianach 74/2026/DSOZ)", latest)
    characteristics = [
        item | {"act_number": act_number}
        for item, act_number in zip(
            cast(list[Json], dataset["characteristics"]), named, strict=True
        )
    ]
    return dataset | {"catalogs": catalogs, "characteristics": characteristics}


def serve(root: Path, latest: str) -> Iterator[TestClient]:
    with TestClient(create_app(build_acts(root, published(root, latest)))) as client:
        yield client


@pytest.fixture(scope="module", params=["102/2026", "130/2026"])
def named(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[tuple[TestClient, str]]:
    """The same code serves a newer bundle, which names its own order."""
    order = cast(str, request.param)
    latest = f"{BASE} (tekst po zmianach {order}/DSOZ)"
    for client in serve(tmp_path_factory.mktemp("acts"), latest):
        yield client, order


@pytest.fixture(scope="module")
def unrecorded(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    """The latest amendment is in no form that names its order."""
    yield from serve(tmp_path_factory.mktemp("unrecorded"), f"{BASE} (tekst jednolity)")


def ruleset_order(client: TestClient, day: str) -> object:
    body = cast(Json, client.get(f"/api/v1/jgp/{day}/groups/A01").json())
    return cast(Json, body["ruleset"])["order_number"]


def releases_order(client: TestClient) -> object:
    body = cast(Json, client.get("/api/v1/releases").json())
    return cast(Json, body["grouping"])["order_number"]


def search_order(client: TestClient) -> object:
    response = client.post("/api/v1/search", json={"system": "jgp", "query": "A01"})
    return cast(Json, cast(Json, response.json())["ruleset"])["order_number"]


def test_an_answer_names_the_order_governing_its_date(
    named: tuple[TestClient, str],
) -> None:
    client, order = named

    assert ruleset_order(client, "2026-05-10") == "46/2026"
    assert ruleset_order(client, "2026-08-01") == order
    assert releases_order(client) == order
    assert search_order(client) == order


def test_pages_past_the_checked_day_name_the_order_and_no_review_date(
    named: tuple[TestClient, str],
) -> None:
    client, order = named
    note = f"Według zarządzenia NFZ {order}. Nowsze mogą to zmienić."

    for path in PAGES:
        page = client.get(path).text

        assert note in page, path
        assert f"JGP: zarządzenie\u00a0{order}</a>" in page, path
        assert "sprawdzone do" not in page, path


def test_an_order_the_bundle_does_not_record_is_left_out(
    unrecorded: TestClient,
) -> None:
    assert ruleset_order(unrecorded, "2026-05-10") == "46/2026"
    assert ruleset_order(unrecorded, "2026-08-01") is None
    assert releases_order(unrecorded) is None
    assert search_order(unrecorded) is None
    for path in PAGES:
        page = unrecorded.get(path).text

        assert 'id="data-versions"' in page, path
        assert "Nowsze mogą to zmienić" not in page, path
        assert "JGP: " not in page, path
        assert "sprawdzone do" not in page, path
