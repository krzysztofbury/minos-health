import json
import logging
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import jsonschema  # type: ignore[import-untyped]
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp.types import CallToolResult

from minos.domain.grouper_rules import MissingCodes
from minos.http import mcp
from minos.http.app import create_app
from minos.http.mcp_docs import EXAMPLES, catalog
from tests.fixtures.grouping_cuts import assert_every_cut_is_named
from tests.fixtures.grouping_interface import grouping_body, grouping_bundle
from tests.integration.test_icd11_reference import icd11_bundle
from tests.integration.test_jgp_condition_consumers import consumer_bundle
from tests.integration.test_source_pages import publish, rsk

type Json = dict[str, object]
_SNAPSHOT = Path(__file__).parents[1] / "golden/mcp-tools.json"
_TOOL_VERBS = ("get_", "search_", "browse_", "map_", "compare_", "group_")
_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "MCP-Protocol-Version": "2025-11-25",
}


def _rpc(client: TestClient, method: str, params: Json | None = None) -> Json:
    response = client.post(
        "/mcp",
        headers=_HEADERS,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )
    assert response.status_code == 200
    return cast(Json, cast(Json, response.json())["result"])


def _call(client: TestClient, name: str, arguments: Json) -> tuple[bool, Json]:
    result = _rpc(client, "tools/call", {"name": name, "arguments": arguments})
    structured = cast(Json, result["structuredContent"])
    text = cast(list[Json], result["content"])[0]["text"]
    assert json.loads(cast(str, text)) == structured
    return bool(result.get("isError")), structured


