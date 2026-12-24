"""Server-rendered data flow at the top of `/zrodla`, with each source's live state.

The flow and schedules come from the checked-in definition, so the static
edge build renders the same flow with live state marked unavailable. Live
state comes only from the validated public status projection; anything that
cannot be read is shown as unavailable, never as a stale success.
"""

import html
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from minos.domain.source_flow import (
    DATA_UPDATE_NODE,
    DATA_UPDATE_ON_CALENDAR,
    DATA_UPDATE_RANDOMIZED_DELAY,
    PUBLISHERS,
    SERVED_OUTPUTS,
    WATCHERS,
    PublisherDefinition,
    ServedOutputDefinition,
    WatcherDefinition,
    flow_edges,
    output_node,
    publisher_node,
    watcher_node,
)
from minos.http.source_flow_graph import KIND_NAMES, GraphEdge, GraphNode, render_graph
from minos.http.source_status_models import (
    PublisherStatus,
    SourceStatusProjection,
    StatusReason,
    WatcherStatus,
)

OVERDUE_GRACE = timedelta(hours=2)
STATUS_PAGE = "https://status.minoshealth.pl/"
WATCHER_NAMES = {
    "rsk": "Obserwator RSK",
    "baw": "Obserwator BAW",
    "nfz": "Obserwator NFZ",
}
RUN_MODE_NAMES = {
    "scheduled": "sprawdzenie",
    "weekly_verification": "pełna weryfikacja",
}
BADGES = {
    "ok": ("is-ok", "Działa"),
    "changed": ("is-changed", "Wykryto zmianę"),
    "failing": ("is-failing", "Błąd"),
    "unknown": ("is-unknown", "Brak danych"),
    "attempt_failed": ("is-failing", "Ostatnia próba nieudana"),
}
ERROR_TEXT = {
    "connection_failed": "Nie udaje się połączyć z serwisem",
    "connection_refused": "Serwis odrzuca połączenie",
    "http_status": "Serwis odpowiada błędem HTTP",
    "parse_error": "Serwis zwraca dane w nieoczekiwanym formacie",
    "timeout": "Serwis nie odpowiada w wyznaczonym czasie",
    "tls": "Nie udaje się nawiązać bezpiecznego połączenia (TLS)",
}
PUBLISHER_LABELS = {
    "rsk": "RSK",
    "baw": "BAW",
    "nfz_gov": "nfz.gov.pl",
    "nfz_slowniki": "CZS",
    "aotmit": "BIP AOTMiT",
    "sejm_eli": "API ELI",
    "dane_gov": "dane.gov.pl, zbiór 2581",
}
OUTPUTS = {
    "dictionaries": (
        "Słowniki",
        "ICD-10 PL, ICD-9 PL i ICD-11 w wyszukiwarce i przeglądarce słowników.",
    ),
    "grouper": (
        "Gruper",
        "Grupy JGP wyliczone z rozpoznań i procedur według zarządzeń NFZ.",
    ),
    "jgp_pages": (
        "Grupy JGP",
        "Charakterystyki grup, taryfy i statystyki hospitalizacji.",
    ),
}
CATALOG_FILTERS = {
    "rsk": ("rsk", "all"),
    "baw": ("baw", "all"),
    "nfz_gov": ("nfz", "nfz"),
    "nfz_slowniki": ("nfz", "nfz"),
    "aotmit": ("nfz", "aotmit"),
    "sejm_eli": ("nfz", "eli"),
    "dane_gov": ("nfz", "nfz"),
}
WATCHER_CATALOG_FILTERS = {
    "rsk": ("rsk", "all"),
    "baw": ("baw", "all"),
    "nfz": ("nfz", "all"),
}
STATIC_STATUS = "Stan niedostępny"
LEGEND = (
    ("ok", "Działa"),
    ("changed", "Wykryto zmianę"),
    ("failing", "Błąd lub nieudana próba"),
    ("unknown", "Brak danych"),
)
UNAVAILABLE = (
    "Bieżący stan sprawdzeń jest chwilowo niedostępny."
    + " Poniżej źródła i harmonogram sprawdzeń."
)
_DAILY_CRON = re.compile(r"0 ([0-9]|1[0-9]|2[0-3]) \* \* (\*|0)")
_ON_CALENDAR = re.compile(r"\*-\*-\* ((?:[0-9]{2},)*[0-9]{2}):([0-9]{2}):00")
_DELAY = re.compile(r"([1-9][0-9]?)min")


