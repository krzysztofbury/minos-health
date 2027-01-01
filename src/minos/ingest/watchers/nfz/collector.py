"""Archive official NFZ hospital publication evidence and request BAW checks."""

import hashlib
import json
import re
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime
from typing import ClassVar, cast, final

import httpx
from defusedxml.ElementTree import fromstring as safe_fromstring
from loguru import logger
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from minos.ingest.watchers.aotmit.client import (
    AotmitRetryableError,
    AotmitSourceError,
    create_aotmit_client,
    honor_retry_after,
)
from minos.ingest.watchers.aotmit.client import (
    fetch_listing as fetch_aotmit_listing,
)
from minos.ingest.watchers.aotmit.client import (
    fetch_pdf as fetch_aotmit_pdf,
)
from minos.ingest.watchers.archive import (
    BlobArchiveError,
    BlobStagingArea,
    BlobStagingError,
    StagedBlobWriter,
)
from minos.ingest.watchers.baw.client import (
    BawRetryableError,
    create_baw_client,
    get_json,
)
from minos.ingest.watchers.config import NfzConfiguration, RskSettings
from minos.ingest.watchers.control import (
    BawDispatchDraft,
    ChangeDraft,
    IncidentDraft,
    JsonValue,
    ObservationBlob,
    ObservationDraft,
    RecordedPage,
)
from minos.ingest.watchers.czs.client import (
    CzsRetryableError,
    CzsSourceError,
    create_czs_client,
    discover_version,
    fetch_pinned_xml,
)
from minos.ingest.watchers.czs.display import fetch_display_version
from minos.ingest.watchers.dane_gov.client import (
    DaneGovRetryableError,
    DaneGovSourceError,
    ListedReport,
    NewestReport,
    ReportFile,
    ReportsResponse,
    create_dane_gov_client,
    fetch_newest_report,
    fetch_report,
)
from minos.ingest.watchers.eli.client import (
    WATCHED,
    EliResponse,
    EliRetryableError,
    EliSourceError,
    create_eli_client,
    fetch_act,
    findings,
)
from minos.ingest.watchers.failure import mark_step, transport_failure_details
from minos.ingest.watchers.nfz.article import (
    ContentBudget,
    NfzArticle,
    parse_article,
)
from minos.ingest.watchers.nfz.discovery import (
    MAX_HOSPITAL_LISTING_PAGES,
    HospitalOrderCandidate,
    NfzListingError,
    NfzRetryableError,
    create_nfz_client,
    fetch_hospital_listing_evidence,
    fetch_order_detail_evidence,
    hospital_listing_url,
    verify_baw_candidate,
)
from minos.ingest.watchers.nfz.icd9 import fetch_companion, fetch_companion_page
from minos.ingest.watchers.nfz.jgp import fetch_jgp_file, parse_jgp_files
from minos.ingest.watchers.nfz.signals import (
    NfzSignal,
    fetch_signal_detail,
    fetch_signal_listing,
)
from minos.ingest.watchers.protocols import (
    CollectedRun,
    CollectionContext,
    RetryableWatcherError,
    SourceDriftWatcherError,
    WatcherRuntimeError,
)
from minos.ingest.watchers.rsk.client import (
    RSK_RETRYABLE_STATUS_CODES,
    RskDeadlineExceededError,
    RskRefusedError,
    create_rsk_client,
    get_rsk_catalog_basic_info,
    parse_rsk_catalog_basic_info,
)
from minos.ingest.watchers.worker_proxy import worker_evidence

_MAX_CANDIDATES = 8
_MAX_KNOWN_DOCUMENTS = 1024
_MAX_SIGNALS = 256
# Why: dane.gov.pl and RSK block foreign addresses; past this long the owner must hear of it.
_OUTAGE_GRACE_MS = 7 * 86_400_000
_STATISTICS_BUDGET_S = 180.0
_REPORT_BUDGET_S = 240.0
_REPORT_MINIMUM_S = 30.0
# Why: archiving the report and committing the run must still fit the claim deadline.
_REPORT_RESERVE_S = 180.0
_RSK_BUDGET_S = 60.0
_RSK_MINIMUM_S = 5.0
_DEADLINE_HEADROOM_S = 15.0
_BASELINE_NOTICE = NfzSignal(
    "news",
    8987,
    "Komunikat dla świadczeniodawców",
    "2026 JGP settlement notice",
    "2026-07-29",
    "https://www.nfz.gov.pl/aktualnosci/aktualnosci-centrali/"
    + "komunikat-dla-swiadczeniodawcow,8987.html",
)


_MONTH = r"20[0-9]{2}-(?:0[1-9]|1[0-2])"


