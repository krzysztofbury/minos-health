"""Validation-only HTTP adapter. Queries are bodies, never URLs or telemetry."""

import asyncio
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from functools import partial
from pathlib import Path
from typing import Annotated, ClassVar, Literal, cast

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from minos.cli.reference_output import search_envelope
from minos.domain import jgp_conditions as c
from minos.domain.jgp_ruleset import (
    KnowledgeBeyondBundle,
    NoRulesetForDate,
    TimeZoneUnavailable,
    today_in_poland,
)
from minos.domain.reference import ArtifactError, QueryLimitError, QueryTimeoutError
from minos.domain.search import (
    SearchInputError,
    SearchRequest,
    prepare_query,
)
from minos.grouper.pipeline import PreparedSources
from minos.http.concepts import CONCEPT_ROUTE, register_concept_routes
from minos.http.data_versions import order_on, with_data_versions
from minos.http.grouping import (
    WARMUP_LOGGER,
    grouping_phases,
    register_grouping_routes,
    warm_grouping,
)
from minos.http.jgp import (
    JGP_PAGE_ROUTE,
    JGP_ROUTE,
    jgp_sitemap,
    register_jgp_pages,
    register_jgp_routes,
)
from minos.http.jgp_comparison import COMPARISON_ROUTE, register_comparison_pages
from minos.http.jgp_condition_pages import membership_panel, shared_procedure_section
from minos.http.jgp_pages import date_bar, error_page
from minos.http.mcp_usage import UsageCounter
from minos.http.pages import (
    CODE_PATTERN,
    DICTIONARIES,
    JgpPanel,
    busy_page,
    code_page,
    hub_page,
    icd11_map_section,
    missing_page,
    not_found_page,
    recovery_page,
    sitemap,
    until_polish_midnight,
)
from minos.http.reference import CapacityError, ReferencePool
from minos.http.source_pages import SOURCE_ROUTE, register_source_pages
from minos.store.artifact import dataset_identity
from minos.store.icd11_maps import map_rows
from minos.store.jgp_age import groups_under_18
from minos.store.jgp_condition_reference import (
    characteristics_calendar,
    code_memberships,
)
from minos.store.komunikat import procedure_rank_evidence
from minos.store.mcp_usage import USAGE_DATABASE
from minos.store.name_search import answer_name
from minos.store.search import search_reference
from minos.store.tree import (
    Hierarchy,
    all_codes,
    block_members,
    find_code,
    known_codes,
    neighbours,
    resolve_hierarchy,
    tree_node,
    tree_roots,
)

LOGGER = logging.getLogger("minos.http")
# Above this the API answers "busy" itself, in the visitor's format. uvicorn's
# --limit-concurrency stays above it as a backstop: its answer is bare text.
MAX_IN_FLIGHT = 24


def sheds(path: str) -> bool:
    """Routes that wait on the reference pool, so that count against the limit.

    Monitoring must keep seeing the truth, and dictionary sitemaps and hubs are
    precomputed bytes; the JGP sitemap reads the catalog once a day, so it counts.
    An MCP tool calls the API routes in-process, which count and shed for it:
    counting /mcp too would spend two slots per call and let a few agents shut
    out the website.
    """
    return (
        path not in ("/healthz", "/readyz", "/mcp")
        and not path.startswith("/sitemap-icd-")
        and not HUB_ROUTE.fullmatch(path)
    )


TREE_ROUTE = re.compile(r"/api/v1/tree/([a-z0-9-]{1,80})/(0|[1-9][0-9]{0,6})")
PAGE_ROUTE = re.compile(
    r"/slowniki/icd-(?:10|9|11)/[A-Za-z0-9][A-Za-z0-9.\-]{0,15}(?:/jgp/20[0-9]{2}-[0-9]{2}-[0-9]{2}(?:/1ae?/[1-9][0-9]{0,1})?)?"
)
HUB_ROUTE = re.compile(r"/slowniki/icd-(?:10|9|11)")
SITEMAP_ROUTE = re.compile(r"/sitemap-(?:icd-(?:10|9|11)|jgp)\.xml")
RANK_ROUTE = re.compile(
    r"/api/v1/procedure-ranks/[a-z0-9-]{1,80}/[A-Za-z0-9][A-Za-z0-9.\-]{0,15}"
)
PAGE_CACHE = "public, max-age=3600"


DISCLAIMER = "Validation only. Reference data, not medical advice or a binding settlement decision. Code documented care only; never infer billability."


