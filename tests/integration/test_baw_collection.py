import hashlib
import io
import json
import re
import sqlite3
import time
import zipfile
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import cast, final

import httpx
import pytest

from minos.cli.main import main
from minos.ingest.watchers.aotmit.client import create_aotmit_client
from minos.ingest.watchers.archive import BlobStagingArea, FilesystemBlobArchive
from minos.ingest.watchers.baw.client import create_baw_client
from minos.ingest.watchers.baw.collector import BawSourceCollector
from minos.ingest.watchers.baw.models import BawSourceError
from minos.ingest.watchers.baw.publication import (
    BawPublicProjectionPublisher,
    build_baw_projection,
)
from minos.ingest.watchers.config import WATCHER_SOURCE_CONFIGURATION_CODECS
from minos.ingest.watchers.control import (
    CommittedRun,
    ControlStore,
    RecoveryReceipt,
    SourceConfiguration,
)
from minos.ingest.watchers.czs.client import create_czs_client
from minos.ingest.watchers.dane_gov.client import (
    create_dane_gov_client,
)
from minos.ingest.watchers.eli.client import create_eli_client
from minos.ingest.watchers.nfz.collector import NfzSourceCollector
from minos.ingest.watchers.nfz.discovery import create_nfz_client, hospital_listing_url
from minos.ingest.watchers.nfz.publication import NfzPublicProjectionPublisher
from minos.ingest.watchers.orchestrator import WatcherOrchestrator
from minos.ingest.watchers.protocols import (
    CollectorRegistry,
    FailureCategory,
    FailureReason,
    RetryableWatcherError,
    SourceDriftWatcherError,
    SourcePublicProjectionPublisher,
    WatcherRuntimeError,
)
from minos.ingest.watchers.publication import (
    ImmutableGenerationPublisher,
    prepare_public_root,
)
from minos.ingest.watchers.recovery import PublishedRecoveryImage, RecoveryClass
from minos.ingest.watchers.rsk.client import create_rsk_client
from minos.ingest.watchers.worker_proxy import WorkerProxy


@final
class _Recovery:
    def publish_run(self, store: ControlStore, run: CommittedRun) -> RecoveryReceipt:
        _ = store
        digest = "a" * 64
        revision = run.committed_state_revision
        return RecoveryReceipt(
            run.run_id,
            revision,
            revision,
            digest,
            4096,
            f"control-recovery/run/{revision:020d}/{digest}.sqlite3",
            digest,
            4096,
        )

    def publish_periodic(
        self, store: ControlStore, recovery_class: RecoveryClass
    ) -> PublishedRecoveryImage:
        _ = store, recovery_class
        raise AssertionError("not used")

    def ensure_periodic(
        self, store: ControlStore, recovery_class: RecoveryClass
    ) -> PublishedRecoveryImage | None:
        _ = store, recovery_class
        return None


@final
class _Heartbeat:
    def start(self, source_id: str) -> None:
        assert source_id in ("baw", "nfz")

    def success(self, source_id: str) -> None:
        assert source_id in ("baw", "nfz")

    def failure(
        self,
        source_id: str,
        category: FailureCategory,
        _reason: FailureReason | None = None,
    ) -> None:
        _ = category
        assert source_id in ("baw", "nfz")


@pytest.fixture(autouse=True)
def _clock_in_next_years_july(monkeypatch: pytest.MonkeyPatch) -> None:
    real = time.time_ns
    july = datetime(datetime.now(UTC).year + 1, 7, 1, tzinfo=UTC)
    offset = int(july.timestamp()) * 1_000_000_000 - real()
    monkeypatch.setattr(time, "time_ns", lambda: real() + offset)


def _zip_file() -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        entry = zipfile.ZipInfo("document.xml", date_time=(2026, 1, 1, 0, 0, 0))
        archive.writestr(entry, "<act />")
    return data.getvalue()


def _nfz_page(title: str, body: str) -> bytes:
    return (
        f'<html><body><div class="news-module"><h3 class="title">{title}</h3>'
        f'<div class="date">29-07-2026</div>{body}</div></body></html>'
    ).encode()


_REDIRECT_BODY = b"<html><body>Object moved</body></html>"
_MODTAR_PATH = "/ModyfikatoryTaryfyJgp/SlownikModyfikatorowTaryfJgp"


def _outpatient_page(year: int | str) -> bytes:
    return (
        f'<ul><li><a href="{_MODTAR_PATH}/7370">{year} - AOS - Kody ({year}65)</a></li>'
        f'<li><a href="{_MODTAR_PATH}/7364">{year} - SZP - Kody ({year}64)</a></li></ul>'
    ).encode()


def _czs_transport(state: dict[str, bool]) -> httpx.MockTransport:
    asked_year = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal asked_year
        if criterion := re.search(rb'rok="([0-9]{4})"', request.content):
            asked_year = criterion[1].decode()
        if request.url.path.endswith("/WersjeSlownikow/MainDictionary"):
            return httpx.Response(
                302,
                content=_REDIRECT_BODY if state.get("redirect_body") else b"",
                headers={
                    "location": f"{_MODTAR_PATH}/{7370 if state.get('outpatient_current') else 7364}"
                },
            )
        if request.url.path.endswith("/WersjeSlownikow/Index/7370"):
            return httpx.Response(
                200,
                content=_outpatient_page(asked_year),
                headers={"content-type": "text/html"},
            )
        if request.url.path.endswith("/WersjeSlownikow/Index/7364"):

            def field(label: str, value: str) -> str:
                return f'<div class="filter-name hidden-sm"><strong>{label}: </strong></div><div class="filter-val">{value}</div>'

            info = (
                '<a href="/ModyfikatoryTaryfyJgp/SlownikModyfikatorowTaryfJgp/7364">dictionary</a>'
                + field("Kod słownika", "MODTAR")
                + field("Nr wersji", f"{asked_year}64")
                + field("Nr wersji technicznej", "102")
                + field("Data publikacji", "09/24/2026")
                + field("Obowiązuje od", "09/24/2026")
                + '<a href="/WersjeSlownikow/PobierzXml?nrGen=102&amp;kodSlownika=MODTAR&amp;idWersji=7364">XML</a>'
            )
            return httpx.Response(
                200, content=info.encode(), headers={"content-type": "text/html"}
            )
        code = "ICD9" if b'kod-slownika="ICD9"' in request.content else "MODTAR"
        generation = (
            "94"
            if code == "ICD9" and state.get("new_generation")
            else "93"
            if code == "ICD9"
            else "102"
        )
        timestamp = "2026-09-24T08:58:10" if code == "ICD9" else "2026-09-24T10:58:10"
        if request.method == "POST":
            selector = (
                f'kod-slownika="{code}" nr-gen="{generation}" data-gen="{timestamp}" fl-obow="T"'
                + (f' rok="{asked_year}" typ-grupera="SZP"' if code == "MODTAR" else "")
            )
            soap = (
                '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"'
                ' xmlns:b="http://xml.kamsoft.pl/ws/broker"'
                ' xmlns:l="http://xml.kamsoft.pl/ws/common"'
                ' xmlns:d="https://czs.nfz.gov.pl/ws/broker/nfz/xml/czs/get-list-slowniki-response/v1.0">'
                "<soap:Body><b:executeServiceReturn><l:location><l:namespace>https://nfz.gov.pl/ws/broker/nfz/cen/czs</l:namespace><l:localname>getListSlowniki</l:localname>"
                "<l:version>1.0</l:version></l:location><b:payload><b:textload><d:komunikat>"
                f"<d:wyniki><d:wersja-slownika {selector}/></d:wyniki>"
                "</d:komunikat></b:textload></b:payload></b:executeServiceReturn></soap:Body></soap:Envelope>"
            ).encode()
            soap_body = (
                b"--boundary\r\nContent-Type: application/xop+xml\r\n\r\n"
                + soap
                + b"\r\n--boundary--\r\n"
            )
            return httpx.Response(
                200,
                content=soap_body,
                headers={"content-type": "multipart/related; boundary=boundary"},
            )
        if request.method == "GET":
            code = request.url.params["kodSlownika"]
            if code == "MODTAR" and state.get("no_content"):
                return httpx.Response(
                    200, content=b"", headers={"XML_STATUS": "NO_CONTENT"}
                )
            generation = (
                "94"
                if code == "ICD9" and state.get("new_generation")
                else "93"
                if code == "ICD9"
                else "102"
            )
            assert request.url.params["nrGen"] == generation
            timestamp = (
                "2026-09-24T08:58:10" if code == "ICD9" else "2026-09-24T10:58:10"
            )
            xml_body = (
                f'<komunikat typ="ICD9" nr_gen="{generation}" symbol="5.90" czas_gen="{timestamp}"><pozycja/>{"<pozycja/>" if state.get("changed_icd9") else ""}</komunikat>'
                if code == "ICD9"
                else f'<komunikat typ="CZS-PUB" kod_slow="MODTAR" rok="{asked_year}" nr-gen="102" data_gen="{timestamp}"><gruper typ_grupera="SZP"><modyfikatory/></gruper></komunikat>'
            )
            return httpx.Response(
                200, content=xml_body.encode(), headers={"content-type": "text/xml"}
            )
        raise AssertionError("unsupported CZS request")

    return httpx.MockTransport(handler)


def _aotmit_transport(state: dict[str, bool]) -> httpx.MockTransport:
    def listing(name: str) -> bytes:
        return (
            b'<div class="blog-item"><div class="item-content"><dd class="published">'
            + b'<time datetime="2026-07-02T12:41:34+02:00">2026</time></dd>'
            + b'<div class="introtext"><p><strong>Obwieszczenie leczenia szpitalnego</strong></p>'
            + b'<a href="/assets/files/taryfikacja/taryfy/obwieszczenia/2026/'
            + name.encode()
            + b'.pdf">PDF</a></div></div></div>'
        )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("860-taryfikacja-obwieszczenia"):
            name = "inny" if state.get("aotmit_left") else "szpital"
            return httpx.Response(
                200, content=listing(name), headers={"content-type": "text/html"}
            )
        if request.url.path.endswith(("/2026/szpital.pdf", "/2026/inny.pdf")):
            revised = b"revised" if state.get("aotmit_revised") else b"fixture"
            return httpx.Response(
                200,
                content=b"%PDF-1.4\n" + revised + b"\n%%EOF",
                headers={"content-type": "application/pdf"},
            )
        raise AssertionError("unexpected AOTMiT request")

    return httpx.MockTransport(handler)


