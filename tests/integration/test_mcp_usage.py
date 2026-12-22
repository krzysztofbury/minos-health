import asyncio
import json
import logging
import sqlite3
import threading
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from minos.cli.main import main
from minos.http import app as http_app
from minos.http import mcp_usage
from minos.http.app import application, create_app
from minos.http.mcp import MinosServer
from minos.store.mcp_usage import (
    USAGE_DATABASE,
    UsageCount,
    UsageKey,
    add_usage,
    read_usage,
)
from minos.store.reference import read_artifact_manifest
from scripts.validation_host import USAGE_TARGET
from tests.integration.test_icd11_reference import icd11_bundle

type Json = dict[str, object]
_VERSION = "2025-11-25"
_SECRET = "neuropatia-unikalna"


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return icd11_bundle(tmp_path_factory.mktemp("mcp-usage"))


def _post(client: TestClient, method: str, params: Json) -> Json:
    response = client.post(
        "/mcp",
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": _VERSION,
        },
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )
    return cast(Json, response.json())


def _call(client: TestClient, name: str, arguments: Json) -> Json:
    return _post(client, "tools/call", {"name": name, "arguments": arguments})


def _initialize(client: TestClient) -> None:
    _ = _post(
        client,
        "initialize",
        {
            "protocolVersion": _VERSION,
            "capabilities": {},
            "clientInfo": {"name": _SECRET, "version": "0"},
        },
    )


def _report(
    database: Path, capsys: pytest.CaptureFixture[str], *options: str
) -> list[Json]:
    main(["mcp-usage", "--database", str(database), "--json", *options])
    return cast(list[Json], json.loads(capsys.readouterr().out)["days"])


