"""The checked-in data flow from official publishers through Minos's watchers.

One definition serves the watcher's schedules, the public status projection,
the `/zrodla` page and the README diagram, so none of them can drift apart.
It holds fixed labels and official addresses only, never live state.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class WatcherSchedule:
    run_mode: str
    cron_expression: str


@dataclass(frozen=True, slots=True)
class WatcherDefinition:
    watcher_id: str
    schedules: tuple[WatcherSchedule, ...]


@dataclass(frozen=True, slots=True)
class PublisherDefinition:
    publisher_id: str
    institution: str
    system: str
    official_url: str
    watcher_id: str
    takes: str


@dataclass(frozen=True, slots=True)
class ServedOutputDefinition:
    output_id: str
    public_path: str


@dataclass(frozen=True, slots=True)
class PublisherIncidentRule:
    """A tolerated publisher failure recorded as an incident on a successful run.

    The publisher fails from the newest such incident until an observation of
    `recovery_observation_kind` in a successful run is newer than it.
    """

    source_id: str
    incident_category: str
    publisher_id: str
    recovery_observation_kind: str


RSK_DAILY_CRON = "0 3 * * *"
RSK_WEEKLY_VERIFICATION_CRON = "0 4 * * 0"
BAW_DAILY_CRON = "0 5 * * *"
NFZ_DAILY_CRON = "0 4 * * *"
DATA_UPDATE_ON_CALENDAR = "*-*-* 01,07,13,19:30:00"
DATA_UPDATE_RANDOMIZED_DELAY = "10min"

WATCHERS: tuple[WatcherDefinition, ...] = (
    WatcherDefinition(
        "rsk",
        (
            WatcherSchedule("scheduled", RSK_DAILY_CRON),
            WatcherSchedule("weekly_verification", RSK_WEEKLY_VERIFICATION_CRON),
        ),
    ),
    WatcherDefinition("baw", (WatcherSchedule("scheduled", BAW_DAILY_CRON),)),
    WatcherDefinition("nfz", (WatcherSchedule("scheduled", NFZ_DAILY_CRON),)),
)

PUBLISHERS: tuple[PublisherDefinition, ...] = (
    PublisherDefinition(
        "rsk",
        "Centrum e-Zdrowia",
        "Rejestr Systemów Kodowania (RSK)",
        "https://rsk3.ezdrowie.gov.pl/",
        "rsk",
        "ICD-10 PL",
    ),
    PublisherDefinition(
        "baw",
        "Narodowy Fundusz Zdrowia",
        "Baza Aktów Własnych (BAW)",
        "https://baw.nfz.gov.pl/",
        "baw",
        "zarządzenia Prezesa NFZ, warunki JGP, katalogi produktów",
    ),
    PublisherDefinition(
        "nfz_gov",
        "Narodowy Fundusz Zdrowia",
        "nfz.gov.pl",
        "https://www.nfz.gov.pl/",
        "nfz",
        "komunikaty i aktualności, taryfy JGP, plik ICD-9 PL",
    ),
    PublisherDefinition(
        "nfz_slowniki",
        "Narodowy Fundusz Zdrowia",
        "Centralny Słownik (CZS)",
        "https://slowniki.nfz.gov.pl/",
        "nfz",
        "słowniki ICD-9 PL i MODTAR",
    ),
    PublisherDefinition(
        "aotmit",
        "Agencja Oceny Technologii Medycznych i Taryfikacji",
        "BIP AOTMiT",
        "https://bip.aotm.gov.pl/",
        "nfz",
        "obwieszczenia taryfowe",
    ),
    PublisherDefinition(
        "sejm_eli",
        "Kancelaria Sejmu",
        "API ELI",
        "https://api.sejm.gov.pl/",
        "nfz",
        "akty prawne",
    ),
    PublisherDefinition(
        "dane_gov",
        "Narodowy Fundusz Zdrowia",
        "dane.gov.pl, zbiór 2581",
        "https://dane.gov.pl/",
        "nfz",
        "miesięczny raport JGP",
    ),
)

DATA_UPDATE_NODE = "data_update"

SERVED_OUTPUTS: tuple[ServedOutputDefinition, ...] = (
    ServedOutputDefinition("dictionaries", "/slowniki"),
    ServedOutputDefinition("grouper", "/gruper"),
    ServedOutputDefinition("jgp_pages", "/jgp"),
)


def publisher_node(publisher_id: str) -> str:
    return f"publisher:{publisher_id}"


def watcher_node(watcher_id: str) -> str:
    return f"watcher:{watcher_id}"


def output_node(output_id: str) -> str:
    return f"output:{output_id}"


def flow_edges() -> tuple[tuple[str, str], ...]:
    """Every arrow of the flow: publisher to its watcher, watcher to the data
    update, data update to each served output."""
    return (
        *(
            (publisher_node(item.publisher_id), watcher_node(item.watcher_id))
            for item in PUBLISHERS
        ),
        *((watcher_node(item.watcher_id), DATA_UPDATE_NODE) for item in WATCHERS),
        *((DATA_UPDATE_NODE, output_node(item.output_id)) for item in SERVED_OUTPUTS),
    )


# Why: an unlisted step is the watcher's own failure, never guessed onto a publisher.
STEP_PUBLISHERS: dict[str, str] = {
    "rsk:role_catalog": "rsk",
    "rsk:catalog_metadata": "rsk",
    "rsk:product_download": "rsk",
    "baw:relations": "baw",
    "baw:document_detail": "baw",
    "baw:file_download": "baw",
    "baw:recheck": "baw",
    "nfz:listing": "nfz_gov",
    "nfz:order_detail": "nfz_gov",
    "nfz:baw_order_detail": "baw",
    "nfz:signal_listing": "nfz_gov",
    "nfz:signal_detail": "nfz_gov",
    "nfz:jgp_listing": "nfz_gov",
    "nfz:jgp_detail": "nfz_gov",
    "nfz:jgp_file": "nfz_gov",
    "nfz:icd9_companion_page": "nfz_gov",
    "nfz:icd9_companion_file": "nfz_gov",
    "nfz:czs_discovery": "nfz_slowniki",
    "nfz:czs_xml": "nfz_slowniki",
    "nfz:czs_display": "nfz_slowniki",
    "nfz:rsk_icd9_catalog": "rsk",
    "nfz:aotmit_listing": "aotmit",
    "nfz:aotmit_pdf": "aotmit",
    "nfz:eli_act": "sejm_eli",
    "nfz:dane_gov_listing": "dane_gov",
    "nfz:dane_gov_report": "dane_gov",
}

PUBLISHER_INCIDENT_RULES: tuple[PublisherIncidentRule, ...] = (
    PublisherIncidentRule(
        "nfz", "jgp_statistics_unreachable", "dane_gov", "jgp_statistics_report"
    ),
)

# Why: only the NFZ watcher reads several publishers; its unknown categories are dropped.
SOURCE_CHANGE_PUBLISHERS: dict[str, str] = {"rsk": "rsk", "baw": "baw"}
NFZ_CHANGE_PUBLISHERS: dict[str, str] = {
    "nfz_hospital_order": "nfz_gov",
    "nfz_news": "nfz_gov",
    "nfz_project_notice": "nfz_gov",
    "nfz_jgp_notice": "nfz_gov",
    "czs_dictionary": "nfz_slowniki",
    "aotmit_tariff_signal": "aotmit",
    "eli_legal_dictionary": "sejm_eli",
    "jgp_statistics_report": "dane_gov",
}


def change_publisher(source_id: str, change_category: str) -> str | None:
    if source_id == "nfz":
        return NFZ_CHANGE_PUBLISHERS.get(change_category)
    return SOURCE_CHANGE_PUBLISHERS.get(source_id)