class _Cursor(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True)

    schema_version: int = Field(ge=1, le=2)
    details: dict[str, str] = Field(max_length=_MAX_KNOWN_DOCUMENTS)
    czs: dict[str, str] = Field(default_factory=dict, max_length=3)
    signals: dict[str, str] = Field(default_factory=dict, max_length=_MAX_SIGNALS)
    jgp_files: dict[str, str] = Field(default_factory=dict, max_length=32)
    baseline_notice_recorded: bool = False
    aotmit: dict[str, str] = Field(default_factory=dict, max_length=32)
    eli: dict[str, str] = Field(default_factory=dict, max_length=len(WATCHED))
    statistics: dict[str, str] = Field(default_factory=dict, max_length=4)
    statistics_files: dict[str, str] = Field(default_factory=dict, max_length=4)
    icd9_xlsx: dict[str, str] = Field(default_factory=dict, max_length=1)
    reported_disagreements: list[str] = Field(default_factory=list, max_length=64)
    rsk: dict[str, str] = Field(default_factory=dict, max_length=1)

    @field_validator("rsk")
    @classmethod
    def validate_rsk(cls, states: dict[str, str]) -> dict[str, str]:
        for name, value in states.items():
            if (
                name != "unreachable_since"
                or re.fullmatch(r"[1-9][0-9]{12}", value) is None
            ):
                raise ValueError("RSK cursor entry is invalid")
        return states

    @field_validator("details")
    @classmethod
    def validate_details(cls, details: dict[str, str]) -> dict[str, str]:
        for document_id, digest in details.items():
            if re.fullmatch(r"[1-9][0-9]{0,9}", document_id) is None:
                raise ValueError("NFZ cursor document ID is invalid")
            if int(document_id) > 2_147_483_647:
                raise ValueError("NFZ cursor document ID exceeds its bound")
            if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError("NFZ cursor document digest is invalid")
        return details

    @field_validator("czs")
    @classmethod
    def validate_czs(cls, versions: dict[str, str]) -> dict[str, str]:
        for key, value in versions.items():
            if key != "ICD9" and re.fullmatch(r"MODTAR:20[0-9]{2}:SZP", key) is None:
                raise ValueError("unknown CZS cursor channel")
            if re.fullmatch(r"[1-9][0-9]{0,5}:[0-9a-f]{64}", value) is None:
                raise ValueError("CZS cursor digest is invalid")
        return versions

    @field_validator("signals")
    @classmethod
    def validate_signals(cls, signals: dict[str, str]) -> dict[str, str]:
        for key, digest in signals.items():
            if re.fullmatch(r"(?:news|project|jgp):[1-9][0-9]{0,9}", key) is None:
                raise ValueError("NFZ signal cursor key is invalid")
            if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError("NFZ signal cursor digest is invalid")
        return signals

    @field_validator("jgp_files")
    @classmethod
    def validate_jgp_files(cls, files: dict[str, str]) -> dict[str, str]:
        for url, digest in files.items():
            if (
                re.fullmatch(
                    r"https://www\.nfz\.gov\.pl/download/gfx/nfz/pl/defaultaktualnosci/354/"
                    + r"[1-9][0-9]{0,9}/[1-9][0-9]{0,2}/[a-zA-Z0-9_.-]{3,160}\.(?:docx|xlsx)",
                    url,
                )
                is None
            ):
                raise ValueError("NFZ JGP cursor file URL is invalid")
            if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError("NFZ JGP cursor digest is invalid")
        return files

    @field_validator("aotmit")
    @classmethod
    def validate_aotmit(cls, files: dict[str, str]) -> dict[str, str]:
        for url, digest in files.items():
            if (
                not url.startswith(
                    "https://bip.aotm.gov.pl/assets/files/taryfikacja/taryfy/obwieszczenia/"
                )
                or len(url) > 256
            ):
                raise ValueError("AOTMiT cursor URL is invalid")
            if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError("AOTMiT cursor digest is invalid")
        return files

    @field_validator("eli")
    @classmethod
    def validate_eli(cls, states: dict[str, str]) -> dict[str, str]:
        names = {item.name for item in WATCHED}
        for name, digest in states.items():
            if name not in names or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError("ELI cursor entry is invalid")
        return states

    @field_validator("statistics")
    @classmethod
    def validate_statistics(cls, states: dict[str, str]) -> dict[str, str]:
        for name, value in states.items():
            shape = {
                "month": r"20[0-9]{2}-[0-9]{2}",
                "unreachable_since": r"[1-9][0-9]{12}",
            }.get(name, r"[0-9a-f]{64}")
            if (
                name not in ("month", "report", "problems", "unreachable_since")
                or re.fullmatch(shape, value) is None
            ):
                raise ValueError("statistics cursor entry is invalid")
        return states

    @field_validator("statistics_files")
    @classmethod
    def validate_statistics_files(cls, states: dict[str, str]) -> dict[str, str]:
        for name, value in states.items():
            shape = {
                "failed": _MONTH,
                "unreachable_since": r"[1-9][0-9]{12}",
            }.get(name, r"[0-9a-f]{64}:[0-9a-f]{64}:[1-9][0-9]{12}")
            if (
                name not in ("failed", "unreachable_since")
                and re.fullmatch(_MONTH, name) is None
            ) or re.fullmatch(shape, value) is None:
                raise ValueError("statistics file cursor entry is invalid")
        return states

    @field_validator("icd9_xlsx")
    @classmethod
    def validate_icd9_xlsx(cls, files: dict[str, str]) -> dict[str, str]:
        for url, digest in files.items():
            if (
                re.fullmatch(
                    r"https://www\.nfz\.gov\.pl/download/gfx/nfz/pl/defaultstronaopisowa/782/1/2/"
                    + r"[a-zA-Z0-9_.-]{3,140}\.xlsx",
                    url,
                )
                is None
            ):
                raise ValueError("NFZ ICD-9 cursor URL is invalid")
            if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
                raise ValueError("NFZ ICD-9 cursor digest is invalid")
        return files

    @field_validator("reported_disagreements")
    @classmethod
    def validate_disagreements(cls, identifiers: list[str]) -> list[str]:
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("duplicate NFZ disagreement ID")
        if any(re.fullmatch(r"[0-9a-f]{64}", value) is None for value in identifiers):
            raise ValueError("NFZ disagreement ID is invalid")
        return identifiers


@final
class _PageContents:
    """Compares each page of a run with the last content recorded for it."""

    def __init__(self, recorded: Mapping[str, RecordedPage]) -> None:
        self._recorded = recorded
        self._budget = ContentBudget()
        self.unverified: list[JsonValue] = []

    def compare(
        self,
        page: str,
        url: str,
        article: NfzArticle,
        known_digest: str | None,
        digest: str,
    ) -> tuple[dict[str, JsonValue], RecordedPage | None]:
        """Return the content to record, if any, and the content it replaces."""
        recorded = self._recorded.get(page)
        if recorded is not None and recorded.sha256 == article.sha256:
            return {}, None
        content: dict[str, JsonValue] = {"content": self._budget.record(page, article)}
        if known_digest is None:
            return content, None
        if recorded is None and known_digest != digest:
            self.unverified.append(url)
        return content, recorded