def _eli_transport(state: dict[str, bool]) -> httpx.MockTransport:
    fixtures = Path(__file__).parents[1] / "fixtures/eli"

    def handler(request: httpx.Request) -> httpx.Response:
        eli = request.url.path.removeprefix("/eli/acts/")
        if state.get("html"):
            return httpx.Response(
                200,
                content=b"<html>Request Rejected</html>",
                headers={"content-type": "text/html"},
            )
        act = cast(
            dict[str, object],
            json.loads((fixtures / (eli.replace("/", "-") + ".json")).read_bytes()),
        )
        if state.get("new_amendment") and eli == "DU/2019/1207":
            references = cast(dict[str, list[dict[str, str]]], act["references"])
            references["Akty zmieniające"].append({"id": "DU/2026/1500"})
        return httpx.Response(
            200,
            content=json.dumps(act).encode(),
            headers={"content-type": "application/json"},
        )

    return httpx.MockTransport(handler)


def _report_file(path: str) -> bytes:
    return f"<!-- {path} -->".encode().ljust(128)


def _dane_gov_transport(state: dict[str, bool]) -> httpx.MockTransport:
    captured = re.sub(
        rb'"file_size": ?[0-9]+',
        b'"file_size": 128',
        (
            Path(__file__).parents[1] / "fixtures/dane_gov/resources-2581.json"
        ).read_bytes(),
    )
    newest = b"raport_SZP_i_kardiologia_2026_8.xml"

    def handler(request: httpx.Request) -> httpx.Response:
        proxied = state.get("dane_proxied", False)
        assert request.url.host == (
            "dane-gov.worker.test" if proxied else "api.dane.gov.pl"
        )
        assert ("x-minos-proxy-key" in request.headers) == proxied
        if state.get("dane_geofenced"):
            if proxied:
                # The Worker's upstream call timed out (#349).
                return httpx.Response(504, headers={"x-minos-colo": "WAW"})
            raise httpx.ConnectTimeout("timed out", request=request)
        if state.get("dane_busy"):
            return httpx.Response(503)
        if state.get("dane_search_failed") or state.get("dane_rejected"):
            failed = (
                Path(__file__).parents[1] / "fixtures/dane_gov/search-failed-400.json"
            ).read_bytes()
            if state.get("dane_rejected"):
                failed = failed.replace(b"all shards failed", b"bad page")
            return httpx.Response(
                400,
                content=failed,
                headers={
                    "content-type": "application/vnd.api+json",
                    "x-minos-colo": "WAW",
                },
            )
        if state.get("dane_html"):
            return httpx.Response(
                200, content=b"<html>", headers={"content-type": "text/html"}
            )
        colo = {"x-minos-colo": "WAW"} if proxied else {}
        if request.url.path.startswith("/media/"):
            return httpx.Response(
                200,
                content=_report_file(request.url.path),
                headers={"content-type": "text/xml; charset=utf-8", **colo},
            )
        body = captured
        if state.get("new_month") and request.url.params.get("page") == "2":
            body = body.replace(newest, b"raport_SZP_i_kardiologia_2026_9.xml")
        if state.get("missed_month") and request.url.params.get("page") == "2":
            body = body.replace(newest, b"raport_SZP_i_kardiologia_2026_10.xml")
        headers = {"content-type": "application/vnd.api+json", **colo}
        return httpx.Response(200, content=body, headers=headers)

    return httpx.MockTransport(handler)


def _rsk_icd9_transport(state: dict[str, bool]) -> httpx.MockTransport:
    payload = cast(
        dict[str, object],
        json.loads(
            (
                Path(__file__).parents[1] / "fixtures/rsk/basic-info-00CD10.json"
            ).read_bytes()
        ),
    )
    payload["hcd"] = "00CD09"
    files = cast(list[dict[str, object]], payload["files"])
    files[0]["fileName"] = "icd-9_pl_cm_v_5.87"
    files[0]["extension"] = "xlsx"
    body = json.dumps(payload).encode()

    def handler(request: httpx.Request) -> httpx.Response:
        proxied = state.get("rsk_proxied", False)
        assert request.url.host == (
            "rsk.worker.test" if proxied else "rsk3.ezdrowie.gov.pl"
        )
        assert ("x-minos-proxy-key" in request.headers) == proxied
        assert request.url.path == "/api/rsk/resource/basic-info/00CD09"
        if state.get("rsk_misplaced"):
            return httpx.Response(200, headers={"cf-placement": "local-HEL"})
        if state.get("rsk_html"):
            return httpx.Response(
                200,
                stream=httpx.ByteStream(b'<!DOCTYPE html>\n<html lang="pl"></html>'),
                headers={"server": "BigIP"},
            )
        if state.get("rsk_busy"):
            return httpx.Response(503)
        if state.get("rsk_silent"):
            raise httpx.ReadTimeout("timed out", request=request)
        if state.get("rsk_late"):
            state["rsk_retried"] = state.get("rsk_waited", False)
            state["rsk_waited"] = True
            return httpx.Response(503)
        if state.get("rsk_forbidden"):
            return httpx.Response(403)
        return httpx.Response(
            200,
            stream=httpx.ByteStream(body),
            headers={
                "content-type": "application/json",
                "content-length": str(len(body)),
                **({"cf-placement": "remote-WAW"} if proxied else {}),
            },
        )

    return httpx.MockTransport(handler)


def _document(
    document_id: int,
    *,
    amendment: bool = False,
    generated_id: str,
) -> bytes:
    def file(
        file_id: int, name: str, parent: int | None, children: list[dict[str, object]]
    ) -> dict[str, object]:
        return {
            "Id": file_id,
            "Name": name,
            "DisplayName": None,
            "DocumentId": document_id,
            "ParentId": parent,
            "IsZipxAttachment": parent is not None,
            "Children": children,
        }

    root = document_id * 10
    attachment = "Zalacznik1.xlsx" if amendment else "Zalacznik1a.xlsx"
    payload = {
        "Id": document_id,
        "InstitutionId": 4,
        "IsPrivate": False,
        "IsRemoved": False,
        "WasEverPublished": True,
        "ActNumber": "74/2026/DSOZ" if amendment else "46/2026/DSOZ",
        "LegalActTypeDescription": "Zarządzenie",
        "ActDate": "2026-07-23T00:00:00",
        "PublishedDate": None,
        "ValidFrom": "2026-07-24T00:00:00",
        "ValidTo": None,
        "LegalActStatus": {"Name": "Obowiązujący"},
        "LegalBasisActs": [
            {
                "ObjectIdentifier": generated_id,
                "LegalActRegulations": [
                    {"ObjectIdentifier": generated_id, "Section": "unchanged"}
                ],
            }
        ],
        "Files": [
            file(
                root,
                "Zarządzenie_74.2026.DSOZ.zipx" if amendment else "LegalAct.zipx",
                None,
                [
                    file(root + 1, attachment, root, []),
                    file(root + 2, "Zalacznik9.xlsx", root, []),
                ],
            )
        ],
    }
    return json.dumps(payload).encode()


def _relations() -> bytes:
    return json.dumps(
        [
            [
                {
                    "Id": document_id,
                    "AutomaticType": role,
                    "IsProject": False,
                    "SourceDocumentId": None if role == 1 else 43868,
                    "IntroductoryDocumentId": 43942 if role in (3, 4, 5) else None,
                }
                for document_id, role in (
                    (43868, 1),
                    (43942, 6),
                    (43943, 3),
                    (43944, 4),
                    (43945, 5),
                )
            ]
        ]
    ).encode()