def _e(value: object) -> str:
    return html.escape(str(value))


def _parse(timestamp: str) -> datetime:
    return datetime.fromisoformat(timestamp.replace("Z", "+00:00"))


def _time(timestamp: str) -> str:
    instant = _parse(timestamp)
    try:
        local = instant.astimezone(ZoneInfo("Europe/Warsaw"))
        text = local.strftime("%d.%m.%Y %H:%M")
    except ZoneInfoNotFoundError:
        text = instant.strftime("%d.%m.%Y %H:%M") + " UTC"
    return f'<time datetime="{_e(timestamp)}">{_e(text)}</time>'


def _polish_hours(hour: int, minute: int) -> str:
    winter = f"{(hour + 1) % 24:02d}:{minute:02d}"
    summer = f"{(hour + 2) % 24:02d}:{minute:02d}"
    return f"{winter} (w czasie letnim {summer})"


def cron_text(expression: str) -> str:
    """Polish wording of the UTC cron forms the flow definition uses."""
    match = _DAILY_CRON.fullmatch(expression)
    if match is None:
        raise ValueError("unsupported watcher schedule")
    when = "codziennie" if match[2] == "*" else "w niedziele"
    return f"{when} o {_polish_hours(int(match[1]), 0)}"


def _data_update_schedule() -> tuple[list[int], int, str]:
    match = _ON_CALENDAR.fullmatch(DATA_UPDATE_ON_CALENDAR)
    delay = _DELAY.fullmatch(DATA_UPDATE_RANDOMIZED_DELAY)
    if match is None or delay is None:
        raise ValueError("unsupported data update schedule")
    minute = int(match[2])
    hours = [int(hour) for hour in match[1].split(",")]
    if any(hour > 23 for hour in hours) or minute > 59:
        raise ValueError("unsupported data update schedule")
    return hours, minute, delay[1]


def data_update_text() -> str:
    hours, minute, delay = _data_update_schedule()
    winter = ", ".join(f"{(hour + 1) % 24:02d}:{minute:02d}" for hour in hours)
    summer = ", ".join(f"{(hour + 2) % 24:02d}:{minute:02d}" for hour in hours)
    return (
        f"{len(hours)} razy dziennie: {winter} (w czasie letnim {summer}),"
        + f" z opóźnieniem do {delay} min"
    )


def _schedule_text(watcher: WatcherDefinition) -> str:
    return "; ".join(
        f"{RUN_MODE_NAMES[schedule.run_mode]} {cron_text(schedule.cron_expression)}"
        for schedule in watcher.schedules
    )


def _next_due(status: WatcherStatus | None) -> str | None:
    if status is None:
        return None
    due = [
        schedule.next_due_at
        for schedule in status.schedules
        if schedule.next_due_at is not None
    ]
    return min(due, key=_parse) if due else None


def _overdue(status: WatcherStatus | None, now: datetime) -> bool:
    due = _next_due(status)
    return due is not None and now > _parse(due) + OVERDUE_GRACE


def _fact(label: str, value: str) -> str:
    return f"<div><dt>{_e(label)}</dt><dd>{value}</dd></div>"


def _attempt_failed(status: PublisherStatus, watcher: WatcherStatus | None) -> bool:
    return (
        status.result in ("ok", "changed")
        and watcher is not None
        and watcher.result == "failing"
    )


def _badge(result: str) -> str:
    style, label = BADGES[result]
    return f'<p class="flow-badge {style}">{_e(label)}</p>'


def _error(reason: StatusReason | None) -> str:
    if reason is None or reason.error_class is None:
        text = "Sprawdzenie nie powiodło się"
    else:
        text = ERROR_TEXT[reason.error_class]
        if reason.error_class == "http_status" and reason.http_status is not None:
            text += f" {reason.http_status}"
    if (
        reason is not None
        and reason.attempt is not None
        and reason.max_attempts is not None
    ):
        text += f" (próba {reason.attempt} z {reason.max_attempts})"
    return _e(text)


