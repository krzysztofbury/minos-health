"""Server-rendered data flow at the top of `/zrodla`, with each source's live state.

The flow and schedules come from the checked-in definition, so the static
edge build renders the same flow with live state marked unavailable. Live
state comes only from the validated public status projection; anything that
cannot be read is shown as unavailable, never as a stale success.
"""

import html
import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from minos.domain.source_flow import (
    DATA_UPDATE_ON_CALENDAR,
    DATA_UPDATE_RANDOMIZED_DELAY,
    PUBLISHERS,
    WATCHERS,
    PublisherDefinition,
    WatcherDefinition,
)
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
OUTPUTS = (
    (
        "/slowniki",
        "Słowniki",
        "ICD-10 PL, ICD-9 PL i ICD-11 w wyszukiwarce i przeglądarce słowników.",
    ),
    (
        "/gruper",
        "Gruper",
        "Grupy JGP wyliczone z rozpoznań i procedur według zarządzeń NFZ.",
    ),
    (
        "/jgp",
        "Grupy JGP",
        "Charakterystyki grup, taryfy i statystyki hospitalizacji.",
    ),
)
CATALOG_FILTERS = {
    "rsk": ("rsk", "all"),
    "baw": ("baw", "all"),
    "nfz_gov": ("nfz", "nfz"),
    "nfz_slowniki": ("nfz", "nfz"),
    "aotmit": ("nfz", "aotmit"),
    "sejm_eli": ("nfz", "eli"),
    "dane_gov": ("nfz", "nfz"),
}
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