def _setup(
    tmp_path: Path,
    *,
    rotate: bool = False,
    invalid_zip: bool = False,
    volatile_identifiers: bool = False,
    nfz_transport: httpx.BaseTransport | None = None,
    czs_state: dict[str, bool] | None = None,
    eli_state: dict[str, bool] | None = None,
    independent_root_id: int | None = None,
    invalid_file_id: int = 439431,
    invalid_lineage: bool = False,
    rotate_document_id: int = 43868,
    rotate_relations: bool = False,
    missing_comparison_root: bool = False,
    nfz_now_ms: Callable[[], int] | None = None,
    dane_gov_transport: httpx.BaseTransport | None = None,
) -> tuple[ControlStore, WatcherOrchestrator, list[str], Path]:
    database = tmp_path / "control.sqlite3"
    calls: list[str] = []
    read_count = 0
    relation_read_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal read_count, relation_read_count
        path = request.url.path
        calls.append(path)
        if "/details/" in path:
            document_id = int(path.split("/")[-2])
            if document_id == rotate_document_id:
                read_count += 1
            generated_id = (
                "00000000-0000-4000-8000-000000000002"
                if volatile_identifiers and document_id == 43868 and read_count % 2 == 0
                else "00000000-0000-4000-8000-000000000001"
            )
            body = _document(
                document_id,
                amendment=document_id in (43942, independent_root_id),
                generated_id=generated_id,
            )
            if nfz_transport is not None and document_id in (
                43942,
                independent_root_id,
            ):
                document = cast(dict[str, object], json.loads(body))
                document["PublishedDate"] = "2026-07-23T00:00:00"
                body = json.dumps(document).encode()
            if missing_comparison_root and document_id == 43944:
                document = cast(dict[str, object], json.loads(body))
                document["Files"] = []
                body = json.dumps(document).encode()
            if rotate and document_id == rotate_document_id and read_count == 2:
                body = body.replace(b"2026-07-23", b"2026-07-24")
            return httpx.Response(
                200, content=body, headers={"content-type": "application/json"}
            )
        if "/GetAmendments/" in path:
            if independent_root_id is not None and path.endswith(
                f"/{independent_root_id}"
            ):
                independent_relations = json.dumps(
                    [
                        [
                            {
                                "Id": independent_root_id,
                                "AutomaticType": 1,
                                "IsProject": False,
                                "SourceDocumentId": None,
                                "IntroductoryDocumentId": None,
                            }
                        ]
                    ]
                ).encode()
                return httpx.Response(
                    200,
                    content=independent_relations,
                    headers={"content-type": "application/json"},
                )
            relations = _relations()
            relation_read_count += 1
            if rotate_relations and relation_read_count == 2:
                relations += b" "
            if invalid_lineage:
                relations = relations.replace(
                    b'"SourceDocumentId": 43868', b'"SourceDocumentId": 43944'
                )
            return httpx.Response(
                200, content=relations, headers={"content-type": "application/json"}
            )
        if "/GetDocumentAttachments/" in path:
            return httpx.Response(
                200, content=b"[]", headers={"content-type": "application/json"}
            )
        if "/api/file/" in path:
            file_id = int(path.rsplit("/", 1)[1])
            name = (
                "Zarządzenie_74.2026.DSOZ.zipx"
                if file_id == 439420 or file_id == 450000
                else "LegalAct.zipx"
                if file_id % 10 == 0
                else (
                    "Zalacznik9.xlsx"
                    if file_id % 10 == 2
                    else "Zalacznik1.xlsx"
                    if file_id // 10 == 43942
                    else "Zalacznik1a.xlsx"
                )
            )
            content = (
                b"<html>challenge</html>"
                if invalid_zip and file_id == invalid_file_id
                else _zip_file()
            )
            disposition = (
                "attachment; filename=Zarz_dzenie_74.2026.DSOZ.zipx; "
                + "filename*=UTF-8''Zarz%C4%85dzenie_74.2026.DSOZ.zipx"
                if file_id == 439420 or file_id == 450000
                else f"attachment; filename={name}"
            )
            return httpx.Response(
                200,
                content=content,
                headers={
                    "content-type": "application/attachment",
                    "content-length": str(len(content)),
                    "content-disposition": disposition,
                },
            )
        raise AssertionError(f"unexpected request: {path}")

    def client_factory() -> httpx.Client:
        return create_baw_client(transport=httpx.MockTransport(handler))

    store = ControlStore.open(
        database, source_configuration_codecs=WATCHER_SOURCE_CONFIGURATION_CODECS
    )
    _ = store.configure_source(SourceConfiguration("baw", "baw", {}, True))
    if nfz_transport is not None:
        _ = store.configure_source(SourceConfiguration("nfz", "nfz", {}, True))
    # Use the same registry contract as production with an in-memory HTTP boundary.
    collectors = CollectorRegistry()
    collectors.register(
        "baw",
        BawSourceCollector(
            BlobStagingArea(tmp_path / "staging", maximum_size_bytes=1024 * 1024),
            client_factory=client_factory,
        ),
    )
    if nfz_transport is not None:
        collectors.register(
            "nfz",
            NfzSourceCollector(
                BlobStagingArea(
                    tmp_path / "nfz-staging", maximum_size_bytes=1024 * 1024
                ),
                nfz_client_factory=lambda: create_nfz_client(transport=nfz_transport),
                baw_client_factory=client_factory,
                czs_client_factory=lambda: create_czs_client(
                    transport=_czs_transport(czs_state if czs_state is not None else {})
                ),
                aotmit_client_factory=lambda: create_aotmit_client(
                    transport=_aotmit_transport(
                        eli_state if eli_state is not None else {}
                    )
                ),
                eli_client_factory=lambda: create_eli_client(
                    transport=_eli_transport(eli_state if eli_state is not None else {})
                ),
                dane_gov_client_factory=lambda: create_dane_gov_client(
                    transport=dane_gov_transport
                    or _dane_gov_transport(eli_state if eli_state is not None else {}),
                    proxy=WorkerProxy("https://dane-gov.worker.test", "k" * 43)
                    if eli_state is not None and eli_state.get("dane_proxied")
                    else None,
                ),
                rsk_client_factory=lambda settings: create_rsk_client(
                    settings,
                    transport=_rsk_icd9_transport(
                        eli_state if eli_state is not None else {}
                    ),
                    proxy=WorkerProxy("https://rsk.worker.test", "k" * 43)
                    if eli_state is not None and eli_state.get("rsk_proxied")
                    else None,
                ),
                now_ms=nfz_now_ms,
            ),
        )
    prepare_public_root(tmp_path / "public")
    prepare_public_root(tmp_path / "public" / "baw")
    prepare_public_root(tmp_path / "public" / "nfz")
    orchestrator = WatcherOrchestrator(
        store=store,
        archive=FilesystemBlobArchive(tmp_path / "archive"),
        collectors=collectors,
        recovery_publisher=_Recovery(),
        heartbeat=_Heartbeat(),
        public_projection_publisher=SourcePublicProjectionPublisher(
            {
                "baw": BawPublicProjectionPublisher(
                    ImmutableGenerationPublisher(
                        tmp_path / "public" / "baw", source="BAW", retain_citations=True
                    )
                ),
                "nfz": NfzPublicProjectionPublisher(
                    ImmutableGenerationPublisher(
                        tmp_path / "public" / "nfz", source="NFZ"
                    )
                ),
            }
        ),
    )
    return store, orchestrator, calls, database


