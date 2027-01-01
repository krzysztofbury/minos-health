"""Fitting codes over HTTP: the characteristics in force, refusals and privacy."""

import asyncio
import json
import logging
import re
import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import cast

import httpx
import pytest
from fastapi.testclient import TestClient

from minos.grouper import fitting
from minos.http import fitting as route
from minos.http.app import create_app
from minos.http.reference import LEASE_WAIT_SECONDS
from minos.store.coded_together import CodedTogether, coded_together
from minos.store.grouper_rules import dictionary_codes
from minos.store.query_budget import DEFAULT_SECONDS
from scripts.build_validation_edge import _routes  # pyright: ignore[reportPrivateUsage]
from tests.fixtures.grouping_interface import grouping_body, grouping_bundle
from tests.fixtures.jgp_acts import acts_dataset, build_acts

ROUTE = "/api/v1/grouping/fitting-codes"
DAY = "2026-10-05"


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    bundle = grouping_bundle(tmp_path_factory.mktemp("fitting"))
    with TestClient(create_app(bundle)) as opened:
        yield opened


@pytest.fixture
def client(served: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # Why: the shared app lets eight questions through at once, and these tests ask more.
    monkeypatch.setattr(route, "FITTINGS_PER_SECOND", 1e9)
    return served


def codes(answer: dict[str, object]) -> list[tuple[object, object]]:
    found = cast(list[dict[str, object]], answer["codes"])
    return [(item["code"], item["title"]) for item in found]


def test_each_half_of_a_stay_offers_the_other(client: TestClient) -> None:
    diagnoses = client.post(ROUTE, json={"service_date": DAY, "procedures": ["100.01"]})
    procedures = client.post(
        ROUTE, json={"service_date": DAY, "principal_diagnosis": "G60.4"}
    )
    assert diagnoses.status_code == procedures.status_code == 200
    assert diagnoses.headers["cache-control"] == "no-store"
    answer = cast(dict[str, object], diagnoses.json())
    assert (answer["schema"], answer["kind"], answer["service_date"]) == (
        "minos.fitting-codes.v2",
        "diagnosis",
        DAY,
    )
    assert codes(answer)[0] == ("E11.0", "Wariant zerowy")
    assert "To nie zalecenie" in cast(str, answer["explanation"])
    assert ("100.01", None) in codes(cast(dict[str, object], procedures.json()))


def test_counted_codes_of_the_dictionary_in_force_lead_the_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    counted = CodedTogether(
        coded_together().source,
        {},
        {"100.01": "Z99.99 900 U99.9 70 E11.2 50", "99.99": "E11.2 30"},
    )
    monkeypatch.setattr(fitting, "coded_together", lambda: counted)
    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        linked, unlinked = (
            cast(
                dict[str, object],
                client.post(
                    ROUTE, json={"service_date": DAY, "procedures": [known]}
                ).json(),
            )
            for known in ("100.01", "99.99")
        )
    found = cast(list[dict[str, object]], linked["codes"])
    assert [(item["code"], item.get("patients")) for item in found][:3] == [
        ("U99.9", 70),
        ("E11.2", 50),
        ("E11.0", None),
    ]
    assert [item["matches"] for item in found][:3] == [0, 0, 1]
    assert found[0]["title"] is not None
    assert len({str(item["code"]) for item in found}) == len(found)
    assert [
        (item["code"], item["matches"], item["specific"], item["patients"])
        for item in cast(list[dict[str, object]], unlinked["codes"])
    ] == [("E11.2", 0, False, 30)]
    assert linked["patients_source"] == {
        "publisher": "Narodowy Fundusz Zdrowia",
        "url": "https://dane.gov.pl/pl/dataset/4896",
        "licence": "CC0 1.0",
        "period_from": "2025-10",
        "period_to": "2026-09",
    }


def test_a_code_with_subcodes_is_not_offered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E11 has subcodes; of procedures, 00.00001 is in the hospital list and A is not.

    The hospital list holds procedures, so it keeps no diagnosis spelled like one, as
    F01 is in the real ones.
    """
    counted = CodedTogether(
        coded_together().source,
        {"E11.0": "A 900 00.00001 70"},
        {"100.01": "E11 900 U99.9 70"},
    )
    conditions = {
        "diagnosis": ("E11", "E11.0", "00.00001"),
        "procedure": ("A", "A01"),
    }

    def rank(*asked: object) -> tuple[fitting.FittingCode, ...]:
        return tuple(
            fitting.FittingCode(code, 1, specific=True)
            for code in conditions[cast(str, asked[1])]
        )

    def longer(connection: sqlite3.Connection, release: str) -> list[str]:
        return [*dictionary_codes(connection, release), "00.000011"]

    monkeypatch.setattr(fitting, "coded_together", lambda: counted)
    monkeypatch.setattr(fitting, "rank_fitting", rank)
    monkeypatch.setattr(fitting, "dictionary_codes", longer)
    asked = (
        {"procedures": ["100.01"]},
        {"procedures": ["99.99"]},
        {"principal_diagnosis": "E11.0"},
    )
    with TestClient(create_app(grouping_bundle(tmp_path))) as client:
        answers = [
            cast(
                dict[str, object],
                client.post(ROUTE, json={"service_date": DAY} | body).json(),
            )
            for body in asked
        ]
    found = [
        [
            (item["code"], item.get("patients"))
            for item in cast(list[dict[str, object]], answer["codes"])
        ]
        for answer in answers
    ]
    assert found == [
        [("U99.9", 70), ("E11.0", None)],
        [("E11.0", None)],
        [("00.00001", 70), ("A01", None)],
    ]


def test_the_service_date_decides_whose_characteristics_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DL01 swaps E11.2 for A37.0 and a later act takes E11.2 back."""
    monkeypatch.setattr("minos.http.fitting.today_in_poland", lambda: date(2026, 5, 2))
    found: dict[str | None, tuple[object, bool]] = {}
    with TestClient(
        create_app(build_acts(tmp_path, acts_dataset(tmp_path)))
    ) as several:
        for day in ("2026-05-31", "2026-07-01", None):
            body = {"procedures": ["100.01"]} | ({"service_date": day} if day else {})
            answer = cast(dict[str, object], several.post(ROUTE, json=body).json())
            offered = {code for code, _ in codes(answer)}
            found[day] = answer["characteristics_release_id"], "A37.0" in offered
        early = several.post(
            ROUTE, json={"service_date": "2026-04-30", "procedures": ["100.01"]}
        )
    assert found == {
        "2026-05-31": ("act-46", False),
        "2026-07-01": ("act-102", True),
        None: ("act-46", False),
    }
    assert early.status_code == 422
    assert "no_ruleset_for_date" in early.text


def test_a_code_no_group_links_gives_an_empty_answer(client: TestClient) -> None:
    answer = client.post(ROUTE, json={"service_date": DAY, "procedures": ["99.99"]})
    assert answer.status_code == 200
    assert answer.json()["codes"] == []


def test_a_long_answer_names_every_fitting_code_with_its_title(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """87.440 fits 3,995 diagnoses; one left out would look unfitting in a search."""
    ranked = tuple(
        fitting.FittingCode(code, 1, specific=False)
        for code in (*(f"X{number:05}" for number in range(5_000)), "E11.0")
    )

    def rank(*_: object) -> tuple[fitting.FittingCode, ...]:
        return ranked

    monkeypatch.setattr(fitting, "rank_fitting", rank)
    asked = client.post(ROUTE, json={"service_date": DAY, "procedures": ["100.01"]})
    answer = codes(cast(dict[str, object], asked.json()))
    assert len(answer) == 5_001
    assert answer[-1] == ("E11.0", "Wariant zerowy")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"procedures": []},
        {"procedures": ["81.512"] * 51},
        {"procedures": ["81.512"], "principal_diagnosis": "M16.1"},
        {"procedures": ["81.512 PRIVATE"]},
        {"principal_diagnosis": "m16.1"},
        {"principal_diagnosis": "M16.1", "patient_name": "PRIVATE"},
        {"principal_diagnosis": "M16.1", "service_date": "30.12.2026"},
    ],
)
def test_a_wrong_body_is_refused_without_an_echo(
    client: TestClient, body: dict[str, object]
) -> None:
    answer = client.post(ROUTE, json=body)
    assert answer.status_code == 400
    assert answer.json()["error"]["code"] == "invalid_request"
    assert "PRIVATE" not in answer.text