def _outage(watcher_id: str, since: str, failed_runs: int | None) -> str:
    runs = f" (nieudane przebiegi: {failed_runs})" if failed_runs is not None else ""
    return (
        f"{_e(WATCHER_NAMES[watcher_id])} nie kończy sprawdzeń od {_time(since)}{runs}."
    )


def _publisher_reason(
    status: PublisherStatus,
    watcher: WatcherStatus | None,
    overdue: bool,
) -> str:
    if overdue:
        last = (
            watcher.last_run_at
            if watcher is not None and watcher.last_run_at is not None
            else status.last_checked_at
        )
        due = _next_due(watcher)
        text = (
            f"Brak nowego sprawdzenia od {_time(last)}."
            if last is not None
            else "Brak zapisu sprawdzenia."
        )
        if due is not None:
            text += f" Następne było zaplanowane na {_time(due)}."
        return f'<p class="flow-reason">{text}</p>'
    if status.result == "failing" and status.failing_since is not None:
        if status.failed_runs is None:
            text = f"{_error(status.reason)} od {_time(status.failing_since)}."
        else:
            text = f"{_error(status.reason)}. " + _outage(
                status.watcher_id, status.failing_since, status.failed_runs
            )
        return f'<p class="flow-reason">{text}</p>'
    if status.result == "unknown":
        return '<p class="flow-reason">Minos nie ma jeszcze zapisu udanego sprawdzenia tego źródła.</p>'
    if (
        watcher is not None
        and watcher.result == "failing"
        and watcher.failing_since is not None
    ):
        return (
            '<p class="flow-reason">'
            + _outage(status.watcher_id, watcher.failing_since, watcher.failed_runs)
            + " Pokazujemy ostatnie udane sprawdzenie.</p>"
        )
    return ""


def _catalog_link(source: str, facet: str, *, server: bool) -> str:
    href = f"/zrodla/{source}" if server else "#catalog"
    return (
        f'<a class="card-link" href="{href}" data-catalog-source="{source}"'
        + f' data-catalog-publisher="{facet}">Pokaż w katalogu wersji</a>'
    )


def _links(*links: str) -> str:
    return '<p class="flow-links">' + "".join(links) + "</p>"


@dataclass(frozen=True, slots=True)
class _Part:
    node: GraphNode
    title: str
    attributes: str
    body: str


def _publisher(
    definition: PublisherDefinition,
    status: PublisherStatus | None,
    watcher: WatcherStatus | None,
    *,
    live: bool,
    server: bool,
    now: datetime,
) -> _Part:
    watcher_definition = next(
        item for item in WATCHERS if item.watcher_id == definition.watcher_id
    )
    facts = [
        _fact("Wydawca", _e(definition.institution)),
        _fact("Minos pobiera", _e(definition.takes)),
        _fact("Sprawdza", _e(WATCHER_NAMES[definition.watcher_id])),
        _fact("Harmonogram", _e(_schedule_text(watcher_definition))),
    ]
    badge = ""
    reason = ""
    state = "static"
    status_text = STATIC_STATUS
    if live:
        overdue = _overdue(watcher, now)
        result = "unknown" if status is None or overdue else status.result
        attempt_failed = (
            status is not None and not overdue and _attempt_failed(status, watcher)
        )
        state = "failing" if attempt_failed else result
        key = "attempt_failed" if attempt_failed else result
        badge = _badge(key)
        status_text = BADGES[key][1]
        if status is not None:
            if status.last_checked_at is not None:
                label = (
                    "Ostatnie udane sprawdzenie"
                    if attempt_failed
                    else "Ostatnie sprawdzenie"
                )
                facts.append(_fact(label, _time(status.last_checked_at)))
            facts.append(
                _fact(
                    "Ostatnia zmiana",
                    _e("brak zapisu zmiany")
                    if status.last_change_at is None
                    else _time(status.last_change_at),
                )
            )
            reason = _publisher_reason(status, watcher, overdue)
        else:
            reason = '<p class="flow-reason">Brak zapisu stanu tego źródła.</p>'
        due = _next_due(watcher)
        if due is not None and not overdue:
            facts.append(_fact("Następne sprawdzenie", _time(due)))
    source, facet = CATALOG_FILTERS[definition.publisher_id]
    node_id = publisher_node(definition.publisher_id)
    return _Part(
        GraphNode(
            node_id,
            "publisher",
            PUBLISHER_LABELS[definition.publisher_id],
            status_text,
            state,
            f"flow-publisher-{definition.publisher_id}",
        ),
        definition.system,
        f' data-publisher="{_e(definition.publisher_id)}"',
        badge
        + reason
        + '<dl class="flow-facts">'
        + "".join(facts)
        + "</dl>"
        + _links(
            f'<a class="card-link" href="{_e(definition.official_url)}">Oficjalny serwis</a>',
            _catalog_link(source, facet, server=server),
        ),
    )


