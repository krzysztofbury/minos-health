"""Codes for the other half of a stay already entered. No code enters telemetry."""

import asyncio
import json
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated, ClassVar, Self, cast, final

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool

from minos.domain.grouper import GrouperError
from minos.domain.jgp_ruleset import (
    NoRulesetForDate,
    TimeZoneUnavailable,
    today_in_poland,
)
from minos.domain.reference import (
    ArtifactError,
    QueryLimitError,
    QueryTimeoutError,
)
from minos.grouper.fitting import MAX_KNOWN_CODES, FittingSources, fitting_codes
from minos.grouper.pipeline import PreparedSources
from minos.http.reference import CapacityError, ReferencePool
from minos.store.query_budget import DEFAULT_SECONDS

FITTING_SCHEMA = "minos.fitting-codes.v2"
MAX_FITTING_REQUEST_BYTES = 4096
FITTINGS_PER_SECOND = 4.0
FITTING_BURST = 8.0
FITTING_WAIT_SECONDS = 1.0
FITTING_NOTICE = (
    "Najpierw kody, które świadczeniodawcy najczęściej sprawozdają razem z podanym "
    "kodem, z liczbą pacjentów (patients) według danych NFZ. Dalej kody, których razem "
    "z podanym wymaga charakterystyka grup NFZ. Szpitale i poradnie są liczone razem, a "
    "pacjent leczony u dwóch świadczeniodawców dwa razy. To nie zalecenie: częsty kod "
    "nie musi być właściwy, wpisz tylko kod zgodny z dokumentacją."
)

type Code = Annotated[str, Field(pattern=r"^[A-Z0-9][A-Z0-9.\-]{0,15}$")]


class FittingRequest(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True)
    service_date: date | None = None
    principal_diagnosis: Code | None = None
    procedures: Annotated[
        list[Code] | None, Field(min_length=1, max_length=MAX_KNOWN_CODES)
    ] = None

    @model_validator(mode="after")
    def one_known_half(self) -> Self:
        if (self.principal_diagnosis is None) == (self.procedures is None):
            raise ValueError("give the principal diagnosis or the procedures")
        return self


@final
class FittingAdmission:
    """A fixed rate and one worker for all visitors together, apart from groupings.

    The bucket bounds the CPU this route takes from search, and also how many
    questions can wait, so no count of its own is needed. Used only on the event
    loop, so it needs no lock.
    """

    def __init__(self) -> None:
        self._tokens = FITTING_BURST
        self._at = time.monotonic()
        self._worker = asyncio.Semaphore(1)

    def admits(self) -> bool:
        now = time.monotonic()
        self._tokens = min(
            FITTING_BURST, self._tokens + (now - self._at) * FITTINGS_PER_SECOND
        )
        self._at = now
        if self._tokens < 1:
            return False
        self._tokens -= 1
        return True

    @asynccontextmanager
    async def worker(self) -> AsyncGenerator[float]:
        """The seconds spent waiting for the worker, held for the block."""
        began = time.monotonic()
        try:
            async with asyncio.timeout(FITTING_WAIT_SECONDS):
                _ = await self._worker.acquire()
        except TimeoutError:
            raise CapacityError from None
        try:
            yield time.monotonic() - began
        finally:
            self._worker.release()


def find_fitting(
    pool: ReferencePool,
    sources: FittingSources,
    body: bytes,
    seconds: float = DEFAULT_SECONDS,
) -> bytes:
    asked = FittingRequest.model_validate_json(body)
    day = asked.service_date or today_in_poland()
    with pool.borrow(seconds=seconds) as lease:
        found = fitting_codes(
            lease.connection,
            sources,
            lease.cache,
            "procedure" if asked.principal_diagnosis else "diagnosis",
            [asked.principal_diagnosis]
            if asked.principal_diagnosis
            else asked.procedures or [],
            day,
        )
    codes: list[dict[str, object]] = []
    for item in found.codes:
        entry: dict[str, object] = {
            "code": item.code,
            "title": item.title,
            "matches": item.matches,
            "specific": item.specific,
        }
        if item.code in found.patients:
            entry["patients"] = found.patients[item.code]
        codes.append(entry)
    answer = {
        "schema": FITTING_SCHEMA,
        "kind": found.kind,
        "service_date": found.service_date.isoformat(),
        "characteristics_release_id": found.characteristics_release_id,
        "codes": codes,
        "patients_source": {
            "publisher": found.counts.publisher,
            "url": found.counts.dataset_url,
            "licence": found.counts.licence,
            "period_from": found.counts.period_from,
            "period_to": found.counts.period_to,
        },
        "explanation": FITTING_NOTICE,
    }
    return json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode()


def register_fitting_route(
    app: FastAPI,
    prepared: PreparedSources,
    *,
    failure: Callable[[int, str], JSONResponse],
) -> None:
    sources = FittingSources(prepared)
    admission = FittingAdmission()

    async def fitting(request: Request) -> Response:
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip()
            != "application/json"
        ):
            return failure(415, "json_required")
        if not admission.admits():
            return failure(429, "busy")
        body = bytearray()
        try:
            async with asyncio.timeout(2):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > MAX_FITTING_REQUEST_BYTES:
                        return failure(413, "body_too_large")
                    body.extend(chunk)
        except TimeoutError:
            return failure(408, "request_timeout")
        try:
            async with admission.worker() as waited:
                answer = await run_in_threadpool(
                    find_fitting,
                    cast(ReferencePool, app.state.pool),
                    sources,
                    bytes(body),
                    DEFAULT_SECONDS - waited,
                )
        except ValidationError:
            return failure(400, "invalid_request")
        except NoRulesetForDate:
            return failure(422, "no_ruleset_for_date")
        except CapacityError:
            return failure(429, "busy")
        except QueryTimeoutError:
            return failure(504, "query_timeout")
        except QueryLimitError:
            return failure(422, "limit_exceeded")
        except ArtifactError, GrouperError, OSError, TimeZoneUnavailable:
            return failure(503, "unavailable")
        return Response(answer, media_type="application/json")

    app.add_api_route("/api/v1/grouping/fitting-codes", fitting, methods=["POST"])
