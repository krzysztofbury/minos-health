import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import cast, final, override

import pytest

from scripts import measure_api_load
from scripts.measure_api_load import (
    GROUPING_KINDS,
    Sample,
    Step,
    mcp_steps,
    page_error,
    people,
    phase,
    workload,
)

RELEASES: dict[str, object] = {
    "dataset_id": "d",
    "releases": [
        {"system": "icd10-pl", "release_id": "icd10-r"},
        {"system": "icd9-pl", "release_id": "icd9-r"},
    ],
}


class Handler(BaseHTTPRequestHandler):
    def _answer(self, status: int, body: object) -> None:
        content = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        _ = self.wfile.write(content)

    def do_GET(self) -> None:
        if self.path.startswith("/api/v1/concepts/"):
            self._answer(503, {"api": 1, "error": {"code": "unavailable"}})
        elif self.path.startswith("/api/v1/tree/"):
            self._answer(504, {"api": 1, "error": {"code": "query_timeout"}})
        else:
            self._answer(200, {"api": 1})

    def do_POST(self) -> None:
        _ = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/api/v1/group":
            self._answer(429, {"api": 1, "error": {"code": "busy"}})
        elif self.path == "/mcp":
            self._answer(
                200,
                {
                    "result": {
                        "isError": True,
                        "structuredContent": {"error": {"code": "BUSY"}},
                    }
                },
            )
        else:
            self._answer(200, {"api": 1, "results": []})

    @override
    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def base() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def kinds(result: dict[str, object]) -> dict[str, dict[str, object]]:
    return cast(dict[str, dict[str, object]], result["kinds"])


def test_reports_closed_codes_and_no_request_content(base: str) -> None:
    steps = workload(RELEASES) + mcp_steps()

    result = phase(
        base, steps, 2, len(steps) * 2, stop_on_error=False, distinct_clients=True
    )

    measured = kinds(result)
    assert measured["group"]["errors"] == {"busy": 2}
    assert measured["mcp_group_case"]["errors"] == {"BUSY": 2}
    assert measured["concept"]["statuses"] == {"503": 2}
    assert measured["search"]["errors"] == {}
    # Failed requests do not count towards latency percentiles.
    assert measured["group"]["p95_ms"] is None
    report = json.dumps(result)
    for secret in ("zapalenie", "J18.9", "K40.9", "icd10-r", "198.51.100"):
        assert secret not in report


def test_four_people_group_on_the_site_and_through_mcp_beside_others(
    base: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(measure_api_load, "PERSON_SPACING_S", 0.2)

    result = people(base, workload(RELEASES) + mcp_steps(), seconds=0.5)

    measured = kinds(result)
    site, agents = measured["group"], measured["mcp_group_case"]
    # Why: in 0.5 s the pace leaves room for 3, 3, 2 and 2 cases, however fast the answers.
    assert 4 <= cast(int, site["count"]) + cast(int, agents["count"]) <= 10
    assert site["errors"] == {"busy": site["count"]}
    assert agents["errors"] == {"BUSY": agents["count"]}
    assert {"search", "concept", "jgp_group", "mcp_search_codes"} <= set(measured)
    # Why: at that pace the other four would send at most 12, and nothing holds them back.
    others = [item for kind, item in measured.items() if kind not in GROUPING_KINDS]
    assert sum(cast(int, item["count"]) for item in others) > 12


def test_a_public_phase_stops_at_the_first_server_error(base: str) -> None:
    concept = Step("concept", "/api/v1/concepts/icd10-pl/r/J18.9")
    search = Step("search", "/api/v1/search", {"query": "x"})

    result = phase(
        base, [search, concept], 1, 40, stop_on_error=True, distinct_clients=False
    )

    assert result["stopped_early"] is True
    assert cast(int, result["requests"]) < 40


def test_a_closed_deadline_answer_does_not_stop_a_public_phase(base: str) -> None:
    tree = Step("tree", "/api/v1/tree/icd10-r/A00")
    search = Step("search", "/api/v1/search", {"query": "x"})

    result = phase(
        base, [tree, search], 1, 10, stop_on_error=True, distinct_clients=False
    )

    assert result["stopped_early"] is False
    assert kinds(result)["tree"]["errors"] == {"query_timeout": 5}


def test_public_runs_require_https() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        _ = measure_api_load.public("http://minoshealth.pl")


@final
class Edge:
    """Answers cases from one address until more than `limit` arrive within a window."""

    def __init__(self, limit: int, window: float, refusal: str = "http_429") -> None:
        self.limit = limit
        self.window = window
        self.refusal = refusal
        self.seen: list[float] = []
        self.lock = threading.Lock()

    def send(self, _base: str, step: Step, client: str) -> Sample:
        assert (step.kind, client) == ("group", "")
        with self.lock:
            now = time.monotonic()
            self.seen.append(now)
            recent = sum(at > now - self.window for at in self.seen)
        refused = recent > self.limit
        time.sleep(0.002)
        return Sample(
            "group", 429 if refused else 200, 2.0, self.refusal if refused else None
        )


def address_run(
    monkeypatch: pytest.MonkeyPatch, edge: Edge
) -> tuple[dict[str, object], int, int]:
    monkeypatch.setattr(measure_api_load, "PAGE_SPACING_S", 0.2)
    monkeypatch.setattr(measure_api_load, "FLOOD_SPACING_S", 0.01)
    monkeypatch.setattr(measure_api_load, "send", edge.send)
    result = measure_api_load.address("https://edge.test", seconds=0.7, pause=0.5)
    counts = [
        cast(int, kinds(cast(dict[str, object], result[name]))["group"]["count"])
        for name in ("people", "flood")
    ]
    return result, counts[0], counts[1]


def test_one_address_serves_four_people_and_refuses_a_flood(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, people_sent, flood_sent = address_run(monkeypatch, Edge(20, 0.4))

    assert result["people_answered"] is True
    assert result["flood_refused_by_edge"] is True
    # Why: the pace leaves room for at most 4 cases a person in 0.7 s, however fast the answers.
    assert 8 <= people_sent <= 16
    assert flood_sent in (21, 22)


def test_people_refused_at_one_address_stop_asking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, people_sent, _ = address_run(monkeypatch, Edge(3, 60))

    assert result["people_answered"] is False
    assert people_sent <= 7


def test_a_flood_without_an_edge_limit_ends_and_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _, flood_sent = address_run(monkeypatch, Edge(10_000, 1))

    assert result["flood_refused_by_edge"] is False
    assert flood_sent == measure_api_load.FLOOD_LIMIT


def test_the_api_own_refusal_is_not_the_edge_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _, _ = address_run(monkeypatch, Edge(20, 0.4, refusal="busy"))

    assert result["flood_refused_by_edge"] is False


def test_an_address_run_requires_https() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        _ = measure_api_load.address("http://minoshealth.pl")


def test_a_page_failure_names_who_answered() -> None:
    assert page_error(200, b"") is None
    assert page_error(429, b"") == "busy"
    assert page_error(504, b'<p class="not-found-code">504</p>') == "query_timeout"
    assert page_error(504, b"<h1>Serwis niedostepny</h1>") == "edge_504"