def _watcher(
    definition: WatcherDefinition,
    status: WatcherStatus | None,
    *,
    live: bool,
    server: bool,
    now: datetime,
) -> _Part:
    facts = [_fact("Harmonogram", _e(_schedule_text(definition)))]
    badge = ""
    reason = ""
    state = "static"
    status_text = STATIC_STATUS
    if live:
        overdue = _overdue(status, now)
        state = "unknown" if status is None or overdue else status.result
        badge = _badge(state)
        status_text = BADGES[state][1]
        if status is not None and status.last_run_at is not None:
            facts.append(_fact("Ostatni przebieg", _time(status.last_run_at)))
        if overdue and status is not None:
            last = status.last_run_at
            reason = (
                f'<p class="flow-reason">Brak nowego przebiegu od {_time(last)}.</p>'
                if last is not None
                else '<p class="flow-reason">Brak zapisu przebiegu.</p>'
            )
        elif (
            status is not None
            and status.result == "failing"
            and status.failing_since is not None
        ):
            reason = (
                '<p class="flow-reason">Błąd po stronie Minos. '
                + _outage(
                    definition.watcher_id, status.failing_since, status.failed_runs
                )
                + "</p>"
            )
        elif status is None:
            reason = '<p class="flow-reason">Brak zapisu stanu obserwatora.</p>'
    source, facet = WATCHER_CATALOG_FILTERS[definition.watcher_id]
    return _Part(
        GraphNode(
            watcher_node(definition.watcher_id),
            "watcher",
            WATCHER_NAMES[definition.watcher_id],
            status_text,
            state,
            f"flow-watcher-{definition.watcher_id}",
        ),
        WATCHER_NAMES[definition.watcher_id],
        f' data-watcher="{_e(definition.watcher_id)}"',
        badge
        + reason
        + '<dl class="flow-facts">'
        + "".join(facts)
        + "</dl>"
        + _links(_catalog_link(source, facet, server=server)),
    )


def _data_update(release: str | None) -> _Part:
    facts = [
        _fact(
            "Co robi",
            "Buduje nowe wydanie danych ze zmian zapisanych przez obserwatorów i włącza je w API.",
        ),
        _fact("Harmonogram", _e(data_update_text())),
    ]
    if release is not None:
        facts.append(_fact("Wydanie danych w API", f"<code>{_e(release)}</code>"))
    return _Part(
        GraphNode(
            DATA_UPDATE_NODE,
            "update",
            "Aktualizacja danych",
            f"{len(_data_update_schedule()[0])} razy dziennie",
            "static",
            "flow-update",
        ),
        "Aktualizacja danych",
        " data-update",
        '<dl class="flow-facts">'
        + "".join(facts)
        + "</dl>"
        + '<p class="flow-reason is-muted">Stan przebiegów aktualizacji nie jest tu publikowany.</p>',
    )


def _output(definition: ServedOutputDefinition) -> _Part:
    name, text = OUTPUTS[definition.output_id]
    return _Part(
        GraphNode(
            output_node(definition.output_id),
            "output",
            name,
            definition.public_path,
            "static",
            f"flow-output-{definition.output_id}",
        ),
        name,
        f' data-output="{_e(definition.output_id)}"',
        f"<p>{_e(text)}</p>"
        + _links(
            f'<a class="card-link" href="{_e(definition.public_path)}">Otwórz: {_e(name)}</a>'
        ),
    )