def data_update_text() -> str:
    match = _ON_CALENDAR.fullmatch(DATA_UPDATE_ON_CALENDAR)
    delay = _DELAY.fullmatch(DATA_UPDATE_RANDOMIZED_DELAY)
    if match is None or delay is None:
        raise ValueError("unsupported data update schedule")
    minute = int(match[2])
    hours = [int(hour) for hour in match[1].split(",")]
    if any(hour > 23 for hour in hours) or minute > 59:
        raise ValueError("unsupported data update schedule")
    winter = ", ".join(f"{(hour + 1) % 24:02d}:{minute:02d}" for hour in hours)
    summer = ", ".join(f"{(hour + 2) % 24:02d}:{minute:02d}" for hour in hours)
    return (
        f"{len(hours)} razy dziennie: {winter} (w czasie letnim {summer}),"
        + f" z opóźnieniem do {delay[1]} min"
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


def _catalog_link(publisher_id: str, *, server: bool) -> str:
    source, publisher = CATALOG_FILTERS[publisher_id]
    href = f"/zrodla/{source}" if server else "#catalog"
    return (
        f'<a class="card-link" href="{href}" data-catalog-source="{source}"'
        + f' data-catalog-publisher="{publisher}">Pokaż w katalogu wersji</a>'
    )


def _publisher(
    definition: PublisherDefinition,
    status: PublisherStatus | None,
    watcher: WatcherStatus | None,
    *,
    live: bool,
    server: bool,
    now: datetime,
) -> str:
    watcher_definition = next(
        item for item in WATCHERS if item.watcher_id == definition.watcher_id
    )
    facts = [
        _fact(
            "Sprawdza",
            _e(
                WATCHER_NAMES[definition.watcher_id]
                + ", "
                + _schedule_text(watcher_definition)
            ),
        ),
    ]
    details = [
        _fact("Wydawca", _e(definition.institution)),
        _fact("Minos pobiera", _e(definition.takes)),
    ]
    badge = ""
    reason = ""
    state = "static"
    if live:
        overdue = _overdue(watcher, now)
        result = "unknown" if status is None or overdue else status.result
        attempt_failed = (
            status is not None and not overdue and _attempt_failed(status, watcher)
        )
        state = "failing" if attempt_failed else result
        badge = _badge("attempt_failed" if attempt_failed else result)
        if status is not None:
            if status.last_checked_at is not None:
                label = (
                    "Ostatnie udane sprawdzenie"
                    if attempt_failed
                    else "Ostatnie sprawdzenie"
                )
                facts.append(_fact(label, _time(status.last_checked_at)))
            details.append(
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
            details.append(_fact("Następne sprawdzenie", _time(due)))
    return (
        f'<article class="flow-node" data-state="{state}" data-publisher="{_e(definition.publisher_id)}">'
        + f"<header><h4>{_e(definition.system)}</h4>{badge}</header>"
        + '<dl class="flow-facts">'
        + "".join(facts)
        + "</dl>"
        + reason
        + '<details class="fold flow-detail">'
        + f'<summary>Szczegóły<span class="visually-hidden">: {_e(definition.system)}</span></summary>'
        + '<div class="fold-body"><dl class="flow-facts">'
        + "".join(details)
        + "</dl>"
        + f'<a class="card-link" href="{_e(definition.official_url)}">Oficjalny serwis</a>'
        + _catalog_link(definition.publisher_id, server=server)
        + "</div></details></article>"
    )


def _watcher(
    definition: WatcherDefinition,
    status: WatcherStatus | None,
    *,
    live: bool,
    now: datetime,
) -> str:
    reads = ", ".join(
        publisher.system
        for publisher in PUBLISHERS
        if publisher.watcher_id == definition.watcher_id
    )
    facts = [
        _fact("Czyta", _e(reads)),
        _fact("Harmonogram", _e(_schedule_text(definition))),
    ]
    badge = ""
    reason = ""
    state = "static"
    if live:
        overdue = _overdue(status, now)
        result = "unknown" if status is None or overdue else status.result
        state = result
        badge = _badge(result)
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
    return (
        f'<article class="flow-node" data-state="{state}" data-watcher="{_e(definition.watcher_id)}">'
        + f"<header><h4>{_e(WATCHER_NAMES[definition.watcher_id])}</h4>{badge}</header>"
        + '<dl class="flow-facts">'
        + "".join(facts)
        + "</dl>"
        + reason
        + "</article>"
    )


def _data_update(release: str | None) -> str:
    facts = [
        _fact(
            "Co robi",
            "Buduje nowe wydanie danych ze zmian zapisanych przez obserwatorów i włącza je w API.",
        ),
        _fact("Harmonogram", _e(data_update_text())),
    ]
    if release is not None:
        facts.append(_fact("Wydanie danych w API", f"<code>{_e(release)}</code>"))
    return (
        '<article class="flow-node" data-state="static" data-update>'
        + "<header><h4>Aktualizacja danych</h4></header>"
        + '<dl class="flow-facts">'
        + "".join(facts)
        + "</dl>"
        + '<p class="flow-reason">Stan przebiegów aktualizacji nie jest tu publikowany.</p>'
        + "</article>"
    )


def _outputs() -> str:
    return "".join(
        f'<article class="flow-node" data-state="static"><header><h4><a href="{path}">{_e(name)}</a></h4></header><p>{_e(text)}</p></article>'
        for path, name, text in OUTPUTS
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


def render_source_flow(
    projection: SourceStatusProjection | None,
    *,
    live: bool,
    now: datetime | None = None,
    release: str | None = None,
) -> str:
    """The flow section; `live=False` is the static edge build without state."""
    moment = now or datetime.now(UTC)
    watchers = (
        {} if projection is None else {s.watcher_id: s for s in projection.watchers}
    )
    publishers = (
        {} if projection is None else {s.publisher_id: s for s in projection.publishers}
    )
    available = live and projection is not None
    refresh = ""
    if live:
        refresh = f' data-status="{_e(_status_key(projection))}"'
        stale_at = _stale_at(watchers.values(), moment)
        if stale_at is not None:
            refresh += f' data-stale-at="{_e(stale_at)}"'
    if projection is None or not available:
        notice = f'<p class="flow-notice is-unavailable">{_e(UNAVAILABLE)}</p>'
    elif all(
        _overdue(watchers.get(watcher.watcher_id), moment)
        or watchers.get(watcher.watcher_id) is None
        for watcher in WATCHERS
    ):
        notice = (
            '<p class="flow-notice is-stale">Monitor źródeł nie raportuje.'
            + " Żaden obserwator nie zapisał zaplanowanego sprawdzenia; stan poniżej może być nieaktualny."
            + f' Sprawdź <a href="{STATUS_PAGE}">status.minoshealth.pl</a>.</p>'
        )
    else:
        notice = (
            '<p class="flow-notice">Stan z '
            + _time(projection.generated_at)
            + ". Pokazujemy także nieudane sprawdzenia.</p>"
        )
    return (
        f'<section id="przeplyw" class="shell source-flow"{refresh} aria-labelledby="flow-title">'
        + '<h2 id="flow-title">Jak dane trafiają do Minos</h2>'
        + '<p class="flow-lead">Minos codziennie sprawdza oficjalne serwisy wydawców, zapisuje zmiany i kilka razy dziennie aktualizuje dane w słownikach, gruperze i na stronach JGP.</p>'
        + '<a class="card-link" href="#catalog">Przejdź do katalogu wersji</a>'
        + notice
        + '<ol class="flow-stages">'
        + '<li class="flow-stage"><h3>Wydawcy</h3><div class="flow-nodes">'
        + "".join(
            _publisher(
                definition,
                publishers.get(definition.publisher_id),
                watchers.get(definition.watcher_id),
                live=available,
                server=live,
                now=moment,
            )
            for definition in PUBLISHERS
        )
        + "</div></li>"
        + '<li class="flow-stage"><h3>Minos: obserwatorzy i aktualizacja danych</h3><div class="flow-nodes">'
        + "".join(
            _watcher(
                definition,
                watchers.get(definition.watcher_id),
                live=available,
                now=moment,
            )
            for definition in WATCHERS
        )
        + _data_update(release if live else None)
        + "</div></li>"
        + '<li class="flow-stage"><h3>Co z tego korzystasz</h3><div class="flow-nodes">'
        + _outputs()
        + "</div></li>"
        + "</ol></section>"
    )
