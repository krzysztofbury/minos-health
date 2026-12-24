import copy
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest

from minos.domain.source_flow import PUBLISHERS, WATCHERS, flow_edges
from minos.domain.source_status import build_status_projection
from minos.http.source_flow_graph import layouts
from minos.http.source_flow_view import (
    CATALOG_FILTERS,
    UNAVAILABLE,
    cron_text,
    data_update_text,
    render_source_flow,
)
from minos.http.source_pages import source_page
from minos.http.source_status_models import SourceStatusProjection
from minos.ingest.watchers.publication.status import StatusProjectionWriter
from tests.unit.test_watcher_status_projection import (
    _Harness,  # pyright: ignore[reportPrivateUsage]
    _raise_http,  # pyright: ignore[reportPrivateUsage]
    _raise_retryable,  # pyright: ignore[reportPrivateUsage]
    _succeed_everywhere,  # pyright: ignore[reportPrivateUsage]
)

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 15, 21, 0, tzinfo=UTC)
NEXT_DUE = {"rsk": "2026-12-16T03:00:00.000Z", "baw": "2026-12-16T05:00:00.000Z"}
NEXT_DUE["nfz"] = "2026-12-16T04:00:00.000Z"

type Document = dict[str, object]


def _projection() -> Document:
    watchers: list[Document] = [
        {
            "watcher_id": watcher.watcher_id,
            "schedules": [
                {
                    "run_mode": schedule.run_mode,
                    "next_due_at": NEXT_DUE[watcher.watcher_id],
                }
                for schedule in watcher.schedules
            ],
            "last_run_at": "2026-12-15T04:00:30.000Z",
            "last_success_at": "2026-12-15T04:00:30.000Z",
            "result": "ok",
            "failing_since": None,
            "failed_runs": None,
            "reason": None,
        }
        for watcher in WATCHERS
    ]
    publishers: list[Document] = [
        {
            "publisher_id": publisher.publisher_id,
            "watcher_id": publisher.watcher_id,
            "last_checked_at": "2026-12-15T04:00:30.000Z",
            "result": "ok",
            "failing_since": None,
            "failed_runs": None,
            "reason": None,
            "last_change_at": None,
        }
        for publisher in PUBLISHERS
    ]
    return {
        "format_version": 1,
        "generated_at": "2026-12-15T04:00:31.000Z",
        "watchers": watchers,
        "publishers": publishers,
    }


def _node(document: Document, kind: str, identifier: str) -> Document:
    return next(
        node
        for node in cast(list[Document], document[kind])
        if node[kind.removesuffix("s") + "_id"] == identifier
    )


def _public(tmp_path: Path, document: Document | bytes | None) -> Path:
    root = tmp_path / "public"
    root.mkdir(mode=0o755)
    root.chmod(0o755)
    if document is not None:
        content = (
            document
            if isinstance(document, bytes)
            else json.dumps(document, sort_keys=True).encode()
        )
        StatusProjectionWriter(root).write(content)
    return root


def _page(root: Path, now: datetime = NOW) -> str:
    status, html = source_page(root, "/zrodla", now=now, release="0123456789ab")
    assert status == 200
    assert 'id="catalog"' in html
    assert 'data-fallback-source="rsk"' in html
    return html


def _card(html: str, attribute: str) -> str:
    match = re.search(rf'<article class="flow-node"[^>]*{attribute}.*?</article>', html)
    assert match is not None, attribute
    return match.group()