def test_the_most_procedures_a_question_may_name_are_answered(
    client: TestClient,
) -> None:
    named = ["100.01", *(f"99.{number}" for number in range(10, 59))]
    answer = client.post(ROUTE, json={"service_date": DAY, "procedures": named})
    text = client.post(ROUTE, content=json.dumps({"procedures": named}))
    large = client.post(ROUTE, json={"procedures": ["1" * 4096]})
    assert len(named) == 50
    assert (answer.status_code, answer.json()["codes"][0]["matches"]) == (200, 1)
    assert (text.status_code, large.status_code) == (415, 413)


def test_no_code_reaches_the_log(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="minos.http"):
        _ = client.post(ROUTE, json={"service_date": DAY, "procedures": ["100.01"]})
        _ = client.post(ROUTE, json={"principal_diagnosis": "G60.4", "extra": 1})
    logs = [record.message for record in caplog.records if record.name == "minos.http"]
    assert [cast(dict[str, object], json.loads(line))["route"] for line in logs] == [
        ROUTE,
        ROUTE,
    ]
    assert not any(code in "".join(logs) for code in ("100.01", "G60.4", DAY))


def test_the_edge_passes_the_route_on_as_a_small_post_only() -> None:
    block = _routes().split(f"location = {ROUTE} {{", 1)[1].split("\n        }\n", 1)[0]
    assert "if ($request_method != POST) { return 405; }" in block
    assert "client_max_body_size 4k;" in block
    assert "proxy_pass http://reference-api:8081;" in block
    assert "error_log /dev/null;" in block


