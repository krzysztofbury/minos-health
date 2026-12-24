from pathlib import Path

import httpx
import pytest

from minos.ingest.watchers.archive import BlobStagingArea, FilesystemBlobArchive
from minos.ingest.watchers.config import RskSettings
from minos.ingest.watchers.control import (
    ClaimIdentity,
    IncidentDraft,
    RetryPolicy,
    RunClaim,
)
from minos.ingest.watchers.nfz.collector import NfzSourceCollector
from minos.ingest.watchers.protocols import CollectionContext

_NOW_MS = 1_800_000_000_000


@pytest.mark.parametrize(
    ("remaining_seconds", "allowed_seconds"),
    [(600, 60.0), (75, 60.0), (40, 25.0), (20, 5.0), (19.9, None), (1, None)],
)
def test_the_rsk_crosscheck_gets_only_the_time_the_run_has_left(
    tmp_path: Path, remaining_seconds: float, allowed_seconds: float | None
) -> None:
    given: list[float] = []

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    def client(settings: RskSettings) -> httpx.Client:
        given.append(settings.operation_deadline_seconds)
        return httpx.Client(transport=httpx.MockTransport(unreachable))

    collector = NfzSourceCollector(
        BlobStagingArea(tmp_path / "staging"),
        rsk_client_factory=client,
        now_ms=lambda: _NOW_MS,
    )
    deadline_ms = _NOW_MS + int(remaining_seconds * 1000)
    context = CollectionContext(
        "nfz",
        {},
        {},
        RunClaim(
            ClaimIdentity("nfz", "run-nfz-budget", "a" * 64, 1, 1, deadline_ms),
            "scheduled",
            _NOW_MS,
            _NOW_MS,
            1,
            RetryPolicy(2, 0.01, 0.01),
        ),
        FilesystemBlobArchive(tmp_path / "archive"),
    )
    incidents: list[IncidentDraft] = []
    outage: dict[str, str] = {}

    collector._crosscheck_rsk_icd9(  # pyright: ignore[reportPrivateUsage]
        context, "5.90", "b" * 64, [], incidents, outage, set(), set()
    )

    assert given == ([] if allowed_seconds is None else [allowed_seconds])
    assert len(incidents) == len(outage) == len(given)