@final
class NfzSourceCollector:
    def __init__(
        self,
        staging: BlobStagingArea,
        *,
        nfz_client_factory: Callable[
            [], AbstractContextManager[httpx.Client]
        ] = create_nfz_client,
        baw_client_factory: Callable[
            [], AbstractContextManager[httpx.Client]
        ] = create_baw_client,
        czs_client_factory: Callable[
            [], AbstractContextManager[httpx.Client]
        ] = create_czs_client,
        aotmit_client_factory: Callable[
            [], AbstractContextManager[httpx.Client]
        ] = create_aotmit_client,
        eli_client_factory: Callable[
            [], AbstractContextManager[httpx.Client]
        ] = create_eli_client,
        dane_gov_client_factory: Callable[
            [], AbstractContextManager[httpx.Client]
        ] = create_dane_gov_client,
        rsk_client_factory: Callable[
            [RskSettings], AbstractContextManager[httpx.Client]
        ] = create_rsk_client,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        self._staging = staging
        self._nfz_client_factory = nfz_client_factory
        self._baw_client_factory = baw_client_factory
        self._czs_client_factory = czs_client_factory
        self._aotmit_client_factory = aotmit_client_factory
        self._eli_client_factory = eli_client_factory
        self._dane_gov_client_factory = dane_gov_client_factory
        self._rsk_client_factory = rsk_client_factory
        self._now_ms = now_ms or (lambda: time.time_ns() // 1_000_000)

    @contextmanager
    def collect(self, context: CollectionContext) -> Generator[CollectedRun]:
        try:
            yield self._collect(context)
        except (
            httpx.TransportError,
            BawRetryableError,
            NfzRetryableError,
            CzsRetryableError,
            AotmitRetryableError,
            EliRetryableError,
            DaneGovRetryableError,
        ):
            raise RetryableWatcherError("transient NFZ publication failure") from None
        except (
            NfzListingError,
            CzsSourceError,
            AotmitSourceError,
            EliSourceError,
            DaneGovSourceError,
        ):
            raise SourceDriftWatcherError("NFZ publication contract changed") from None

    def _collect(self, context: CollectionContext) -> CollectedRun:
        try:
            _ = NfzConfiguration.model_validate(context.configuration)
            prior = (
                _Cursor.model_validate(context.cursor)
                if context.cursor
                else _Cursor(schema_version=1, details={})
            )
        except ValidationError:
            raise WatcherRuntimeError(
                "stored NFZ configuration or cursor is invalid"
            ) from None
        self._require_deadline(context)
        observations: list[ObservationDraft] = []
        changes: list[ChangeDraft] = []
        incidents: list[IncidentDraft] = []
        dispatches: list[BawDispatchDraft] = []
        details = dict(prior.details)
        czs = dict(prior.czs)
        modtar_year = datetime.fromtimestamp(self._now_ms() / 1000, UTC).year
        if not 2020 <= modtar_year <= 2100:
            raise WatcherRuntimeError("NFZ watcher year is outside the supported range")
        signals = dict(prior.signals)
        jgp_files = dict(prior.jgp_files)
        aotmit = dict(prior.aotmit)
        eli = dict(prior.eli)
        statistics = dict(prior.statistics)
        statistics_files = dict(prior.statistics_files)
        icd9_xlsx = dict(prior.icd9_xlsx)
        rsk = dict(prior.rsk)
        reported_disagreements = set(prior.reported_disagreements)
        archived: set[str] = set()
        contents = _PageContents(context.recorded_pages)
        with (
            self._nfz_client_factory() as nfz_client,
            self._baw_client_factory() as baw_client,
        ):
            candidates = self._collect_hospital_listing(
                context, nfz_client, observations, archived
            )
            for candidate in candidates:
                self._require_deadline(context)
                mark_step("nfz:order_detail")
                detail, document_id = fetch_order_detail_evidence(nfz_client, candidate)
                article = parse_article(detail.body, candidate.url)
                mark_step("nfz:baw_order_detail")
                baw_response = get_json(
                    baw_client, f"/api/documents/4/details/{document_id}/null"
                )
                _ = verify_baw_candidate(baw_response, candidate, document_id)
                detail_digest = self._archive(
                    context, detail.body, "text/html", archived
                )
                baw_digest = self._archive(
                    context, baw_response.body, "application/json", archived
                )
                key = str(document_id)
                page = f"order:{key}"
                content, replaced = contents.compare(
                    page, candidate.url, article, details.get(key), detail_digest
                )
                observation = self._observation(
                    context,
                    "nfz_order_detail",
                    candidate.url,
                    detail_digest,
                    {
                        "act_number": candidate.act_number,
                        "baw_document_id": document_id,
                        "published_date": candidate.published_date,
                        "baw_metadata_sha256": baw_digest,
                        "response_headers": cast(dict[str, JsonValue], detail.headers),
                        **content,
                    },
                    (ObservationBlob("baw_metadata", 0, baw_digest),),
                )
                observations.append(observation)
                if key not in details:
                    if len(details) >= _MAX_KNOWN_DOCUMENTS:
                        raise SourceDriftWatcherError(
                            "NFZ seen-document cursor is full"
                        )
                    dispatches.append(
                        BawDispatchDraft(
                            document_id, candidate.url, observation.observation_id
                        )
                    )
                    changes.append(
                        ChangeDraft(
                            _digest(
                                ["nfz_hospital_order", context.source_id, document_id]
                            ),
                            observation.observation_id,
                            "nfz_hospital_order",
                            {
                                "act_number": candidate.act_number,
                                "baw_document_id": document_id,
                            },
                        )
                    )
                elif replaced is not None:
                    incidents.append(
                        self._content_incident(
                            context,
                            "nfz_detail_changed",
                            page,
                            {"document_id": document_id},
                            (details[key], replaced),
                            (observation, article),
                        )
                    )
                details[key] = detail_digest
            baseline_notice_recorded = self._collect_signals(
                context,
                nfz_client,
                observations,
                changes,
                incidents,
                signals,
                contents,
                archived,
                prior.baseline_notice_recorded or "news:8987" in signals,
            )
            self._collect_jgp(
                context,
                nfz_client,
                observations,
                changes,
                incidents,
                signals,
                jgp_files,
                contents,
                archived,
            )
        if contents.unverified:
            incidents.append(
                IncidentDraft(
                    _digest(["nfz_content_baseline", context.run.identity.run_id]),
                    "nfz_content_baseline",
                    {"unverified_pages": contents.unverified},
                )
            )
        with self._czs_client_factory() as czs_client:
            icd9_symbol = ""
            icd9_xml_digest = ""
            for channel in ("ICD9", f"MODTAR:{modtar_year}:SZP"):
                self._require_deadline(context)
                mark_step("nfz:czs_discovery")
                if channel == "ICD9":
                    version, soap = discover_version(czs_client, "ICD9")
                else:
                    version, soap = discover_version(
                        czs_client, "MODTAR", year=modtar_year, grouper_type="SZP"
                    )
                mark_step("nfz:czs_xml")
                xml = fetch_pinned_xml(czs_client, version)
                soap_digest = self._archive(
                    context, soap.body, soap.media_type, archived
                )
                xml_digest = self._archive(context, xml.body, xml.media_type, archived)
                if channel == "ICD9":
                    icd9_symbol = safe_fromstring(xml.body).attrib["symbol"]
                    icd9_xml_digest = xml_digest
                url = (
                    "https://slowniki.nfz.gov.pl/WersjeSlownikow/PobierzXml"
                    f"?kodSlownika={version.code}&nrGen={version.generation}"
                )
                observation = self._observation(
                    context,
                    "czs_dictionary",
                    url,
                    xml_digest,
                    {
                        "code": version.code,
                        "generation": version.generation,
                        "generated_at": version.generated_at,
                        "year": version.year,
                        "grouper_type": version.grouper_type,
                        "soap_sha256": soap_digest,
                        "soap_response_headers": cast(
                            dict[str, JsonValue], soap.headers
                        ),
                        "xml_response_headers": cast(dict[str, JsonValue], xml.headers),
                    },
                    (ObservationBlob("soap_discovery", 0, soap_digest),),
                )
                observations.append(observation)
                if version.code == "MODTAR":
                    mark_step("nfz:czs_display")
                    display, redirect, info, current_page = fetch_display_version(
                        czs_client, version
                    )
                    display_blobs: list[ObservationBlob] = []
                    redirect_digest = (
                        self._archive(context, redirect.body, "text/html", archived)
                        if redirect.body
                        else None
                    )
                    if redirect_digest is not None:
                        display_blobs.append(
                            ObservationBlob(
                                "current_version_redirect", 0, redirect_digest
                            )
                        )
                    if current_page is not None:
                        display_blobs.append(
                            ObservationBlob(
                                "current_version_page",
                                0,
                                self._archive(
                                    context, current_page.body, "text/html", archived
                                ),
                            )
                        )
                    info_digest = self._archive(
                        context, info.body, "text/html", archived
                    )
                    observations.append(
                        self._observation(
                            context,
                            "czs_modtar_display",
                            f"https://slowniki.nfz.gov.pl/WersjeSlownikow/Index/{display.page_id}?kod=MODTAR",
                            info_digest,
                            {
                                "display_label": display.label,
                                "technical_generation": display.technical_generation,
                                "effective_from": display.effective_from,
                                "published_date": display.published_date,
                                "pinned_xml_sha256": xml_digest,
                                "soap_sha256": soap_digest,
                                "redirect_sha256": redirect_digest,
                                "redirect_status": 302,
                                "redirect_location": redirect.headers["location"],
                                "response_headers": cast(
                                    dict[str, JsonValue], info.headers
                                ),
                            },
                            tuple(display_blobs),
                        )
                    )
                previous = czs.get(channel)
                current = f"{version.generation}:{xml_digest}"
                if previous is not None and version.generation < int(
                    previous.split(":", 1)[0]
                ):
                    raise CzsSourceError("CZS dictionary generation regressed")
                if previous != current:
                    if previous is not None and previous.split(":", 1)[0] == str(
                        version.generation
                    ):
                        incidents.append(
                            IncidentDraft(
                                _digest(
                                    [
                                        "czs_dictionary_bytes_changed",
                                        channel,
                                        previous,
                                        xml_digest,
                                        context.run.identity.run_id,
                                    ]
                                ),
                                "czs_dictionary_bytes_changed",
                                {
                                    "channel": channel,
                                    "old_sha256": previous.split(":", 1)[1],
                                    "new_sha256": xml_digest,
                                },
                            )
                        )
                    else:
                        changes.append(
                            ChangeDraft(
                                _digest(
                                    [
                                        "czs_dictionary",
                                        context.source_id,
                                        channel,
                                        version.generation,
                                    ]
                                ),
                                observation.observation_id,
                                "czs_dictionary",
                                {
                                    "channel": channel,
                                    "generation": version.generation,
                                    "sha256": xml_digest,
                                },
                            )
                        )
                    czs[channel] = current
            for key in tuple(czs):
                if (
                    key.startswith("MODTAR:")
                    and int(key.split(":", 2)[1]) < modtar_year - 1
                ):
                    del czs[key]
        with self._nfz_client_factory() as nfz_client:
            self._collect_icd9_companion(
                context,
                nfz_client,
                icd9_symbol,
                icd9_xml_digest,
                observations,
                incidents,
                icd9_xlsx,
                archived,
                reported_disagreements,
            )
        with self._aotmit_client_factory() as aotmit_client:
            self._collect_aotmit(
                context,
                aotmit_client,
                observations,
                changes,
                incidents,
                aotmit,
                archived,
            )
        with self._eli_client_factory() as eli_client:
            self._collect_eli(context, eli_client, observations, changes, eli, archived)
        self._crosscheck_rsk_icd9(
            context,
            icd9_symbol,
            icd9_xml_digest,
            observations,
            incidents,
            rsk,
            archived,
            reported_disagreements,
        )
        # Why: last, so a report is downloaded only when nothing else can fail the run.
        with self._dane_gov_client_factory() as dane_gov_client:
            self._collect_statistics(
                context,
                dane_gov_client,
                observations,
                changes,
                incidents,
                statistics,
                statistics_files,
                archived,
            )
        optional = {"rsk": rsk, "statistics_files": statistics_files}
        return CollectedRun(
            tuple(observations),
            cast(
                dict[str, JsonValue],
                _Cursor(
                    schema_version=2,
                    details=details,
                    czs=czs,
                    signals=signals,
                    jgp_files=jgp_files,
                    baseline_notice_recorded=baseline_notice_recorded,
                    aotmit=aotmit,
                    eli=eli,
                    statistics=statistics,
                    icd9_xlsx=icd9_xlsx,
                    reported_disagreements=sorted(reported_disagreements),
                    **optional,
                    # Why: an older watcher refuses these keys, so an empty one is left out.
                ).model_dump(
                    mode="json", exclude={key for key in optional if not optional[key]}
                ),
            ),
            tuple(changes),
            tuple(incidents),
            tuple(dispatches),
        )

    def _crosscheck_rsk_icd9(
        self,
        context: CollectionContext,
        symbol: str,
        czs_digest: str,
        observations: list[ObservationDraft],
        incidents: list[IncidentDraft],
        known: dict[str, str],
        archived: set[str],
        reported_disagreements: set[str],
    ) -> None:
        self._require_deadline(context)
        budget_s = self._budget_seconds(context, _RSK_BUDGET_S)
        if budget_s < _RSK_MINIMUM_S:
            # Why: a run that ran out of time says nothing about RSK, so no outage starts.
            logger.bind(
                event="rsk_icd9_crosscheck_skipped",
                source_id=context.source_id,
                run_id=context.run.identity.run_id,
            ).warning("No time left for the RSK ICD-9 cross-check")
            return
        settings = RskSettings.model_validate({})
        settings = settings.model_copy(
            update={
                "operation_deadline_seconds": min(
                    settings.operation_deadline_seconds, budget_s
                )
            }
        )
        mark_step("nfz:rsk_icd9_catalog")
        try:
            with self._rsk_client_factory(settings) as client:
                response = get_rsk_catalog_basic_info(client, settings, "00CD09")
        except (
            httpx.TransportError,
            httpx.HTTPStatusError,
            RskDeadlineExceededError,
            RskRefusedError,
        ) as error:
            if (
                isinstance(error, httpx.HTTPStatusError)
                and error.response.status_code not in RSK_RETRYABLE_STATUS_CODES
            ):
                raise SourceDriftWatcherError(
                    "RSK rejected the ICD-9 cross-check"
                ) from error
            if self._outage_within_grace(
                context, "rsk_icd9_crosscheck_unreachable", error, known, incidents
            ):
                return
            raise RetryableWatcherError(
                "RSK is unreachable past its grace period"
            ) from error
        _ = known.pop("unreachable_since", None)
        metadata = parse_rsk_catalog_basic_info(response, "00CD09")
        candidates: set[str] = set()
        for file in metadata.files:
            if file.extension == "xlsx" and file.file_name is not None:
                match = re.search(r"5\.([0-9]{1,3})", file.file_name)
                if match is not None:
                    candidates.add("5." + match[1])
        if len(candidates) != 1:
            raise SourceDriftWatcherError("RSK ICD-9 file version is ambiguous")
        rsk_symbol = next(iter(candidates))
        digest = self._archive(context, response.body, "application/json", archived)
        evidence: dict[str, JsonValue] = {
            "rsk_version": rsk_symbol,
            "czs_version": symbol,
            "czs_xml_sha256": czs_digest,
            "response_headers": cast(dict[str, JsonValue], dict(response.headers)),
        }
        if response.placement is not None:
            evidence["fetched_via"] = worker_evidence([response.placement])
        observations.append(
            self._observation(
                context, "rsk_icd9_crosscheck", response.source_url, digest, evidence
            )
        )
        incident_id = _digest(["czs_rsk_icd9_disagreement", rsk_symbol, symbol])
        if rsk_symbol != symbol and incident_id not in reported_disagreements:
            incidents.append(
                IncidentDraft(
                    incident_id,
                    "czs_rsk_icd9_disagreement",
                    {
                        "rsk_version": rsk_symbol,
                        "czs_version": symbol,
                        "rsk_metadata_sha256": digest,
                        "czs_xml_sha256": czs_digest,
                    },
                )
            )
            if len(reported_disagreements) >= 64:
                raise SourceDriftWatcherError("NFZ disagreement cursor is full")
            reported_disagreements.add(incident_id)

    def _collect_icd9_companion(
        self,
        context: CollectionContext,
        client: httpx.Client,
        symbol: str,
        czs_digest: str,
        observations: list[ObservationDraft],
        incidents: list[IncidentDraft],
        known: dict[str, str],
        archived: set[str],
        reported_disagreements: set[str],
    ) -> None:
        self._require_deadline(context)
        mark_step("nfz:icd9_companion_page")
        page, versions = fetch_companion_page(client)
        page_digest = self._archive(context, page.body, "text/html", archived)
        observations.append(
            self._observation(
                context,
                "nfz_icd9_companion_page",
                "https://www.nfz.gov.pl/dla-swiadczeniodawcy/slowniki/pliki-icd-9-pl/",
                page_digest,
                {"response_headers": cast(dict[str, JsonValue], page.headers)},
            )
        )
        latest = max(versions, key=lambda item: tuple(map(int, item.split("."))))
        incident_id = _digest(["nfz_icd9_czs_disagreement", latest, symbol])
        if latest != symbol and incident_id not in reported_disagreements:
            incidents.append(
                IncidentDraft(
                    incident_id,
                    "nfz_icd9_czs_disagreement",
                    {
                        "nfz_xlsx_latest_version": latest,
                        "czs_version": symbol,
                        "czs_xml_sha256": czs_digest,
                        "nfz_page_sha256": page_digest,
                    },
                )
            )
            if len(reported_disagreements) >= 64:
                raise SourceDriftWatcherError("NFZ disagreement cursor is full")
            reported_disagreements.add(incident_id)
        url = versions.get(symbol)
        if url is None:
            known.clear()
            return
        self._require_deadline(context)
        mark_step("nfz:icd9_companion_file")
        xlsx = fetch_companion(client, url)
        digest = self._archive(context, xlsx.body, "application/zip", archived)
        observations.append(
            self._observation(
                context,
                "nfz_icd9_companion",
                url,
                digest,
                {
                    "version": symbol,
                    "czs_xml_sha256": czs_digest,
                    "nfz_page_sha256": page_digest,
                    "response_headers": cast(dict[str, JsonValue], xlsx.headers),
                },
            )
        )
        previous = known.get(url)
        if previous is not None and previous != digest:
            incidents.append(
                IncidentDraft(
                    _digest(
                        [
                            "nfz_icd9_xlsx_changed",
                            url,
                            previous,
                            digest,
                            context.run.identity.run_id,
                        ]
                    ),
                    "nfz_icd9_xlsx_changed",
                    {"old_sha256": previous, "new_sha256": digest},
                )
            )
        known.clear()
        known[url] = digest

    def _collect_aotmit(
        self,
        context: CollectionContext,
        client: httpx.Client,
        observations: list[ObservationDraft],
        changes: list[ChangeDraft],
        incidents: list[IncidentDraft],
        known: dict[str, str],
        archived: set[str],
    ) -> None:
        self._require_deadline(context)
        mark_step("nfz:aotmit_listing")
        listing, notices = fetch_aotmit_listing(client)
        url = "https://bip.aotm.gov.pl/taryfikacja-swiadczen/860-taryfikacja-obwieszczenia"
        digest = self._archive(context, listing.body, "text/html", archived)
        observations.append(
            self._observation(
                context,
                "aotmit_listing",
                url,
                digest,
                {"response_headers": cast(dict[str, JsonValue], listing.headers)},
            )
        )
        recent_year = max(int(item.published[:4]) for item in notices)
        selected = [item for item in notices if int(item.published[:4]) == recent_year]
        if not selected or len(selected) > 12:
            raise AotmitSourceError(
                "AOTMiT recent hospital PDF set is outside its bound"
            )
        honor_retry_after(
            listing,
            remaining_seconds=(context.run.identity.deadline_at_ms - self._now_ms())
            / 1000,
        )
        current: dict[str, str] = {}
        for item in selected:
            self._require_deadline(context)
            mark_step("nfz:aotmit_pdf")
            pdf = fetch_aotmit_pdf(client, item)
            digest = self._archive(context, pdf.body, "application/pdf", archived)
            observation = self._observation(
                context,
                "aotmit_tariff_notice",
                item.url,
                digest,
                {
                    "title": item.title,
                    "published_date": item.published,
                    "response_headers": cast(dict[str, JsonValue], pdf.headers),
                },
            )
            observations.append(observation)
            previous = known.get(item.url)
            if previous is None:
                changes.append(
                    ChangeDraft(
                        # The run keeps a PDF that leaves the listing and returns
                        # from reusing a committed change ID (#289), as below.
                        _digest(
                            [
                                "aotmit_tariff_notice",
                                context.source_id,
                                item.url,
                                context.run.identity.run_id,
                            ]
                        ),
                        observation.observation_id,
                        "aotmit_tariff_signal",
                        {"title": item.title, "published_date": item.published},
                    )
                )
            elif previous != digest:
                incidents.append(
                    IncidentDraft(
                        _digest(
                            [
                                "aotmit_tariff_bytes_changed",
                                item.url,
                                previous,
                                digest,
                                context.run.identity.run_id,
                            ]
                        ),
                        "aotmit_tariff_bytes_changed",
                        {"old_sha256": previous, "new_sha256": digest},
                    )
                )
            current[item.url] = digest
            honor_retry_after(
                pdf,
                remaining_seconds=(context.run.identity.deadline_at_ms - self._now_ms())
                / 1000,
            )
        known.clear()
        known.update(current)

    def _collect_eli(
        self,
        context: CollectionContext,
        client: httpx.Client,
        observations: list[ObservationDraft],
        changes: list[ChangeDraft],
        known: dict[str, str],
        archived: set[str],
    ) -> None:
        for watched in WATCHED:
            answers: list[EliResponse] = []
            digests: list[str] = []
            for eli in (watched.pinned, watched.base):
                self._require_deadline(context)
                mark_step("nfz:eli_act")
                answers.append(fetch_act(client, eli))
                digests.append(
                    self._archive(
                        context, answers[-1].body, "application/json", archived
                    )
                )
            pinned, base = answers
            found = findings(watched, pinned.act, base.act)
            observation = self._observation(
                context,
                "eli_dictionary",
                pinned.url,
                digests[0],
                {
                    "dictionary": watched.name,
                    "eli": watched.pinned,
                    "base_eli": watched.base,
                    "in_force": pinned.act.inForce,
                    "findings": cast(list[JsonValue], found),
                    "base_sha256": digests[1],
                    "response_headers": cast(dict[str, JsonValue], pinned.headers),
                },
                (ObservationBlob("base_act", 0, digests[1]),),
            )
            observations.append(observation)
            observations.append(
                self._observation(
                    context,
                    "eli_base_act",
                    base.url,
                    digests[1],
                    {
                        "dictionary": watched.name,
                        "eli": watched.base,
                        "in_force": base.act.inForce,
                        "response_headers": cast(dict[str, JsonValue], base.headers),
                    },
                )
            )
            state = _digest(["eli_legal_dictionary", watched.name, list(found)])
            # One review item per distinct set of differences, not one per run.
            if found and known.get(watched.name) != state:
                changes.append(
                    ChangeDraft(
                        # The run's observation keeps a finding that returns
                        # after it cleared from reusing a committed change ID.
                        _digest(
                            [
                                "eli_legal_dictionary",
                                context.source_id,
                                watched.name,
                                list(found),
                                observation.observation_id,
                            ]
                        ),
                        observation.observation_id,
                        "eli_legal_dictionary",
                        {
                            "dictionary": watched.name,
                            "pinned_eli": watched.pinned,
                            "findings": list(found),
                        },
                    )
                )
            known[watched.name] = state

    def _collect_statistics(
        self,
        context: CollectionContext,
        client: httpx.Client,
        observations: list[ObservationDraft],
        changes: list[ChangeDraft],
        incidents: list[IncidentDraft],
        known: dict[str, str],
        files: dict[str, str],
        archived: set[str],
    ) -> None:
        self._require_deadline(context)
        budget_s = self._budget_seconds(context, _STATISTICS_BUDGET_S)
        mark_step("nfz:dane_gov_listing")
        try:
            answer = fetch_newest_report(client, max_seconds=budget_s)
        except (httpx.TransportError, DaneGovRetryableError) as error:
            if self._outage_within_grace(
                context, "jgp_statistics_unreachable", error, known, incidents
            ):
                return
            raise
        _ = known.pop("unreachable_since", None)
        report = answer.report
        latest = known.get("month")
        regressed = latest is not None and report.month < latest
        if not regressed:
            self._capture_report(
                context, client, answer, observations, incidents, files, archived
            )
        if answer.earlier is not None:
            _ = self._listed_report(
                context, answer.earlier, files, observations, archived
            )
        observation = self._listed_report(
            context, answer, files, observations, archived
        )
        # One incident per distinct set of findings. The owner reads this listing
        # by hand, so neither stops the NFZ orders and notices of the same run.
        problems: list[JsonValue] = [
            f"unrecognized:{item}" for item in answer.unrecognized
        ]
        if regressed:
            problems.append(f"regressed:{report.month}")
        state = _digest(["jgp_statistics_problems", problems])
        if problems and known.get("problems") != state:
            incidents.append(
                IncidentDraft(
                    _digest(
                        ["jgp_statistics_listing", problems, observation.observation_id]
                    ),
                    "jgp_statistics_listing",
                    {"findings": problems},
                )
            )
        known["problems"] = state
        if regressed:
            return
        identity = _digest(
            [
                "jgp_statistics_report",
                report.month,
                report.resource_id,
                report.size_bytes,
                report.modified,
            ]
        )
        # A replaced report keeps its month, so the identity decides, not the month.
        if known.get("report") not in (None, identity):
            changes.append(
                ChangeDraft(
                    _digest(
                        [
                            "jgp_statistics_report",
                            context.source_id,
                            identity,
                            observation.observation_id,
                        ]
                    ),
                    observation.observation_id,
                    "jgp_statistics_report",
                    {"month": report.month, "resource_id": report.resource_id},
                )
            )
        known["month"] = report.month
        known["report"] = identity

    def _listed_report(
        self,
        context: CollectionContext,
        listed: ListedReport,
        files: Mapping[str, str],
        observations: list[ObservationDraft],
        archived: set[str],
    ) -> ObservationDraft:
        report = listed.report
        metadata: dict[str, JsonValue] = {
            "title": report.title,
            "month": report.month,
            "resource_id": report.resource_id,
            "published_date": report.published_date,
            "size_bytes": report.size_bytes,
            "response_headers": cast(dict[str, JsonValue], listed.headers),
            **_fetched_via(listed.proxy_colo),
        }
        identity, digest, captured_at_ms = _captured(files, report.month)
        if identity == _file_identity(report):
            metadata["capture"] = {
                "sha256": digest,
                "captured_at_ms": int(captured_at_ms),
            }
        observation = self._observation(
            context,
            "jgp_statistics_report",
            report.source_url,
            self._archive(context, listed.body, "application/json", archived),
            metadata,
        )
        observations.append(observation)
        return observation

    def _capture_report(
        self,
        context: CollectionContext,
        client: httpx.Client,
        answer: ReportsResponse,
        observations: list[ObservationDraft],
        incidents: list[IncidentDraft],
        files: dict[str, str],
        archived: set[str],
    ) -> None:
        """Archive at most one listed report whose file is not archived yet (#365).

        The run goes on without a report that cannot be fetched or archived: the
        orders and notices it already read must not wait for one. The failed
        month steps back, so that it cannot keep the other from its turn.
        """
        reports = [answer.report]
        if answer.earlier is not None:
            reports.append(answer.earlier.report)
        months = {report.month for report in reports}
        for name in tuple(files):
            if name not in months | {"failed", "unreachable_since"}:
                del files[name]
        missing = [
            report
            for report in reports
            if _captured(files, report.month)[0] != _file_identity(report)
        ]
        if not missing:
            _ = files.pop("failed", None)
            _ = files.pop("unreachable_since", None)
            return
        remaining = (context.run.identity.deadline_at_ms - self._now_ms()) / 1000
        budget_s = min(_REPORT_BUDGET_S, remaining - _REPORT_RESERVE_S)
        log = logger.bind(
            source_id=context.source_id, run_id=context.run.identity.run_id
        )
        if budget_s < _REPORT_MINIMUM_S:
            log.bind(event="jgp_statistics_file_skipped").warning(
                "No time left to fetch the monthly JGP report"
            )
            return
        report = min(
            missing, key=lambda item: (item.month == files.get("failed"), item.month)
        )
        mark_step("nfz:dane_gov_report")
        try:
            file, digest = self._archive_report(
                context, client, report, archived, max_seconds=budget_s
            )
        except (
            httpx.HTTPError,
            DaneGovRetryableError,
            DaneGovSourceError,
            BlobArchiveError,
            OSError,
        ) as error:
            reason = transport_failure_details(error)
            log.bind(event="jgp_statistics_file_failed", **reason).warning(
                "The monthly JGP report could not be archived"
            )
            self._report_not_captured(context, report, reason, files, incidents)
            return
        now_ms = self._now_ms()
        _, known_digest, known_at_ms = _captured(files, report.month)
        captured_at_ms = known_at_ms if known_digest == digest else str(now_ms)
        files[report.month] = f"{_file_identity(report)}:{digest}:{captured_at_ms}"
        _ = files.pop("failed", None)
        _ = files.pop("unreachable_since", None)
        observations.append(
            self._observation(
                context,
                "jgp_statistics_file",
                report.source_url,
                digest,
                {
                    "month": report.month,
                    "resource_id": report.resource_id,
                    "size_bytes": report.size_bytes,
                    "response_headers": cast(dict[str, JsonValue], file.headers),
                    **_fetched_via(file.proxy_colo),
                },
            )
        )

    def _archive_report(
        self,
        context: CollectionContext,
        client: httpx.Client,
        report: NewestReport,
        archived: set[str],
        *,
        max_seconds: float,
    ) -> tuple[ReportFile, str]:
        with self._staging.stage() as writer:
            file = fetch_report(
                client,
                report,
                lambda part: _write_all(writer, part),
                max_seconds=max_seconds,
            )
            blob = writer.seal(media_type="text/xml")
            if blob.sha256 not in archived:
                _ = context.archive.put(blob)
                archived.add(blob.sha256)
        return file, blob.sha256

    def _report_not_captured(
        self,
        context: CollectionContext,
        report: NewestReport,
        reason: dict[str, JsonValue],
        files: dict[str, str],
        incidents: list[IncidentDraft],
    ) -> None:
        now_ms = self._now_ms()
        files["failed"] = report.month
        since = files.get("unreachable_since")
        if since is not None and now_ms - int(since) < _OUTAGE_GRACE_MS:
            return
        files["unreachable_since"] = str(now_ms)
        category = "jgp_statistics_file_unavailable"
        incidents.append(
            IncidentDraft(
                _digest([category, now_ms, context.run.identity.run_id]),
                category,
                {
                    "month": report.month,
                    "repeat_days": _OUTAGE_GRACE_MS // 86_400_000,
                    **reason,
                },
            )
        )

    def _collect_jgp(
        self,
        context: CollectionContext,
        client: httpx.Client,
        observations: list[ObservationDraft],
        changes: list[ChangeDraft],
        incidents: list[IncidentDraft],
        signals: dict[str, str],
        prior_files: dict[str, str],
        contents: _PageContents,
        archived: set[str],
    ) -> None:
        self._require_deadline(context)
        mark_step("nfz:jgp_listing")
        listing, candidates = fetch_signal_listing(client, "jgp")
        url = "https://www.nfz.gov.pl/dla-swiadczeniodawcy/jednorodne-grupy-pacjentow/komunikaty-jgp/"
        digest = self._archive(context, listing.body, "text/html", archived)
        observations.append(
            self._observation(
                context,
                "nfz_jgp_listing",
                url,
                digest,
                {"response_headers": cast(dict[str, JsonValue], listing.headers)},
            )
        )
        latest_id = max(item.item_id for item in candidates)
        known_ids = [
            int(key.split(":", 1)[1]) for key in signals if key.startswith("jgp:")
        ]
        previous_latest = max(known_ids, default=0)
        if previous_latest and latest_id < previous_latest:
            raise NfzListingError("NFZ JGP latest notice regressed")
        selected = (
            [item for item in candidates if item.item_id >= previous_latest]
            if previous_latest
            else [item for item in candidates if item.item_id == latest_id]
        )
        if not selected or len(selected) > 4:
            raise NfzListingError("NFZ JGP notice catch-up exceeds its bound")
        current_files: dict[str, str] = {}
        for item in sorted(selected, key=lambda value: value.item_id):
            self._require_deadline(context)
            mark_step("nfz:jgp_detail")
            detail = fetch_signal_detail(client, item)
            files = parse_jgp_files(detail.body, item.item_id)
            article = parse_article(detail.body, item.url)
            detail_digest = self._archive(context, detail.body, "text/html", archived)
            key = f"jgp:{item.item_id}"
            old_detail = signals.get(key)
            content, replaced = contents.compare(
                key, item.url, article, old_detail, detail_digest
            )
            observation = self._observation(
                context,
                "nfz_jgp_detail",
                item.url,
                detail_digest,
                {
                    "item_id": item.item_id,
                    "title": item.title,
                    "published_date": item.published_date,
                    "file_urls": cast(list[JsonValue], list(files)),
                    "response_headers": cast(dict[str, JsonValue], detail.headers),
                    **content,
                },
            )
            observations.append(observation)
            if old_detail is None:
                if len(signals) >= _MAX_SIGNALS:
                    raise SourceDriftWatcherError("NFZ JGP cursor is full")
                changes.append(
                    ChangeDraft(
                        _digest(
                            [
                                "nfz_jgp_notice",
                                context.source_id,
                                item.item_id,
                                context.run.identity.run_id,
                            ]
                        ),
                        observation.observation_id,
                        "nfz_jgp_notice",
                        {
                            "item_id": item.item_id,
                            "title": item.title,
                            "file_count": len(files),
                        },
                    )
                )
            elif replaced is not None:
                incidents.append(
                    self._content_incident(
                        context,
                        "nfz_jgp_detail_changed",
                        key,
                        {"item_id": item.item_id},
                        (old_detail, replaced),
                        (observation, article),
                    )
                )
            signals[key] = detail_digest
            for file_url in files:
                self._require_deadline(context)
                mark_step("nfz:jgp_file")
                file = fetch_jgp_file(client, file_url, item.item_id)
                file_digest = self._archive(
                    context, file.body, "application/zip", archived
                )
                observations.append(
                    self._observation(
                        context,
                        "nfz_jgp_file",
                        file_url,
                        file_digest,
                        {
                            "item_id": item.item_id,
                            "detail_sha256": detail_digest,
                            "response_headers": cast(
                                dict[str, JsonValue], file.headers
                            ),
                        },
                    )
                )
                previous_digest = prior_files.get(file_url)
                if previous_digest is not None and previous_digest != file_digest:
                    incidents.append(
                        IncidentDraft(
                            _digest(
                                [
                                    "nfz_jgp_file_changed",
                                    file_url,
                                    previous_digest,
                                    file_digest,
                                    context.run.identity.run_id,
                                ]
                            ),
                            "nfz_jgp_file_changed",
                            {
                                "item_id": item.item_id,
                                "old_sha256": previous_digest,
                                "new_sha256": file_digest,
                            },
                        )
                    )
                if item.item_id == latest_id:
                    current_files[file_url] = file_digest
        if len(current_files) > 8:
            raise SourceDriftWatcherError("NFZ JGP current files exceed the bound")
        prior_files.clear()
        prior_files.update(current_files)
        for key in tuple(signals):
            if key.startswith("jgp:") and int(key.split(":", 1)[1]) < latest_id:
                del signals[key]

    def _collect_hospital_listing(
        self,
        context: CollectionContext,
        client: httpx.Client,
        observations: list[ObservationDraft],
        archived: set[str],
    ) -> tuple[HospitalOrderCandidate, ...]:
        for page in range(1, MAX_HOSPITAL_LISTING_PAGES + 1):
            self._require_deadline(context)
            mark_step("nfz:listing")
            listing, candidates = fetch_hospital_listing_evidence(client, page=page)
            if len(candidates) > _MAX_CANDIDATES:
                raise SourceDriftWatcherError("NFZ hospital search exceeds its bound")
            digest = self._archive(context, listing.body, "text/html", archived)
            observations.append(
                self._observation(
                    context,
                    "nfz_listing",
                    hospital_listing_url(page),
                    digest,
                    {
                        "page": page,
                        "response_headers": cast(dict[str, JsonValue], listing.headers),
                    },
                )
            )
            if candidates:
                return candidates
        raise NfzListingError(
            "NFZ listing has no hospital orders within its page bound"
        )

    def _collect_signals(
        self,
        context: CollectionContext,
        client: httpx.Client,
        observations: list[ObservationDraft],
        changes: list[ChangeDraft],
        incidents: list[IncidentDraft],
        signals: dict[str, str],
        contents: _PageContents,
        archived: set[str],
        baseline_notice_recorded: bool,
    ) -> bool:
        for channel in ("news", "project"):
            pages = (1, 2) if channel == "news" else (1,)
            seen: dict[int, NfzSignal] = {}
            for page in pages:
                self._require_deadline(context)
                mark_step("nfz:signal_listing")
                listing, candidates = fetch_signal_listing(client, channel, page=page)
                url = (
                    "https://www.nfz.gov.pl/aktualnosci/aktualnosci-centrali/"
                    if channel == "news"
                    else "https://www.nfz.gov.pl/zarzadzenia-prezesa/projekty-zarzadzen/"
                )
                if page == 2:
                    url += "2,strona.html"
                digest = self._archive(context, listing.body, "text/html", archived)
                observations.append(
                    self._observation(
                        context,
                        "nfz_signal_listing",
                        url,
                        digest,
                        {
                            "channel": channel,
                            "page": page,
                            "response_headers": cast(
                                dict[str, JsonValue], listing.headers
                            ),
                        },
                    )
                )
                for item in candidates:
                    earlier = seen.get(item.item_id)
                    if earlier is not None and earlier != item:
                        raise NfzListingError(
                            "NFZ signal has conflicting pagination entries"
                        )
                    seen[item.item_id] = item
            if channel == "news" and not baseline_notice_recorded:
                earlier = seen.get(_BASELINE_NOTICE.item_id)
                if earlier is not None and earlier.url != _BASELINE_NOTICE.url:
                    raise NfzListingError("NFZ baseline notice URL changed")
                _ = seen.setdefault(_BASELINE_NOTICE.item_id, _BASELINE_NOTICE)
            if len(seen) > 64:
                raise SourceDriftWatcherError("NFZ signal page set exceeds its bound")
            for item in seen.values():
                self._require_deadline(context)
                mark_step("nfz:signal_detail")
                detail = fetch_signal_detail(client, item)
                if item.item_id == 8987 and (
                    b"74/2026" not in detail.body or b"1ae" not in detail.body.lower()
                ):
                    raise NfzListingError(
                        "NFZ baseline JGP notice lost its settlement references"
                    )
                article = parse_article(detail.body, item.url)
                digest = self._archive(context, detail.body, "text/html", archived)
                key = f"{channel}:{item.item_id}"
                previous = signals.get(key)
                content, replaced = contents.compare(
                    key, item.url, article, previous, digest
                )
                observation = self._observation(
                    context,
                    "nfz_signal_detail",
                    item.url,
                    digest,
                    {
                        "channel": channel,
                        "item_id": item.item_id,
                        "title": item.title,
                        "published_date": item.published_date,
                        "summary": item.summary,
                        "response_headers": cast(dict[str, JsonValue], detail.headers),
                        **content,
                    },
                )
                observations.append(observation)
                if previous is None:
                    if len(signals) >= _MAX_SIGNALS:
                        raise SourceDriftWatcherError("NFZ signal cursor is full")
                    changes.append(
                        ChangeDraft(
                            _digest(
                                [
                                    "nfz_signal",
                                    context.source_id,
                                    key,
                                    context.run.identity.run_id,
                                ]
                            ),
                            observation.observation_id,
                            "nfz_news" if channel == "news" else "nfz_project_notice",
                            {
                                "channel": channel,
                                "item_id": item.item_id,
                                "title": item.title,
                            },
                        )
                    )
                elif replaced is not None:
                    incidents.append(
                        self._content_incident(
                            context,
                            "nfz_signal_bytes_changed",
                            key,
                            {"channel": channel, "item_id": item.item_id},
                            (previous, replaced),
                            (observation, article),
                        )
                    )
                signals[key] = digest
            for key in tuple(signals):
                if (
                    key.startswith(channel + ":")
                    and int(key.split(":", 1)[1]) not in seen
                ):
                    del signals[key]
            if channel == "news" and _BASELINE_NOTICE.item_id in seen:
                baseline_notice_recorded = True
        return baseline_notice_recorded

    def _archive(
        self,
        context: CollectionContext,
        body: bytes,
        media_type: str,
        archived: set[str],
    ) -> str:
        digest = hashlib.sha256(body).hexdigest()
        with self._staging.stage() as writer:
            _write_all(writer, body)
            blob = writer.seal(
                media_type=media_type,
                expected_sha256=digest,
                expected_size_bytes=len(body),
            )
            if digest not in archived:
                _ = context.archive.put(blob)
                archived.add(digest)
        return digest

    def _observation(
        self,
        context: CollectionContext,
        kind: str,
        url: str,
        digest: str,
        metadata: dict[str, JsonValue],
        blobs: tuple[ObservationBlob, ...] = (),
    ) -> ObservationDraft:
        return ObservationDraft(
            _digest([context.run.identity.run_id, kind, url, digest]),
            kind,
            url,
            digest,
            self._now_ms(),
            metadata,
            blobs,
        )

    def _content_incident(
        self,
        context: CollectionContext,
        category: str,
        page: str,
        identity: dict[str, JsonValue],
        old: tuple[str, RecordedPage],
        new: tuple[ObservationDraft, NfzArticle],
    ) -> IncidentDraft:
        """Name both contents by digest and observation, never by their text."""
        old_digest, recorded = old
        observation, article = new
        return IncidentDraft(
            _digest(
                [
                    category,
                    page,
                    recorded.sha256,
                    article.sha256,
                    context.run.identity.run_id,
                ]
            ),
            category,
            {
                **identity,
                "old_sha256": old_digest,
                "new_sha256": observation.response_sha256,
                "old_content_sha256": recorded.sha256,
                "new_content_sha256": article.sha256,
                "old_observation_id": recorded.observation_id,
                "new_observation_id": observation.observation_id,
            },
        )

    def _outage_within_grace(
        self,
        context: CollectionContext,
        category: str,
        error: Exception,
        known: dict[str, str],
        incidents: list[IncidentDraft],
    ) -> bool:
        """Record the start of an outage once, and say whether to go on without it."""
        now_ms = self._now_ms()
        since = known.get("unreachable_since")
        if since is not None:
            return now_ms - int(since) < _OUTAGE_GRACE_MS
        known["unreachable_since"] = str(now_ms)
        incidents.append(
            IncidentDraft(
                _digest([category, now_ms, context.run.identity.run_id]),
                category,
                {
                    "grace_days": _OUTAGE_GRACE_MS // 86_400_000,
                    **transport_failure_details(error),
                },
            )
        )
        return True

    def _budget_seconds(self, context: CollectionContext, limit: float) -> float:
        remaining = (context.run.identity.deadline_at_ms - self._now_ms()) / 1000.0
        return min(limit, max(0.0, remaining - _DEADLINE_HEADROOM_S))

    def _require_deadline(self, context: CollectionContext) -> None:
        if self._now_ms() >= context.run.identity.deadline_at_ms:
            raise WatcherRuntimeError("NFZ collection exceeded its claim deadline")


def _digest(value: list[JsonValue]) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def _write_all(writer: StagedBlobWriter, body: bytes) -> None:
    offset = 0
    while offset < len(body):
        written = writer.write(body[offset:])
        if written < 1:
            raise BlobStagingError("NFZ evidence could not be staged")
        offset += written


def _file_identity(report: NewestReport) -> str:
    """Changes whenever the listing may point at another file for the month."""
    return _digest(
        [
            "jgp_statistics_file",
            report.month,
            report.resource_id,
            report.source_url,
            report.size_bytes,
            report.modified,
        ]
    )


def _captured(files: Mapping[str, str], month: str) -> tuple[str, str, str]:
    """The listing identity, SHA-256 and time of a month's archived file."""
    identity, digest, captured_at_ms = files.get(month, "::").split(":")
    return identity, digest, captured_at_ms


def _fetched_via(colo: str | None) -> dict[str, JsonValue]:
    """Where the Worker ran (#349), never its host; the source stays dane.gov.pl."""
    if colo is None:
        return {}
    return {"fetched_via": {"proxy": "cloudflare_worker", "colo": colo}}