def test_questions_are_limited_to_a_burst_of_eight_and_four_a_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [1000.0]
    monkeypatch.setattr(route, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    with TestClient(create_app(grouping_bundle(tmp_path))) as client:

        def answered() -> int:
            """Questions answered until the first refusal."""
            for count in range(20):
                answer = client.post(
                    ROUTE, json={"service_date": DAY, "procedures": ["100.01"]}
                )
                if answer.status_code != 200:
                    assert answer.status_code == 429
                    assert answer.json()["error"]["code"] == "busy"
                    return count
            return 20

        assert answered() == 8
        clock[0] += 1
        assert answered() == 4
        clock[0] += 60
        assert answered() == 8
        assert client.post("/api/v1/group", json=grouping_body()).status_code == 200


def test_one_question_is_worked_on_at_a_time_and_the_next_waits_its_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, release = Event(), Event()
    left: list[float] = []

    def held(*arguments: object) -> bytes:
        left.append(cast(float, arguments[-1]))
        started.set()
        assert release.wait(10)
        return b"{}"

    monkeypatch.setattr(route, "find_fitting", held)
    app = create_app(grouping_bundle(tmp_path))

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):

            async def ask() -> httpx.Response:
                return await client.post(ROUTE, json={"procedures": ["100.01"]})

            first = asyncio.create_task(ask())
            assert await asyncio.to_thread(started.wait, 5)
            monkeypatch.setattr(route, "FITTING_WAIT_SECONDS", 0.1)
            assert (await ask()).status_code == 429
            monkeypatch.setattr(route, "FITTING_WAIT_SECONDS", 10.0)
            waiting = asyncio.create_task(ask())
            await asyncio.sleep(0.3)
            assert (len(left), waiting.done()) == (1, False)
            release.set()
            answers = await asyncio.gather(first, waiting)
            assert [answer.status_code for answer in answers] == [200, 200]

    asyncio.run(scenario())
    assert left[0] > DEFAULT_SECONDS - 0.1
    assert left[1] <= DEFAULT_SECONDS - 0.2


def test_the_longest_question_answers_before_the_edge_gives_up() -> None:
    block = _routes().split(f"location = {ROUTE} {{", 1)[1]
    timeout = re.search(r"proxy_read_timeout (\d+)s", block)
    assert timeout is not None
    assert route.FITTING_WAIT_SECONDS < DEFAULT_SECONDS
    assert DEFAULT_SECONDS + LEASE_WAIT_SECONDS < int(timeout[1])