def test_calls_are_counted_per_day_and_tool_across_restarts(
    bundle: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    database = tmp_path / "usage.sqlite3"
    today = date(2026, 12, 21)
    monkeypatch.setattr(mcp_usage, "today_in_poland", lambda: today)
    with TestClient(create_app(bundle, usage_database=database)) as client:
        _initialize(client)
        _ = _post(client, "tools/list", {})
        _ = _call(client, "get_service_info", {})
        _ = _call(client, "get_code", {"system": "icd10-pl", "code": "ZZZ.9"})
        today = date(2026, 12, 22)
        _ = _call(client, "get_service_info", {})
    # Why: both colours of a switch write the same file while they overlap.
    with (
        TestClient(create_app(bundle, usage_database=database)) as old,
        TestClient(create_app(bundle, usage_database=database)) as new,
    ):
        _ = _call(old, "get_service_info", {})
        _ = _call(new, "get_service_info", {})

    assert _report(database, capsys) == [
        {
            "day": "2026-12-22",
            "sessions": 0,
            "calls": 3,
            "errors": 0,
            "tools": [{"name": "get_service_info", "calls": 3, "errors": 0}],
        },
        {
            "day": "2026-12-21",
            "sessions": 1,
            "calls": 2,
            "errors": 1,
            "tools": [
                {"name": "get_code", "calls": 1, "errors": 1},
                {"name": "get_service_info", "calls": 1, "errors": 0},
            ],
        },
    ]
    assert [day["day"] for day in _report(database, capsys, "--days", "1")] == [
        "2026-12-22"
    ]


def test_nothing_a_caller_sends_reaches_the_file(
    bundle: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "usage.sqlite3"
    with TestClient(create_app(bundle, usage_database=database)) as client:
        _initialize(client)
        _ = _call(client, "search_codes", {"query": _SECRET})
        _ = _call(client, "search_codes", {_SECRET: _SECRET})
        _ = _call(client, _SECRET, {})
        _ = _call(client, _SECRET + "-2", {})

    assert _SECRET.encode() not in database.read_bytes()
    tools = cast(list[Json], _report(database, capsys)[0]["tools"])
    assert {str(tool["name"]) for tool in tools} == {"(unknown)", "search_codes"}
    assert {"name": "(unknown)", "calls": 2, "errors": 2} in tools


def test_a_refused_handshake_is_not_a_session(
    bundle: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "usage.sqlite3"
    with TestClient(create_app(bundle, usage_database=database)) as client:
        assert "error" in _post(client, "initialize", {"capabilities": _SECRET})
        _initialize(client)

    assert _report(database, capsys)[0]["sessions"] == 1


def test_a_discovery_handshake_of_a_newer_client_is_a_session(
    bundle: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "usage.sqlite3"
    version = "2026-07-28"
    with TestClient(create_app(bundle, usage_database=database)) as client:
        response = client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": version,
                "Mcp-Method": "server/discover",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "server/discover",
                "params": {
                    "_meta": {
                        "io.modelcontextprotocol/protocolVersion": version,
                        "io.modelcontextprotocol/clientInfo": {
                            "name": _SECRET,
                            "version": "0",
                        },
                        "io.modelcontextprotocol/clientCapabilities": {},
                    }
                },
            },
        )
        assert "result" in cast(Json, response.json()), response.text

    assert _report(database, capsys)[0]["sessions"] == 1
    assert _SECRET.encode() not in database.read_bytes()


def test_an_unwritable_file_never_fails_a_call_and_counts_are_kept(
    bundle: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(mcp_usage, "FLUSH_SECONDS", 0.01)
    directory = tmp_path / "absent"
    database = directory / "usage.sqlite3"
    failed = "mcp_usage_write_failed"
    with (
        caplog.at_level(logging.WARNING, logger="minos.http"),
        TestClient(create_app(bundle, usage_database=database)) as client,
    ):
        answer = _call(client, "get_service_info", {})
        assert cast(Json, answer["result"])["isError"] is False
        for _ in range(500):
            if failed in caplog.text:
                break
            _ = client.get("/healthz")
        directory.mkdir()

    assert failed in caplog.text
    assert str(tmp_path) not in caplog.text
    assert _report(database, capsys)[0]["calls"] == 1


def test_a_call_during_the_last_periodic_write_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "usage.sqlite3"
    counter = mcp_usage.UsageCounter(database)
    writing, resume = threading.Event(), threading.Event()

    def slow(path: Path, counts: Mapping[UsageKey, UsageCount]) -> None:
        writing.set()
        assert resume.wait(10)
        add_usage(path, counts)

    async def serve() -> None:
        async with counter.running():
            counter.call("get_code", failed=False)
            assert await asyncio.to_thread(writing.wait, 10)
            counter.call("get_code", failed=True)
            _ = asyncio.get_running_loop().call_later(0.05, resume.set)

    monkeypatch.setattr(mcp_usage, "FLUSH_SECONDS", 0.01)
    monkeypatch.setattr(mcp_usage, "add_usage", slow)
    asyncio.run(serve())

    assert [(row.calls, row.errors) for row in read_usage(database, 1)] == [(2, 1)]


def test_a_call_cut_off_before_its_answer_is_an_error(tmp_path: Path) -> None:
    database = tmp_path / "usage.sqlite3"
    server = MinosServer("cut-off")
    counter = mcp_usage.UsageCounter(database)
    server.usage = counter
    server.counted_tools = frozenset({"wait"})

    async def serve() -> None:
        started = asyncio.Event()

        async def wait() -> str:
            started.set()
            _ = await asyncio.Event().wait()
            return "never"

        server.add_tool(wait)
        async with counter.running():
            call = asyncio.create_task(server.call_tool("wait", {}))
            async with asyncio.timeout(10):
                _ = await started.wait()
            _ = call.cancel()
            with pytest.raises(asyncio.CancelledError):
                _ = await call

    asyncio.run(serve())

    assert [(row.name, row.calls, row.errors) for row in read_usage(database, 1)] == [
        ("wait", 1, 1)
    ]


def test_the_production_app_counts_into_the_mounted_directory(
    bundle: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "usage.sqlite3"
    monkeypatch.setattr(http_app, "USAGE_DATABASE", database)
    monkeypatch.setattr(http_app.LOGGER, "handlers", [logging.NullHandler()])
    monkeypatch.setenv("MINOS_REFERENCE_BUNDLE", str(bundle))
    monkeypatch.setenv(
        "MINOS_REFERENCE_DATABASE_SHA256",
        read_artifact_manifest(bundle).database_sha256,
    )
    with TestClient(application()) as client:
        _ = _call(client, "get_service_info", {})

    assert [(row.name, row.calls) for row in read_usage(database, 1)] == [
        ("get_service_info", 1)
    ]
    assert USAGE_DATABASE.parent == Path(USAGE_TARGET)


def test_an_app_without_a_usage_file_still_answers_calls(bundle: Path) -> None:
    with TestClient(create_app(bundle)) as client:
        answer = _call(client, "get_service_info", {})

    assert cast(Json, answer["result"])["isError"] is False


def test_the_report_is_readable_text_by_default(
    bundle: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    database = tmp_path / "usage.sqlite3"
    monkeypatch.setattr(mcp_usage, "today_in_poland", lambda: date(2026, 12, 21))
    with TestClient(create_app(bundle, usage_database=database)) as client:
        _initialize(client)
        _ = _call(client, "get_service_info", {})

    main(["mcp-usage", "--database", str(database)])

    assert capsys.readouterr().out.splitlines() == [
        "2026-12-21  sessions 1  calls 1  errors 0",
        "  get_service_info  calls 1  errors 0",
    ]


@pytest.mark.parametrize("content", [None, b"not a database" * 100])
def test_a_missing_or_foreign_file_is_an_error_not_an_empty_report(
    tmp_path: Path, content: bytes | None, capsys: pytest.CaptureFixture[str]
) -> None:
    database = tmp_path / "usage.sqlite3"
    if content is not None:
        _ = database.write_bytes(content)

    with pytest.raises(SystemExit) as exited:
        main(["mcp-usage", "--database", str(database)])

    assert exited.value.code == 1
    assert str(tmp_path) not in capsys.readouterr().err
    assert database.exists() is (content is not None)


@pytest.mark.parametrize("days", ["0", "-1", "3661", "x"])
def test_the_day_count_is_bounded(tmp_path: Path, days: str) -> None:
    with sqlite3.connect(tmp_path / "usage.sqlite3"):
        pass
    with pytest.raises(SystemExit) as exited:
        main(["mcp-usage", "--database", str(tmp_path / "x"), "--days", days])
    assert exited.value.code == 2
