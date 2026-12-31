"""Actual HTTP and stdin CLI boundaries, including input privacy and recovery."""

import asyncio
import json
import logging
import re
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Event, Lock, Semaphore
from types import SimpleNamespace
from typing import cast

import httpx
import pytest
from fastapi.testclient import TestClient

from minos.http.app import create_app
from tests.fixtures.grouping_interface import grouping_body, grouping_bundle


def test_http_and_installed_cli_share_versioned_trace(tmp_path: Path) -> None:
    bundle = grouping_bundle(tmp_path)
    body = grouping_body()
    with TestClient(create_app(bundle)) as client:
        response = client.post("/api/v1/group", json=body)
        assert response.status_code == 200, response.text
        answer = cast(dict[str, object], response.json())
        assert answer["schema"] == "minos.grouping.v1"
        assert answer["tariff_status"] == "unbound"
        group = next(
            g
            for g in cast(list[dict[str, object]], answer["groups"])
            if g["group"] == "A01"
        )
        assert group["status"] == "valid"
        assert group["final_points"] is None
        trace = cast(list[dict[str, object]], group["trace"])
        assert trace[0]["matched_codes"] == ["100.01"]
        assert trace[1]["matched_codes"] == ["G60.4"]
        assert all(event["source_rows"] for event in trace)
        skipped = [
            (catalog, code)
            for entry in cast(list[dict[str, object]], answer["not_evaluated"])
            for catalog, codes in cast(dict[str, list[str]], entry["groups"]).items()
            for code in codes
        ]
        evaluated = [
            (g["catalog"], g["group"])
            for g in cast(list[dict[str, object]], answer["groups"])
        ]
        assert skipped and len(set(skipped)) == len(skipped)
        assert not set(skipped) & set(evaluated)
        assert response.headers["cache-control"] == "no-store"
        assert client.post("/api/v1/group", json=body).json() == answer
    process = subprocess.run(
        [
            str(Path(sys.executable).with_name("minos")),
            "group",
            "--data",
            str(bundle),
            "--json",
        ],
        input=json.dumps(body),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout) == answer
    assert not process.stderr


def test_one_missing_list_names_its_codes_and_adding_one_completes_the_group(
    tmp_path: Path,
) -> None:
    from minos.cli.grouping_output import MISSING_CODE_NOTICE, human_output

    body = grouping_body()
    encounter = cast(dict[str, object], body["encounter"])
    reported = encounter["procedures"]
    encounter["procedures"] = []
    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        answer = cast(dict[str, object], client.post("/api/v1/group", json=body).json())
        encounter["procedures"] = reported
        complete = cast(
            dict[str, object], client.post("/api/v1/group", json=body).json()
        )
    [hint] = cast(list[dict[str, object]], answer["missing_codes"])
    assert answer["missing_codes_total"] == 1
    assert hint == {
        "catalog": "1a",
        "group": "A01",
        "kind": "procedure",
        "nodes": hint["nodes"],
        "lists": ["A01"],
        "codes": [{"code": "100.01", "title": None}],
        "needs": [],
        "explanation": MISSING_CODE_NOTICE,
    }
    [group] = [
        g
        for g in cast(list[dict[str, object]], answer["groups"])
        if g["group"] == "A01"
    ]
    assert hint["nodes"] == [
        event["node"]
        for event in cast(list[dict[str, object]], group["trace"])
        if event["kind"] == "procedure_presence"
    ]
    assert human_output(answer).splitlines()[-2:] == [
        "A01: brakuje jednej procedury z listy A01: 100.01",
        MISSING_CODE_NOTICE,
    ]
    assert (complete["missing_codes"], complete["missing_codes_total"]) == ([], 0)