@pytest.mark.parametrize(
    ("redirect_body", "outpatient_current"),
    [(False, False), (True, False), (False, True)],
)
@pytest.mark.parametrize("document_id", [43942, 45000])
def test_nfz_order_dispatches_to_baw_graph_or_retained_root_once(
    tmp_path: Path,
    document_id: int,
    redirect_body: bool,
    outpatient_current: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _no_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr("minos.ingest.watchers.dane_gov.client.time.sleep", _no_sleep)
    monkeypatch.setattr("minos.ingest.watchers.rsk.client._sleep", _no_sleep)
    monkeypatch.setattr(
        "minos.ingest.watchers.rsk.client._monotonic",
        lambda: time.monotonic() + (61 if eli_state.get("rsk_waited") else 0),
    )
    zip_seconds = count(1_767_225_600, 2)

    def advancing_zip_timestamp(_seconds: float | None = None) -> time.struct_time:
        return time.gmtime(next(zip_seconds))

    # Every regenerated ZIP crosses its two-second timestamp boundary. Only the
    # explicit content revision below may change a fixture's archived bytes.
    monkeypatch.setattr(time, "localtime", advancing_zip_timestamp)
    url = (
        "https://www.nfz.gov.pl/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/"
        "zarzadzenie-nr-742026dsoz,7850.html"
    )
    listing = (
        '<div class="news row collapse"><div>'
        f'<h3 class="title"><a href="{url.removeprefix("https://www.nfz.gov.pl")}">'
        "Zarządzenie nr 74/2026/DSOZ</a></h3>"
        '<div class="date">23.07.2026</div>'
        '<div class="desc">zmieniające zarządzenie w sprawie określenia warunków '
        "zawierania i realizacji umów w rodzaju leczenie szpitalne oraz leczenie "
        "szpitalne - świadczenia wysokospecjalistyczne</div></div></div>"
    ).encode()
    baw_link = (
        f'<a href="https://baw.nfz.gov.pl/NFZ/document/{document_id}/'
        'Zarzadzenie-74_2026_DSOZ">Zarządzenie nr 74/2026/DSOZ</a>'
    )
    detail = _nfz_page("Zarządzenie nr 74/2026/DSOZ", baw_link)
    unrelated_listing = (
        '<div class="news row collapse"><div>'
        '<h3 class="title"><a href="/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/'
        'zarzadzenie-nr-1172026dgl,7994.html">Zarządzenie nr 117/2026/DGL</a></h3>'
        '<div class="date">17.12.2026</div>'
        '<div class="desc">zmieniające zarządzenie w sprawie określenia warunków '
        "zawierania i realizacji umów w rodzaju leczenie szpitalne w zakresie "
        "programy lekowe</div></div></div>"
    ).encode()
    hospital_page = [1]
    listing_pages: list[int] = []
    revised_detail = False
    revised_jgp_file = False
    czs_state: dict[str, bool] = {
        "redirect_body": redirect_body,
        "outpatient_current": outpatient_current,
    }
    eli_state: dict[str, bool] = {}
    nfz_clock_shift_ms = [0]

    def card(path: str, title: str, summary: str) -> bytes:
        return (
            '<div class="news row collapse"><div><h3 class="title"><a href="'
            + path
            + '">'
            + title
            + '</a></h3><div class="date">29.07.2026</div>'
            + '<div class="desc">'
            + summary
            + "</div></div></div>"
        ).encode()

    news_prefix = "/aktualnosci/aktualnosci-centrali/"
    project_prefix = "/zarzadzenia-prezesa/projekty-zarzadzen/"
    jgp_prefix = "/dla-swiadczeniodawcy/jednorodne-grupy-pacjentow/komunikaty-jgp/"
    jgp_file_path = "/download/gfx/nfz/pl/defaultaktualnosci/354/54/1/opis_algorytmu_grupera_2026.docx"
    icd9_file_path = (
        "/download/gfx/nfz/pl/defaultstronaopisowa/782/1/2/icd-9_pl_cm_v_5.90.xlsx"
    )
    icd9_page = (
        '<a class="files-link" href="' + icd9_file_path + '">ICD-9 5.90</a>'
    ).encode()
    jgp_cards = card(
        jgp_prefix + "informacja-dotyczaca-publikacji-opisu-algorytmu-jgp,54.html",
        "Opis algorytmu JGP",
        "Algorytm 1.1.2026",
    )
    jgp_detail = _nfz_page(
        "Opis algorytmu JGP",
        '<ul class="files-list"><li class="files-item"><a class="files-link" href="'
        + jgp_file_path
        + '">opis_algorytmu_grupera_2026.docx</a></li></ul>',
    )

    def jgp_docx(*, changed: bool) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as document:
            document.writestr(
                zipfile.ZipInfo("[Content_Types].xml", date_time=(2026, 1, 1, 0, 0, 0)),
                "<Types/>",
            )
            document.writestr(
                zipfile.ZipInfo("word/document.xml", date_time=(2026, 1, 1, 0, 0, 0)),
                "<document>revised</document>" if changed else "<document/>",
            )
        return output.getvalue()

    news_cards = card(
        news_prefix + "komunikat-dla-swiadczeniodawcow,8987.html",
        "Komunikat JGP",
        "74/2026 DSOZ 1ae",
    ) + card(
        news_prefix + "opublikowano-nowa-wersje-slownika-icd-9,9020.html",
        "Nowa wersja ICD-9",
        "ICD-9 5.90",
    )
    project_cards = card(
        project_prefix + "projekt-zarzadzenia-leczenie-szpitalne,7007.html",
        "Projekt leczenie szpitalne",
        "leczenie szpitalne",
    )

    def nfz_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "www.nfz.gov.pl"
        path = request.url.path
        if "zarzadzenia-prezesa-nfz" in path and path.endswith(",strona.html"):
            page = int(path.rsplit("/", 1)[1].removesuffix(",strona.html"))
            assert request.url.params.get("szukaj") == "szpitaln"
            listing_pages.append(page)
            body = listing if page == hospital_page[0] else unrelated_listing
        elif "zarzadzenia-prezesa-nfz" in path:
            body = (
                _nfz_page("Zarządzenie nr 74/2026/DSOZ", baw_link + "<p>Errata</p>")
                if revised_detail
                else detail
            )
        elif path.startswith(news_prefix):
            body = (
                news_cards
                if path == news_prefix
                else card(
                    news_prefix + "komunikat-dgl,9021.html",
                    "Komunikat DGL",
                    "Koszty DGL",
                )
                if path.endswith("2,strona.html")
                else _nfz_page("Komunikat JGP", "<p>74/2026 1ae JGP</p>")
            )
        elif path.startswith(project_prefix):
            body = (
                project_cards
                if path == project_prefix
                else _nfz_page("Projekt", "<p>Projekt leczenie szpitalne</p>")
            )
        elif path.startswith(jgp_prefix):
            body = jgp_cards if path == jgp_prefix else jgp_detail
        elif path == jgp_file_path:
            return httpx.Response(
                200,
                content=jgp_docx(changed=revised_jgp_file),
                headers={"content-type": "application/octetstream"},
            )
        elif path.endswith("/slowniki/pliki-icd-9-pl/"):
            body = icd9_page
        elif path == icd9_file_path:
            workbook = io.BytesIO()
            with zipfile.ZipFile(workbook, "w") as document:
                document.writestr(
                    zipfile.ZipInfo(
                        "[Content_Types].xml", date_time=(2026, 1, 1, 0, 0, 0)
                    ),
                    "<Types/>",
                )
                document.writestr(
                    zipfile.ZipInfo("xl/workbook.xml", date_time=(2026, 1, 1, 0, 0, 0)),
                    "<workbook/>",
                )
            return httpx.Response(
                200,
                content=workbook.getvalue(),
                headers={"content-type": "application/octetstream"},
            )
        else:
            raise AssertionError("unexpected NFZ route")
        return httpx.Response(200, content=body, headers={"content-type": "text/html"})

    store, orchestrator, _calls, database = _setup(
        tmp_path,
        nfz_transport=httpx.MockTransport(nfz_handler),
        czs_state=czs_state,
        eli_state=eli_state,
        independent_root_id=45000 if document_id == 45000 else None,
        nfz_now_ms=lambda: time.time_ns() // 1_000_000 + nfz_clock_shift_ms[0],
    )
    try:
        first = store.claim_manual("nfz")
        _ = orchestrator.run_claim(first, first.retry_policy)
        assert [item.document_id for item in store.list_pending_baw_dispatches()] == [
            document_id
        ]
        nfz_public = tmp_path / "public/nfz/current/api/v1/provenance/nfz.json"
        public_bytes = nfz_public.read_bytes()
        public = cast(dict[str, object], json.loads(public_bytes))
        entries = cast(list[dict[str, object]], public["entries"])
        assert {entry["channel"] for entry in entries} == {
            "order",
            "news",
            "project",
            "jgp",
            "czs",
            "icd9_companion",
            "aotmit",
            "eli",
            "statistics",
        }
        assert {
            entry["dictionary"]: (entry["in_force"], entry["findings"])
            for entry in entries
            if entry["channel"] == "eli"
        } == {"specialties": ("IN_FORCE", []), "discharge_modes": ("IN_FORCE", [])}
        assert [
            (entry["month"], entry["resource_id"], entry["published_date"])
            for entry in entries
            if entry["channel"] == "statistics"
        ] == [
            ("2026-07", 2724418, "2026-10-01"),
            ("2026-08", 2834329, "2026-10-20"),
        ]
        dictionaries = {
            entry["code"]: entry for entry in entries if entry["channel"] == "czs"
        }
        assert dictionaries["ICD9"]["version"] == "5.90"
        watcher_year = datetime.fromtimestamp(time.time_ns() // 1_000_000_000, UTC).year
        assert dictionaries["MODTAR"]["year"] == watcher_year
        assert dictionaries["MODTAR"]["version"] == f"{watcher_year}64"
        assert dictionaries["MODTAR"]["generation"] == 102
        assert dictionaries["MODTAR"]["generated_at"] == "2026-09-24T10:58:10"
        assert dictionaries["MODTAR"]["publisher_valid_from"] == "2026-09-24"
        assert all(
            entry["service_applicability"] == "not_reviewed" for entry in entries
        )
        assert all(
            secret not in public_bytes
            for secret in (
                b"response_headers",
                b"blobs/",
                b"run_id",
                b"summary",
                b"cursor",
            )
        )
        NfzPublicProjectionPublisher(
            ImmutableGenerationPublisher(tmp_path / "public/nfz", source="NFZ")
        ).restore(store)
        assert nfz_public.read_bytes() == public_bytes
        metadata = cast(
            dict[str, object],
            json.loads(
                cast(
                    str,
                    _query(
                        database,
                        "SELECT metadata_json FROM observations WHERE source_id = 'nfz' AND observation_kind = 'nfz_order_detail'",
                    )[0][0],
                )
            ),
        )
        assert metadata["response_headers"] == {
            "content-length": str(len(detail)),
            "content-type": "text/html",
        }
        display = cast(
            dict[str, object],
            json.loads(
                cast(
                    str,
                    _query(
                        database,
                        "SELECT metadata_json FROM observations WHERE observation_kind = 'czs_modtar_display'",
                    )[0][0],
                )
            ),
        )
        redirect_sha256 = (
            hashlib.sha256(_REDIRECT_BODY).hexdigest() if redirect_body else None
        )
        assert {
            key: display[key]
            for key in (
                "published_date",
                "effective_from",
                "redirect_sha256",
                "redirect_status",
                "redirect_location",
            )
        } == {
            "published_date": "2026-09-24",
            "effective_from": "2026-09-24",
            "redirect_sha256": redirect_sha256,
            "redirect_status": 302,
            "redirect_location": f"{_MODTAR_PATH}/{7370 if outpatient_current else 7364}",
        }
        outpatient_page = _outpatient_page(watcher_year)
        assert _query(
            database,
            "SELECT ob.blob_role, ob.sha256, b.size_bytes FROM observation_blobs AS ob JOIN blobs AS b ON b.sha256 = ob.sha256 WHERE ob.observation_id = (SELECT observation_id FROM observations WHERE observation_kind = 'czs_modtar_display')",
        ) == (
            [("current_version_redirect", redirect_sha256, len(_REDIRECT_BODY))]
            if redirect_body
            else [
                (
                    "current_version_page",
                    hashlib.sha256(outpatient_page).hexdigest(),
                    len(outpatient_page),
                )
            ]
            if outpatient_current
            else []
        )
        assert _query(
            database,
            "SELECT change_category FROM source_changes WHERE change_category = 'nfz_hospital_order'",
        ) == [("nfz_hospital_order",)]
        assert _query(
            database,
            "SELECT count(*) FROM source_changes WHERE change_category = 'czs_dictionary'",
        ) == [(2,)]
        assert _query(
            database,
            "SELECT change_category,count(*) FROM source_changes WHERE source_id='nfz' AND change_category IN ('nfz_news','nfz_project_notice') GROUP BY change_category ORDER BY change_category",
        ) == [("nfz_news", 2), ("nfz_project_notice", 1)]
        assert _query(
            database,
            "SELECT count(*) FROM source_changes WHERE change_category = 'nfz_jgp_notice'",
        ) == [(1,)]
        assert _query(
            database,
            "SELECT count(*) FROM source_changes WHERE change_category = 'aotmit_tariff_signal'",
        ) == [(1,)]
        assert _query(
            database,
            "SELECT count(*) FROM incidents WHERE incident_category='czs_rsk_icd9_disagreement'",
        ) == [(1,)]

        baw = store.claim_manual("baw")
        _ = orchestrator.run_claim(baw, baw.retry_policy)
        assert store.list_pending_baw_dispatches() == ()
        assert _query(
            database,
            "SELECT delivered_run_id FROM baw_dispatch_outbox",
        ) == [(baw.identity.run_id,)]
        assert store.list_retained_baw_roots() == (
            (45000,) if document_id == 45000 else ()
        )
        repeat_baw = store.claim_manual("baw")
        _ = orchestrator.run_claim(repeat_baw, repeat_baw.retry_policy)
        assert store.list_retained_baw_roots() == (
            (45000,) if document_id == 45000 else ()
        )
        assert _query(
            database, "SELECT count(*) FROM source_changes WHERE source_id = 'baw'"
        ) == [(1,)]
        second = store.claim_manual("nfz")
        _ = orchestrator.run_claim(second, second.retry_policy)
        assert store.list_pending_baw_dispatches() == ()
        assert _query(database, "SELECT count(*) FROM baw_dispatch_outbox") == [(1,)]
        assert _query(
            database,
            "SELECT count(*) FROM source_changes WHERE source_id = 'nfz'",
        ) == [(8,)]
        assert _query(
            database,
            "SELECT count(*) FROM observations WHERE source_id = 'nfz'",
        ) == [(52,)]

        revised_jgp_file = True
        changed_file = store.claim_manual("nfz")
        _ = orchestrator.run_claim(changed_file, changed_file.retry_policy)
        assert _query(
            database,
            "SELECT count(*) FROM incidents WHERE source_id = 'nfz' AND incident_category = 'nfz_jgp_file_changed'",
        ) == [(1,)]
        assert _query(
            database, "SELECT count(*) FROM source_changes WHERE source_id = 'nfz'"
        ) == [(8,)]
        repeat_file = store.claim_manual("nfz")
        _ = orchestrator.run_claim(repeat_file, repeat_file.retry_policy)
        assert _query(
            database,
            "SELECT count(*) FROM incidents WHERE source_id = 'nfz' AND incident_category = 'nfz_jgp_file_changed'",
        ) == [(1,)]

        revised_detail = True
        third = store.claim_manual("nfz")
        _ = orchestrator.run_claim(third, third.retry_policy)
        assert _query(
            database,
            "SELECT incident_category FROM incidents WHERE source_id = 'nfz'",
        ) == [
            ("czs_rsk_icd9_disagreement",),
            ("nfz_jgp_file_changed",),
            ("nfz_detail_changed",),
        ]
        assert _query(database, "SELECT count(*) FROM baw_dispatch_outbox") == [(1,)]
        assert _query(
            database,
            "SELECT count(*) FROM source_changes WHERE source_id = 'nfz'",
        ) == [(8,)]
        czs_state["changed_icd9"] = True
        fourth = store.claim_manual("nfz")
        _ = orchestrator.run_claim(fourth, fourth.retry_policy)
        assert _query(
            database,
            "SELECT incident_category FROM incidents WHERE source_id = 'nfz' ORDER BY incident_category",
        ) == [
            ("czs_dictionary_bytes_changed",),
            ("czs_rsk_icd9_disagreement",),
            ("nfz_detail_changed",),
            ("nfz_jgp_file_changed",),
        ]
        assert _query(
            database, "SELECT count(*) FROM source_changes WHERE source_id = 'nfz'"
        ) == [(8,)]
        hospital_page[0] = 2
        listing_pages.clear()
        paged = store.claim_manual("nfz")
        _ = orchestrator.run_claim(paged, paged.retry_policy)
        assert listing_pages == [1, 2]
        assert _query(
            database,
            "SELECT observation_kind, source_identity, json_extract(metadata_json, '$.page') FROM observations WHERE run_id = '"
            + paged.identity.run_id
            + "' AND observation_kind IN ('nfz_listing', 'nfz_order_detail') ORDER BY observed_at_ms, rowid",
        ) == [
            ("nfz_listing", hospital_listing_url(1), 1),
            ("nfz_listing", hospital_listing_url(2), 2),
            ("nfz_order_detail", url, None),
        ]
        assert _query(
            database, "SELECT count(*) FROM source_changes WHERE source_id = 'nfz'"
        ) == [(8,)]
        assert _query(database, "SELECT count(*) FROM baw_dispatch_outbox") == [(1,)]

        prior_cursor = store.load_source_state("nfz").cursor
        prior_public = nfz_public.read_bytes()
        hospital_page[0] = 0
        listing_pages.clear()
        missing = store.claim_manual("nfz")
        with pytest.raises(SourceDriftWatcherError):
            _ = orchestrator.run_claim(missing, missing.retry_policy)
        assert listing_pages == [1, 2, 3, 4, 5]
        assert store.load_source_state("nfz").cursor == prior_cursor
        assert nfz_public.read_bytes() == prior_public

        hospital_page[0] = 1
        czs_state["no_content"] = True
        rejected = store.claim_manual("nfz")
        with pytest.raises(SourceDriftWatcherError):
            _ = orchestrator.run_claim(rejected, rejected.retry_policy)
        assert store.load_source_state("nfz").cursor == prior_cursor
        assert nfz_public.read_bytes() == prior_public
        assert _query(
            database, "SELECT count(*) FROM source_changes WHERE source_id = 'nfz'"
        ) == [(8,)]
        czs_state["no_content"] = False
        czs_state["new_generation"] = True
        advanced = store.claim_manual("nfz")
        _ = orchestrator.run_claim(advanced, advanced.retry_policy)
        assert _query(
            database, "SELECT count(*) FROM source_changes WHERE source_id = 'nfz'"
        ) == [(9,)]
        for present in (True, True, False, True):
            eli_state["new_amendment"] = present
            amended = store.claim_manual("nfz")
            _ = orchestrator.run_claim(amended, amended.retry_policy)
        assert _query(
            database,
            "SELECT change_category,summary_json FROM source_changes WHERE change_category = 'eli_legal_dictionary'",
        ) == 2 * [
            (
                "eli_legal_dictionary",
                '{"dictionary":"discharge_modes","findings":["amendment:DU/2026/1500"],"pinned_eli":"DU/2025/1588"}',
            )
        ]
        amended_entries = cast(
            list[dict[str, object]], json.loads(nfz_public.read_bytes())["entries"]
        )
        assert [
            entry["findings"]
            for entry in amended_entries
            if entry["channel"] == "eli" and entry["dictionary"] == "discharge_modes"
        ] == [["amendment:DU/2026/1500"]]
        for present in (True, True, False, False):
            eli_state["new_month"] = present
            reported = store.claim_manual("nfz")
            _ = orchestrator.run_claim(reported, reported.retry_policy)
        assert _query(
            database,
            "SELECT summary_json FROM source_changes WHERE change_category = 'jgp_statistics_report'",
        ) == [('{"month":"2026-09","resource_id":2834329}',)]
        assert _query(
            database,
            "SELECT count(*) FROM incidents WHERE incident_category = 'jgp_statistics_listing'",
        ) == [(1,)]
        # A PDF that leaves and returns, and bytes that flip back and forth, get a
        # review item each time. A reused ID would fail every later NFZ run (#289).
        for flag, present in (
            ("aotmit_left", True),
            ("aotmit_left", False),
            ("aotmit_revised", True),
            ("aotmit_revised", False),
            ("aotmit_revised", True),
            ("aotmit_revised", False),
        ):
            eli_state[flag] = present
            returned = store.claim_manual("nfz")
            _ = orchestrator.run_claim(returned, returned.retry_policy)
        assert _query(
            database,
            "SELECT count(*) FROM incidents WHERE incident_category = 'aotmit_tariff_bytes_changed'",
        ) == [(4,)]
        assert _query(
            database,
            "SELECT count(*) FROM source_changes WHERE change_category = 'aotmit_tariff_signal'",
        ) == [(3,)]
        for revised in (False, True):
            revised_jgp_file = revised
            flipped = store.claim_manual("nfz")
            _ = orchestrator.run_claim(flipped, flipped.retry_policy)
        eli_state["dane_html"] = True
        unread = store.claim_manual("nfz")
        before = store.load_source_state("nfz").cursor
        with pytest.raises(SourceDriftWatcherError):
            _ = orchestrator.run_claim(unread, unread.retry_policy)
        assert store.load_source_state("nfz").cursor == before
        eli_state["dane_html"] = False
        # dane.gov.pl answers only Polish addresses. While it is unreachable the
        # statistics state holds and one incident says so; the rest of the run
        # goes on for a week, then the run fails so the owner hears of it.
        day_ms = 86_400_000
        statistics = cast(dict[str, str], before["statistics"])
        for shift_days, flag, green in (
            (-8, "dane_geofenced", True),
            (-1.5, "dane_busy", True),
            (0, "dane_geofenced", False),
        ):
            eli_state[flag] = True
            nfz_clock_shift_ms[0] = int(shift_days * day_ms)
            unread = store.claim_manual("nfz")
            ahead = store.load_source_state("nfz").cursor
            if green:
                _ = orchestrator.run_claim(unread, unread.retry_policy)
                held = cast(
                    dict[str, str], store.load_source_state("nfz").cursor["statistics"]
                )
                assert {k: v for k, v in held.items() if k != "unreachable_since"} == (
                    statistics
                )
            else:
                with pytest.raises(RetryableWatcherError):
                    _ = orchestrator.run_claim(unread, unread.retry_policy)
                assert store.load_source_state("nfz").cursor == ahead
            eli_state[flag] = False
        assert _query(
            database,
            "SELECT count(*) FROM incidents WHERE incident_category = 'jgp_statistics_unreachable'",
        ) == [(1,)]
        assert _query(
            database,
            "SELECT details_json FROM incidents WHERE incident_category = 'jgp_statistics_unreachable'",
        ) == [
            (
                '{"error_class":"timeout","grace_days":7,"host":"api.dane.gov.pl",'
                + '"http_status":null}',
            )
        ]
        assert json.loads(
            cast(
                str,
                _query(
                    database,
                    "SELECT details_json FROM incidents WHERE incident_category = 'collection_failure'",
                )[0][0],
            )
        ) == {
            "phase": "collect",
            "step": "nfz:dane_gov_listing",
            "error_class": "timeout",
            "http_status": None,
            "host": "api.dane.gov.pl",
            "attempt": unread.retry_policy.max_attempts,
            "max_attempts": unread.retry_policy.max_attempts,
        }
        nfz_clock_shift_ms[0] = 0
        reachable = store.claim_manual("nfz")
        _ = orchestrator.run_claim(reachable, reachable.retry_policy)
        assert store.load_source_state("nfz").cursor["statistics"] == statistics
        # Through the Polish Worker (#349): a Worker 504 is the same outage
        # with the same grace, and a read records the canonical dane.gov.pl
        # source with the Worker's location, never the Worker's host.
        eli_state["dane_proxied"] = True
        for shift_days, geofenced in ((-1, True), (0, False)):
            eli_state["dane_geofenced"] = geofenced
            nfz_clock_shift_ms[0] = int(shift_days * day_ms)
            proxied = store.claim_manual("nfz")
            _ = orchestrator.run_claim(proxied, proxied.retry_policy)
        eli_state["dane_geofenced"] = False
        nfz_clock_shift_ms[0] = 0
        assert store.load_source_state("nfz").cursor["statistics"] == statistics
        assert _query(
            database,
            "SELECT count(*) FROM incidents WHERE incident_category = 'jgp_statistics_unreachable'",
        ) == [(2,)]
        assert _query(
            database,
            "SELECT details_json FROM incidents WHERE incident_category = 'jgp_statistics_unreachable' ORDER BY created_at_ms DESC, rowid DESC LIMIT 1",
        ) == [
            (
                '{"error_class":"http_status","grace_days":7,"host":"api.dane.gov.pl",'
                + '"http_status":504}',
            )
        ]
        source_identity, metadata_json = _query(
            database,
            "SELECT source_identity, metadata_json FROM observations WHERE observation_kind = 'jgp_statistics_report' ORDER BY observed_at_ms DESC, rowid DESC LIMIT 1",
        )[0]
        assert source_identity == (
            "https://api.dane.gov.pl/media/resources/20261020/"
            "raport_SZP_i_kardiologia_2026_8.xml"
        )
        assert json.loads(cast(str, metadata_json))["fetched_via"] == {
            "proxy": "cloudflare_worker",
            "colo": "WAW",
        }
        assert "worker.test" not in cast(str, metadata_json)
        eli_state["dane_proxied"] = False
        # Why: RSK blocks foreign addresses (#510), and only the cross-check reads it.
        steady = store.load_source_state("nfz").cursor
        assert "rsk" not in steady
        for shift_days, flag, green in (
            (-8, "rsk_html", True),
            (-3, "rsk_silent", True),
            (-2, "rsk_late", True),
            (-1.5, "rsk_busy", True),
            (0, "rsk_html", False),
        ):
            eli_state[flag] = True
            nfz_clock_shift_ms[0] = int(shift_days * day_ms)
            skipped = store.claim_manual("nfz")
            ahead = store.load_source_state("nfz").cursor
            if green:
                _ = orchestrator.run_claim(skipped, skipped.retry_policy)
                outage = dict(store.load_source_state("nfz").cursor)
                assert list(cast(dict[str, object], outage.pop("rsk"))) == [
                    "unreachable_since"
                ]
                assert outage == steady
                kinds = {
                    kind
                    for (kind,) in _query(
                        database,
                        "SELECT observation_kind FROM observations WHERE run_id = "
                        + f"'{skipped.identity.run_id}'",
                    )
                }
                assert {
                    "nfz_order_detail",
                    "nfz_signal_detail",
                    "czs_dictionary",
                    "aotmit_tariff_notice",
                    "eli_dictionary",
                    "jgp_statistics_report",
                } <= kinds
                assert "rsk_icd9_crosscheck" not in kinds
            else:
                with pytest.raises(RetryableWatcherError):
                    _ = orchestrator.run_claim(skipped, skipped.retry_policy)
                assert store.load_source_state("nfz").cursor == ahead
            eli_state[flag] = eli_state["rsk_waited"] = False
        assert eli_state["rsk_retried"] is False
        assert _query(
            database,
            "SELECT details_json FROM incidents WHERE incident_category = 'rsk_icd9_crosscheck_unreachable'",
        ) == [
            (
                '{"error_class":"source_refused","grace_days":7,'
                + '"host":"rsk3.ezdrowie.gov.pl","http_status":null}',
            )
        ]
        final_failure = cast(
            dict[str, object],
            json.loads(
                cast(
                    str,
                    _query(
                        database,
                        "SELECT details_json FROM incidents WHERE incident_category = 'collection_failure' ORDER BY rowid DESC LIMIT 1",
                    )[0][0],
                )
            ),
        )
        assert (final_failure["step"], final_failure["error_class"]) == (
            "nfz:rsk_icd9_catalog",
            "source_refused",
        )
        nfz_clock_shift_ms[0] = 0
        answered = store.claim_manual("nfz")
        _ = orchestrator.run_claim(answered, answered.retry_policy)
        assert store.load_source_state("nfz").cursor == steady
        eli_state["rsk_forbidden"] = True
        rejected = store.claim_manual("nfz")
        with pytest.raises(SourceDriftWatcherError):
            _ = orchestrator.run_claim(rejected, rejected.retry_policy)
        eli_state["rsk_forbidden"] = False
        assert store.load_source_state("nfz").cursor == steady
        # Why: production reads RSK through its Worker (#510), never naming it.
        eli_state["rsk_proxied"] = True
        for misplaced in (True, False):
            eli_state["rsk_misplaced"] = misplaced
            through_worker = store.claim_manual("nfz")
            _ = orchestrator.run_claim(through_worker, through_worker.retry_policy)
            assert ("rsk" in store.load_source_state("nfz").cursor) == misplaced
        eli_state["rsk_proxied"] = False
        assert store.load_source_state("nfz").cursor == steady
        source_identity, metadata_json = _query(
            database,
            "SELECT source_identity, metadata_json FROM observations WHERE "
            + f"observation_kind = 'rsk_icd9_crosscheck' AND run_id = '{through_worker.identity.run_id}'",
        )[0]
        assert source_identity == (
            "https://rsk3.ezdrowie.gov.pl/api/rsk/resource/basic-info/00CD09"
        )
        assert json.loads(cast(str, metadata_json))["fetched_via"] == {
            "proxy": "cloudflare_worker",
            "placements": ["remote-WAW"],
        }
        assert "worker.test" not in cast(str, metadata_json)
        # Why: a broken search at the publisher is an outage, a rejected request is not (#520).
        eli_state["dane_proxied"] = True
        eli_state["dane_rejected"] = True
        refused = store.claim_manual("nfz")
        with pytest.raises(SourceDriftWatcherError):
            _ = orchestrator.run_claim(refused, refused.retry_policy)
        eli_state["dane_rejected"] = False
        assert store.load_source_state("nfz").cursor == steady
        eli_state["dane_search_failed"] = True
        for shift_days, green in ((-8, True), (-1.5, True), (0, False)):
            nfz_clock_shift_ms[0] = int(shift_days * day_ms)
            broken = store.claim_manual("nfz")
            ahead = store.load_source_state("nfz").cursor
            if green:
                _ = orchestrator.run_claim(broken, broken.retry_policy)
                outage = dict(store.load_source_state("nfz").cursor)
                held = dict(cast(dict[str, str], outage.pop("statistics")))
                assert held.pop("unreachable_since").isdecimal()
                assert {**outage, "statistics": held} == steady
                assert {
                    "nfz_order_detail",
                    "nfz_signal_detail",
                    "czs_dictionary",
                    "rsk_icd9_crosscheck",
                } <= {
                    kind
                    for (kind,) in _query(
                        database,
                        "SELECT observation_kind FROM observations WHERE run_id = "
                        + f"'{broken.identity.run_id}'",
                    )
                }
            else:
                with pytest.raises(RetryableWatcherError):
                    _ = orchestrator.run_claim(broken, broken.retry_policy)
                assert store.load_source_state("nfz").cursor == ahead
        eli_state["dane_search_failed"] = False
        nfz_clock_shift_ms[0] = 0
        assert _query(
            database,
            "SELECT details_json FROM incidents WHERE incident_category = 'jgp_statistics_unreachable' ORDER BY rowid",
        )[2:] == [
            (
                '{"error_class":"http_status","grace_days":7,"host":"api.dane.gov.pl",'
                + '"http_status":400}',
            )
        ]
        assert cast(dict[str, str], steady["statistics"])["month"] == "2026-09"
        eli_state["missed_month"] = True
        listed = store.claim_manual("nfz")
        _ = orchestrator.run_claim(listed, listed.retry_policy)
        recovered = cast(
            dict[str, str], store.load_source_state("nfz").cursor["statistics"]
        )
        assert recovered["month"] == "2026-10"
        assert "unreachable_since" not in recovered
        assert _query(
            database,
            "SELECT summary_json FROM source_changes WHERE change_category = 'jgp_statistics_report' ORDER BY rowid",
        ) == [
            ('{"month":"2026-09","resource_id":2834329}',),
            ('{"month":"2026-10","resource_id":2834329}',),
        ]
        amended_cursor = store.load_source_state("nfz").cursor
        eli_state["html"] = True
        blocked = store.claim_manual("nfz")
        with pytest.raises(SourceDriftWatcherError):
            _ = orchestrator.run_claim(blocked, blocked.retry_policy)
        assert store.load_source_state("nfz").cursor == amended_cursor
        eli_state["html"] = False
        advanced_cursor = amended_cursor
        czs_state["new_generation"] = False
        regressed = store.claim_manual("nfz")
        with pytest.raises(SourceDriftWatcherError):
            _ = orchestrator.run_claim(regressed, regressed.retry_policy)
        assert store.load_source_state("nfz").cursor == advanced_cursor
    finally:
        store.close()
    with ControlStore.open(
        database, source_configuration_codecs=WATCHER_SOURCE_CONFIGURATION_CODECS
    ) as reopened:
        assert reopened.list_retained_baw_roots() == (
            (45000,) if document_id == 45000 else ()
        )


def test_baw_graph_archives_selected_bytes_and_does_not_repeat_change(
    tmp_path: Path,
) -> None:
    store, orchestrator, calls, database = _setup(tmp_path, volatile_identifiers=True)
    try:
        first = store.claim_manual("baw")
        _ = orchestrator.run_claim(first, first.retry_policy)
        state = store.load_source_state("baw").cursor
        documents = cast(dict[str, str], state["documents"])
        products = cast(dict[str, str], state["products"])
        assert set(documents) == {"43868", "43942", "43943", "43944", "43945"}
        assert len(products) == 15
        assert products["43942:439421"] == products["43943:439431"]
        assert "/api/file/GetZipxAttachment/4/439431" in calls
        assert "/api/file/4/438680" in calls
        assert "/api/file/4/439440" in calls
        assert "/api/file/4/439450" in calls
        assert _query(database, "SELECT COUNT(*) FROM source_changes") == [(1,)]
        metadata = cast(
            dict[str, object],
            json.loads(
                cast(
                    str,
                    _query(
                        database,
                        "SELECT metadata_json FROM observations WHERE observation_kind = 'baw_document' AND source_identity = '43942'",
                    )[0][0],
                )
            ),
        )
        assert metadata["entry_into_force"] == "2026-07-24T00:00:00"
        assert metadata["legal_act_type"] == "Zarządzenie"
        assert metadata["service_applicability_date"] == "2026-07-01"
        assert "section 4" in cast(str, metadata["service_applicability_evidence"])
        public = cast(
            dict[str, object],
            json.loads(
                (
                    tmp_path
                    / "public"
                    / "baw"
                    / "current"
                    / "api"
                    / "v1"
                    / "provenance"
                    / "baw.json"
                ).read_text()
            ),
        )
        assert public["source"] == "BAW"
        assert public["schema_version"] == 2
        redistribution = cast(dict[str, object], public["redistribution"])
        public_documents = cast(list[dict[str, object]], public["documents"])
        assert redistribution["artifacts"] == []
        assert len(public_documents) == 5
        assert (
            sum(len(cast(list[object], item["files"])) for item in public_documents)
            == 15
        )
        assert [
            item["document_id"]
            for item in public_documents
            if item["service_applicability_date"] is not None
        ] == [43942]
        reviewed = next(
            item for item in public_documents if item["document_id"] == 43942
        )
        assert reviewed["service_applicability_date"] == "2026-07-01"
        assert "section 4" in cast(str, reviewed["service_applicability_evidence"])
        assert {item["source_url"] for item in public_documents} == {
            "https://baw.nfz.gov.pl/NFZ/document/43868/Zarzadzenie-46_2026_DSOZ",
            "https://baw.nfz.gov.pl/NFZ/document/43942/Zarzadzenie-74_2026_DSOZ",
            "https://baw.nfz.gov.pl/NFZ/document/43943/Zarzadzenie-46_2026_DSOZ",
            "https://baw.nfz.gov.pl/NFZ/document/43944/Zarzadzenie-46_2026_DSOZ",
            "https://baw.nfz.gov.pl/NFZ/document/43945/Zarzadzenie-46_2026_DSOZ",
        }
        comparison = next(
            item for item in public_documents if item["document_id"] == 43944
        )
        assert comparison["lineage"] == {
            "automatic_type": 4,
            "source_document_id": 43868,
            "introductory_document_id": 43942,
        }

        second = store.claim_manual("baw")
        _ = orchestrator.run_claim(second, second.retry_policy)
        assert _query(database, "SELECT COUNT(*) FROM source_changes") == [(1,)]
        retained = {
            path.name: path.read_bytes()
            for path in (tmp_path / "public/baw/citations").glob("*.json")
        }
        assert len(retained) == 2
        recovered = tmp_path / "recovered-baw"
        prepare_public_root(recovered)
        BawPublicProjectionPublisher(
            ImmutableGenerationPublisher(recovered, source="BAW", retain_citations=True)
        ).restore(store)
        assert {
            path.name: path.read_bytes()
            for path in (recovered / "citations").glob("*.json")
        } == retained
    finally:
        store.close()


@pytest.mark.parametrize("with_legal_type", [False, True])
def test_legacy_baw_observation_restores_immutable_public_generation(
    tmp_path: Path,
    with_legal_type: bool,
) -> None:
    store, orchestrator, _, _ = _setup(tmp_path)
    try:
        claim = store.claim_manual("baw")
        _ = orchestrator.run_claim(claim, claim.retry_policy)
        latest = store.latest_recovery_reconciled_run("baw")
        assert latest is not None
        history = store.load_committed_observation_history(
            "baw",
            "baw_document",
            through_state_revision=latest.committed_state_revision,
            product_kind="baw_file",
        )
        assert len(history.revisions) == 1
        revision = history.revisions[0]
        legacy = replace(
            history,
            revisions=(
                replace(
                    revision,
                    observations=tuple(
                        replace(
                            observation,
                            metadata={
                                key: value
                                for key, value in observation.metadata.items()
                                if key
                                not in (
                                    "legal_act_type"
                                    if not with_legal_type
                                    else "unused",
                                    "lineage",
                                    "selected_file_ids",
                                )
                            },
                        )
                        for observation in revision.observations
                    ),
                ),
            ),
        )
        before = build_baw_projection(legacy)
        public = cast(dict[str, object], json.loads(before))
        documents = cast(list[dict[str, object]], public["documents"])
        assert {item["source_url"] for item in documents} == {
            f"https://baw.nfz.gov.pl/NFZ/document/{document_id}"
            + (
                "/Zarzadzenie-74_2026_DSOZ"
                if document_id == 43942
                else "/Zarzadzenie-46_2026_DSOZ"
            )
            if with_legal_type
            else f"https://baw.nfz.gov.pl/NFZ/document/{document_id}"
            for document_id in (43868, 43942, 43943, 43944, 43945)
        }
        assert public["schema_version"] == 1
        current = (
            tmp_path / "public/baw/current/api/v1/provenance/baw.json"
        ).read_bytes()
        assert before != current
    finally:
        store.close()


def test_public_baw_files_match_the_current_inventory_not_retained_history(
    tmp_path: Path,
) -> None:
    store, orchestrator, _, _ = _setup(tmp_path)
    try:
        claim = store.claim_manual("baw")
        _ = orchestrator.run_claim(claim, claim.retry_policy)
        latest = store.latest_recovery_reconciled_run("baw")
        assert latest is not None
        history = store.load_committed_observation_history(
            "baw",
            "baw_document",
            through_state_revision=latest.committed_state_revision,
            product_kind="baw_file",
        )
        revision = history.revisions[-1]
        original = next(
            item for item in revision.observations if item.source_identity == "43868"
        )
        removed = replace(
            original, metadata={**original.metadata, "selected_file_ids": [438680]}
        )
        narrowed = replace(
            history,
            revisions=(
                replace(
                    revision,
                    observations=tuple(
                        removed if item is original else item
                        for item in revision.observations
                    ),
                ),
            ),
        )
        result = cast(dict[str, object], json.loads(build_baw_projection(narrowed)))
        documents = cast(list[dict[str, object]], result["documents"])
        public_original = next(
            item for item in documents if item["document_id"] == 43868
        )
        files = cast(list[dict[str, object]], public_original["files"])
        assert [item["file_id"] for item in files] == [438680]
        missing = replace(
            removed, metadata={**removed.metadata, "selected_file_ids": [999999]}
        )
        incomplete = replace(
            history,
            revisions=(
                replace(
                    revision,
                    observations=tuple(
                        missing if item is original else item
                        for item in revision.observations
                    ),
                ),
            ),
        )
        with pytest.raises(
            WatcherRuntimeError, match="selected public file evidence is incomplete"
        ):
            _ = build_baw_projection(incomplete)
        for role in (True, 1.0, 2):
            corrupted = replace(
                original,
                metadata={
                    **original.metadata,
                    "lineage": {
                        "automatic_type": role,
                        "source_document_id": None,
                        "introductory_document_id": None,
                    },
                },
            )
            invalid = replace(
                history,
                revisions=(
                    replace(
                        revision,
                        observations=tuple(
                            corrupted if item is original else item
                            for item in revision.observations
                        ),
                    ),
                ),
            )
            with pytest.raises(WatcherRuntimeError, match="public lineage is invalid"):
                _ = build_baw_projection(invalid)
    finally:
        store.close()


@pytest.mark.parametrize(
    "fault", ["comparison_drift", "relation_drift", "missing_root"]
)
def test_baw_comparison_or_lineage_failure_cannot_advance(
    tmp_path: Path, fault: str
) -> None:
    store, orchestrator, _, database = _setup(
        tmp_path,
        rotate=fault == "comparison_drift",
        rotate_document_id=43944,
        rotate_relations=fault == "relation_drift",
        missing_comparison_root=fault == "missing_root",
    )
    try:
        claim = store.claim_manual("baw")
        with pytest.raises(
            BawSourceError, match="changed during|missing its root ZIPX"
        ):
            _ = orchestrator.run_claim(claim, claim.retry_policy)
        assert store.load_source_state("baw").cursor == {}
        assert _query(database, "SELECT COUNT(*) FROM observations") == [(0,)]
        assert not (tmp_path / "public/baw/current").exists()
    finally:
        store.close()


@pytest.mark.parametrize(
    ("rotate", "invalid_zip", "invalid_file_id", "invalid_lineage", "message"),
    [
        (True, False, 439431, False, "BAW document changed"),
        (False, True, 439431, False, "not a valid ZIP"),
        (False, True, 439440, False, "not a valid ZIP"),
        (False, True, 439450, False, "not a valid ZIP"),
        (False, False, 439431, True, "lineage does not reference an original act"),
    ],
)
def test_baw_invalid_source_cannot_advance(
    tmp_path: Path,
    rotate: bool,
    invalid_zip: bool,
    invalid_file_id: int,
    invalid_lineage: bool,
    message: str,
) -> None:
    store, orchestrator, _, database = _setup(
        tmp_path,
        rotate=rotate,
        invalid_zip=invalid_zip,
        invalid_file_id=invalid_file_id,
        invalid_lineage=invalid_lineage,
    )
    try:
        claim = store.claim_manual("baw")
        with pytest.raises(BawSourceError, match=message):
            _ = orchestrator.run_claim(claim, claim.retry_policy)
        assert store.load_source_state("baw").cursor == {}
        assert _query(database, "SELECT COUNT(*) FROM observations") == [(0,)]
        assert not (tmp_path / "public" / "baw" / "current").exists()
    finally:
        store.close()


_NFZ_ORDER = (
    "/zarzadzenia-prezesa/zarzadzenia-prezesa-nfz/zarzadzenie-nr-742026dsoz,7850.html"
)
_NFZ_NOTICE = (
    "/aktualnosci/aktualnosci-centrali/komunikat-dla-swiadczeniodawcow,8987.html"
)
_NFZ_PROJECT = (
    "/zarzadzenia-prezesa/projekty-zarzadzen/projekt-zarzadzenia-leczenie,7007.html"
)
_NFZ_JGP = (
    "/dla-swiadczeniodawcy/jednorodne-grupy-pacjentow/komunikaty-jgp/"
    "informacja-dotyczaca-publikacji-opisu-algorytmu-jgp,54.html"
)
_NFZ_JGP_FILES = "/download/gfx/nfz/pl/defaultaktualnosci/354/54/1/"
_NFZ_ICD9 = "/download/gfx/nfz/pl/defaultstronaopisowa/782/1/2/icd-9_pl_cm_v_5.90.xlsx"


def _nfz_articles() -> dict[str, tuple[str, str]]:
    return {
        _NFZ_ORDER: (
            "Zarządzenie nr 74/2026/DSOZ",
            '<a href="https://baw.nfz.gov.pl/NFZ/document/43942/'
            + 'Zarzadzenie-74_2026_DSOZ">Zarządzenie nr 74/2026/DSOZ</a>',
        ),
        _NFZ_NOTICE: ("Komunikat", "<p>74/2026 1ae JGP. Termin to 1 sierpnia.</p>"),
        _NFZ_PROJECT: ("Projekt", "<p>Uwagi do 1 sierpnia.</p>"),
        _NFZ_JGP: (
            "Opis algorytmu JGP",
            f'<ul class="files-list"><li><a class="files-link" href="{_NFZ_JGP_FILES}'
            + 'opis_2026.docx">Opis</a></li></ul>',
        ),
    }


def _nfz_site(
    articles: dict[str, tuple[str, str]], template: list[str]
) -> httpx.MockTransport:
    """An NFZ site whose articles and page template change apart from each other."""

    def office(name: str) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as document:
            for entry in ("[Content_Types].xml", name):
                document.writestr(
                    zipfile.ZipInfo(entry, date_time=(2026, 1, 1, 0, 0, 0)), "<x/>"
                )
        return output.getvalue()

    def listing(path: str, summary: str, date: str = "29.07.2026") -> str:
        return (
            f'<div class="news row collapse"><h3 class="title"><a href="{path}">'
            f'{articles[path][0]}</a></h3><div class="date">{date}</div>'
            f'<div class="desc">{summary}</div></div>'
        )

    hospital = (
        "zmieniające zarządzenie w sprawie określenia warunków zawierania i "
        "realizacji umów w rodzaju leczenie szpitalne oraz leczenie szpitalne - "
        "świadczenia wysokospecjalistyczne"
    )
    notice = listing(_NFZ_NOTICE, "74/2026 DSOZ 1ae")
    pages = {
        _NFZ_ORDER.rsplit("/", 1)[0] + "/1,strona.html": listing(
            _NFZ_ORDER, hospital, "23.07.2026"
        ),
        _NFZ_NOTICE.rsplit("/", 1)[0] + "/": notice,
        _NFZ_NOTICE.rsplit("/", 1)[0] + "/2,strona.html": notice,
        _NFZ_PROJECT.rsplit("/", 1)[0] + "/": listing(_NFZ_PROJECT, "szpitalne"),
        _NFZ_JGP.rsplit("/", 1)[0] + "/": listing(_NFZ_JGP, "Algorytm"),
        "/dla-swiadczeniodawcy/slowniki/pliki-icd-9-pl/": (
            f'<a class="files-link" href="{_NFZ_ICD9}">ICD-9 5.90</a>'
        ),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        headers = {"content-type": "text/html"}
        if path in articles:
            body = _nfz_page(*articles[path]) + template[0].encode()
        elif path.endswith((".docx", ".xlsx")):
            headers = {"content-type": "application/octetstream"}
            body = office(
                "word/document.xml" if path.endswith("docx") else "xl/workbook.xml"
            )
        else:
            body = pages[path].encode()
        return httpx.Response(200, content=body, headers=headers)

    return httpx.MockTransport(handler)


def _open_page_incidents(database: Path) -> list[tuple[object, ...]]:
    return _query(
        database,
        "SELECT incident_category, count(*) FROM incidents WHERE source_id = 'nfz' "
        + "AND incident_category IN ('nfz_detail_changed', 'nfz_content_baseline', "
        + "'nfz_signal_bytes_changed', 'nfz_jgp_detail_changed') "
        + "GROUP BY 1 ORDER BY 1",
    )


@pytest.mark.parametrize("template_changed", [False, True])
def test_nfz_pages_recorded_before_content_was_kept_open_one_incident_at_most(
    tmp_path: Path, template_changed: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    articles, template = _nfz_articles(), ["<!-- 1 -->"]
    store, orchestrator, _calls, database = _setup(
        tmp_path, nfz_transport=_nfz_site(articles, template)
    )

    def run() -> None:
        claim = store.claim_manual("nfz")
        _ = orchestrator.run_claim(claim, claim.retry_policy)

    with store:
        run()
        run()
        _ = store.resolve_incidents("nfz", "czs_rsk_icd9_disagreement")
        _ = _query(
            database,
            "UPDATE observations SET metadata_json = json_remove(metadata_json, '$.content')",
        )
        before = store.load_source_state("nfz").cursor
        if template_changed:
            template[0] = "<!-- 2 -->"
        run()
        expected = [("nfz_content_baseline", 1)] if template_changed else []
        assert _open_page_incidents(database) == expected
        cursor = store.load_source_state("nfz").cursor
        assert cursor.keys() == before.keys()
        assert (cursor == before) == (not template_changed)
        for pages in ("details", "signals"):
            old, new = (
                cast(dict[str, str], state[pages]) for state in (before, cursor)
            )
            assert old.keys() == new.keys()
            assert all((old[key] != new[key]) == template_changed for key in old)
        assert len(store.load_recorded_pages("nfz")) == len(articles)
        if template_changed:
            assert json.loads(
                cast(
                    str,
                    _query(
                        database,
                        "SELECT details_json FROM incidents "
                        + "WHERE incident_category = 'nfz_content_baseline'",
                    )[0][0],
                )
            ) == {
                "unverified_pages": [
                    "https://www.nfz.gov.pl" + path
                    for path in (_NFZ_ORDER, _NFZ_NOTICE, _NFZ_PROJECT, _NFZ_JGP)
                ]
            }
            main(["watcher", "review-incidents", "nfz", "--database", str(database)])
            output = capsys.readouterr().out
            assert output.startswith("open incidents: 1, showing 1-1\n")
            assert output.count("\npage: https://www.nfz.gov.pl/") == len(articles)
        template[0] = "<!-- 3 -->"
        run()
        assert _open_page_incidents(database) == expected


def test_nfz_page_changes_open_reviewable_incidents_and_template_changes_do_not(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    articles, template = _nfz_articles(), ["<!-- 1 -->"]
    store, orchestrator, _calls, database = _setup(
        tmp_path, nfz_transport=_nfz_site(articles, template)
    )

    def run() -> None:
        claim = store.claim_manual("nfz")
        _ = orchestrator.run_claim(claim, claim.retry_policy)

    def review(*options: str) -> str:
        main(
            [
                "watcher",
                "review-incidents",
                "nfz",
                "--database",
                str(database),
                *options,
            ]
        )
        return capsys.readouterr().out

    with store:
        run()
        _ = store.resolve_incidents("nfz", "czs_rsk_icd9_disagreement")
        unchanged = store.load_recorded_pages("nfz")
        template[0] = '<div class="public-register">Metryka</div>'
        run()
        assert _open_page_incidents(database) == []
        assert store.load_recorded_pages("nfz") == unchanged
        assert review() == "open incidents: 0\n"
        assert _query(
            database,
            "SELECT count(DISTINCT response_sha256) FROM observations "
            + "WHERE observation_kind = 'nfz_signal_detail'",
        ) == [(4,)]

        original = dict(articles)
        title, body = articles[_NFZ_ORDER]
        articles[_NFZ_ORDER] = (title, body + "<p>Sprostowanie.\x1b[2J</p>")
        articles[_NFZ_NOTICE] = (
            "Komunikat",
            "<p>74/2026 1ae JGP. Termin to 15 sierpnia.</p>",
        )
        articles[_NFZ_JGP] = (
            "Opis algorytmu JGP",
            original[_NFZ_JGP][1].replace("opis_2026.docx", "opis_2026_v2.docx"),
        )
        run()
        run()
        assert _open_page_incidents(database) == [
            ("nfz_detail_changed", 1),
            ("nfz_jgp_detail_changed", 1),
            ("nfz_signal_bytes_changed", 1),
        ]
        files = "https://www.nfz.gov.pl" + _NFZ_JGP_FILES
        output = review()
        assert output.startswith("open incidents: 3, showing 1-3\n")
        for page, changed in (
            (_NFZ_ORDER, ["+ text: Sprostowanie.\\x1b[2J"]),
            (
                _NFZ_NOTICE,
                ["- text: Termin to 1 sierpnia.", "+ text: Termin to 15 sierpnia."],
            ),
            (
                _NFZ_JGP,
                [
                    f"- file: Opis <{files}opis_2026.docx>",
                    f"+ file: Opis <{files}opis_2026_v2.docx>",
                ],
            ),
        ):
            section = output.split(f"page: https://www.nfz.gov.pl{page}\n")[1]
            shown = section.split("\n\n")[0].strip().splitlines()
            assert shown == changed
        assert review("--category", "nfz_detail_changed").count("page: ") == 1

        details = _query(
            database,
            "SELECT group_concat(details_json) FROM incidents UNION ALL "
            + "SELECT group_concat(details_json) FROM audit_events",
        )
        main(["watcher", "status", "nfz", "--database", str(database), "--json"])
        for kept_out in (str(details), capsys.readouterr().out):
            assert "sierpnia" not in kept_out
            assert "Sprostowanie" not in kept_out
        public = tmp_path / "public/nfz/current/api/v1/provenance/nfz.json"
        assert "sierpnia" not in public.read_text()

        resolved = store.resolve_incidents("nfz", "nfz_signal_bytes_changed")
        assert resolved.resolved == 1
        assert _NFZ_NOTICE not in review()
        articles.update(original)
        run()
        assert _open_page_incidents(database) == [
            ("nfz_detail_changed", 2),
            ("nfz_jgp_detail_changed", 2),
            ("nfz_signal_bytes_changed", 2),
        ]


def test_nfz_content_changed_under_an_older_watcher_is_still_reported(
    tmp_path: Path,
) -> None:
    articles, template = _nfz_articles(), [""]
    store, orchestrator, _calls, database = _setup(
        tmp_path, nfz_transport=_nfz_site(articles, template)
    )

    def run() -> None:
        claim = store.claim_manual("nfz")
        _ = orchestrator.run_claim(claim, claim.retry_policy)

    with store:
        run()
        first = store.load_recorded_pages("nfz")
        articles[_NFZ_PROJECT] = ("Projekt", "<p>Uwagi do 15 sierpnia.</p>")
        run()
        _ = _query(
            database,
            "UPDATE observations SET metadata_json = json_remove(metadata_json, "
            + "'$.content') WHERE state_revision = (SELECT max(state_revision) "
            + "FROM observations)",
        )
        assert store.load_recorded_pages("nfz") == first
        run()
        assert _open_page_incidents(database) == [("nfz_signal_bytes_changed", 2)]
        run()
        assert _open_page_incidents(database) == [("nfz_signal_bytes_changed", 2)]


def test_nfz_page_without_its_article_stops_the_run_and_keeps_the_state(
    tmp_path: Path,
) -> None:
    articles, template = _nfz_articles(), [""]
    site = _nfz_site(articles, template)
    broken: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        response = site.handle_request(request)
        if request.url.path not in broken:
            return response
        content = response.content.replace(b"news-module", b"article-module")
        return httpx.Response(
            200, content=content, headers={"content-type": "text/html"}
        )

    store, orchestrator, _calls, database = _setup(
        tmp_path, nfz_transport=httpx.MockTransport(handler)
    )
    with store:
        claim = store.claim_manual("nfz")
        _ = orchestrator.run_claim(claim, claim.retry_policy)
        cursor = store.load_source_state("nfz").cursor
        for path, step in (
            (_NFZ_ORDER, "nfz:order_detail"),
            (_NFZ_NOTICE, "nfz:signal_detail"),
            (_NFZ_JGP, "nfz:jgp_detail"),
        ):
            broken[:] = [path]
            claim = store.claim_manual("nfz")
            with pytest.raises(SourceDriftWatcherError):
                _ = orchestrator.run_claim(claim, claim.retry_policy)
            assert store.load_source_state("nfz").cursor == cursor
            assert _query(
                database,
                "SELECT json_extract(details_json, '$.step'), "
                + "json_extract(details_json, '$.error_class') FROM incidents "
                + f"WHERE run_id = '{claim.identity.run_id}'",
            ) == [(step, "parse_error")]


def _query(database: Path, sql: str) -> list[tuple[object, ...]]:
    with sqlite3.connect(database) as connection:
        return connection.execute(sql).fetchall()
