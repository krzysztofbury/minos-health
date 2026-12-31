"""Stateless bounded grouping transport. No request model enters telemetry."""

import asyncio
import json
import logging
import threading
import time
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict
from typing import cast, final

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from minos.cli.grouping_output import grouping_answer
from minos.domain.encounter import EncounterInputError
from minos.domain.grouper import GrouperError
from minos.domain.jgp_ruleset import NoRulesetForDate
from minos.domain.reference import QueryLimitError, QueryTimeoutError, ReferenceError
from minos.domain.wards import WARDS
from minos.grouper.pipeline import PreparedSources, group_request
from minos.grouper.warmup import Warmup, WarmupCancelled, WarmupStep
from minos.http.fitting import register_fitting_route
from minos.http.reference import CapacityError, ReferencePool
from minos.ingest.grouping_request import (
    MAX_GROUPING_REQUEST_BYTES,
    parse_grouping_request,
)
from minos.store.grouping_dictionaries import read_grouping_dictionaries

MAX_GROUPING_RESPONSE_BYTES = 4 * 1024 * 1024
GROUPINGS_PER_SECOND = 6.0
GROUPING_BURST = 8.0
MAX_GROUPINGS = 12
GROUPING_WORKERS = 2
UPLOAD_SECONDS = 2.0
EVALUATION_START_SECONDS = 3.0


@final
class GroupingAdmission:
    """Fixed limits for all visitors and agents together; no IP or user state.

    The token bucket bounds the CPU that groupings take from search; its rate is
    measured in docs/validation/api-load.md. A place is taken before the upload,
    which bounds concurrent body readers, and is held until the answer. A worker
    is taken only after the complete body arrives, so slow uploads cannot hold
    evaluation. The upload and the wait for a worker share three seconds; with
    half a second for a lease and three of evaluation, a case ends before the
    edge's seven. Used only on the event loop, so it needs no lock.
    """

    def __init__(self) -> None:
        self._tokens = GROUPING_BURST
        self._at = time.monotonic()
        self._places = MAX_GROUPINGS
        self._workers = asyncio.Semaphore(GROUPING_WORKERS)

    @contextmanager
    def place(self) -> Generator[bool]:
        """Whether this case may upload its body; the place lasts the block."""
        now = time.monotonic()
        self._tokens = min(
            GROUPING_BURST, self._tokens + (now - self._at) * GROUPINGS_PER_SECOND
        )
        self._at = now
        if self._tokens < 1 or not self._places:
            yield False
            return
        self._tokens -= 1
        self._places -= 1
        try:
            yield True
        finally:
            self._places += 1

    @asynccontextmanager
    async def worker(self, deadline: float) -> AsyncGenerator[bool]:
        """Whether a worker came free by `deadline`, the oldest case first."""
        try:
            async with asyncio.timeout_at(deadline):
                _ = await self._workers.acquire()
        except TimeoutError:
            yield False
            return
        try:
            yield True
        finally:
            self._workers.release()