def _edge_state(
    source: str, target: str, nodes: dict[str, GraphNode], *, live: bool
) -> str:
    """Broken where either end fails, stalled where it is overdue, else
    changed or ok; a watcher's edge into the update carries its publishers'
    changes."""
    if not live:
        return "static"
    if source == DATA_UPDATE_NODE:
        if all(
            _edge_state(item, into, nodes, live=live) in ("broken", "stalled")
            for item, into in flow_edges()
            if into == DATA_UPDATE_NODE
        ):
            return "stalled"
        changed = any(node.state == "changed" for node in nodes.values())
        return "changed" if changed else "ok"
    ends: tuple[str, ...]
    if target == DATA_UPDATE_NODE:
        ends = (nodes[source].state,)
        fed = [nodes[item].state for item, into in flow_edges() if into == source]
    else:
        ends = (nodes[source].state, nodes[target].state)
        fed = []
    if "failing" in ends:
        return "broken"
    if "unknown" in ends:
        return "stalled"
    return "changed" if ends[0] == "changed" or "changed" in fed else "ok"


def _chips(title: str, node_ids: Iterable[str], nodes: dict[str, GraphNode]) -> str:
    chips = "".join(
        f'<li><a class="flow-chip" href="#{_e(nodes[node_id].anchor)}"'
        + f' data-goto="{_e(node_id)}" data-state="{_e(nodes[node_id].state)}">'
        + '<span class="dot" aria-hidden="true"></span>'
        + f"{_e(nodes[node_id].label)}</a></li>"
        for node_id in node_ids
    )
    return f'<p>{_e(title)}</p><ul class="flow-chips">{chips}</ul>' if chips else ""


def _article(part: _Part, nodes: dict[str, GraphNode]) -> str:
    node = part.node
    upstream = [source for source, target in flow_edges() if target == node.node_id]
    downstream = [target for source, target in flow_edges() if source == node.node_id]
    return (
        f'<article class="flow-node" id="{_e(node.anchor)}" data-node="{_e(node.node_id)}"'
        + f'{part.attributes} data-state="{_e(node.state)}">'
        + f'<header><p class="flow-kind">{_e(KIND_NAMES[node.kind])}</p>'
        + f"<h4>{_e(part.title)}</h4></header>"
        + part.body
        + '<div class="flow-path">'
        + _chips("Otrzymuje dane od", upstream, nodes)
        + _chips("Przekazuje dane do", downstream, nodes)
        + "</div></article>"
    )


def _status_key(projection: SourceStatusProjection | None) -> str:
    return "unavailable" if projection is None else projection.generated_at


