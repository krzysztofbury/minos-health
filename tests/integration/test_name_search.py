import logging
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from minos.domain.morphology import PolishMorphology
from minos.domain.reference import ArtifactError, QueryLimitError, QueryTimeoutError
from minos.domain.search import Correction, SearchRequest, prepare_query
from minos.domain.wards import WARDS
from minos.http.app import create_app
from minos.ingest.reference_artifact import build_reference_artifact
from minos.store import name_search
from minos.store.bundle_cache import BundleCache
from minos.store.jgp_search import build_group_index
from minos.store.name_dictionary import (
    Dictionary,
    NameMatches,
    NameQuery,
    rank_query,
)
from minos.store.name_search import answer_name, prepare
from minos.store.query_budget import QueryBudget, query_budget
from minos.store.reference import open_reference_bundle, read_artifact_manifest
from minos.store.search import search_reference
from tests.fixtures.icd9_xml import XML
from tests.fixtures.icd9_xml import source_manifest as icd9_manifest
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


def test_a_typo_two_dictionaries_correct_differently_lists_both(
    ranked_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = rank_query
    calls: list[Dictionary] = []

    def ranking(
        dictionary: Dictionary,
        query: NameQuery,
        budget: QueryBudget,
        *,
        limit: int,
        exclude: frozenset[int] | None = None,
    ) -> NameMatches:
        found = real(dictionary, query, budget, limit=limit, exclude=exclude)
        calls.append(dictionary)
        if len(calls) == 2:
            return NameMatches(found.candidates, (Correction("numerc", "numerical"),))
        return found

    monkeypatch.setattr("minos.store.name_search.rank_query", ranking)
    spelling = cast(
        dict[str, object],
        answer(ranked_bundle, "synthetic numerc procedure")["spelling"],
    )
    assert spelling["query"] == "synthetic numeric / numerical procedure"
    assert [
        (item["typed"], item["used"])
        for item in cast(list[dict[str, object]], spelling["corrections"])
    ] == [("numerc", "numeric"), ("numerc", "numerical")]


def test_procedure_labels_after_an_expired_lease_raise_its_timeout(
    ranked_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [0.0]
    monkeypatch.setattr("minos.store.query_budget.time.monotonic", lambda: clock[0])
    real = cast(Callable[..., list[dict[str, object]]], name_search.ordered_groups)

    def late(*arguments: object, **options: object) -> list[dict[str, object]]:
        clock[0] = 100.0
        return real(*arguments, **options)

    monkeypatch.setattr(name_search, "ordered_groups", late)
    with open_reference_bundle(ranked_bundle) as (connection, _manifest):
        analyzer = PolishMorphology()
        cache = BundleCache()
        index = build_group_index(connection, analyzer)
        prepare(connection, cache, analyzer)
        with query_budget(connection):
            with pytest.raises(QueryTimeoutError):
                _ = answer_name(
                    connection,
                    index,
                    prepare_query("synthetic numeric procedure"),
                    DAY,
                    analyzer,
                    cache,
                )
            clock[0] = 0.0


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


def named_wards(found: dict[str, object], entry: dict[str, object]) -> list[str]:
    names = cast(list[str], found["wards"])
    return [names[position] for position in cast(list[int], entry["wards"])]


def test_http_search_names_each_groups_wards_from_its_catalog_scopes(
    ranked_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("minos.http.app.today_in_poland", lambda: DAY)
    with TestClient(create_app(ranked_bundle)) as client:
        named, chest = (
            cast(
                dict[str, object],
                client.post(
                    "/api/v1/search", json={"system": "jgp", "query": query}
                ).json(),
            )
            for query in (
                "synthetic numeric procedure",
                "duże zabiegi klatki piersiowej",
            )
        )
    a01 = ["chirurgia-ogolna", "neurochirurgia", "neurochirurgia-dla-dzieci"]
    first = groups(named)[0]
    assert (first["code"], named_wards(named, first)) == ("A01", a01)
    listed = cast(list[dict[str, object]], procedures(named)[0]["groups"])
    assert [(group["code"], named_wards(named, group)) for group in listed] == [
        ("A01", a01)
    ]
    assert (groups(chest)[0]["code"], named_wards(chest, groups(chest)[0])) == (
        "PZD02",
        ["chirurgia-dziecieca"],
    )


def test_releases_offer_only_wards_some_catalog_group_falls_in(
    ranked_bundle: Path,
) -> None:
    with TestClient(create_app(ranked_bundle)) as client:
        offered = cast(list[str], client.get("/api/v1/releases").json()["jgp_wards"])
    assert offered == [
        "alergologia",
        "alergologia-dla-dzieci",
        "chirurgia-dziecieca",
        "chirurgia-ogolna",
        "interna",
        "neonatologia",
        "neurochirurgia",
        "neurochirurgia-dla-dzieci",
        "ortopedia-i-traumatologia",
    ]


def test_an_answer_names_each_ward_once_and_groups_point_into_that_list(
    ranked_bundle: Path,
) -> None:
    found = answer(ranked_bundle, "synthetic numeric procedure")
    listed = cast(list[dict[str, object]], procedures(found)[0]["groups"])
    entries = [*groups(found), *listed]
    named = {slug for entry in entries for slug in named_wards(found, entry)}
    order = [ward.slug for ward in WARDS]
    assert found["wards"] == sorted(named, key=order.index)
    assert all(
        isinstance(position, int)
        for entry in entries
        for position in cast(list[object], entry["wards"])
    )


def test_a_1ae_group_takes_the_wards_of_its_own_catalog_row(
    ranked_bundle: Path,
) -> None:
    # Why: AU35C (1ae) and A01 (1a) sit on the same sheet row of their catalogs.
    found = {code: answer(ranked_bundle, code) for code in ("AU35C", "A01")}
    assert {
        code: named_wards(item, groups(item)[0]) for code, item in found.items()
    } == {
        "AU35C": ["interna", "neonatologia"],
        "A01": ["chirurgia-ogolna", "neurochirurgia", "neurochirurgia-dla-dzieci"],
    }


@pytest.mark.parametrize(("bound", "fails"), [(9, False), (8, True)])
def test_a_catalog_with_more_scope_marks_than_the_bound_is_refused(
    ranked_bundle: Path, monkeypatch: pytest.MonkeyPatch, bound: int, fails: bool
) -> None:
    # Why: the synthetic catalogs carry nine scope marks in all.
    monkeypatch.setattr(name_search, "MAX_SCOPE_MARKS", bound)
    with open_reference_bundle(ranked_bundle) as (connection, _manifest):
        if fails:
            with pytest.raises(ArtifactError, match="scope bound"):
                prepare(connection, BundleCache(), PolishMorphology())
        else:
            prepare(connection, BundleCache(), PolishMorphology())


@pytest.fixture
def family_bundle(ranked_bundle: Path, tmp_path: Path) -> Path:
    """The ranked bundle with 00.0000, a code on no list above the listed 00.00001."""
    content = XML.replace(
        b' <pozycja_slownika kod="00.00001"',
        b' <pozycja_slownika kod="00.0000" nazwa="Synthetic numeric family"'
        + b' status="A"/>\n <pozycja_slownika kod="00.00001"',
    )
    icd9 = icd9_manifest(content)
    icd9 = icd9.model_copy(
        update={
            "expected": icd9.expected.model_copy(
                update={"nodes": 5, "concepts": 5, "descriptions": 5}
            )
        }
    )
    _ = (tmp_path / "blobs/sha256" / icd9.sha256).write_bytes(content)
    dataset = read_artifact_manifest(ranked_bundle).dataset
    sources = tuple(
        icd9 if source.release_id == icd9.release_id else source
        for source in dataset.sources
    )
    bundle = tmp_path / "family"
    _ = build_reference_artifact(
        dataset.model_copy(update={"sources": sources}), tmp_path, bundle
    )
    return bundle


def test_http_search_points_a_code_on_no_list_to_its_listed_child(
    family_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("minos.http.app.today_in_poland", lambda: DAY)
    with TestClient(create_app(family_bundle)) as client:
        response = client.post(
            "/api/v1/search",
            json={"system": "jgp", "query": "synthetic numeric family"},
        )
    assert response.status_code == 200
    by_code = {
        cast(str, item["code"]): item
        for item in procedures(cast(dict[str, object], response.json()))
    }
    family, listed = by_code["00.0000"], by_code["00.00001"]
    assert (family["billable"], family["groups"]) == (False, [])
    assert family["billable_children"] == [
        {"code": "00.00001", "label": "Synthetic numeric procedure"}
    ]
    assert family["billable_child_count"] == 1
    assert listed["billable"] is True
    assert (listed["billable_children"], listed["billable_child_count"]) == ([], 0)


def test_http_search_for_a_typed_code_answers_its_procedure_row(
    family_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("minos.http.app.today_in_poland", lambda: DAY)
    found: dict[str, list[dict[str, object]]] = {}
    answers: dict[str, dict[str, object]] = {}
    with TestClient(create_app(family_bundle)) as client:
        for query in ("00.0000", "00.0000.", "00.00001", "K40"):
            response = client.post(
                "/api/v1/search", json={"system": "jgp", "query": query}
            )
            assert response.status_code == 200
            answers[query] = cast(dict[str, object], response.json())
            found[query] = procedures(answers[query])
    (family,) = found["00.0000"]
    assert (family["code"], family["label"], family["match_type"]) == (
        "00.0000",
        "Synthetic numeric family",
        "exact_code",
    )
    assert family["billable"] is False
    assert found["00.0000."] == [family]
    (child,) = cast(list[dict[str, object]], family["billable_children"])
    assert (child["code"], child["label"], child["group_count"]) == (
        "00.00001",
        "Synthetic numeric procedure",
        1,
    )
    groups = cast(list[dict[str, object]], child["groups"])
    assert [(group["code"], group["href"]) for group in groups] == [
        ("A01", f"/jgp/{DAY.isoformat()}/A01")
    ]
    assert named_wards(answers["00.0000"], groups[0]) == [
        "chirurgia-ogolna",
        "neurochirurgia",
        "neurochirurgia-dla-dzieci",
    ]
    (listed,) = found["00.00001"]
    assert (listed["label"], listed["billable"], listed["group_count"]) == (
        "Synthetic numeric procedure",
        True,
        1,
    )
    assert found["K40"] == []


def mcp_jgp(bundle: Path, query: str) -> dict[str, object]:
    with TestClient(create_app(bundle)) as client:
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
                    "arguments": {"query": query, "systems": ["jgp"]},
                },
            },
        )
    result = cast(dict[str, object], response.json())["result"]
    return cast(
        list[dict[str, object]],
        cast(dict[str, object], cast(dict[str, object], result)["structuredContent"])[
            "systems"
        ],
    )[0]


def test_mcp_search_returns_the_group_base_points(
    ranked_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("minos.http.app.today_in_poland", lambda: DAY)
    system = mcp_jgp(ranked_bundle, "synthetic numeric procedure")
    assert system["spelling"] is None
    assert system["groups_withheld"] is None
    assert cast(list[dict[str, object]], system["procedures"])[0] == {
        "code": "00.00001",
        "title": "Synthetic numeric procedure",
        "match_type": "prefix_tokens",
        "billable": True,
        "group_count": 1,
        "groups": ["A01"],
        "billable_child_count": 0,
        "billable_children": [],
    }
    assert cast(list[dict[str, object]], system["results"])[0] == {
        "code": "A01",
        "label": "Zabiegi wewnątrzczaszkowe *",
        "catalog": "1a",
        "act_number": "46/2026/DSOZ",
        "match_type": "procedure_list",
        "hospitalization_display": "13586.00",
    }


def test_mcp_search_leads_a_code_on_no_list_to_its_billable_children(
    family_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("minos.http.app.today_in_poland", lambda: DAY)
    named = mcp_jgp(family_bundle, "synthetic numeric family")
    typed = mcp_jgp(family_bundle, "00.0000")
    by_code = {
        item["code"]: item
        for item in cast(list[dict[str, object]], named["procedures"])
    }
    assert {
        key: by_code["00.0000"][key]
        for key in ("billable", "groups", "billable_child_count", "billable_children")
    } == {
        "billable": False,
        "groups": [],
        "billable_child_count": 1,
        "billable_children": [
            {
                "code": "00.00001",
                "title": "Synthetic numeric procedure",
                "group_count": None,
                "groups": None,
            }
        ],
    }
    assert by_code["00.00001"]["billable"] is True
    (family,) = cast(list[dict[str, object]], typed["procedures"])
    assert family["billable_children"] == [
        {
            "code": "00.00001",
            "title": "Synthetic numeric procedure",
            "group_count": 1,
            "groups": ["A01"],
        }
    ]


def test_mcp_search_reports_the_spelling_it_used(
    ranked_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("minos.http.app.today_in_poland", lambda: DAY)
    system = mcp_jgp(ranked_bundle, "synthetic numerc procedure")
    assert system["spelling"] == {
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
    assert cast(list[dict[str, object]], system["results"])[0]["code"] == "A01"