def _text(fragment: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", fragment).split()).replace(" .", ".")


def test_every_publisher_reports_ok_with_its_last_check_in_polish_time(
    tmp_path: Path,
) -> None:
    html = _page(_public(tmp_path, _projection()))

    for publisher in PUBLISHERS:
        card = _card(html, f'data-publisher="{publisher.publisher_id}"')
        assert 'data-state="ok"' in card
        assert "Działa" in card
        assert "Ostatnie sprawdzenie" in _text(card)
        assert (
            '<time datetime="2026-12-15T04:00:30.000Z">15.12.2026 05:00</time>' in card
        )
        assert f'href="{publisher.official_url}"' in card
    assert "Stan z 15.12.2026 05:00" in _text(html)
    assert "<code>0123456789ab</code>" in html
    assert html.index('id="stan-zrodel"') < html.index('id="catalog"')
    assert html.index('id="catalog"') < html.index('id="przeplyw"')


def _state_above_the_catalog(html: str) -> str:
    return _text(html.split('id="stan-zrodel"')[1].split("</div>")[0])


def test_trouble_with_a_source_is_named_above_the_catalog(tmp_path: Path) -> None:
    document = _projection()
    _node(document, "publishers", "dane_gov").update(
        result="failing", failing_since="2026-12-14T04:00:00.000Z"
    )
    _node(document, "publishers", "baw").update(result="unknown")

    line = _state_above_the_catalog(_page(_public(tmp_path, document)))

    assert "Błąd: dane.gov.pl, zbiór 2581." in line
    assert "Brak danych: Baza Aktów Własnych (BAW)." in line


def test_working_sources_raise_no_alarm_above_the_catalog(tmp_path: Path) -> None:
    line = _state_above_the_catalog(_page(_public(tmp_path, _projection())))

    assert "Stan z 15.12.2026 05:00" in line
    assert line.endswith("Stan źródeł danych")
    assert "Błąd" not in line and "Brak danych" not in line


def test_a_silent_monitor_is_named_above_the_catalog(tmp_path: Path) -> None:
    late = datetime(2027, 1, 15, 12, tzinfo=UTC)

    line = _state_above_the_catalog(_page(_public(tmp_path, _projection()), late))

    assert "Monitor źródeł nie raportuje." in line


def test_a_changed_publisher_shows_its_last_change(tmp_path: Path) -> None:
    document = _projection()
    _node(document, "publishers", "baw").update(
        result="changed", last_change_at="2026-12-15T05:00:10.000Z"
    )

    card = _card(_page(_public(tmp_path, document)), 'data-publisher="baw"')

    assert 'data-state="changed"' in card
    assert "Wykryto zmianę" in card
    assert "Ostatnia zmiana 15.12.2026 06:00" in _text(card)


def test_a_failing_publisher_names_the_reason_and_the_watcher_outage(
    tmp_path: Path,
) -> None:
    document = _projection()
    _node(document, "publishers", "dane_gov").update(
        result="failing",
        last_checked_at="2026-12-15T04:00:30.000Z",
        failing_since="2026-12-14T04:00:00.000Z",
        failed_runs=2,
        reason={
            "error_class": "http_status",
            "http_status": 503,
            "attempt": 3,
            "max_attempts": 3,
        },
    )

    html = _page(_public(tmp_path, document))
    card = _text(_card(html, 'data-publisher="dane_gov"'))

    assert "Błąd" in card
    assert (
        "Serwis odpowiada błędem HTTP 503 (próba 3 z 3). Obserwator NFZ nie kończy"
        + " sprawdzeń od 14.12.2026 05:00 (nieudane przebiegi: 2)."
    ) in card
    for publisher in ("nfz_gov", "nfz_slowniki", "aotmit", "sejm_eli"):
        assert 'data-state="ok"' in _card(html, f'data-publisher="{publisher}"')


def test_a_tolerated_publisher_incident_is_dated_from_the_incident(
    tmp_path: Path,
) -> None:
    document = _projection()
    _node(document, "publishers", "dane_gov").update(
        result="failing",
        failing_since="2026-12-14T04:00:00.000Z",
        reason={
            "error_class": "timeout",
            "http_status": None,
            "attempt": None,
            "max_attempts": None,
        },
    )

    card = _text(_card(_page(_public(tmp_path, document)), 'data-publisher="dane_gov"'))

    assert "Serwis nie odpowiada w wyznaczonym czasie od 14.12.2026 05:00." in card
    assert "Obserwator NFZ nie kończy" not in card


def _fail_watcher(document: Document, watcher_id: str) -> None:
    _node(document, "watchers", watcher_id).update(
        result="failing",
        failing_since="2026-12-15T03:00:00.000Z",
        failed_runs=1,
        reason={
            "error_class": None,
            "http_status": None,
            "attempt": None,
            "max_attempts": None,
        },
    )


def test_a_watcher_failure_marks_its_publishers_as_failed_attempts(
    tmp_path: Path,
) -> None:
    document = _projection()
    _fail_watcher(document, "rsk")

    html = _page(_public(tmp_path, document))
    watcher = _text(_card(html, 'data-watcher="rsk"'))
    publisher = _card(html, 'data-publisher="rsk"')

    assert "Błąd po stronie Minos. Obserwator RSK nie kończy sprawdzeń od" in watcher
    assert 'data-state="failing"' in publisher
    assert "Działa" not in publisher
    assert "Ostatnia próba nieudana" in publisher
    assert "Ostatnie udane sprawdzenie 15.12.2026 05:00" in _text(publisher)
    assert (
        "Obserwator RSK nie kończy sprawdzeń od 15.12.2026 04:00 (nieudane"
        + " przebiegi: 1). Pokazujemy ostatnie udane sprawdzenie."
    ) in _text(publisher)
    baw = _card(html, 'data-publisher="baw"')
    assert 'data-state="ok"' in baw
    assert "Działa" in baw


def test_a_watcher_failure_keeps_each_publishers_own_worse_state(
    tmp_path: Path,
) -> None:
    document = _projection()
    _fail_watcher(document, "nfz")
    _node(document, "publishers", "nfz_slowniki").update(
        result="changed", last_change_at="2026-12-15T04:00:10.000Z"
    )
    _node(document, "publishers", "dane_gov").update(
        result="failing",
        failing_since="2026-12-14T04:00:00.000Z",
        reason={
            "error_class": "timeout",
            "http_status": None,
            "attempt": None,
            "max_attempts": None,
        },
    )
    _node(document, "publishers", "aotmit").update(
        result="unknown", last_checked_at=None
    )

    html = _page(_public(tmp_path, document))
    changed = _card(html, 'data-publisher="nfz_slowniki"')
    own_failure = _card(html, 'data-publisher="dane_gov"')
    never_checked = _card(html, 'data-publisher="aotmit"')

    assert 'data-state="failing"' in changed
    assert "Ostatnia próba nieudana" in changed
    assert "Wykryto zmianę" not in changed
    assert "Ostatnia zmiana 15.12.2026 05:00" in _text(changed)
    assert ">Błąd<" in own_failure
    assert "Serwis nie odpowiada w wyznaczonym czasie od 14.12.2026 05:00." in _text(
        own_failure
    )
    assert 'data-state="unknown"' in never_checked
    assert "Brak danych" in never_checked


def test_an_overdue_failed_watcher_reads_as_unknown(tmp_path: Path) -> None:
    document = _projection()
    _fail_watcher(document, "rsk")
    for schedule in cast(
        list[Document], _node(document, "watchers", "rsk")["schedules"]
    ):
        schedule["next_due_at"] = "2026-12-15T04:00:00.000Z"

    card = _card(
        _page(_public(tmp_path, document), datetime(2026, 12, 15, 6, 0, 1, tzinfo=UTC)),
        'data-publisher="rsk"',
    )

    assert 'data-state="unknown"' in card
    assert "Ostatnia próba nieudana" not in card
    assert "Brak nowego sprawdzenia od 15.12.2026 05:00." in _text(card)


def test_a_watcher_overdue_past_the_grace_reads_as_unknown(tmp_path: Path) -> None:
    document = _projection()
    for schedule in cast(
        list[Document], _node(document, "watchers", "nfz")["schedules"]
    ):
        schedule["next_due_at"] = "2026-12-15T04:00:00.000Z"
    root = _public(tmp_path, document)

    at_grace = _page(root, datetime(2026, 12, 15, 6, 0, tzinfo=UTC))
    past_grace = _page(root, datetime(2026, 12, 15, 6, 0, 1, tzinfo=UTC))

    assert 'data-state="ok"' in _card(at_grace, 'data-publisher="dane_gov"')
    for publisher in ("nfz_gov", "dane_gov", "aotmit"):
        card = _card(past_grace, f'data-publisher="{publisher}"')
        assert 'data-state="unknown"' in card
        assert "Brak danych" in card
        assert (
            "Brak nowego sprawdzenia od 15.12.2026 05:00. Następne było zaplanowane"
            + " na 15.12.2026 05:00."
        ) in _text(card)
    assert 'data-state="ok"' in _card(past_grace, 'data-publisher="rsk"')
    assert "Monitor źródeł nie raportuje" not in past_grace


def test_every_watcher_overdue_shows_the_page_notice(tmp_path: Path) -> None:
    html = _page(
        _public(tmp_path, _projection()), datetime(2026, 12, 16, 7, 1, tzinfo=UTC)
    )

    assert "Monitor źródeł nie raportuje." in html
    assert 'href="https://status.minoshealth.pl/"' in html
    assert 'data-state="ok"' not in html


@pytest.mark.parametrize(
    "content",
    [
        None,
        b"{not json",
        b"[]",
        b'{"format_version":2}',
    ],
    ids=["missing", "malformed", "array", "future-format"],
)
def test_a_missing_or_invalid_projection_keeps_the_flow_and_catalog(
    tmp_path: Path, content: bytes | None
) -> None:
    html = _page(_public(tmp_path, content))

    assert UNAVAILABLE in html
    assert "flow-badge" not in html
    for publisher in PUBLISHERS:
        assert f'data-publisher="{publisher.publisher_id}"' in html
    assert "codziennie o 04:00 (w czasie letnim 05:00)" in html


def _hostile(document: Document, case: str) -> Document:
    hostile = copy.deepcopy(document)
    if case == "extra-field":
        _node(hostile, "publishers", "dane_gov")["host"] = "worker.example.invalid"
    elif case == "unknown-publisher":
        _node(hostile, "publishers", "dane_gov")["publisher_id"] = "worker_origin"
    elif case == "free-text-reason":
        _node(hostile, "publishers", "dane_gov").update(
            result="failing",
            failing_since="2026-12-14T04:00:00.000Z",
            reason={
                "error_class": "<script>worker.example.invalid</script>",
                "http_status": 503,
                "attempt": 1,
                "max_attempts": 3,
            },
        )
    else:
        _node(hostile, "publishers", "dane_gov")["result"] = "failing"
    return hostile


@pytest.mark.parametrize(
    "case",
    ["extra-field", "unknown-publisher", "free-text-reason", "failing-without-since"],
)
def test_a_projection_outside_the_allowlist_is_rejected_whole(
    tmp_path: Path, case: str
) -> None:
    html = _page(_public(tmp_path, _hostile(_projection(), case)))

    assert UNAVAILABLE in html
    assert "worker" not in html
    assert "<script>" not in html


def test_the_static_edge_build_shows_the_flow_without_live_state() -> None:
    for name in ("infra/ansible/files/sources.html",):
        html = (ROOT / name).read_text(encoding="utf-8")
        assert UNAVAILABLE in html
        assert "flow-badge" not in html
        assert "<code>" not in html.split('id="przeplyw"')[1].split("</section>")[0]
        for publisher in PUBLISHERS:
            assert f'data-publisher="{publisher.publisher_id}"' in html
        for watcher in WATCHERS:
            assert f'data-watcher="{watcher.watcher_id}"' in html
        assert "pełna weryfikacja w niedziele o 05:00 (w czasie letnim 06:00)" in html
        assert html.index('id="catalog"') < html.index('id="przeplyw"')


def test_schedules_read_in_polish_time_for_both_seasons() -> None:
    assert cron_text("0 3 * * *") == "codziennie o 04:00 (w czasie letnim 05:00)"
    assert cron_text("0 4 * * 0") == "w niedziele o 05:00 (w czasie letnim 06:00)"
    assert cron_text("0 23 * * *") == "codziennie o 00:00 (w czasie letnim 01:00)"
    assert data_update_text() == (
        "4 razy dziennie: 02:30, 08:30, 14:30, 20:30 (w czasie letnim 03:30,"
        + " 09:30, 15:30, 21:30), z opóźnieniem do 10 min"
    )
    for unsupported in ("*/5 * * * *", "0 3 * * 1", "30 3 * * *", "0 24 * * *"):
        with pytest.raises(ValueError, match="unsupported"):
            _ = cron_text(unsupported)


def test_the_watcher_projection_validates_at_the_page_boundary() -> None:
    empty = build_status_projection({}, {}, generated_at="2026-12-15T04:00:00.000Z")

    projection = SourceStatusProjection.model_validate_json(json.dumps(empty))

    assert {status.result for status in projection.publishers} == {"unknown"}
    assert "Brak danych" in render_source_flow(projection, live=True, now=NOW)


def test_a_real_dane_gov_failure_reaches_the_page(tmp_path: Path) -> None:
    harness = _Harness(tmp_path)
    try:
        _succeed_everywhere(harness)
        harness.fail(
            "nfz", [_raise_retryable, _raise_http("nfz:dane_gov_listing", 503)]
        )

        status, html = source_page(harness.public, "/zrodla")
    finally:
        harness.close()

    assert status == 200
    card = _text(_card(html, 'data-publisher="dane_gov"'))
    assert 'data-state="failing"' in _card(html, 'data-publisher="dane_gov"')
    assert "Serwis odpowiada błędem HTTP 503 (próba 2 z 3)." in card
    assert "(nieudane przebiegi: 1)" in card
    assert 'data-state="changed"' in _card(html, 'data-publisher="nfz_slowniki"')
    assert 'data-state="ok"' in _card(html, 'data-publisher="rsk"')


def _links(card: str) -> str:
    match = re.search(r'<p class="flow-links">.*?</p>', card)
    assert match is not None
    return match.group()


def test_each_publisher_detail_names_what_minos_takes_and_its_catalog(
    tmp_path: Path,
) -> None:
    document = _projection()
    _node(document, "publishers", "baw").update(
        result="changed", last_change_at="2026-12-15T05:00:10.000Z"
    )
    html = _page(_public(tmp_path, document))

    for publisher in PUBLISHERS:
        card = _card(html, f'data-publisher="{publisher.publisher_id}"')
        source, facet = CATALOG_FILTERS[publisher.publisher_id]
        assert f'id="flow-publisher-{publisher.publisher_id}"' in card
        assert f"Minos pobiera {publisher.takes}" in _text(card)
        assert f"Wydawca {publisher.institution}" in _text(card)
        assert f'href="{publisher.official_url}"' in _links(card)
        assert (
            f'<a class="card-link" href="/zrodla/{source}" data-catalog-source="{source}"'
            + f' data-catalog-publisher="{facet}">'
        ) in _links(card)
        assert "Następne sprawdzenie" in _text(card)
    assert "Ostatnia zmiana 15.12.2026 06:00" in _text(
        _card(html, 'data-publisher="baw"')
    )
    assert "Ostatnia zmiana brak zapisu zmiany" in _text(
        _card(html, 'data-publisher="rsk"')
    )
    assert CATALOG_FILTERS["aotmit"] == ("nfz", "aotmit")
    assert CATALOG_FILTERS["sejm_eli"] == ("nfz", "eli")
    assert set(CATALOG_FILTERS) == {p.publisher_id for p in PUBLISHERS}


def test_the_static_detail_links_the_catalog_on_the_same_page() -> None:
    html = render_source_flow(None, live=False)

    assert "data-status" not in html
    assert "data-stale-at" not in html
    assert "/zrodla/" not in html
    for publisher in PUBLISHERS:
        card = _card(html, f'data-publisher="{publisher.publisher_id}"')
        source, facet = CATALOG_FILTERS[publisher.publisher_id]
        assert (
            f'href="#catalog" data-catalog-source="{source}"'
            + f' data-catalog-publisher="{facet}"'
        ) in card
        assert "Ostatnia zmiana" not in card


def _graph_nodes(html: str) -> dict[str, str]:
    return {
        match.group(1): match.group()
        for match in re.finditer(
            r'<a class="graph-node" href="#[^"]+" data-node="([^"]+)".*?</a>', html
        )
    }


def test_every_node_links_to_its_detail_and_shows_only_name_and_status(
    tmp_path: Path,
) -> None:
    document = _projection()
    _fail_watcher(document, "nfz")
    html = _page(_public(tmp_path, document))
    nodes = _graph_nodes(html)
    expected = {node for edge in flow_edges() for node in edge}

    assert set(nodes) == expected
    for node_id, node in nodes.items():
        anchor = re.search(r'href="#([^"]+)"', node)
        assert anchor is not None
        assert (
            f'<article class="flow-node" id="{anchor.group(1)}" data-node="{node_id}"'
            in html
        )
        assert "<dl" not in node
        assert "<time" not in node
    assert _text(nodes["publisher:aotmit"]) == (
        "Wydawca: BIP AOTMiT , Ostatnia próba nieudana"
    )
    assert 'data-state="failing"' in nodes["publisher:aotmit"]
    assert _text(nodes["watcher:nfz"]) == "Obserwator Minos: Obserwator NFZ , Błąd"
    assert _text(nodes["watcher:rsk"]) == "Obserwator Minos: Obserwator RSK , Działa"
    assert _text(nodes["data_update"]) == "Minos: Aktualizacja danych , 4 razy dziennie"
    assert _text(nodes["output:grouper"]) == "Wynik: Gruper , /gruper"
    static = _graph_nodes(render_source_flow(None, live=False))
    assert _text(static["publisher:rsk"]) == "Wydawca: RSK , Stan niedostępny"
    assert 'data-state="static"' in static["publisher:rsk"]


def _edges(html: str, layout: str) -> dict[tuple[str, str], str]:
    svg = re.search(rf'<svg class="graph-edges" data-layout="{layout}".*?</svg>', html)
    assert svg is not None
    return {
        (edge.group(1), edge.group(2)): edge.group(3)
        for edge in re.finditer(
            r'<g class="edge" data-from="([^"]+)" data-to="([^"]+)" data-hop="\d"'
            + r' data-state="([^"]+)">',
            svg.group(),
        )
    }


def test_every_layout_draws_each_arrow_of_the_flow_once() -> None:
    html = render_source_flow(None, live=False)

    for layout in ("wide", "tablet", "phone"):
        edges = _edges(html, layout)
        assert list(edges) == list(flow_edges())
        assert set(edges.values()) == {"static"}


def test_edges_carry_the_state_of_the_sources_they_join(tmp_path: Path) -> None:
    document = _projection()
    _fail_watcher(document, "nfz")
    _node(document, "publishers", "baw").update(
        result="changed", last_change_at="2026-12-15T05:00:10.000Z"
    )
    for schedule in cast(
        list[Document], _node(document, "watchers", "rsk")["schedules"]
    ):
        schedule["next_due_at"] = "2026-12-15T04:00:00.000Z"

    edges = _edges(_page(_public(tmp_path, document)), "wide")

    assert edges["publisher:dane_gov", "watcher:nfz"] == "broken"
    assert edges["watcher:nfz", "data_update"] == "broken"
    assert edges["publisher:rsk", "watcher:rsk"] == "stalled"
    assert edges["watcher:rsk", "data_update"] == "stalled"
    assert edges["publisher:baw", "watcher:baw"] == "changed"
    assert edges["watcher:baw", "data_update"] == "changed"
    assert edges["data_update", "output:grouper"] == "changed"


def test_outputs_stall_when_no_watcher_delivers(tmp_path: Path) -> None:
    html = _page(
        _public(tmp_path, _projection()), datetime(2026, 12, 16, 7, 1, tzinfo=UTC)
    )

    edges = _edges(html, "phone")

    assert set(edges.values()) == {"stalled"}


def _numbers(path: str) -> list[float]:
    return [float(match.group()) for match in re.finditer(r"-?[0-9.]+", path)]


def _at(value: float, expected: float) -> bool:
    return abs(value - expected) < 0.01


def test_each_edge_leaves_its_source_side_and_meets_its_target_side() -> None:
    for layout in layouts():
        scale = layout.view_width / 1000
        for (source, target), path in layout.paths.items():
            x1, y1, *_, x2, y2 = _numbers(path)
            start, end = layout.boxes[source], layout.boxes[target]
            where = (layout.name, source, target)
            leaves_right = _at(x1, start.right * scale) and _at(y1, start.middle)
            leaves_bottom = _at(y1, start.bottom) and (
                start.left * scale < x1 < start.right * scale
            )
            assert leaves_right or leaves_bottom, where
            meets_left = _at(x2, (end.left - 1) * scale) and _at(y2, end.middle)
            meets_top = _at(y2, end.top - 1) and _at(x2, end.centre * scale)
            assert meets_left or meets_top, where
        assert layout.height >= max(box.bottom for box in layout.boxes.values())


def test_the_stylesheet_places_every_watcher_row_and_span() -> None:
    css = (ROOT / "apps/web/site.css").read_text(encoding="utf-8")
    html = render_source_flow(None, live=False)

    rows = {match.group(1) for match in re.finditer(r'<li data-row="(\d+)"', html)}
    spans = {match.group(1) for match in re.finditer(r'data-span="(\d+)"', html)} - {
        "1"
    }

    assert rows == {str(index + 1) for index in range(len(PUBLISHERS))}
    for row in rows:
        assert f'.graph-list > [data-row="{row}"] {{ grid-row-start: {row}; }}' in css
    for span in spans:
        assert (
            f'.graph-list > [data-span="{span}"] {{ grid-row-end: span {span}; }}'
            in css
        )


def test_a_watcher_whose_publishers_are_apart_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import minos.http.source_flow_graph as graph

    reordered = (PUBLISHERS[2], PUBLISHERS[0], PUBLISHERS[3], *PUBLISHERS[4:])
    monkeypatch.setattr(graph, "PUBLISHERS", (*reordered, PUBLISHERS[1]))
    with pytest.raises(ValueError, match="adjacent"):
        _ = graph.watcher_rows()


def _section(html: str) -> str:
    match = re.search(r'<section id="przeplyw"[^>]*>', html)
    assert match is not None
    return match.group()


def test_the_live_page_marks_the_projection_it_was_rendered_from(
    tmp_path: Path,
) -> None:
    root = _public(tmp_path, _projection())

    section = _section(_page(root))

    assert 'data-status="2026-12-15T04:00:31.000Z"' in section
    assert 'data-stale-at="2026-12-16T05:00:00.000Z"' in section


@pytest.mark.parametrize("content", [None, b"{not json"], ids=["missing", "invalid"])
def test_an_unreadable_projection_is_marked_unavailable(
    tmp_path: Path, content: bytes | None
) -> None:
    section = _section(_page(_public(tmp_path, content)))

    assert 'data-status="unavailable"' in section
    assert "data-stale-at" not in section


def test_the_stale_mark_names_the_next_watcher_to_turn_overdue(
    tmp_path: Path,
) -> None:
    root = _public(tmp_path, _projection())

    at_rsk_grace = _section(_page(root, datetime(2026, 12, 16, 5, 0, tzinfo=UTC)))
    past_rsk_grace = _section(_page(root, datetime(2026, 12, 16, 5, 0, 1, tzinfo=UTC)))
    all_overdue = _section(_page(root, datetime(2026, 12, 16, 7, 1, tzinfo=UTC)))

    assert 'data-stale-at="2026-12-16T05:00:00.000Z"' in at_rsk_grace
    assert 'data-stale-at="2026-12-16T06:00:00.000Z"' in past_rsk_grace
    assert "data-stale-at" not in all_overdue