def test_a_list_the_source_leaves_unnamed_reaches_no_reader_of_a_grouping(
    tmp_path: Path,
) -> None:
    """A56: the ingest calls such a list "poniższa lista", which is not its name."""
    from minos.cli.grouping_output import human_output

    bundle = grouping_bundle(tmp_path, unnamed_list=True)
    body = grouping_body()
    cast(dict[str, object], body["encounter"])["secondary_diagnoses"] = [
        {"code": "E11.0", "hospitalization_level": True}
    ]
    with TestClient(create_app(bundle)) as client:
        response = client.post("/api/v1/group", json=body)
    process = subprocess.run(
        [
            str(Path(sys.executable).with_name("minos")),
            "group",
            "--data",
            str(bundle),
            "--json",
        ],
        input=json.dumps(body),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert response.status_code == 200, response.text
    answer = cast(dict[str, object], response.json())
    [group] = [
        g
        for g in cast(list[dict[str, object]], answer["groups"])
        if g["group"] == "A01"
    ]
    assert group["status"] == "valid"
    named = {
        event["kind"]: cast(dict[str, object], event["selector"])["list_labels"]
        for event in cast(list[dict[str, object]], group["trace"])
        if event["selector"] is not None
    }
    assert named == {"procedure_presence": ["A01"], "diagnosis_presence": [""]}
    assert json.loads(process.stdout) == answer
    for text in (response.text, process.stdout, human_output(answer)):
        assert "poniższa lista" not in text


EXCLUDED_WARD = {"department": "0010", "service_code": "4"}


def _hint_stay(
    client: TestClient,
    stays: list[dict[str, object]],
    started_on: str | None,
    procedure: dict[str, object] | None = None,
) -> tuple[list[object], list[object], dict[str, object]]:
    """What the A01 hints ask for, A01's status and the answer, for one stay."""
    from tests.fixtures.grouping_interface import W_PRODUCT

    body = grouping_body()
    encounter = cast(dict[str, object], body["encounter"])
    encounter["stays"] = stays
    encounter["procedures"] = [] if procedure is None else [procedure]
    if started_on is not None:
        encounter["settlement_products"] = [
            {"code": W_PRODUCT, "started_on": started_on, "ended_on": "2026-10-05"}
        ]
    response = client.post("/api/v1/group", json=body)
    assert response.status_code == 200, response.text
    answer = cast(dict[str, object], response.json())
    groups = cast(list[dict[str, object]], answer["groups"])
    found = cast(list[dict[str, object]], answer["missing_codes"])
    return (
        [hint["needs"] for hint in found],
        [group["status"] for group in groups if group["group"] == "A01"],
        answer,
    )


def _ward() -> dict[str, object]:
    encounter = cast(dict[str, object], grouping_body()["encounter"])
    [ward] = cast(list[dict[str, object]], encounter["stays"])
    return ward


def test_a_hint_asks_for_the_ward_or_date_that_lets_the_added_procedure_count(
    tmp_path: Path,
) -> None:
    from minos.cli.grouping_output import human_output

    ward = _ward()
    two: list[dict[str, object]] = [
        ward,
        {
            **ward,
            **EXCLUDED_WARD,
            "identifier": "icu",
            "admitted_on": "2026-10-03",
            "discharged_on": "2026-10-04",
        },
    ]
    bare: dict[str, object] = {"code": "100.01"}
    placed = {**bare, "stay_id": "ward"}
    dated = {**placed, "performed_on": "2026-10-02"}
    with TestClient(create_app(grouping_bundle(tmp_path, products=True))) as client:
        needs, _, answer = _hint_stay(client, two, None)
        assert needs == [["ward"]]
        assert human_output(answer).splitlines()[-2] == (
            "A01: brakuje jednej procedury z listy A01: 100.01. "
            "Podaj też oddział wykonania tej procedury"
        )
        assert _hint_stay(client, two, None, bare)[1] == ["undetermined"]
        assert _hint_stay(client, two, None, placed)[1] == ["valid"]
        assert _hint_stay(client, [ward], "2026-10-04")[0] == [["date"]]
        assert _hint_stay(client, [ward], "2026-10-04", placed)[1] == ["undetermined"]
        assert _hint_stay(client, [ward], "2026-10-04", dated)[1] == ["valid"]


def test_a_procedure_that_can_never_count_is_not_offered(tmp_path: Path) -> None:
    ward = _ward()
    placed: dict[str, object] = {"code": "100.01", "stay_id": "ward"}
    with TestClient(create_app(grouping_bundle(tmp_path, products=True))) as client:
        assert _hint_stay(client, [ward], "2026-10-01")[0] == []
        assert _hint_stay(client, [ward], "2026-10-01", placed)[1] != ["valid"]
        excluded = {**ward, **EXCLUDED_WARD}
        assert _hint_stay(client, [excluded], None)[0] == []
        assert _hint_stay(client, [excluded], None, placed)[1] != ["valid"]


def test_a_hint_names_its_codes_from_the_dictionaries_in_force(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The titles, not the choice of codes: the synthetic group lists none with a name."""
    from minos.cli.grouping_output import human_output
    from minos.domain.grouper_rules import MissingCodes

    unknown = tuple(f"X{n}" for n in range(10, 20))
    found = (
        MissingCodes("1a", "A01", "procedure", (1,), (), ("A01",)),
        MissingCodes("1a", "A01", "diagnosis", (2,), ("D1",), ("E11.0", *unknown)),
    )

    def hinted(*_: object) -> tuple[tuple[MissingCodes, ...], int]:
        return found, 2

    monkeypatch.setattr("minos.grouper.pipeline.stay_missing_codes", hinted)
    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        answer = cast(
            dict[str, object],
            client.post("/api/v1/group", json=grouping_body()).json(),
        )
    procedure, diagnosis = cast(list[dict[str, object]], answer["missing_codes"])
    [examination] = cast(list[dict[str, str]], procedure["codes"])
    assert (examination["code"], examination["title"].strip()) == (
        "A01",
        "Badanie moczu",
    )
    assert cast(list[object], diagnosis["codes"])[:2] == [
        {"code": "E11.0", "title": "Wariant zerowy"},
        {"code": "X10", "title": None},
    ]
    assert human_output(answer).splitlines()[-4] == (
        "A01: Wystarczy jedno z dwojga: procedura albo rozpoznanie."
    )
    assert human_output(answer).splitlines()[-2] == (
        "A01: brakuje jednego rozpoznania współistniejącego z listy D1: "
        + "E11.0 Wariant zerowy; "
        + "; ".join(unknown[:9])
        + "; i jeszcze 1"
    )


def test_the_command_line_says_either_way_is_enough_once_for_one_group_only() -> None:
    from minos.cli.grouping_output import MISSING_CODE_NOTICE, human_output

    def hint(catalog: str, group: str, kind: str, *lists: str) -> dict[str, object]:
        return {
            "catalog": catalog,
            "group": group,
            "kind": kind,
            "lists": list(lists),
            "codes": [{"code": "X1", "title": None}],
            "needs": [],
        }

    hints = [
        hint("1a", "A01", "procedure", "H1", "H2"),
        hint("1a", "A02", "procedure", "H4"),
        hint("1a", "A02", "diagnosis", "Lista Ogólna"),
        hint("1a", "A03", "diagnosis", "Lista Ogólna", "H8"),
        hint("1b", "A03", "procedure", "H9"),
    ]
    answer: dict[str, object] = {
        "status": "evaluated",
        "dataset_id": "x",
        "missing_codes": hints,
    }

    assert human_output(answer).splitlines()[3:] == [
        "A01: brakuje jednej procedury z listy H1 lub H2: X1",
        "A02: Wystarczy jedno z dwojga: procedura albo rozpoznanie.",
        "A02: brakuje jednej procedury z listy H4: X1",
        "A02: brakuje jednego rozpoznania współistniejącego z listy ogólnej: X1",
        "A03: brakuje jednego rozpoznania współistniejącego z listy ogólnej lub H8: X1",
        "A03: brakuje jednej procedury z listy H9: X1",
        MISSING_CODE_NOTICE,
    ]


def test_code_titles_come_from_the_asked_dictionary_and_leave_out_unknown_codes(
    tmp_path: Path,
) -> None:
    from minos.store.grouper_rules import code_titles
    from minos.store.reference import open_reference_bundle

    with open_reference_bundle(grouping_bundle(tmp_path)) as (connection, _):
        [(release,)] = cast(
            list[tuple[str]],
            connection.execute(
                "SELECT source_release_id FROM concept WHERE lookup_code='E11.0'"
            ).fetchall(),
        )
        found = code_titles(connection, release, {"E11.0", "X99.9"})
        assert code_titles(connection, "icd9-czs-synthetic-v1", {"E11.0"}) == {}
        assert code_titles(connection, release, set()) == {}
    assert found == {"E11.0": "Wariant zerowy"}


def test_a_ward_outside_the_catalog_scopes_warns_and_changes_nothing_else(
    tmp_path: Path,
) -> None:
    """Synthetic A01 is marked for chirurgia ogólna and neurochirurgia only."""

    def answer(department: str) -> tuple[dict[str, object], object]:
        body = grouping_body()
        encounter = cast(dict[str, object], body["encounter"])
        cast(list[dict[str, object]], encounter["stays"])[0]["department"] = department
        found = cast(dict[str, object], client.post("/api/v1/group", json=body).json())
        [group] = [
            g
            for g in cast(list[dict[str, object]], found["groups"])
            if g["group"] == "A01"
        ]
        warnings = group.pop("warnings")
        del found["preparation"]
        return found, warnings

    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        surgery, listed = answer("4500")
        interna, unlisted = answer("4000")
        _, unmapped = answer("4900")
    assert listed == unmapped == []
    assert unlisted == [
        {
            "code": "ward_scope_not_listed",
            "wards": [{"specialty": "4000", "name": "interna (choroby wewnętrzne)"}],
            "message": "Katalog NFZ nie podaje przy tej grupie zakresu oddziału:"
            + " 4000 interna (choroby wewnętrzne). Sprawdź umowę z NFZ.",
        }
    ]
    assert interna == surgery


def test_only_an_answer_without_bound_modifiers_says_they_are_missing(
    tmp_path: Path,
) -> None:
    from dataclasses import replace

    from minos.cli.grouping_output import grouping_answer, human_output
    from minos.domain.grouping_request import GroupingOutcome
    from minos.grouper.pipeline import group_request
    from minos.ingest.grouping_request import parse_grouping_request
    from minos.store.reference import open_reference_bundle

    request = parse_grouping_request(json.dumps(grouping_body()).encode())
    with open_reference_bundle(grouping_bundle(tmp_path)) as (connection, manifest):
        outcome = group_request(connection, manifest.dataset, request)
    assert isinstance(outcome, GroupingOutcome)
    unbound = grouping_answer(manifest, request, outcome)
    bound = grouping_answer(manifest, request, replace(outcome, tariff_bound=True))
    notice = (
        "Minos nie ma modyfikatorów dla dnia 05.10.2026."
        + " To tylko punkty bazowe, nie końcowe."
        + " Według zarządzenia NFZ 102/2026. Nowsze mogą zmienić punkty i zakresy."
    )
    assert (unbound["tariff_notice"], bound["tariff_notice"]) == (notice, None)
    assert notice in human_output(unbound).splitlines()
    assert "Minos nie ma modyfikatorów" not in human_output(bound)
    assert "  Uwaga: Katalog NFZ nie podaje" in human_output(unbound)


@pytest.mark.parametrize(
    ("procedures", "candidates"),
    [(True, {"A01": "invalid"}), (False, {})],
    ids=["every candidate fails", "no candidate"],
)
def test_without_a_qualifying_group_the_notice_names_no_base_points(
    tmp_path: Path, procedures: bool, candidates: dict[str, str]
) -> None:
    body = grouping_body()
    encounter = cast(dict[str, object], body["encounter"])
    cast(dict[str, object], encounter["principal_diagnosis"])["code"] = "A00"
    if not procedures:
        encounter["procedures"] = []
    bundle = grouping_bundle(tmp_path)
    with TestClient(create_app(bundle)) as client:
        response = client.post("/api/v1/group", json=body)
    answer = cast(dict[str, object], response.json())
    printed = subprocess.run(
        [str(Path(sys.executable).with_name("minos")), "group", "--data", str(bundle)],
        input=json.dumps(body),
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    ).stdout.splitlines()
    notice = (
        "Minos nie ma modyfikatorów dla dnia 05.10.2026."
        + " Według zarządzenia NFZ 102/2026. Nowsze mogą zmienić punkty i zakresy."
    )
    groups = cast(list[dict[str, object]], answer["groups"])
    assert {g["group"]: g["status"] for g in groups} == candidates
    assert answer["ranking"] == []
    assert answer["tariff_notice"] == notice
    assert notice in printed


def test_undetermined_candidates_alone_get_a_notice_without_base_points(
    tmp_path: Path,
) -> None:
    from dataclasses import replace

    from minos.cli.grouping_output import grouping_answer
    from minos.domain.grouping_request import GroupingOutcome
    from minos.grouper.pipeline import group_request
    from minos.ingest.grouping_request import parse_grouping_request
    from minos.store.reference import open_reference_bundle

    body = grouping_body()
    encounter = cast(dict[str, object], body["encounter"])
    cast(dict[str, object], encounter["principal_diagnosis"])["code"] = "A00"
    request = parse_grouping_request(json.dumps(body).encode())
    with open_reference_bundle(grouping_bundle(tmp_path)) as (connection, manifest):
        outcome = group_request(connection, manifest.dataset, request)
    assert isinstance(outcome, GroupingOutcome)
    undetermined = replace(
        outcome.result,
        evaluations=tuple(
            replace(evaluation, status="undetermined")
            for evaluation in outcome.result.evaluations
        ),
    )
    answer = grouping_answer(manifest, request, replace(outcome, result=undetermined))
    groups = cast(list[dict[str, object]], answer["groups"])
    assert {g["group"]: g["status"] for g in groups} == {"A01": "undetermined"}
    assert answer["ranking"] == []
    assert answer["tariff_notice"] == (
        "Minos nie ma modyfikatorów dla dnia 05.10.2026."
        + " Według zarządzenia NFZ 102/2026. Nowsze mogą zmienić punkty i zakresy."
    )


def test_the_missing_modifiers_notice_names_the_order_governing_the_date(
    tmp_path: Path,
) -> None:
    from minos.cli.grouping_output import grouping_answer
    from minos.domain.grouping_request import GroupingOutcome
    from minos.grouper.pipeline import group_request
    from minos.ingest.grouping_request import parse_grouping_request
    from minos.store.reference import open_reference_bundle

    request = parse_grouping_request(json.dumps(grouping_body()).encode())
    with open_reference_bundle(grouping_bundle(tmp_path)) as (connection, manifest):
        outcome = group_request(connection, manifest.dataset, request)
    assert isinstance(outcome, GroupingOutcome)
    used = outcome.result.candidates.sources.characteristics_release_id
    [governing] = [
        item for item in manifest.dataset.characteristics if item.release_id == used
    ]
    other = governing.model_copy(
        update={"release_id": "conditions-other", "act_number": "5/2025/DSOZ"}
    )
    consolidated = "46/2026/DSOZ (tekst po zmianach {}/DSOZ)"
    expected = {
        "46/2026/DSOZ": "46/2026",
        consolidated.format("74/2026"): "74/2026",
        consolidated.format("102/2026"): "102/2026",
        "46/2026/DSOZ (tekst jednolity)": None,
        consolidated.format("74/2026/DSOZ, 102/2026"): None,
        None: None,
    }
    named: dict[str | None, str] = {}
    sourced: dict[str | None, object] = {}
    for act_number in expected:
        releases = (
            (other,)
            if act_number is None
            else (
                other,
                governing.model_copy(update={"act_number": act_number}),
                other.model_copy(update={"release_id": "conditions-later"}),
            )
        )
        dataset = manifest.dataset.model_copy(update={"characteristics": releases})
        answer = grouping_answer(
            manifest.model_copy(update={"dataset": dataset}), request, outcome
        )
        named[act_number] = str(answer["tariff_notice"])
        sourced[act_number] = cast(dict[str, object], answer["sources"])["order_number"]
    assert sourced == expected
    base = (
        "Minos nie ma modyfikatorów dla dnia 05.10.2026."
        + " To tylko punkty bazowe, nie końcowe."
    )
    assert named == {
        act_number: base
        if order is None
        else f"{base} Według zarządzenia NFZ {order}."
        + " Nowsze mogą zmienić punkty i zakresy."
        for act_number, order in expected.items()
    }


def test_http_reuses_release_static_inputs_without_changing_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from minos.domain.grouper_candidates import Catalog
    from minos.grouper import pipeline
    from minos.store.grouper_bundle import CharacteristicsGraph, load_graph

    loads: list[str] = []

    def counted(
        connection: sqlite3.Connection,
        release_id: str,
        catalog: Catalog,
        *,
        seconds: float,
    ) -> CharacteristicsGraph:
        loads.append(release_id)
        return load_graph(connection, release_id, catalog, seconds=seconds)

    monkeypatch.setattr(pipeline, "load_graph", counted)
    app = create_app(grouping_bundle(tmp_path))
    with TestClient(app) as client:
        assert cast(pipeline.PreparedSources, app.state.grouping_prepared).warmed.wait(
            10
        )
        loaded = len(loads)
        first = client.post("/api/v1/group", json=grouping_body())
        second = client.post("/api/v1/group", json=grouping_body())
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    # #149: decoding the characteristics graph dominated every request.
    assert loaded >= 1 and len(loads) == loaded


def test_first_request_after_start_uses_warmed_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minos.grouper import pipeline

    def unexpected(*_args: object) -> object:
        raise AssertionError("a request rebuilt release-static inputs")

    app = create_app(grouping_bundle(tmp_path))
    with TestClient(app) as client:
        prepared = cast(pipeline.PreparedSources, app.state.grouping_prepared)
        assert prepared.warmed.wait(10)
        monkeypatch.setattr(pipeline, "load_graph", unexpected)
        monkeypatch.setattr(pipeline, "load_bundle_algorithm", unexpected)
        response = client.post("/api/v1/group", json=grouping_body())
        assert client.get("/readyz").status_code == 200
    assert response.status_code == 200, response.text


def test_dictionaries_offer_named_codes_with_derived_children(tmp_path: Path) -> None:
    from tests.integration.test_jgp_condition_consumers import consumer_bundle

    with TestClient(create_app(grouping_bundle(tmp_path / "with"))) as client:
        response = client.get("/api/v1/grouping/dictionaries")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=300"
        answer = cast(dict[str, dict[str, object]], response.json())
        assert client.get("/api/v1/grouping/dictionaries").json() == answer
    assert {
        name: (answer[name]["eli"], answer[name]["source_url"])
        for name in ("specialties", "discharge_modes")
    } == {
        "specialties": (
            "DU/2019/173",
            "https://api.sejm.gov.pl/eli/acts/DU/2019/173/text.pdf",
        ),
        "discharge_modes": (
            "DU/2025/1588",
            "https://api.sejm.gov.pl/eli/acts/DU/2025/1588/text.pdf",
        ),
    }
    entries = cast(list[dict[str, object]], answer["specialties"]["entries"])
    named = {str(entry["code"]): entry for entry in entries}
    assert named["4000"]["derived"] is False
    # § 9 ust. 4: the children's unit of 4000 is 4001; 4401 is itself odd.
    assert named["4001"] == {**named["4000"], "code": "4001", "derived": True}
    assert "4402" not in named
    assert cast(object, answer["wards"]) == [
        {
            "slug": "interna",
            "name": "interna (choroby wewnętrzne)",
            "specialty": "4000",
        },
        {"slug": "pediatria", "name": "pediatria", "specialty": "4401"},
    ]
    modes = cast(list[dict[str, object]], answer["discharge_modes"]["entries"])
    assert modes == [
        {"code": 1, "name": "zakończenie procesu terapeutycznego lub diagnostycznego"},
        {"code": 9, "name": "zgon pacjenta"},
    ]
    with TestClient(create_app(consumer_bundle(tmp_path / "without"))) as client:
        missing = client.get("/api/v1/grouping/dictionaries")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "dictionaries_unavailable"


def test_warmup_status_reaches_the_configured_api_logger(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from minos.grouper import pipeline

    app = create_app(grouping_bundle(tmp_path))
    with caplog.at_level(logging.INFO, logger="minos.http"), TestClient(app) as client:
        prepared = cast(pipeline.PreparedSources, app.state.grouping_prepared)
        assert prepared.warmed.wait(10)
        # #332: activation moves the edge only once /readyz reports this.
        for _ in range(500):
            if client.get("/readyz").json()["search_warm"] is True:
                break
            time.sleep(0.02)
        else:
            raise AssertionError("search warm-up never finished")
    events = [
        cast(dict[str, object], json.loads(record.getMessage()))
        for record in caplog.records
        if record.name == "minos.http.warmup"
    ]
    # #155: only the `minos.http` hierarchy has a handler in production.
    summaries = [event for event in events if event["event"] == "grouping_warmup"]
    assert len(summaries) == 1
    assert set(summaries[0]) == {
        "event",
        "status",
        "sheets",
        "product_catalogs",
        "duration_ms",
        "attempts",
    }
    assert summaries[0]["status"] == "completed"
    assert summaries[0]["attempts"] == 1
    # Fixed fields only: never a query, code or path.
    searched = [event for event in events if event["event"] == "search_warmup"]
    assert len(searched) == 1
    assert set(searched[0]) == {
        "event",
        "status",
        "items",
        "answered",
        "attempts",
        "duration_ms",
    }
    assert searched[0]["status"] == "completed"
    startup = [
        cast(dict[str, object], json.loads(record.getMessage()))
        for record in caplog.records
        if record.name == "minos.http.startup"
    ]
    assert len(startup) == 1
    assert set(startup[0]) == {"event", "pool_ms", "trees_ms", "conditions_check"}


def _case_variants() -> dict[str, dict[str, object]]:
    def changed(edit: Callable[[dict[str, object]], None]) -> dict[str, object]:
        body = grouping_body()
        edit(cast(dict[str, object], body["encounter"]))
        return body

    return {
        "valid": grouping_body(),
        # Specialty 0010 is excluded only for service code 4, which is unknown here.
        "unresolved_stay": changed(
            lambda e: cast(list[dict[str, object]], e["stays"])[0].__setitem__(
                "department", "0010"
            )
        ),
        "no_procedure": changed(lambda e: e.__setitem__("procedures", [])),
        "unattributed": changed(
            lambda e: e.__setitem__(
                "procedures", [{"code": "100.01", "performed_on": "2026-10-02"}]
            )
        ),
        "unrelated": changed(
            lambda e: e.__setitem__(
                "principal_diagnosis", {"code": "Z00.0", "hospitalization_level": True}
            )
        ),
    }


def test_every_group_outcome_is_explained_by_the_trace_alone(tmp_path: Path) -> None:
    """#36: 'why this group and not X' needs no engine code, for every case."""
    import sqlite3

    from minos.store.grouper_rules import group_titles

    bundle = grouping_bundle(tmp_path)
    unknown_report = grouping_body()
    cast(dict[str, object], unknown_report["encounter"])["product_reporting"] = (
        "unknown"
    )
    with TestClient(create_app(bundle)) as client:
        answers = {
            name: cast(
                dict[str, object], client.post("/api/v1/group", json=body).json()
            )
            for name, body in _case_variants().items()
        }
        unsupported = cast(
            dict[str, object], client.post("/api/v1/group", json=unknown_report).json()
        )
    assert unsupported["status"] == "unsupported_product_report"
    assert any(
        "produkt" in text for text in cast(list[str], unsupported["limitations"])
    )
    for name, answer in answers.items():
        sources = cast(dict[str, object], answer["sources"])
        with sqlite3.connect(f"file:{bundle / 'minos.db'}?mode=ro", uri=True) as db:
            titled = set(
                group_titles(
                    db,
                    str(sources["catalog_release_id"]),
                    date.fromisoformat(str(answer["service_date"])),
                )
            )
            rows = cast(
                list[tuple[str, str]],
                db.execute(
                    "SELECT catalog, code FROM characteristics_group WHERE release_id=?",
                    (str(sources["characteristics_release_id"]),),
                ).fetchall(),
            )
            characterised = set(rows)
        groups = cast(list[dict[str, object]], answer["groups"])
        evaluated = [(str(g["catalog"]), str(g["group"])) for g in groups]
        placed: dict[tuple[str, str], str] = {}
        for entry in cast(list[dict[str, object]], answer["not_evaluated"]):
            for catalog, codes in cast(dict[str, list[str]], entry["groups"]).items():
                for code in codes:
                    assert (catalog, code) not in placed, (name, code)
                    placed[(catalog, code)] = str(entry["reason"])
        underivable = {
            (str(item["catalog"]), str(item["group"]))
            for item in cast(list[dict[str, object]], answer["underivable"])
        }
        answered = set(evaluated) | set(placed) | underivable
        assert answered >= titled | characterised, name
        assert len(set(evaluated)) == len(evaluated) and not set(evaluated) & set(
            placed
        )
        # A placement reason is checked independently of the serializer.
        for key, reason in placed.items():
            assert (reason == "no_characteristics_group") == (key not in characterised)
        for group in groups:
            trace = cast(list[dict[str, object]], group["trace"])
            nodes = {cast(int, event["node"]): event for event in trace}
            consulted: set[int] = set()
            pending = list(cast(list[int], group["roots"]))
            while pending:
                node = pending.pop()
                if node in consulted:
                    continue
                consulted.add(node)
                event = nodes[node]
                # Only executable expressions consult their children.
                if event["kind"] in ("all", "any"):
                    parameters = cast(dict[str, object], event["parameters"])
                    pending.extend(cast(list[int], parameters.get("children", [])))
            assert set(nodes) == consulted, (name, group["group"])
            verdicts = {str(event["verdict"]) for event in trace}
            causes = set(cast(list[str], group["reasons"]))
            if group["status"] == "invalid":
                assert (
                    "not_met" in verdicts
                    or group["routing"] == "not_met"
                    or ("not_in_governing_catalog" in causes)
                ), (name, group["group"])
            elif group["status"] == "undetermined":
                assert (
                    "undetermined" in verdicts or group["routing"] == "undetermined"
                ), (
                    name,
                    group["group"],
                )
            assert len(cast(list[str], group["explanations"])) == len(causes)


def test_trace_preserves_attribution_and_canonical_stay_ordinals(
    tmp_path: Path,
) -> None:
    body = grouping_body()
    encounter = cast(dict[str, object], body["encounter"])
    stays = cast(list[dict[str, object]], encounter["stays"])
    stays.append(
        {
            "identifier": "later",
            "department": "4500",
            "admitted_on": "2026-10-03",
            "discharged_on": "2026-10-05",
        }
    )
    encounter["secondary_diagnoses"] = [{"code": "E11.0", "stay_id": "ward"}]
    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        first = cast(dict[str, object], client.post("/api/v1/group", json=body).json())
        stays.reverse()
        second = cast(dict[str, object], client.post("/api/v1/group", json=body).json())
        assert first == second
        prepared = cast(dict[str, object], first["preparation"])
        assert [
            s["identifier"] for s in cast(list[dict[str, object]], prepared["stays"])
        ] == ["ward", "later"]
        assert (
            cast(list[dict[str, object]], prepared["secondary_diagnoses"])[0]["stay_id"]
            == "ward"
        )
        assert (
            cast(dict[str, object], prepared["principal_diagnosis"])[
                "hospitalization_level"
            ]
            is True
        )


def test_post_privacy_for_valid_invalid_exception_and_url_paths(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minos.http import grouping

    secret = "PRIVATE_ENCOUNTER_SENTINEL"
    with (
        TestClient(create_app(grouping_bundle(tmp_path))) as client,
        caplog.at_level(logging.INFO, logger="minos.http"),
    ):
        assert client.post("/api/v1/group", json=grouping_body()).status_code == 200
        invalid = {**grouping_body(), "patient_name": secret}
        assert client.post("/api/v1/group", json=invalid).status_code == 400
        assert client.post("/api/v1/group", content=secret).status_code == 415
        assert (
            client.post(
                "/api/v1/group?private=" + secret, json=grouping_body()
            ).status_code
            == 400
        )

        def fail(*_args: object) -> bytes:
            raise RuntimeError(secret)

        monkeypatch.setattr(grouping, "evaluate", fail)
        response = client.post("/api/v1/group", json=grouping_body())
        assert response.status_code == 503 and secret not in response.text
    logs = [record.message for record in caplog.records if record.name == "minos.http"]
    assert len(logs) == 5
    assert sum('"phases": null' in message for message in logs) == 2
    for message in logs:
        assert all(
            value not in message
            for value in (secret, "G60.4", "100.01", "2026-10-05", str(tmp_path))
        )
        logged = cast(dict[str, object], json.loads(message))
        assert set(logged) == {
            "request_id",
            "route",
            "method",
            "status_class",
            "status_code",
            "failure_code",
            "duration_ms",
            "result_count",
            "dataset_id",
            "phases",
        }
        phases = cast(dict[str, object] | None, logged["phases"])
        if phases is None:
            # The JSON check and the URL-query guard refuse before admission.
            assert logged["status_code"] in (400, 415)
            continue
        assert phases is not None
        assert set(phases) <= {
            "upload_ms",
            "queue_ms",
            "parse_ms",
            "borrow_ms",
            "evaluate_ms",
            "render_ms",
            "respond_ms",
        }
        assert all(type(value) is int for value in phases.values())
        if logged["status_code"] == 200:
            assert {"evaluate_ms", "render_ms", "respond_ms"} <= set(phases)


@pytest.mark.parametrize(
    "change",
    [
        {"schema_version": True},
        {"schema_version": 2},
        {"reporting_month": "2026-10-02"},
        {"service_date": "2026-09-30"},
        {"declared_modifiers": ["17.1", "17.1"]},
        {"declared_modifiers": ["private input\n"]},
    ],
)
def test_invalid_envelopes_do_not_echo_values(
    tmp_path: Path, change: dict[str, object]
) -> None:
    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        response = client.post("/api/v1/group", json={**grouping_body(), **change})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "invalid_request"


def test_payload_caps_duplicate_keys_and_product_unknowns(tmp_path: Path) -> None:
    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        assert (
            client.post(
                "/api/v1/group",
                content=b" " * (256 * 1024 + 1),
                headers={"Content-Type": "application/json"},
            ).status_code
            == 413
        )
        payload = json.dumps(grouping_body()).replace(
            '"schema_version": 1', '"schema_version": 1, "schema_version": 1'
        )
        assert (
            client.post(
                "/api/v1/group",
                content=payload,
                headers={"Content-Type": "application/json"},
            ).status_code
            == 400
        )
        body = grouping_body()
        cast(dict[str, object], body["encounter"])["product_reporting"] = "unknown"
        answer = cast(dict[str, object], client.post("/api/v1/group", json=body).json())
        assert (
            answer["status"] == "unsupported_product_report" and answer["groups"] == []
        )
        assert client.get("/healthz").status_code == 200


def test_grouping_admission_preserves_search_capacity_and_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minos.grouper.pipeline import PreparedSources
    from minos.http import grouping
    from minos.http.reference import ReferencePool

    started = [Event(), Event()]
    release = Event()
    original = grouping.evaluate

    def held(
        pool: ReferencePool,
        body: bytes,
        prepared: PreparedSources,
        marks: dict[str, float] | None = None,
    ) -> bytes:
        # A real leased worker is busy, rather than a fabricated busy response.
        with pool.borrow():
            position = 0 if not started[0].is_set() else 1
            started[position].set()
            assert release.wait(5)
        return original(pool, body, prepared, marks)

    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        monkeypatch.setattr(grouping, "evaluate", held)
        monkeypatch.setattr(grouping, "EVALUATION_START_SECONDS", 0.2)
        with ThreadPoolExecutor(max_workers=2) as executor:
            try:
                first = executor.submit(
                    client.post, "/api/v1/group", json=grouping_body()
                )
                assert started[0].wait(3)
                second = executor.submit(
                    client.post, "/api/v1/group", json=grouping_body()
                )
                assert started[1].wait(3)
                assert (
                    client.post("/api/v1/group", json=grouping_body()).status_code
                    == 429
                )
                assert client.get("/readyz").status_code == 200
                search = client.post(
                    "/api/v1/search",
                    json={
                        "system": "icd10-pl",
                        "release_id": "icd10-synthetic-v1",
                        "query": "E11.0",
                    },
                )
                assert search.status_code == 200
            finally:
                release.set()
            assert first.result().status_code == second.result().status_code == 200
        monkeypatch.setattr(grouping, "evaluate", original)
        assert client.post("/api/v1/group", json=grouping_body()).status_code == 200


def test_four_people_and_agents_grouping_at_once_are_all_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minos.http import grouping

    release, lock = Event(), Lock()
    original = grouping.evaluate
    active: list[int] = [0]
    seen: list[int] = []
    both = Event()

    def held(*arguments: object) -> bytes:
        with lock:
            active[0] += 1
            seen.append(active[0])
            if active[0] == 2:
                both.set()
        try:
            assert release.wait(5)
            return cast(Callable[..., bytes], original)(*arguments)
        finally:
            with lock:
                active[0] -= 1

    def site() -> bool:
        return client.post("/api/v1/group", json=grouping_body()).status_code == 200

    def agent() -> bool:
        call = {"name": "group_case", "arguments": {"case": case}}
        answer = client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Host": "minoshealth.pl",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call},
        )
        result = cast(dict[str, dict[str, object]], answer.json())["result"]
        return result.get("isError") is not True

    monkeypatch.setattr(grouping, "evaluate", held)
    case = grouping_body()["encounter"]
    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        with ThreadPoolExecutor(max_workers=4) as executor:
            try:
                calls = [executor.submit(call) for call in (site, agent, site, agent)]
                assert both.wait(5)
                # Why: the other two cases have to arrive while both workers are taken.
                time.sleep(0.3)
            finally:
                release.set()
            assert [call.result() for call in calls] == [True] * 4
    assert len(seen) == 4 and max(seen) == 2


def _fixed_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The grouping limits on a clock the test moves, with an instant answer."""
    from minos.http import grouping

    clock = [1000.0]

    def instant(*_arguments: object) -> bytes:
        return b"{}"

    monkeypatch.setattr(grouping, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(grouping, "evaluate", instant)
    return clock


def test_groupings_are_limited_to_a_burst_of_eight_and_six_a_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _fixed_clock(monkeypatch)
    with TestClient(create_app(grouping_bundle(tmp_path))) as client:

        def answered() -> int:
            """Cases answered until the first refusal."""
            for count in range(20):
                response = client.post("/api/v1/group", json=grouping_body())
                if response.status_code != 200:
                    assert response.status_code == 429
                    assert response.json()["error"]["code"] == "busy"
                    return count
            return 20

        assert answered() == 8
        clock[0] += 1
        assert answered() == 6
        clock[0] += 60
        assert answered() == 8


async def _uploads(
    client: httpx.AsyncClient, count: int, resume: asyncio.Event
) -> list[asyncio.Task[httpx.Response]]:
    """`count` uploads the API is reading, held open until `resume`."""
    body = json.dumps(grouping_body()).encode()
    reading: list[int] = []

    async def trickle() -> AsyncIterator[bytes]:
        yield body[:1]
        # Why: the API asks for more only once it has admitted the case.
        reading.append(1)
        _ = await resume.wait()
        yield body[1:]

    tasks = [
        asyncio.create_task(
            client.post(
                "/api/v1/group",
                content=trickle(),
                headers={"Content-Type": "application/json"},
            )
        )
        for _ in range(count)
    ]
    for _ in range(200):
        if len(reading) == count:
            break
        await asyncio.sleep(0.01)
    assert len(reading) == count
    return tasks


def test_twelve_open_uploads_are_the_most_and_leave_room_for_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = _fixed_clock(monkeypatch)
    app = create_app(grouping_bundle(tmp_path))

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            resume = asyncio.Event()
            open_uploads = await _uploads(client, 8, resume)
            clock[0] += 1
            open_uploads += await _uploads(client, 4, resume)
            assert not any(task.done() for task in open_uploads)
            # Why: two tokens are left, so only the places can refuse this one.
            refused = await client.post("/api/v1/group", json=grouping_body())
            assert refused.status_code == 429
            search = await client.post(
                "/api/v1/search",
                json={
                    "system": "icd10-pl",
                    "release_id": "icd10-synthetic-v1",
                    "query": "E11.0",
                },
            )
            assert search.status_code == 200
            resume.set()
            answers = await asyncio.gather(*open_uploads)
            assert [answer.status_code for answer in answers] == [200] * 12
            clock[0] += 60
            again = await client.post("/api/v1/group", json=grouping_body())
            assert again.status_code == 200

    asyncio.run(scenario())


def test_a_case_keeps_its_place_after_its_upload_until_it_is_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minos.http import grouping

    clock = _fixed_clock(monkeypatch)
    release, evaluating = Event(), Semaphore(0)

    def held(*_arguments: object) -> bytes:
        evaluating.release()
        assert release.wait(10)
        return b"{}"

    monkeypatch.setattr(grouping, "evaluate", held)
    # Why: no waiting case may time out and free a place while the test looks.
    monkeypatch.setattr(grouping, "EVALUATION_START_SECONDS", 10.0)
    app = create_app(grouping_bundle(tmp_path))

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            sent = asyncio.Event()
            sent.set()
            uploaded = await _uploads(client, 8, sent)
            clock[0] += 1
            uploaded += await _uploads(client, 4, sent)
            # Why: an evaluation starts only after its body has arrived.
            for _ in range(2):
                assert await asyncio.to_thread(evaluating.acquire, timeout=5)
            # Why: two tokens are left, so only the places can refuse this one.
            extra = asyncio.create_task(
                client.post("/api/v1/group", json=grouping_body())
            )
            done, _ = await asyncio.wait({extra}, timeout=1.0)
            release.set()
            assert done == {extra}
            assert extra.result().status_code == 429
            answers = await asyncio.gather(*uploaded)
            assert [answer.status_code for answer in answers] == [200] * 12

    asyncio.run(scenario())


def test_an_abandoned_case_gives_its_place_and_its_turn_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minos.http import grouping

    clock = _fixed_clock(monkeypatch)
    release = Event()

    def held(*_arguments: object) -> bytes:
        assert release.wait(5)
        return b"{}"

    monkeypatch.setattr(grouping, "evaluate", held)
    app = create_app(grouping_bundle(tmp_path))

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            sent = asyncio.Event()
            sent.set()
            working = await _uploads(client, 2, sent)
            # Why: eighteen cases leave, more than the places, so a lost place shows.
            for _ in range(3):
                clock[0] += 60
                waiting = await _uploads(client, 6, sent)
                await asyncio.sleep(0.05)
                assert not any(task.done() for task in waiting)
                for task in waiting:
                    _ = task.cancel()
                _ = await asyncio.gather(*waiting, return_exceptions=True)
            clock[0] += 60
            last = await _uploads(client, 2, sent)
            release.set()
            answers = await asyncio.gather(*working, *last)
            assert [answer.status_code for answer in answers] == [200] * 4

    asyncio.run(scenario())


def test_a_slow_upload_shortens_the_wait_for_a_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from minos.http import grouping

    release = Event()

    def held(*_arguments: object) -> bytes:
        assert release.wait(10)
        return b"{}"

    monkeypatch.setattr(grouping, "evaluate", held)
    monkeypatch.setattr(grouping, "EVALUATION_START_SECONDS", 1.5)
    app = create_app(grouping_bundle(tmp_path))

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            sent, resume = asyncio.Event(), asyncio.Event()
            sent.set()
            working = await _uploads(client, 2, sent)
            [slow] = await _uploads(client, 1, resume)
            await asyncio.sleep(1.4)
            assert not slow.done()
            resume.set()
            # Why: 0.1 s of the 1.5 s is left; a wait counted from the upload would last 1.5 s.
            done, _ = await asyncio.wait({slow}, timeout=1.0)
            release.set()
            assert done == {slow}
            assert slow.result().status_code == 429
            answers = await asyncio.gather(*working)
            assert [answer.status_code for answer in answers] == [200] * 2

    asyncio.run(scenario())


def test_the_longest_grouping_answers_before_the_edge_gives_up() -> None:
    from minos.grouper.budget import evaluation_budget, seconds_left
    from minos.http.grouping import EVALUATION_START_SECONDS, UPLOAD_SECONDS
    from minos.http.reference import LEASE_WAIT_SECONDS

    edge = (
        Path(__file__).resolve().parents[2] / "scripts/build_validation_edge.py"
    ).read_text()
    timeout = re.search(
        r"location = /api/v1/group \{.*?proxy_read_timeout (\d+)s", edge, re.DOTALL
    )
    assert timeout is not None
    with evaluation_budget():
        evaluation = seconds_left()
    assert evaluation is not None
    longest = EVALUATION_START_SECONDS + LEASE_WAIT_SECONDS + round(evaluation, 1)
    assert longest <= int(timeout[1]) - 0.5
    assert UPLOAD_SECONDS < EVALUATION_START_SECONDS


def test_slow_uploads_do_not_hold_evaluation_workers(tmp_path: Path) -> None:
    app = create_app(grouping_bundle(tmp_path))
    body = json.dumps(grouping_body()).encode()
    headers = {"Content-Type": "application/json"}

    async def scenario() -> list[int]:
        resume = asyncio.Event()

        async def trickle() -> AsyncIterator[bytes]:
            yield body[:1]
            _ = await resume.wait()
            yield body[1:]

        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            slow = [
                asyncio.create_task(
                    client.post("/api/v1/group", content=trickle(), headers=headers)
                )
                for _ in range(2)
            ]
            await asyncio.sleep(0.2)
            fast = await client.post("/api/v1/group", content=body, headers=headers)
            resume.set()
            return [fast.status_code, *[(await task).status_code for task in slow]]

    assert asyncio.run(scenario()) == [200, 200, 200]


def test_evaluation_and_response_limits_return_no_partial_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from functools import partial

    from minos.grouper import pipeline as service
    from minos.grouper.budget import evaluation_budget
    from minos.http import grouping as transport

    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        with monkeypatch.context() as patch:
            patch.setattr(
                service, "evaluation_budget", partial(evaluation_budget, steps=0)
            )
            response = client.post("/api/v1/group", json=grouping_body())
            assert response.status_code == 422
            assert response.json()["error"]["code"] == "evaluation_limit"
            assert "groups" not in response.json()
        with monkeypatch.context() as patch:
            patch.setattr(
                service, "evaluation_budget", partial(evaluation_budget, seconds=0)
            )
            assert client.post("/api/v1/group", json=grouping_body()).status_code == 504
        with monkeypatch.context() as patch:
            patch.setattr(transport, "MAX_GROUPING_RESPONSE_BYTES", 1)
            assert client.post("/api/v1/group", json=grouping_body()).status_code == 422
        assert client.post("/api/v1/group", json=grouping_body()).status_code == 200
