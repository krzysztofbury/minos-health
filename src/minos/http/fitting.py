"""Codes that fit the half of a stay already entered. No code enters telemetry."""

import asyncio
import json
from collections.abc import Callable
from datetime import date
from typing import Annotated, ClassVar, Self, cast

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

FITTING_SCHEMA = "minos.fitting-codes.v1"
MAX_FITTING_REQUEST_BYTES = 4096
FITTING_NOTICE = (
    "Kody, których charakterystyka grup NFZ wymaga razem z podanym kodem. "
    "To nie zalecenie: wpisz tylko kod zgodny z dokumentacją."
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


def find_fitting(
    pool: ReferencePool, sources: FittingSources, body: bytes
) -> dict[str, object]:
    asked = FittingRequest.model_validate_json(body)
    day = asked.service_date or today_in_poland()
    with pool.borrow() as lease:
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
    return {
        "schema": FITTING_SCHEMA,
        "kind": found.kind,
        "service_date": found.service_date.isoformat(),
        "characteristics_release_id": found.characteristics_release_id,
        "codes": [
            {
                "code": item.code,
                "title": item.title,
                "matches": item.matches,
                "specific": item.specific,
            }
            for item in found.codes
        ],
        "total": found.total,
        "explanation": FITTING_NOTICE,
    }


def register_fitting_route(
    app: FastAPI,
    prepared: PreparedSources,
    *,
    failure: Callable[[int, str], JSONResponse],
) -> None:
    sources = FittingSources(prepared)

    async def fitting(request: Request) -> Response:
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip()
            != "application/json"
        ):
            return failure(415, "json_required")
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
            answer = await run_in_threadpool(
                find_fitting,
                cast(ReferencePool, app.state.pool),
                sources,
                bytes(body),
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
        return Response(
            json.dumps(answer, ensure_ascii=False, separators=(",", ":")).encode(),
            media_type="application/json",
        )

    app.add_api_route("/api/v1/grouping/fitting-codes", fitting, methods=["POST"])
