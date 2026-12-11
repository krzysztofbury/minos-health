import logging
from datetime import date
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from minos.domain.morphology import PolishMorphology
from minos.domain.reference import QueryLimitError
from minos.domain.search import SearchRequest, prepare_query
from minos.http.app import create_app
from minos.store.bundle_cache import BundleCache
from minos.store.jgp_search import build_group_index
from minos.store.name_search import answer_name, prepare
from minos.store.reference import open_reference_bundle
from minos.store.search import search_reference
from tests.integration.test_search_jgp import ranked_bundle

__all__ = ["ranked_bundle"]
DAY = date(2026, 10, 4)


def answer(bundle: Path, query: str) -> dict[str, object]:
    with open_reference_bundle(bundle) as (connection, _manifest):
        analyzer = PolishMorphology()
        cache = BundleCache()
        index = build_group_index(connection, analyzer)
        prepare(connection, cache, analyzer)
        return answer_name(
            connection, index, prepare_query(query), DAY, analyzer, cache
        )


def groups(found: dict[str, object]) -> list[dict[str, object]]:
    return cast(list[dict[str, object]], found["results"])


def procedures(found: dict[str, object]) -> list[dict[str, object]]:
    return cast(
        list[dict[str, object]], cast(dict[str, object], found["procedures"])["results"]
    )


def test_a_procedure_name_reaches_its_listed_group_with_dated_base_points(
    ranked_bundle: Path,
) -> None:
    found = answer(ranked_bundle, "synthetic numeric procedure")
    first = groups(found)[0]
    procedure = procedures(found)[0]
    assert (first["code"], first["match_type"]) == ("A01", "procedure_list")
    assert first["hospitalization_display"] == "13586.00"
    assert first["href"] == "/jgp/2026-10-04/A01"
    assert (procedure["code"], procedure["billable"]) == ("00.00001", True)
    assert [
        group["code"] for group in cast(list[dict[str, object]], procedure["groups"])
    ] == ["A01"]
    assert found["spelling"] is None


def test_a_misspelt_name_shows_the_spelling_it_used(ranked_bundle: Path) -> None:
    found = answer(ranked_bundle, "synthetic numerc procedure")
    assert found["spelling"] == {
        "query": "synthetic numeric procedure",
        "corrections": [
            {
                "typed": "numerc",
                "used": "numeric",
                "source": "spelling",
                "review_status": None,
                "typed_kept": False,
            }
        ],
    }
    assert groups(found)[0]["code"] == "A01"


def test_a_procedure_on_no_group_list_withholds_hospital_groups(
    ranked_bundle: Path,
) -> None:
    found = answer(ranked_bundle, "badanie moczu")
    assert procedures(found)[0]["code"] == "A01"
    assert found["groups_withheld"] == "likely_non_hospital"
    assert groups(found) == []


def test_a_name_ranking_past_its_limit_keeps_the_group_name_results(
    ranked_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    complete = answer(ranked_bundle, "zabiegi wewnątrzczaszkowe")

    def exhausted(*_arguments: object) -> object:
        raise QueryLimitError("search exceeded elapsed deadline")

    monkeypatch.setattr("minos.store.name_search._evidence", exhausted)
    limited = answer(ranked_bundle, "zabiegi wewnątrzczaszkowe")
    assert complete["name_ranking"] == "complete"
    assert limited["name_ranking"] == "limit_reached"
    assert [group["code"] for group in groups(limited)] == ["A01"]


def test_a_dictionary_fill_past_its_limit_keeps_the_strict_hits(
    ranked_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def exhausted(*_arguments: object, **_options: object) -> object:
        raise QueryLimitError("search exceeded elapsed deadline")

    monkeypatch.setattr("minos.store.search.rank_dictionary", exhausted)
    with open_reference_bundle(ranked_bundle) as (connection, _manifest):
        result = search_reference(
            connection, SearchRequest("icd10-pl", prepare_query("wariant"))
        )
    assert {hit.code for hit in result.hits} >= {"E11.0", "E11.2"}


def test_http_search_answers_a_name_with_points_and_never_logs_it(
    ranked_bundle: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr("minos.http.app.today_in_poland", lambda: DAY)
    caplog.set_level(logging.DEBUG)
    with TestClient(create_app(ranked_bundle)) as client:
        response = client.post(
            "/api/v1/search",
            json={"system": "jgp", "query": "synthetic numeric procedure"},
        )
    assert response.status_code == 200
    found = cast(dict[str, object], response.json())
    assert groups(found)[0]["code"] == "A01"
    assert groups(found)[0]["hospitalization_display"] == "13586.00"
    assert procedures(found)[0]["code"] == "00.00001"
    assert "numeric" not in caplog.text


def test_mcp_search_returns_the_group_base_points(
    ranked_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("minos.http.app.today_in_poland", lambda: DAY)
    with TestClient(create_app(ranked_bundle)) as client:
        response = client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "MCP-Protocol-Version": "2025-11-25",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "search_codes",
                    "arguments": {
                        "query": "synthetic numeric procedure",
                        "systems": ["jgp"],
                    },
                },
            },
        )
    result = cast(dict[str, object], response.json())["result"]
    systems = cast(
        list[dict[str, object]],
        cast(dict[str, object], cast(dict[str, object], result)["structuredContent"])[
            "systems"
        ],
    )
    assert systems[0]["spelling"] is None
    assert systems[0]["groups_withheld"] is None
    assert cast(list[dict[str, object]], systems[0]["procedures"])[0] == {
        "code": "00.00001",
        "title": "Synthetic numeric procedure",
        "match_type": "prefix_tokens",
        "group_count": 1,
        "groups": ["A01"],
    }
    assert cast(list[dict[str, object]], systems[0]["results"])[0] == {
        "code": "A01",
        "label": "Zabiegi wewnątrzczaszkowe *",
        "catalog": "1a",
        "act_number": "46/2026/DSOZ",
        "match_type": "procedure_list",
        "hospitalization_display": "13586.00",
    }