@pytest.fixture(scope="module")
def reference(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    root = tmp_path_factory.mktemp("mcp")
    public = root / "public"
    _ = publish(public, "RSK", rsk())
    app = create_app(icd11_bundle(root), public_directory=public)
    with TestClient(app) as client:
        yield client


@pytest.fixture(scope="module")
def grouping(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    app = create_app(grouping_bundle(tmp_path_factory.mktemp("mcp-grouping")))
    with TestClient(app) as client:
        yield client


def test_catalog_is_read_only_typed_compact_and_documented(
    reference: TestClient,
) -> None:
    tools = cast(list[Json], _rpc(reference, "tools/list")["tools"])

    names = sorted(cast(str, tool["name"]) for tool in tools)
    assert names == sorted(EXAMPLES)
    # 17.5 KiB on 2026-10-22, 20.1 KiB with parameter descriptions (#266),
    # 19.9 KiB after the description rewrite (#268);
    # a doubling fails here.
    assert len(json.dumps(tools).encode()) < 32 * 1024
    for tool in tools:
        annotations = cast(Json, tool["annotations"])
        assert annotations["readOnlyHint"] is True
        assert annotations["destructiveHint"] is False
        assert tool["outputSchema"]
        assert tool["title"]
        properties = cast(Json, cast(Json, tool["inputSchema"]).get("properties", {}))
        for name, argument in properties.items():
            assert cast(Json, argument).get("description"), (tool["name"], name)
        assert '"title"' not in json.dumps(tool["inputSchema"])
        jsonschema.validate(
            EXAMPLES[cast(str, tool["name"])], cast(Json, tool["inputSchema"])
        )
    assert sorted(tool.name for tool in catalog()) == names
    for tool in tools:
        description = cast(str, tool["description"])
        mentioned: set[str] = set(re.findall(r"\b[a-z]+(?:_[a-z0-9]+)+\b", description))
        siblings = {name for name in mentioned if name.startswith(_TOOL_VERBS)}
        assert siblings - {tool["name"]}, tool["name"]
        assert siblings <= set(names), (tool["name"], siblings - set(names))


def test_served_tool_definitions_match_the_reviewed_snapshot(
    reference: TestClient,
) -> None:
    # Names, descriptions, schemas and annotations are what agents and
    # directories such as Glama score (#268); every change is reviewed here.
    # After a deliberate change: MINOS_UPDATE_MCP_SNAPSHOT=1 uv run pytest -k snapshot
    tools = sorted(
        cast(list[Json], _rpc(reference, "tools/list")["tools"]),
        key=lambda tool: cast(str, tool["name"]),
    )
    served = json.dumps(tools, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if os.environ.get("MINOS_UPDATE_MCP_SNAPSHOT") == "1":
        _ = _SNAPSHOT.write_text(served, encoding="utf-8")
    assert served == _SNAPSHOT.read_text(encoding="utf-8")


def test_the_registry_listing_names_this_server(reference: TestClient) -> None:
    listing = cast(Json, json.loads(Path("server.json").read_text()))
    info = cast(
        Json,
        _rpc(
            reference,
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0"},
            },
        )["serverInfo"],
    )

    assert listing["remotes"] == [
        {"type": "streamable-http", "url": mcp.SITE + mcp.MCP_PATH}
    ]
    assert listing["websiteUrl"] == info["websiteUrl"] == mcp.SITE + mcp.DOCS_PATH
    assert listing["title"] == info["title"]
    assert listing["version"] == info["version"]
    assert listing["icons"] == info["icons"]
    # /dla-agentow names the listing that registry clients search for.
    page = Path("apps/web/site/pages/agents.html").read_text()
    assert cast(str, listing["name"]) in page


def test_terminology_tools_answer_like_the_pages(reference: TestClient) -> None:
    _, found = _call(
        reference,
        "search_codes",
        {"query": "termin indeksu", "systems": ["icd11-pl", "icd10-pl"]},
    )
    _, icd11 = _call(reference, "get_code", {"system": "icd11-pl", "code": "1A00"})
    _, icd10 = _call(reference, "get_code", {"system": "icd10-pl", "code": "E11.0"})
    _, mapped = _call(
        reference, "map_icd10_icd11", {"code": "E11.0", "direction": "to_icd11"}
    )
    _, top = _call(reference, "browse_codes", {"system": "icd11-pl"})
    _, chapter = _call(
        reference, "browse_codes", {"system": "icd11-pl", "parent": "01"}
    )

    systems = cast(list[Json], found["systems"])
    assert [cast(list[Json], item["results"])[0]["code"] for item in systems[:1]] == [
        "1A00"
    ]
    assert cast(dict[str, str], icd11["attributes"])["uri"].endswith("/mms/3")
    assert cast(Json, icd11["notes"])["term"] == {
        "count": 1,
        "items": ["syntetyczny termin indeksu"],
    }
    assert icd11["jgp_lists"] is None
    assert icd10["jgp_lists"] is not None
    assert [row["icd11_code"] for row in cast(list[Json], mapped["rows"])] == [
        "1A00&XN0",
        "1A00&XN0",
    ]
    assert [child["code"] for child in cast(list[Json], top["children"])] == ["01"]
    # An ICD-11 block is a level with a node id but no code.
    block = cast(list[Json], chapter["children"])[0]
    assert (block["code"], block["title"], block["has_children"]) == (
        None,
        "Syntetyczny blok",
        True,
    )
    _, inside = _call(
        reference, "browse_codes", {"system": "icd11-pl", "node": block["node"]}
    )
    assert [child["code"] for child in cast(list[Json], inside["children"])] == [
        "1A00",
        "1A01",
    ]


def test_jgp_tools_cover_groups_lists_sections_and_dates(reference: TestClient) -> None:
    error, group = _call(
        reference, "get_jgp_group", {"code": "A01", "service_date": "2026-07-15"}
    )
    _, sections = _call(reference, "browse_jgp_catalog", {"service_date": "2026-07-15"})
    _, same = _call(
        reference,
        "compare_jgp_group",
        {"code": "A01", "before_date": "2026-07-15", "after_date": "2026-08-15"},
    )
    uncovered, before_catalogs = _call(
        reference,
        "compare_jgp_group",
        {"code": "A01", "before_date": "2026-05-15", "after_date": "2026-07-15"},
    )

    assert not error
    assert cast(Json, group["group"])["code"] == "A01"
    assert sections["sections"]
    assert same["changed"] == []
    assert cast(Json, same["before"])["release_id"] == "jgp-catalog-synthetic"
    assert (uncovered, before_catalogs) == (
        True,
        {"error": {"code": "NO_RELEASE_FOR_DATE"}},
    )


def test_group_case_summary_drops_traces_that_detail_keeps(
    grouping: TestClient,
) -> None:
    body = grouping_body()
    case = cast(Json, body["encounter"])

    _, short = _call(grouping, "group_case", {"case": case})
    _, full = _call(grouping, "group_case", {"case": case, "detail": "trace"})
    _, dictionaries = _call(grouping, "get_case_dictionaries", {})

    assert short["status"] == full["status"] == "evaluated"
    assert short["service_date"] == "2026-10-05"
    assert all("trace" not in group for group in cast(list[Json], short["groups"]))
    assert any("trace" in group for group in cast(list[Json], full["groups"]))
    assert "Minos nie ma modyfikatorów dla dnia 05.10.2026." in str(
        short["tariff_notice"]
    )
    warned = {
        str(group["group"]): [
            item["code"] for item in cast(list[Json], group["warnings"])
        ]
        for group in cast(list[Json], short["groups"])
    }
    assert warned["A01"] == ["ward_scope_not_listed"]
    unmatched = {**case, "principal_diagnosis": {"code": "A00"}}
    _, none_qualifies = _call(grouping, "group_case", {"case": unmatched})
    assert none_qualifies["ranking"] == []
    assert none_qualifies["tariff_notice"] == (
        "Minos nie ma modyfikatorów dla dnia 05.10.2026."
        + " Według zarządzenia NFZ 102/2026. Nowsze mogą zmienić punkty i zakresy."
    )
    assert dictionaries["hospitalization_types"] == [
        "hospitalization",
        "planned",
        "one_day",
    ]
    ward_codes = [
        str(item["code"])
        for item in cast(list[Json], cast(Json, dictionaries["specialties"])["entries"])
    ]
    assert ward_codes and all(code.startswith("4") for code in ward_codes)
    assert dictionaries["everyday_wards"] == [
        {"name": "interna (choroby wewnętrzne)", "specialty": "4000"},
        {"name": "pediatria", "specialty": "4401"},
    ]
    assert [
        cast(Json, dictionaries[name])["eli"]
        for name in ("specialties", "discharge_modes")
    ] == ["DU/2019/173", "DU/2025/1588"]


def test_a_comparison_names_a_list_without_a_name_by_its_system_alone(
    tmp_path: Path,
) -> None:
    with TestClient(create_app(consumer_bundle(tmp_path, unnamed_list=True))) as client:
        _, same = _call(
            client,
            "compare_jgp_group",
            {"code": "A01", "before_date": "2026-07-15", "after_date": "2026-08-15"},
        )
    assert cast(Json, same["before"])["condition_lists"] == [
        "icd10-pl",
        "icd9-pl A01",
    ]


def test_source_status_summarises_the_published_projection(
    reference: TestClient,
) -> None:
    error, status = _call(reference, "get_source_status", {"source": "rsk"})
    missing, unavailable = _call(reference, "get_source_status", {"source": "baw"})

    assert not error
    assert status["items"]
    assert (missing, unavailable) == (True, {"error": {"code": "UNAVAILABLE"}})


@pytest.mark.parametrize(
    "name,arguments,code",
    [
        ("get_code", {"system": "icd10-pl", "code": "ZZZ.9"}, "NOT_FOUND"),
        ("get_code", {"system": "icd10-pl", "code": "bad code"}, "INVALID_INPUT"),
        ("search_codes", {"query": ""}, "INVALID_INPUT"),
        (
            "browse_codes",
            {"system": "icd11-pl", "parent": "01", "node": 1},
            "INVALID_INPUT",
        ),
        ("group_case", {"case": {"admitted_on": "x"}}, "INVALID_INPUT"),
    ],
)
def test_failures_are_closed_codes_without_input(
    reference: TestClient, name: str, arguments: Json, code: str
) -> None:
    error, payload = _call(reference, name, arguments)

    assert (error, payload) == (True, {"error": {"code": code}})


def test_get_code_compacts_a_long_listing_instead_of_failing(
    grouping: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    arguments: Json = {
        "system": "icd10-pl",
        "code": "E11.0",
        "service_date": "2026-07-01",
    }
    _, whole = _call(grouping, "get_code", arguments)
    listing = cast(Json, whole["jgp_lists"])
    assert "compact" not in listing
    monkeypatch.setattr(mcp, "MAX_JGP_LIST_BYTES", 1)

    error, answer = _call(grouping, "get_code", arguments)

    compact = cast(Json, answer["jgp_lists"])
    assert error is False
    assert compact["compact"] is True
    assert "get_jgp_group" in cast(str, compact["compact_note"])
    catalogs = cast(list[Json], compact["catalogs"])
    assert catalogs and all(
        "conditions" not in group
        for catalog in catalogs
        for group in cast(list[Json], catalog["groups"])
    )


def test_a_result_over_the_bound_is_limit_not_a_cut(
    reference: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcp, "MAX_RESULT_BYTES", 512)

    error, payload = _call(reference, "get_service_info", {})

    assert (error, payload) == (True, {"error": {"code": "LIMIT"}})


def _hinted(monkeypatch: pytest.MonkeyPatch, *hints: MissingCodes) -> None:
    def found(*_: object) -> tuple[tuple[MissingCodes, ...], int]:
        return hints, len(hints)

    monkeypatch.setattr("minos.grouper.pipeline.stay_missing_codes", found)
    # Why: the shared app lets eight groupings through at once, and these tests make more.
    monkeypatch.setattr("minos.http.grouping.GROUPINGS_PER_SECOND", 1e9)


_SHORT_HINT = MissingCodes("1a", "A01", "procedure", (1,), ("A01",), ("A01",))
_LONG_HINT = MissingCodes(
    "1a", "A02", "diagnosis", (2,), ("Lista Ogólna",), tuple(map(str, range(5000)))
)


def _trace(client: TestClient) -> tuple[bool, Json]:
    case = cast(Json, grouping_body()["encounter"])
    return _call(client, "group_case", {"case": case, "detail": "trace"})


def test_a_long_hint_list_is_left_out_of_a_trace_instead_of_failing(
    grouping: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hinted(monkeypatch, _SHORT_HINT, _LONG_HINT)

    error, answer = _trace(grouping)

    short, long = cast(list[Json], answer["missing_codes"])
    assert not error
    assert cast(list[Json], short["codes"])[0]["code"] == "A01"
    assert "codes_omitted" not in short
    assert (long["group"], long["lists"], long["codes"], long["codes_omitted"]) == (
        "A02",
        ["Lista Ogólna"],
        [],
        5000,
    )
    assert answer["missing_codes_total"] == 2
    assert any("trace" in group for group in cast(list[Json], answer["groups"]))

    monkeypatch.setattr(mcp, "MAX_RESULT_BYTES", 1 << 24)
    _, whole = _trace(grouping)
    kept = cast(list[Json], whole["missing_codes"])[1]
    assert len(cast(list[Json], kept["codes"])) == 5000
    assert "codes_omitted" not in kept


def _api_answer(client: TestClient) -> Json:
    return cast(Json, client.post("/api/v1/group", json=grouping_body()).json())


def _bytes_of(client: TestClient, detail: str) -> int:
    case = cast(Json, grouping_body()["encounter"])
    answered = _rpc(
        client,
        "tools/call",
        {"name": "group_case", "arguments": {"case": case, "detail": detail}},
    )
    return len(
        CallToolResult.model_validate(answered).model_dump_json(by_alias=True).encode()
    )


@pytest.mark.parametrize("detail", ["summary", "trace"])
def test_a_grouping_over_the_bound_names_what_it_leaves_out(
    grouping: TestClient, monkeypatch: pytest.MonkeyPatch, detail: str
) -> None:
    _hinted(monkeypatch)
    case = cast(Json, grouping_body()["encounter"])
    arguments: Json = {"case": case, "detail": detail}
    _, whole = _call(grouping, "group_case", arguments)
    bare = _bytes_of(grouping, detail)
    monkeypatch.setattr(mcp, "MAX_RESULT_BYTES", bare)
    assert _call(grouping, "group_case", arguments) == (False, whole)
    monkeypatch.setattr(mcp, "MAX_RESULT_BYTES", bare - 1)

    error, answer = _call(grouping, "group_case", arguments)

    assert not error
    assert "omitted_note" in answer
    assert answer != whole
    assert _bytes_of(grouping, detail) <= bare - 1
    assert answer.pop("notice") == whole.pop("notice")
    assert_every_cut_is_named(answer, whole)


def test_a_hint_never_makes_a_trace_that_fits_without_it_a_limit(
    grouping: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hinted(monkeypatch)
    bare = _bytes_of(grouping, "trace")
    _hinted(monkeypatch, _SHORT_HINT, _LONG_HINT)
    api = _api_answer(grouping)
    monkeypatch.setattr(mcp, "MAX_RESULT_BYTES", bare + 100)

    error, answer = _trace(grouping)

    assert not error
    short, long = cast(list[Json], answer["missing_codes"])
    assert cast(list[Json], short["codes"])[0]["code"] == "A01"
    assert long["codes_omitted"] == 5000
    assert answer.pop("notice")
    assert_every_cut_is_named(answer, api)
    monkeypatch.setattr(mcp, "MAX_RESULT_BYTES", 512)
    assert _trace(grouping) == (True, {"error": {"code": "LIMIT"}})


def test_only_a_grouping_leaves_parts_out(
    reference: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    arguments: Json = {"catalog": "1a", "section": 1, "service_date": "2026-07-15"}
    _, section = _call(reference, "browse_jgp_catalog", arguments)
    assert section["groups"]
    monkeypatch.setattr(mcp, "MAX_RESULT_BYTES", len(json.dumps(section)) * 2 - 1)

    error, payload = _call(reference, "browse_jgp_catalog", arguments)

    assert (error, payload) == (True, {"error": {"code": "LIMIT"}})


def test_logs_never_carry_tool_arguments(
    grouping: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    case = cast(Json, grouping_body()["encounter"])
    with caplog.at_level(logging.DEBUG):
        _ = _call(grouping, "group_case", {"case": case})
        _ = _call(grouping, "search_codes", {"query": "neuropatia unikalna"})
        # A code argument travels in the in-process request URL (#220).
        _ = _call(grouping, "get_code", {"system": "icd10-pl", "code": "Y35.7"})

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "G60.4" not in logged
    assert "neuropatia" not in logged
    assert "Y35.7" not in logged


def test_the_server_leaves_root_logging_alone() -> None:
    # The SDK's basicConfig is a no-op while pytest's handlers sit on the root.
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    root.handlers.clear()
    try:
        _ = catalog()

        assert (root.handlers, root.level) == ([], level)
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)


def test_resources_and_prompts_are_listed(reference: TestClient) -> None:
    resources = cast(list[Json], _rpc(reference, "resources/list")["resources"])
    prompts = cast(list[Json], _rpc(reference, "prompts/list")["prompts"])
    about = cast(
        list[Json],
        _rpc(reference, "resources/read", {"uri": "minos://about"})["contents"],
    )

    assert {item["uri"] for item in resources} == {"minos://about", "minos://releases"}
    assert {item["name"] for item in prompts} == {
        "code-hospital-stay",
        "explain-jgp-group",
    }
    assert "Nothing a caller sends is stored" in cast(str, about[0]["text"])


def test_the_server_never_calls_minos_noncommercial(reference: TestClient) -> None:
    client = {"name": "test", "version": "1"}
    hello = _rpc(
        reference,
        "initialize",
        {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": client},
    )
    about = _rpc(reference, "resources/read", {"uri": "minos://about"})
    listings = {
        name: _rpc(reference, name)
        for name in (
            "tools/list",
            "resources/list",
            "resources/templates/list",
            "prompts/list",
        )
    }
    prompts = [
        _rpc(
            reference,
            "prompts/get",
            {
                "name": prompt["name"],
                "arguments": {
                    argument["name"]: "A01"
                    for argument in cast(list[Json], prompt.get("arguments", []))
                },
            },
        )
        for prompt in cast(list[Json], listings["prompts/list"]["prompts"])
    ]
    served = [hello, about, *listings.values(), *prompts]
    wording = re.compile(r"niekomerc|non.?commercial", re.IGNORECASE)

    assert prompts
    assert wording.search(json.dumps(served, ensure_ascii=False)) is None


def test_icd9_codes_resolve_in_the_hierarchy_the_tree_browses(
    reference: TestClient,
) -> None:
    # ICD-9 trees browse the NFZ workbook's hierarchy, numbered apart from the
    # CZS concepts; get_code answered with another code's node (#242).
    from minos.http.app import Tree
    from minos.http.reference import ReferencePool
    from minos.store.tree import all_codes

    app = cast(FastAPI, reference.app)
    pool = cast(ReferencePool, app.state.pool)
    trees = cast(dict[str, Tree], app.state.trees)
    icd9 = next(tree for tree in trees.values() if tree.system == "icd9-pl")
    assert icd9.hierarchy.supporting
    with pool.borrow() as lease:
        codes = all_codes(lease.connection, icd9.hierarchy)
    assert {"A", "AA"} <= set(codes)  # their concept and tree numbers differ
    release = next(key for key, tree in trees.items() if tree is icd9)
    # get_code serves codes with a CZS concept; workbook-only rows are not codes.
    served = [
        code
        for code in codes
        if reference.get(f"/api/v1/concepts/icd9-pl/{release}/{code}").status_code
        == 200
    ]
    assert {"A", "AA"} <= set(served)
    for code in served:
        failed, detail = _call(
            reference, "get_code", {"system": "icd9-pl", "code": code}
        )
        assert not failed, code
        assert detail["code"] == code
    failed, listing = _call(
        reference, "browse_codes", {"system": "icd9-pl", "parent": "A"}
    )
    assert not failed
    assert cast(Json, listing["parent"])["code"] == "A"
    children = [child["code"] for child in cast(list[Json], listing["children"])]
    assert children and all(str(child).startswith("A") for child in children)


def _real_stay(
    principal: str, procedures: tuple[str, ...] = (), department: str = "4000"
) -> Json:
    days: Json = {"admitted_on": "2026-12-10", "discharged_on": "2026-12-15"}
    return {
        **days,
        "hospitalization_type": "hospitalization",
        "age_completed_years": 66,
        "principal_diagnosis": {"code": principal, "hospitalization_level": True},
        "stays": [{**days, "identifier": "s1", "department": department}],
        "procedures": [
            {"code": code, "performed_on": "2026-12-12", "stay_id": "s1"}
            for code in procedures
        ],
        "product_reporting": "complete",
    }


@pytest.mark.jgp_live
@pytest.mark.parametrize(
    "case",
    [
        _real_stay("M16.1", ("81.512",), "4580"),
        _real_stay("E10.6"),
        _real_stay("N18.8", ("39.951",), "4130"),
        _real_stay("T84.1", ("81.581", "82.22", "86.71", "83.43"), "4580"),
        _real_stay("C18.7", ("45.74",), "4500"),
    ],
    ids=["M16.1", "E10.6", "N18.8", "T84.1", "C18.7"],
)
def test_an_ordinary_real_stay_gets_a_trace_under_the_limit(case: Json) -> None:
    bundle = os.environ.get("MINOS_GROUPER_BUNDLE")
    if not bundle:
        pytest.skip("real pinned conditions bundle opt-in is not configured")
    with TestClient(create_app(Path(bundle))) as client:
        api = cast(
            Json,
            client.post(
                "/api/v1/group",
                json={
                    "schema_version": 1,
                    "encounter": case,
                    "service_date": "2026-12-15",
                    "reporting_month": "2026-12-01",
                    "declared_modifiers": [],
                },
            ).json(),
        )
        result = _rpc(
            client,
            "tools/call",
            {"name": "group_case", "arguments": {"case": case, "detail": "trace"}},
        )

    assert not result.get("isError"), result["structuredContent"]
    encoded = CallToolResult.model_validate(result).model_dump_json(by_alias=True)
    assert len(encoded.encode()) <= 256 * 1024
    answer = cast(Json, result["structuredContent"])
    assert answer.pop("notice")
    assert_every_cut_is_named(answer, api)
    groups = cast(list[Json], answer["groups"])
    assert any(group["trace"] for group in groups)
    hinted = {hint["group"] for hint in cast(list[Json], api["missing_codes"])}
    decided = {group["group"] for group in cast(list[Json], api["ranking"])} | hinted
    assert all(group["trace"] for group in groups if group["group"] in decided)
    if cast(Json, case["principal_diagnosis"])["code"] == "M16.1":
        h13 = next(
            hint
            for hint in cast(list[Json], answer["missing_codes"])
            if hint["group"] == "H13"
        )
        assert [code["code"] for code in cast(list[Json], h13["codes"])] == [
            f"00.78{digit}" for digit in range(1, 6)
        ]