def _stale_at(statuses: Iterable[WatcherStatus], now: datetime) -> str | None:
    """The next moment a watcher turns overdue, so an open page can re-render."""
    moments = [
        _parse(due) + OVERDUE_GRACE
        for status in statuses
        if (due := _next_due(status)) is not None
    ]
    future = [moment for moment in moments if moment >= now]
    if not future:
        return None
    return (
        min(future)
        .astimezone(UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _legend() -> str:
    return (
        '<ul class="legend" aria-label="Legenda">'
        + "".join(
            f'<li data-tone="{state}"><span class="dot" aria-hidden="true"></span>{_e(text)}</li>'
            for state, text in LEGEND
        )
        + "</ul>"
    )


PANEL = (
    '<dialog id="flow-panel" class="flow-panel" aria-labelledby="flow-panel-title">'
    + '<div class="sheet-grab" aria-hidden="true"></div>'
    + '<div class="panel-head"><div><p class="panel-kind"></p>'
    + '<h3 id="flow-panel-title" tabindex="-1"></h3></div>'
    + '<button class="panel-close" type="button" aria-label="Zamknij szczegóły">'
    + '<svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true" focusable="false">'
    + '<path d="M4 4l10 10M14 4L4 14"/></svg></button></div>'
    + '<div class="panel-body"></div></dialog>'
)


def _watchers(projection: SourceStatusProjection | None) -> dict[str, WatcherStatus]:
    return {} if projection is None else {s.watcher_id: s for s in projection.watchers}


def _publisher_parts(
    projection: SourceStatusProjection | None, *, live: bool, moment: datetime
) -> list[_Part]:
    publishers = (
        {} if projection is None else {s.publisher_id: s for s in projection.publishers}
    )
    watchers = _watchers(projection)
    return [
        _publisher(
            definition,
            publishers.get(definition.publisher_id),
            watchers.get(definition.watcher_id),
            live=live and projection is not None,
            server=live,
            now=moment,
        )
        for definition in PUBLISHERS
    ]


def _notice(
    projection: SourceStatusProjection | None, *, live: bool, moment: datetime
) -> str:
    watchers = _watchers(projection)
    if projection is None or not live:
        return f'<p class="flow-notice is-unavailable">{_e(UNAVAILABLE)}</p>'
    if all(
        _overdue(watchers.get(watcher.watcher_id), moment)
        or watchers.get(watcher.watcher_id) is None
        for watcher in WATCHERS
    ):
        return (
            '<p class="flow-notice is-stale">Monitor źródeł nie raportuje.'
            + " Żaden obserwator nie zapisał zaplanowanego sprawdzenia; stan poniżej może być nieaktualny."
            + f' Sprawdź <a href="{STATUS_PAGE}">status.minoshealth.pl</a>.</p>'
        )
    return (
        '<p class="flow-notice">Stan z '
        + _time(projection.generated_at)
        + ". Pokazujemy także nieudane sprawdzenia.</p>"
    )


def render_source_state(
    projection: SourceStatusProjection | None,
    *,
    live: bool,
    now: datetime | None = None,
) -> str:
    """The state above the catalog: the diagram that details it comes after."""
    moment = now or datetime.now(UTC)
    trouble = ""
    if projection is not None:
        parts = _publisher_parts(projection, live=live, moment=moment)
        lines = [
            f"{label}: {', '.join(names)}."
            for state, label in (
                ("failing", "Błąd lub nieudana próba"),
                ("unknown", "Brak danych"),
            )
            if (names := [part.title for part in parts if part.node.state == state])
        ]
        if lines:
            trouble = f'<p class="flow-notice is-stale">{_e(" ".join(lines))}</p>'
    return (
        '<div id="stan-zrodel" class="shell source-state">'
        + _notice(projection, live=live, moment=moment)
        + trouble
        + '<p class="flow-jump"><a class="card-link" href="#przeplyw">Jak dane trafiają do Minos i stan każdego źródła</a></p></div>'
    )


def render_source_flow(
    projection: SourceStatusProjection | None,
    *,
    live: bool,
    now: datetime | None = None,
    release: str | None = None,
) -> str:
    """The flow section; `live=False` is the static edge build without state."""
    moment = now or datetime.now(UTC)
    watchers = _watchers(projection)
    available = live and projection is not None
    refresh = ""
    if live:
        refresh = f' data-status="{_e(_status_key(projection))}"'
        stale_at = _stale_at(watchers.values(), moment)
        if stale_at is not None:
            refresh += f' data-stale-at="{_e(stale_at)}"'
    parts = [
        *_publisher_parts(projection, live=live, moment=moment),
        *(
            _watcher(
                definition,
                watchers.get(definition.watcher_id),
                live=available,
                server=live,
                now=moment,
            )
            for definition in WATCHERS
        ),
        _data_update(release if live else None),
        *(_output(definition) for definition in SERVED_OUTPUTS),
    ]
    nodes = {part.node.node_id: part.node for part in parts}
    edges = [
        GraphEdge(
            source,
            target,
            0
            if source.startswith("publisher:")
            else 1
            if target == DATA_UPDATE_NODE
            else 2,
            _edge_state(source, target, nodes, live=available),
        )
        for source, target in flow_edges()
    ]
    return (
        f'<section id="przeplyw" class="shell source-flow"{refresh} aria-labelledby="flow-title">'
        + '<h2 id="flow-title">Jak dane trafiają do Minos</h2>'
        + '<p class="flow-lead">Minos codziennie sprawdza oficjalne serwisy wydawców, zapisuje zmiany i kilka razy dziennie aktualizuje dane w słownikach, gruperze i na stronach JGP.</p>'
        + _notice(projection, live=live, moment=moment)
        + f'<div class="graph-card" data-live="{"true" if available else "false"}">'
        + '<div class="graph-meta">'
        + (_legend() if available else "")
        + '<p class="graph-hint">Wybierz element, aby zobaczyć szczegóły.</p>'
        + '<button class="graph-motion" type="button" hidden>Zatrzymaj animację</button>'
        + "</div>"
        + render_graph(nodes, edges)
        + PANEL
        + "</div>"
        + '<div class="flow-details"><h3>Szczegóły elementów</h3><div class="flow-nodes">'
        + "".join(_article(part, nodes) for part in parts)
        + "</div></div>"
        + "</section>"
    )