class Lookup(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid", strict=True)
    system: Annotated[str, Field(min_length=1, max_length=80)]
    release_id: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    query: Annotated[str, Field(min_length=1, max_length=256)]
    language: Literal["pl", "en"] = "pl"
    limit: Annotated[int, Field(ge=1, le=20)] = 10
    service_date: date | None = None


def failure(status: int, code: str) -> JSONResponse:
    return JSONResponse(
        {"api": 1, "status": "error", "error": {"code": code}},
        status_code=status,
        headers={"Retry-After": "1"} if status in (429, 503) else None,
    )


def not_found() -> HTMLResponse:
    """A page route's 404: the designed page, never the API's JSON envelope."""
    return HTMLResponse(
        not_found_page(), status_code=404, headers={"Cache-Control": "no-store"}
    )


def lookup_failure(error: Exception) -> tuple[int, str]:
    if isinstance(error, CapacityError):
        return 429, "busy"
    if isinstance(error, (QueryTimeoutError, TimeoutError)):
        return 504, "query_timeout"
    if isinstance(error, QueryLimitError):
        return 422, "limit_exceeded"
    return 503, "unavailable"


def _instant(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat().replace("+00:00", "Z")


def lookup(pool: ReferencePool, payload: Lookup) -> dict[str, object]:
    if payload.system == "jgp":
        if (
            payload.release_id is not None
            or payload.service_date is not None
            or payload.language != "pl"
        ):
            raise SearchInputError("group search selects today's catalog on the server")
        day = today_in_poland()
        query = prepare_query(payload.query)
        with pool.borrow() as lease:
            try:
                if not pool.group_index:
                    raise NoRulesetForDate("bundle has no group catalogs")
                return answer_name(
                    lease.connection,
                    pool.group_index,
                    query,
                    day,
                    lease.analyzer,
                    lease.cache,
                    limit=payload.limit,
                )
            except NoRulesetForDate:
                return {
                    "api": 1,
                    "system": "jgp-szp",
                    "status": "not_covered",
                    "service_date": day.isoformat(),
                    "results": [],
                    "truncated": False,
                }
    release_id = payload.release_id
    if payload.service_date is not None:
        # A dated question is answered from the release in force that day (#141).
        governing = pool.manifest.dataset.release_in_force(
            payload.system, payload.service_date
        )
        if governing is None:
            raise SearchInputError("no release governs the service date")
        if release_id is None:
            release_id = governing.release_id
        elif release_id != governing.release_id:
            raise SearchInputError("release does not govern the service date")
    if release_id is None:
        raise SearchInputError("dictionary release is required")
    with pool.borrow() as lease:
        result = search_reference(
            lease.connection,
            SearchRequest(
                payload.system,
                prepare_query(payload.query, language=payload.language),
                release_id=release_id,
                language=payload.language,
                limit=payload.limit,
                service_date=payload.service_date,
            ),
            analyzer=lease.analyzer,
            cache=lease.cache,
        )
        answer = search_envelope(result, pool.manifest, disclaimer=DISCLAIMER)
        answer["api"] = 1
        return answer


@dataclass(frozen=True)
class Tree:
    hierarchy: Hierarchy
    roots: dict[str, object]
    system: str
    version: str
    sitemap: bytes
    hub: bytes


def load_trees(pool: ReferencePool) -> dict[str, Tree]:
    """Precompute each catalog's root listing; the release scan is too slow per request.

    Startup, not a request: it reads every dictionary on a cold disk, so it keeps
    the per-stage budgets and has no whole-lease deadline.
    """
    trees: dict[str, Tree] = {}
    with pool.borrow(seconds=None) as lease:
        for source in pool.manifest.dataset.sources:
            if source.context_for is not None:
                continue
            hierarchy = resolve_hierarchy(lease.connection, source.release_id)
            roots = tree_roots(lease.connection, hierarchy)
            codes = all_codes(lease.connection, hierarchy)
            unplaced = cast(list[dict[str, object]], roots.get("unplaced", []))
            codes += [cast(str, item["code"]) for item in unplaced]
            dictionary = next(
                (
                    item
                    for item in DICTIONARIES.values()
                    if item.system == source.system
                ),
                None,
            )
            trees[source.release_id] = Tree(
                hierarchy,
                roots,
                source.system,
                source.source_version,
                sitemap(dictionary, codes) if dictionary else b"",
                hub_page(dictionary, roots) if dictionary else b"",
            )
    return trees


def tree_in_force(
    pool: ReferencePool, trees: dict[str, Tree], system: str, day: date | None
) -> Tree | None:
    """The tree of the release in force on ``day``, or today when it is None."""
    if day is None:
        try:
            day = today_in_poland()
        except TimeZoneUnavailable:
            day = None
    governing = (
        pool.manifest.dataset.release_in_force(system, day) if day is not None else None
    )
    if governing is not None and governing.release_id in trees:
        return trees[governing.release_id]
    return next((item for item in trees.values() if item.system == system), None)


def render_code(
    pool: ReferencePool,
    trees: dict[str, Tree],
    slug: str,
    code: str,
    service_date: date | None = None,
    membership_catalog: str | None = None,
    membership_page: int = 1,
) -> tuple[int, str]:
    dictionary = DICTIONARIES[slug]
    tree = tree_in_force(pool, trees, dictionary.system, service_date)
    if tree is None and dictionary.system == "icd11-pl":
        # ICD-11 is optional; a bundle without it has no such pages.
        return 404, missing_page(dictionary, code)
    if tree is None:
        raise ArtifactError("dictionary is not in the dataset")
    canonical_icd9 = any(
        source.release_id == tree.hierarchy.release_id
        and (source.system, source.origin) == ("icd9-pl", "czs")
        for source in pool.manifest.dataset.sources
    )
    # One lease per page: a second borrow could turn an already-resolved page
    # into a capacity failure.
    with pool.borrow() as lease:
        ordinal = find_code(lease.connection, tree.hierarchy, code)
        if ordinal is None:
            unplaced = cast(list[dict[str, object]], tree.roots.get("unplaced", []))
            item = next((entry for entry in unplaced if entry["code"] == code), None)
            if item is None:
                return 404, missing_page(dictionary, code)
            node: dict[str, object] = {**item, "path": [], "notes": []}
            children: list[dict[str, object]] = []
            truncated = False
            blocks: dict[int, list[dict[str, object]]] = {}
            cut_blocks: frozenset[int] = frozenset()
            siblings: list[dict[str, object]] = []
        else:
            answer = tree_node(lease.connection, tree.hierarchy, ordinal)
            node = cast(dict[str, object], answer["node"])
            children = cast(list[dict[str, object]], answer["children"])
            # ICD-11 blocks carry no code, so a code page lists their members
            # under the block title instead of linking to a page that cannot exist.
            blocks, cut_blocks = block_members(
                lease.connection,
                tree.hierarchy,
                [
                    cast(int, child["ordinal"])
                    for child in children
                    if child["code"] is None and child["kind"] == "container"
                ],
            )
            truncated = answer.get("truncated") is True or bool(cut_blocks)
            above = cast(list[dict[str, object]], node["path"])
            siblings = (
                neighbours(
                    lease.connection,
                    tree.hierarchy,
                    cast(int, above[-1]["ordinal"]),
                    ordinal,
                )
                if above
                else []
            )
        maps = pool.manifest.dataset.icd11_maps
        map_section = ""
        if maps is not None and ordinal is not None:
            rows = map_rows(lease.connection, maps, dictionary.system, code)
            target, field = (
                ("icd11-pl", "icd11_code")
                if dictionary.system == "icd10-pl"
                else ("icd10-pl", "icd10_code")
            )
            # Why: the WHO tables name codes the Polish releases lack.
            target_tree = tree_in_force(pool, trees, target, service_date)
            linked = (
                known_codes(
                    lease.connection,
                    target_tree.hierarchy,
                    [cast(str, row[field]) for row in rows if row[field] is not None],
                )
                if target_tree is not None
                else frozenset[str]()
            )
            map_section = icd11_map_section(dictionary.system, rows, linked)
        # Supporting-only workbook nodes have no canonical concept to rank.
        ranks = (
            procedure_rank_evidence(
                lease.connection,
                pool.manifest.dataset,
                tree.hierarchy.release_id,
                code,
            )
            if canonical_icd9 and node.get("canonical") is not False
            else None
        )
        jgp: JgpPanel | None = None
        # JGP conditions name ICD-10 and ICD-9 codes only; ICD-11 is not in force.
        grouped = dictionary.system in ("icd10-pl", "icd9-pl")
        day: date | None = service_date if grouped else None
        if day is None and grouped and pool.manifest.dataset.characteristics:
            try:
                day = today_in_poland()
            except TimeZoneUnavailable:
                # The ICD page itself never depended on the clock; only its
                # dated JGP section is omitted when "today" is unknown.
                day = None
        if day is not None and pool.manifest.dataset.characteristics:
            memberships: list[dict[str, object]] = []
            for catalog in ("1a", "1ae"):
                try:
                    answer = code_memberships(
                        lease.connection,
                        cast(c.System, dictionary.system),
                        code,
                        catalog,
                        day,
                        membership_page if membership_catalog == catalog else 1,
                        lease.cache,
                    )
                    memberships.append({"status": "covered", **answer})
                except NoRulesetForDate:
                    memberships.append(
                        {"status": "context_not_covered", "catalog": catalog}
                    )
            if service_date is not None and all(
                a["status"] != "covered" for a in memberships
            ):
                raise NoRulesetForDate("no characteristics cover the selected day")
            from minos.store.shared_procedures import shared_procedures

            under_18 = frozenset(
                code
                for release in {
                    cast(str, cast(dict[str, object], item["source"])["release_id"])
                    for item in memberships
                    if item["status"] == "covered"
                }
                for code in lease.cache.get(
                    ("groups_under_18", release),
                    partial(groups_under_18, lease.connection, release),
                )
            )
            shared = (
                shared_procedure_section(
                    shared_procedures(
                        lease.connection, code, day, tree.hierarchy.release_id
                    ),
                    current=service_date is None,
                )
                if dictionary.system == "icd10-pl"
                else ""
            )
            jgp = membership_panel(
                memberships,
                slug=slug,
                code=code,
                day=day.isoformat(),
                date_bar=date_bar(
                    day.isoformat(),
                    "",
                    characteristics_calendar(lease.connection),
                    prefix=f"/slowniki/{slug}/{code}/jgp/",
                ),
                shared=shared,
                current=service_date is None,
                under_18=under_18,
            )
        elif service_date is not None:
            raise NoRulesetForDate("bundle has no characteristics")
    dated_path: str | None = None
    if service_date is not None:
        dated_path = f"/slowniki/{slug}/{code}/jgp/{service_date}"
        if membership_catalog is not None:
            dated_path += f"/{membership_catalog}/{membership_page}"
    return 200, code_page(
        dictionary,
        node,
        children,
        tree.version,
        tree.hierarchy.supporting,
        ranks,
        jgp,
        dated_path,
        map_section,
        truncated,
        blocks,
        siblings,
        cut_blocks,
    )


def browse(
    pool: ReferencePool, trees: dict[str, Tree], release_id: str, ordinal: int
) -> dict[str, object]:
    tree = trees.get(release_id)
    if tree is None:
        raise SearchInputError("release is not a selectable catalog")
    if ordinal == 0:
        answer = dict(tree.roots)
    else:
        with pool.borrow() as lease:
            answer = tree_node(lease.connection, tree.hierarchy, ordinal)
    answer.update(
        {
            "api": 1,
            "release_id": release_id,
            "hierarchy_release_id": tree.hierarchy.hierarchy_release_id,
            "supporting_hierarchy": tree.hierarchy.supporting,
        }
    )
    return answer


# A child of the configured `minos.http` logger, like the warm-up status (#155).
STARTUP_LOGGER = logging.getLogger("minos.http.startup")

# Startup hashes the whole database through a page cache the API's memory limit
# cannot hold, so the first requests after a switch read the VPS disk and time out
# (#332). One broad search and one code page per dictionary bring in the index
# levels and JGP membership every later request shares.
WARM_SEARCHES = (
    ("icd10-pl", "zapalenie płuc"),
    ("icd10-pl", "choroba"),
    ("icd9-pl", "usunięcie"),
    ("icd11-pl", "zapalenie"),
    ("jgp", "leczenie"),
)
WARM_PAGES = (("icd-10", "J18.9"), ("icd-9", "51.22"), ("icd-11", "CA40"))
# Each attempt is a real request under its real deadline. One that times out
# leaves what it read cached, so the next gets further; this bounds the stall.
WARM_ATTEMPTS = 5


def _warm_search(pool: ReferencePool, system: str, query: str) -> object:
    day = None if system == "jgp" else today_in_poland()
    return lookup(pool, Lookup(system=system, query=query, limit=20, service_date=day))


def warm_requests(
    pool: ReferencePool, trees: dict[str, Tree], stop: threading.Event
) -> None:
    """Best effort: an item a bundle lacks or keeps refusing is left cold."""
    started = time.monotonic()
    items: list[Callable[[], object]] = [
        *(
            partial(_warm_search, pool, system, query)
            for system, query in WARM_SEARCHES
        ),
        *(partial(render_code, pool, trees, slug, code) for slug, code in WARM_PAGES),
    ]
    answered = attempts = 0
    status = "completed"
    for item in items:
        for _attempt in range(WARM_ATTEMPTS):
            if stop.is_set():
                status = "cancelled"
                break
            attempts += 1
            try:
                _ = item()
            except QueryTimeoutError, CapacityError:
                continue
            except Exception:  # noqa: BLE001 - never crash the API for a warm-up
                break
            answered += 1
            break
        if status == "cancelled":
            break
    WARMUP_LOGGER.info(
        json.dumps(
            {
                "event": "search_warmup",
                "status": status,
                "items": len(items),
                "answered": answered,
                "attempts": attempts,
                "duration_ms": round((time.monotonic() - started) * 1000),
            }
        )
    )


def create_app(
    bundle: Path,
    *,
    expected_database_sha256: str | None = None,
    required_search_profile: str | None = None,
    public_directory: Path | None = None,
    usage_database: Path | None = None,
    pool_capacity: int = 4,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        warmup_stop = threading.Event()
        try:
            started = time.monotonic()
            pool = await run_in_threadpool(
                partial(ReferencePool, bundle, capacity=pool_capacity)
            )
            pool_ms = round((time.monotonic() - started) * 1000)
            if (
                required_search_profile is not None
                and pool.manifest.dataset.search_profile != required_search_profile
            ):
                pool.close()
                raise ArtifactError(
                    "reference bundle lacks the required search profile"
                )
            if (
                expected_database_sha256 is not None
                and pool.manifest.database_sha256 != expected_database_sha256
            ):
                pool.close()
                raise ArtifactError(
                    "reference dataset is not the selected deployment artifact"
                )
            _app.state.pool = pool
            try:
                trees = await run_in_threadpool(load_trees, pool)
                _app.state.trees = trees
                # Today's JGP sitemap, built on its first request of the day.
                _app.state.jgp_sitemap = ("", b"")
            except BaseException:
                pool.close()
                raise
            # Fixed fields only: host activation timing evidence for #189.
            STARTUP_LOGGER.info(
                json.dumps(
                    {
                        "event": "api_startup",
                        "pool_ms": pool_ms,
                        "trees_ms": round((time.monotonic() - started) * 1000)
                        - pool_ms,
                        "conditions_check": pool.conditions_check,
                    }
                )
            )
            # Readiness never waits for warm-up; the edge moves to a new colour
            # only after `search_warm`, read from /readyz (#332). Search runs last,
            # so its pages are the most recently read when traffic arrives.
            prepared = cast(
                PreparedSources | None, getattr(_app.state, "grouping_prepared", None)
            )
            if not (
                prepared is not None
                and pool.manifest.dataset.characteristics
                and pool.manifest.dataset.komunikaty
            ):
                prepared = None
            _app.state.search_warm = False

            def warm() -> None:
                try:
                    if prepared is not None:
                        warm_grouping(pool, prepared, warmup_stop)
                    warm_requests(pool, trees, warmup_stop)
                finally:
                    # Finished, not necessarily complete: activation must never
                    # wait out its bound for a warm-up that already gave up.
                    _app.state.search_warm = True

            warmup = threading.Thread(target=warm, name="warmup", daemon=True)
            warmup.start()
        except BaseException as error:
            # Uvicorn logs startup failures only at error level, which the image
            # suppresses; the class name alone survives for #198. Never the
            # message or traceback, which can carry paths.
            STARTUP_LOGGER.error(
                json.dumps(
                    {"event": "api_startup_failed", "error_class": type(error).__name__}
                )
            )
            raise
        try:
            # Stateless MCP still needs its session manager's task group.
            async with usage.running(), mcp_sessions.run():
                yield
            await close_mcp()
        finally:
            warmup_stop.set()
            # Do not close SQLite underneath a still-running warm-up lease.
            # Readers are bounded; cancellation prevents the next step/retry.
            warmup.join()
            pool.close()
            # Why: FastAPI's callable caches keep a stopped app alive, so it drops the bundle.
            for name in ("pool", "trees", "jgp_sitemap"):
                delattr(_app.state, name)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    in_flight = 0

    def shed(path: str) -> Response:
        if path.startswith("/api/"):
            return failure(429, "busy")
        return HTMLResponse(
            busy_page(path),
            status_code=429,
            headers={"Cache-Control": "no-store", "Retry-After": "1"},
        )

    async def guard(request: Request, call_next: object) -> JSONResponse:
        from collections.abc import Awaitable

        nonlocal in_flight
        request_id = uuid.uuid4().hex
        began = time.monotonic()
        path = request.url.path
        try:
            if request.url.query:
                response: Response = failure(400, "queries_must_not_be_in_urls")
            elif not sheds(path):
                handler = cast(Callable[[Request], Awaitable[Response]], call_next)
                response = await handler(request)
            elif in_flight >= MAX_IN_FLIGHT:
                request.state.failure_code = "busy"
                response = shed(path)
            else:
                handler = cast(Callable[[Request], Awaitable[Response]], call_next)
                in_flight += 1
                try:
                    response = await handler(request)
                finally:
                    in_flight -= 1
        except Exception:
            # Fixed failures deliberately omit exception/input/path representations.
            response = failure(503, "unavailable")
        if "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Request-ID"] = request_id
        LOGGER.info(
            json.dumps(
                {
                    "request_id": request_id,
                    "route": request.url.path
                    if request.url.path
                    in (
                        "/healthz",
                        "/readyz",
                        "/api/v1/releases",
                        "/api/v1/search",
                        "/api/v1/group",
                        "/api/v1/grouping/dictionaries",
                        "/api/v1/grouping/fitting-codes",
                        "/mcp",
                    )
                    else "/api/v1/tree"
                    if TREE_ROUTE.fullmatch(request.url.path)
                    else "/api/v1/concepts"
                    if CONCEPT_ROUTE.fullmatch(request.url.path)
                    else "/slowniki/code"
                    if PAGE_ROUTE.fullmatch(request.url.path)
                    else "/sitemap"
                    if SITEMAP_ROUTE.fullmatch(request.url.path)
                    else "/slowniki/hub"
                    if HUB_ROUTE.fullmatch(request.url.path)
                    else "/zrodla"
                    if SOURCE_ROUTE.fullmatch(request.url.path)
                    else "/api/v1/procedure-ranks"
                    if RANK_ROUTE.fullmatch(request.url.path)
                    else "/api/v1/jgp"
                    if JGP_ROUTE.fullmatch(request.url.path)
                    else "/jgp"
                    if JGP_PAGE_ROUTE.fullmatch(request.url.path)
                    or COMPARISON_ROUTE.fullmatch(request.url.path)
                    else "unmatched",
                    "method": request.method
                    if request.method in ("GET", "POST", "HEAD", "OPTIONS")
                    else "OTHER",
                    "status_class": response.status_code // 100,
                    "status_code": response.status_code,
                    "failure_code": getattr(request.state, "failure_code", None),
                    "duration_ms": min(
                        round((time.monotonic() - began) * 1000), 10_000
                    ),
                    "result_count": getattr(request.state, "result_count", None),
                    "phases": grouping_phases(request),
                    "dataset_id": dataset_identity(
                        cast(ReferencePool, app.state.pool).manifest.dataset
                    ),
                }
            )
        )
        return cast(JSONResponse, response)

    def health() -> dict[str, object]:
        return {"api": 1, "status": "ok", "mode": "validation"}

    def ready() -> JSONResponse:
        pool = cast(ReferencePool, app.state.pool)
        try:
            with pool.borrow() as lease:
                if lease.connection.execute(
                    "SELECT count(*) FROM source_release"
                ).fetchone() != (len(pool.manifest.dataset.sources),):
                    return failure(503, "unavailable")
            return JSONResponse(
                {
                    "api": 1,
                    "status": "ready",
                    "dataset_id": dataset_identity(pool.manifest.dataset),
                    "search_warm": getattr(app.state, "search_warm", False) is True,
                }
            )
        except CapacityError:
            return failure(503, "busy")
        except ArtifactError, OSError:
            return failure(503, "unavailable")

    def releases() -> dict[str, object]:
        from minos.ingest.search_synonyms import dictionary_notice

        pool = cast(ReferencePool, app.state.pool)
        dataset = pool.manifest.dataset
        try:
            today: date | None = today_in_poland()
        except TimeZoneUnavailable:
            today = None
        in_force = {
            governing.release_id
            for governing in (
                dataset.release_in_force(system, today) if today else None
                for system in {source.system for source in dataset.sources}
            )
            if governing is not None
        }
        # Clients take the first release of each system, so the one in force
        # today leads and the rest keep manifest order (#141).
        canonical = sorted(
            (source for source in dataset.sources if source.context_for is None),
            key=lambda source: source.release_id not in in_force,
        )
        return {
            "api": 1,
            "mode": "validation",
            "disclaimer": DISCLAIMER,
            "dataset_id": dataset_identity(pool.manifest.dataset),
            "jgp_search": bool(pool.group_index),
            "jgp_wards": list(pool.offered_wards),
            "grouping": {
                "available": bool(
                    pool.manifest.dataset.characteristics
                    and pool.manifest.dataset.komunikaty
                ),
                "schema": "minos.grouping.v1",
                "characteristics_knowledge_as_of": str(
                    pool.manifest.dataset.characteristics_knowledge_as_of
                ),
                "order_number": order_on(dataset, today) if today else None,
                "service_windows": [
                    {
                        "from": str(item.valid_from),
                        "to": str(item.valid_to) if item.valid_to else None,
                    }
                    for item in pool.manifest.dataset.characteristics
                ],
            },
            "search_dictionary_notice": dictionary_notice(
                pool.manifest.dataset.search_synonyms
            ),
            "releases": [
                {
                    "release_id": source.release_id,
                    "system": source.system,
                    "origin": source.origin,
                    "source_version": source.source_version,
                    "valid_from": _instant(source.valid_from),
                    "valid_to": _instant(source.valid_to),
                    "in_force": source.release_id in in_force,
                    "publisher": source.publisher,
                    "source_url": source.source_url,
                    "license": source.license,
                    "notices": source.notices,
                    "supporting_sources": [
                        {
                            "release_id": evidence.release_id,
                            "source_sha256": evidence.sha256,
                            "source_url": evidence.source_url,
                            "publisher": evidence.publisher,
                            "source_version": evidence.source_version,
                            "license": evidence.license,
                            "notices": evidence.notices,
                        }
                        for evidence in pool.manifest.dataset.sources
                        if evidence.context_for == source.release_id
                    ],
                }
                for source in canonical
            ],
        }

    async def search(request: Request) -> JSONResponse:
        if (
            request.headers.get("content-type", "").split(";", 1)[0]
            != "application/json"
        ):
            return failure(415, "json_required")
        try:
            body = bytearray()
            async with asyncio.timeout(2):
                async for chunk in request.stream():
                    if len(body) + len(chunk) > 4096:
                        return failure(413, "body_too_large")
                    body.extend(chunk)
            payload = Lookup.model_validate_json(bytes(body))
            answer = await run_in_threadpool(
                lookup, cast(ReferencePool, app.state.pool), payload
            )
            request.state.result_count = len(cast(list[object], answer["results"]))
            return JSONResponse(answer)
        except ValidationError, SearchInputError, ValueError:
            return failure(400, "invalid_request")
        except CapacityError:
            return failure(429, "busy")
        except QueryTimeoutError:
            request.state.failure_code = "query_timeout"
            return failure(504, "query_timeout")
        except QueryLimitError:
            request.state.failure_code = "limit_exceeded"
            return failure(422, "limit_exceeded")
        except TimeoutError:
            return failure(408, "request_timeout")
        except ArtifactError, OSError, TimeZoneUnavailable:
            return failure(503, "unavailable")

    _ = app.middleware("http")(guard)
    register_concept_routes(app, failure=failure)

    async def tree(release_id: str, node: str) -> JSONResponse:
        # Paths carry only a release identity and a source node number, never text.
        if TREE_ROUTE.fullmatch(f"/api/v1/tree/{release_id}/{node}") is None:
            return failure(404, "not_found")
        try:
            answer = await run_in_threadpool(
                browse,
                cast(ReferencePool, app.state.pool),
                cast(dict[str, Tree], app.state.trees),
                release_id,
                int(node),
            )
            return JSONResponse(answer)
        except SearchInputError:
            return failure(404, "not_found")
        except CapacityError:
            return failure(429, "busy")
        except QueryTimeoutError, TimeoutError:
            return failure(504, "query_timeout")
        except QueryLimitError:
            return failure(422, "limit_exceeded")
        except ArtifactError, OSError:
            return failure(503, "unavailable")

    async def dictionary_page(
        request: Request,
        dictionary: str,
        code: str,
        service_date: str | None = None,
        membership_catalog: str | None = None,
        membership_page: str | None = None,
    ) -> Response:
        # Codes are public identifiers, never typed free text; no query strings.
        if dictionary not in DICTIONARIES or not CODE_PATTERN.fullmatch(code):
            return not_found()
        if service_date is not None and DICTIONARIES[dictionary].system == "icd11-pl":
            return not_found()
        if membership_catalog is not None and (
            membership_catalog not in ("1a", "1ae")
            or membership_page is None
            or not re.fullmatch(r"[1-9][0-9]?", membership_page)
        ):
            return not_found()
        selected: date | None = None
        if service_date is not None:
            if not re.fullmatch(r"20[0-9]{2}-[0-9]{2}-[0-9]{2}", service_date):
                return not_found()
            try:
                selected = date.fromisoformat(service_date)
            except ValueError:
                return not_found()
        if code != code.upper():
            return RedirectResponse(
                f"/slowniki/{dictionary}/{code.upper()}"
                + (f"/jgp/{service_date}" if service_date else "")
                + (
                    f"/{membership_catalog}/{membership_page}"
                    if membership_catalog
                    else ""
                ),
                status_code=301,
            )
        # Read before rendering: a page finished after midnight must not earn a
        # full hour with the day before in it.
        until_midnight = until_polish_midnight()
        try:
            status, page = await run_in_threadpool(
                render_code,
                cast(ReferencePool, app.state.pool),
                cast(dict[str, Tree], app.state.trees),
                dictionary,
                code,
                selected,
                membership_catalog,
                int(membership_page) if membership_page else 1,
            )
        except NoRulesetForDate:
            # A page route: a branded HTML error, never a JSON envelope.
            return HTMLResponse(
                error_page(404, "no_ruleset_for_date", None, None),
                status_code=404,
                headers={"Cache-Control": "no-store"},
            )
        except SearchInputError:
            return not_found()
        except (
            CapacityError,
            QueryLimitError,
            TimeoutError,
            ArtifactError,
            OSError,
        ) as error:
            status, reason = lookup_failure(error)
            request.state.failure_code = reason
            return HTMLResponse(
                recovery_page(dictionary, code, reason, request.url.path),
                status_code=status,
                headers={
                    "Cache-Control": "no-store",
                    **({"Retry-After": "1"} if status in (429, 503) else {}),
                },
            )
        return HTMLResponse(
            with_data_versions(app, page),
            status_code=status,
            headers={
                "Cache-Control": "no-store"
                if status != 200
                else PAGE_CACHE
                if service_date is not None
                or not cast(
                    ReferencePool, app.state.pool
                ).manifest.dataset.characteristics
                else until_midnight
            },
        )

    def dictionary_hub(slug: str) -> Response:
        dictionary = DICTIONARIES[slug]
        tree = tree_in_force(
            cast(ReferencePool, app.state.pool),
            cast(dict[str, Tree], app.state.trees),
            dictionary.system,
            None,
        )
        # The static hub this replaces revalidated on every visit (no-cache).
        hub = tree.hub if tree is not None else hub_page(dictionary, None)
        return HTMLResponse(
            with_data_versions(app, hub.decode()),
            headers={"Cache-Control": "no-cache"},
        )

    def dictionary_sitemap(dictionary: str) -> Response:
        if dictionary == "jgp.xml":
            pool = cast(ReferencePool, app.state.pool)
            if not pool.manifest.dataset.catalogs:
                return failure(404, "not_found")
            try:
                today = today_in_poland()
            except TimeZoneUnavailable:
                return failure(503, "timezone_unavailable")
            day, body = cast(tuple[str, bytes], app.state.jgp_sitemap)
            if day != today.isoformat():
                try:
                    with pool.borrow() as lease:
                        body = jgp_sitemap(lease.connection, today)
                except CapacityError:
                    return failure(429, "busy")
                except QueryTimeoutError, TimeoutError:
                    return failure(504, "query_timeout")
                except QueryLimitError:
                    return failure(422, "limit_exceeded")
                except ArtifactError, KnowledgeBeyondBundle, OSError:
                    return failure(503, "unavailable")
                # One tuple, replaced whole: a concurrent request at worst
                # builds the same bytes again.
                app.state.jgp_sitemap = (today.isoformat(), body)
            if not body:
                return failure(404, "not_found")
            # The group set changes at midnight in Poland, never within a day.
            return Response(
                body,
                media_type="application/xml",
                headers={"Cache-Control": until_polish_midnight()},
            )
        slug = dictionary.removesuffix(".xml")
        tree = (
            tree_in_force(
                cast(ReferencePool, app.state.pool),
                cast(dict[str, Tree], app.state.trees),
                DICTIONARIES[slug].system,
                None,
            )
            if slug in DICTIONARIES
            else None
        )
        if tree is None or not tree.sitemap:
            return failure(404, "not_found")
        return Response(
            tree.sitemap,
            media_type="application/xml",
            headers={"Cache-Control": PAGE_CACHE},
        )

    def procedure_rank(release_id: str, code: str) -> JSONResponse:
        if not CODE_PATTERN.fullmatch(code) or len(release_id) > 80:
            return failure(404, "not_found")
        pool = cast(ReferencePool, app.state.pool)
        try:
            with pool.borrow() as lease:
                evidence = procedure_rank_evidence(
                    lease.connection, pool.manifest.dataset, release_id, code
                )
            return JSONResponse({"api": 1, "evidence": evidence})
        except SearchInputError:
            return failure(404, "not_found")
        except CapacityError:
            return failure(429, "busy")
        except QueryTimeoutError, TimeoutError:
            return failure(504, "query_timeout")
        except QueryLimitError:
            return failure(422, "limit_exceeded")
        except ArtifactError, OSError:
            return failure(503, "unavailable")

    app.add_api_route("/healthz", health, methods=["GET"])
    app.add_api_route("/readyz", ready, methods=["GET"])
    app.add_api_route("/api/v1/releases", releases, methods=["GET"])
    app.add_api_route("/api/v1/search", search, methods=["POST"])
    app.add_api_route("/api/v1/tree/{release_id}/{node}", tree, methods=["GET"])
    app.add_api_route("/slowniki/{dictionary}/{code}", dictionary_page, methods=["GET"])
    app.add_api_route(
        "/slowniki/{dictionary}/{code}/jgp/{service_date}",
        dictionary_page,
        methods=["GET"],
    )
    app.add_api_route(
        "/slowniki/{dictionary}/{code}/jgp/{service_date}/{membership_catalog}/{membership_page}",
        dictionary_page,
        methods=["GET"],
    )
    app.add_api_route("/sitemap-{dictionary}", dictionary_sitemap, methods=["GET"])
    for hub_slug in DICTIONARIES:
        app.add_api_route(
            f"/slowniki/{hub_slug}",
            partial(dictionary_hub, hub_slug),
            methods=["GET"],
        )
    app.add_api_route(
        "/api/v1/procedure-ranks/{release_id}/{code}", procedure_rank, methods=["GET"]
    )
    register_jgp_routes(
        app, failure=failure, disclaimer=DISCLAIMER, cache_control=PAGE_CACHE
    )
    register_jgp_pages(app, cache_control=PAGE_CACHE)
    register_comparison_pages(app, cache_control=PAGE_CACHE)
    register_grouping_routes(app, failure=failure)
    public = public_directory or Path("/var/lib/minos/public")
    register_source_pages(app, public)
    from minos.http.mcp import create_mcp, mount_mcp

    usage = UsageCounter(usage_database)
    mcp_server, close_mcp = create_mcp(app, public, usage)
    mcp_sessions = mount_mcp(app, mcp_server)
    return app


def application() -> FastAPI:
    import os
    import sys

    if not LOGGER.handlers:
        LOGGER.addHandler(logging.StreamHandler(sys.stdout))
        LOGGER.setLevel(logging.INFO)
    return create_app(
        Path(os.environ.get("MINOS_REFERENCE_BUNDLE", "/app/data")),
        expected_database_sha256=os.environ.get("MINOS_REFERENCE_DATABASE_SHA256", ""),
        required_search_profile="polish-folded-1",
        usage_database=USAGE_DATABASE if USAGE_DATABASE.parent.is_dir() else None,
    )