def evaluate(
    pool: ReferencePool,
    body: bytes,
    prepared: PreparedSources,
    marks: dict[str, float] | None = None,
) -> bytes:
    marks = marks if marks is not None else {}
    marks["started"] = time.monotonic()
    request = parse_grouping_request(body)
    marks["parsed"] = time.monotonic()
    with pool.borrow(seconds=None) as lease:
        marks["leased"] = time.monotonic()
        outcome = group_request(
            lease.connection, pool.manifest.dataset, request, prepared
        )
    marks["grouped"] = time.monotonic()
    answer = grouping_answer(pool.manifest, request, outcome)
    encoded = json.dumps(
        answer, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    marks["encoded"] = time.monotonic()
    if len(encoded) > MAX_GROUPING_RESPONSE_BYTES:
        raise QueryLimitError("grouping response exceeds bound")
    return encoded


def grouping_phases(request: Request) -> dict[str, int] | None:
    """Milliseconds between the stamps one request reached; never content."""
    marks = cast(
        dict[str, float] | None, getattr(request.state, "grouping_marks", None)
    )
    if marks is None:
        return None
    order = (
        "admitted",
        "uploaded",
        "started",
        "parsed",
        "leased",
        "grouped",
        "encoded",
    )
    # Each name covers the time after its stamp. The last reached phase runs
    # until this log line, so a failed or timed-out phase keeps its own name;
    # `respond_ms` is the handler's return after success, before the body is sent.
    names = (
        "upload_ms",
        "queue_ms",
        "parse_ms",
        "borrow_ms",
        "evaluate_ms",
        "render_ms",
        "respond_ms",
    )
    reached = [marks[name] for name in order if name in marks]
    ends = [*reached[1:], time.monotonic()]
    return {
        name: min(round((end - start) * 1000), 60_000)
        for name, start, end in zip(names, reached, ends, strict=False)
    }


# A child of the configured `minos.http` logger, so production prints it (#155).
WARMUP_LOGGER = logging.getLogger("minos.http.warmup")


def _warmup_step(step: WarmupStep) -> None:
    WARMUP_LOGGER.info(json.dumps({"event": "grouping_warmup_step", **asdict(step)}))


def warm_grouping(
    pool: ReferencePool, prepared: PreparedSources, stop: threading.Event
) -> None:
    """Background warm-up; incomplete entries retain on-demand preparation."""
    started = time.monotonic()
    warmup = Warmup(stop, _warmup_step)
    try:
        with pool.borrow(seconds=None) as lease:
            warmup.run(lease.connection, prepared)
        status = "completed"
    except WarmupCancelled:
        status = "cancelled"
    except Exception as error:  # noqa: BLE001 - never crash the API for a warm-up
        status = "failed:" + type(error).__name__
    WARMUP_LOGGER.info(
        json.dumps(
            {
                "event": "grouping_warmup",
                "status": status,
                "sheets": warmup.sheets,
                "product_catalogs": warmup.products,
                "attempts": warmup.attempt,
                "duration_ms": round((time.monotonic() - started) * 1000),
            }
        )
    )


DICTIONARY_SCHEMA = "minos.grouping-dictionaries.v1"


def _citation(url: str) -> dict[str, str]:
    """The Dziennik Ustaw identifier and authentic file of a pinned act."""
    # The manifest restricts pins to .../eli/acts/DU/<year>/<pos>/text.<ext>.
    eli = url.removeprefix("https://api.sejm.gov.pl/eli/acts/").rsplit("/", 1)[0]
    return {"eli": eli, "source_url": url}


def dictionaries_json(pool: ReferencePool) -> bytes:
    """Named codes for the builder; identical for every request of this app."""
    manifest = pool.manifest.dataset.grouping_dictionaries
    if manifest is None:
        raise GrouperError("grouping dictionaries unavailable")
    with pool.borrow() as lease:
        specialties, modes = read_grouping_dictionaries(lease.connection, manifest)
    codes = {item.code for item in specialties}
    answer = {
        "schema": DICTIONARY_SCHEMA,
        "specialties": {
            "release_id": manifest.specialties.release_id,
            "act": manifest.specialties.act,
            "annex": manifest.specialties.annex,
            "children_rule": manifest.specialties.children_rule,
            **_citation(manifest.specialties.source.source_url),
            "entries": [
                {
                    "code": item.code,
                    "name": item.name,
                    "section": item.section,
                    "derived": item.derivation == "children_rule",
                }
                for item in specialties
            ],
        },
        "discharge_modes": {
            "release_id": manifest.discharge_modes.release_id,
            "act": manifest.discharge_modes.act,
            "annex": manifest.discharge_modes.annex,
            **_citation(manifest.discharge_modes.source.source_url),
            "entries": [{"code": mode.code, "name": mode.name} for mode in modes],
        },
        # Why: staff name their ward; a code this bundle lacks is not offered.
        "wards": [
            {"slug": ward.slug, "name": ward.name, "specialty": ward.specialty}
            for ward in WARDS
            if ward.specialty in codes
        ],
    }
    return json.dumps(
        answer, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def register_grouping_routes(
    app: FastAPI, *, failure: Callable[[int, str], JSONResponse]
) -> None:
    admission = GroupingAdmission()
    # The app serves one verified bundle whose identity is checked on every
    # lease, so release-static inputs can live as long as the app.
    prepared = PreparedSources()
    app.state.grouping_prepared = prepared

    async def group(request: Request) -> Response:
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip()
            != "application/json"
        ):
            return failure(415, "json_required")
        if request.headers.get("content-encoding", "identity") != "identity":
            return failure(415, "content_encoding_unsupported")
        with admission.place() as placed:
            if not placed:
                return failure(429, "busy")
            return await answer(request)

    async def answer(request: Request) -> Response:
        marks = {"admitted": time.monotonic()}
        request.state.grouping_marks = marks
        deadline = asyncio.get_running_loop().time() + EVALUATION_START_SECONDS
        body = bytearray()
        try:
            async with asyncio.timeout(UPLOAD_SECONDS):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > MAX_GROUPING_REQUEST_BYTES:
                        return failure(413, "body_too_large")
                    body.extend(chunk)
        except TimeoutError:
            return failure(408, "request_timeout")
        marks["uploaded"] = time.monotonic()
        try:
            async with admission.worker(deadline) as ready:
                if not ready:
                    return failure(429, "busy")
                # AnyIO's default threadpool wait retains ownership until the worker
                # stops; a client abort must not start another unbounded CPU worker.
                encoded = await run_in_threadpool(
                    evaluate,
                    cast(ReferencePool, app.state.pool),
                    bytes(body),
                    prepared,
                    marks,
                )
            return Response(
                encoded,
                media_type="application/json",
                headers={"Cache-Control": "no-store"},
            )
        except EncounterInputError:
            return failure(400, "invalid_request")
        except NoRulesetForDate:
            return failure(422, "no_ruleset_for_date")
        except CapacityError:
            return failure(429, "busy")
        except QueryTimeoutError:
            return failure(504, "evaluation_timeout")
        except QueryLimitError:
            return failure(422, "evaluation_limit")
        except GrouperError:
            return failure(422, "grouping_unavailable")
        except ReferenceError, OSError, ValueError:
            return failure(503, "unavailable")

    app.add_api_route("/api/v1/group", group, methods=["POST"])
    register_fitting_route(app, prepared, failure=failure)
    cached: list[bytes] = []

    async def dictionaries(_request: Request) -> Response:
        try:
            if not cached:
                cached.append(
                    await run_in_threadpool(
                        dictionaries_json, cast(ReferencePool, app.state.pool)
                    )
                )
        except GrouperError:
            return failure(404, "dictionaries_unavailable")
        except CapacityError:
            return failure(429, "busy")
        except ReferenceError, OSError, ValueError:
            return failure(503, "unavailable")
        return Response(
            cached[0],
            media_type="application/json",
            headers={"Cache-Control": "public, max-age=300"},
        )

    app.add_api_route("/api/v1/grouping/dictionaries", dictionaries, methods=["GET"])
