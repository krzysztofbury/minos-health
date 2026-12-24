"""The website's own API and pages, called in process instead of over a socket.

The app hands each request to the same ASGI application the site runs, so the
phone and the site cannot disagree on a group, a point value or a trace.
"""

import asyncio
import sys
import threading
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, MutableMapping
from concurrent.futures import Future
from contextlib import asynccontextmanager
from importlib.abc import Loader, MetaPathFinder
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from typing import NamedTuple, cast, final, override
from urllib.parse import unquote, urlsplit

from .morphology import WordTable, install

WORD_TABLE = "morphology.db"
MAX_BODY_BYTES = 256 * 1024
START_SECONDS = 300.0
REQUEST_SECONDS = 60.0
PATIENCE = 20.0
STOP_SECONDS = 15.0

type Message = MutableMapping[str, object]
type Application = Callable[
    [
        Message,
        Callable[[], Awaitable[Message]],
        Callable[[Message], Awaitable[None]],
    ],
    Awaitable[None],
]


class EngineError(Exception):
    """A fixed reason the engine cannot serve; never a query or an encounter."""


class Answer(NamedTuple):
    status: int
    content_type: str
    location: str
    body: bytes


def _without_mcp() -> None:
    """The phone serves no agents, and the MCP SDK needs native code it lacks."""

    @final
    class NoSessions:
        @asynccontextmanager
        async def run(self) -> AsyncGenerator[None]:
            yield

    async def close() -> None:
        return None

    def create_mcp(*_arguments: object) -> tuple[None, Callable[[], Awaitable[None]]]:
        return None, close

    def mount_mcp(*_arguments: object) -> NoSessions:
        return NoSessions()

    module = ModuleType("minos.http.mcp")
    vars(module).update(create_mcp=create_mcp, mount_mcp=mount_mcp)
    sys.modules["minos.http.mcp"] = module


@final
class _AbsentCloudSdk(MetaPathFinder, Loader):
    """Let the store import watcher modules whose cloud SDK the phone omits.

    `minos.store` reaches the watchers' R2 adapters only through type imports.
    Every name resolves to an exception class, so a handler can still name it
    while any call to create a client fails.
    """

    @override
    def find_spec(
        self, fullname: str, path: object, target: object = None
    ) -> ModuleSpec | None:
        if fullname.split(".", 1)[0] not in ("boto3", "botocore"):
            return None
        return ModuleSpec(fullname, self, is_package=True)

    @override
    def exec_module(self, module: ModuleType) -> None:
        def absent(name: str) -> type[Exception]:
            if name.startswith("__"):
                raise AttributeError(name)
            return type(name, (Exception,), {})

        vars(module)["__getattr__"] = absent


@final
class _PatientClock:
    """Seconds that pass slower, so each time budget lasts `PATIENCE` times longer.

    The site bounds a request to protect its other visitors, and a search stage
    that runs out of time returns fewer hits. A phone serves one person, so a
    slow processor must cost seconds, never results. Step and output limits stay.
    """

    @staticmethod
    def monotonic() -> float:
        return time.monotonic() / PATIENCE


def _take_time() -> None:
    from minos.grouper import budget
    from minos.store import query_budget, reference

    replaced: tuple[tuple[ModuleType, str, object], ...] = (
        (query_budget, "time", _PatientClock),
        (reference, "time", _PatientClock),
        (budget, "monotonic", _PatientClock.monotonic),
    )
    for module, name, value in replaced:
        cast(dict[str, object], cast(object, vars(module)))[name] = value


def _application(bundle: Path) -> Application:
    _without_mcp()
    if not any(isinstance(finder, _AbsentCloudSdk) for finder in sys.meta_path):
        sys.meta_path.insert(0, _AbsentCloudSdk())
    from minos.http import app as http

    _take_time()

    # Why: the server warms every rule sheet for its next visitor; a phone would spend battery and memory on it.
    http.WARM_SEARCHES = ()
    http.WARM_PAGES = ()
    application = http.create_app(
        bundle,
        required_search_profile="polish-folded-1",
        public_directory=bundle / "public",
        pool_capacity=3,
    )
    application.state.grouping_prepared = None
    return cast(Application, application)


@final
class Engine:
    """One verified bundle, served from one background event loop."""

    def __init__(self, bundle: Path) -> None:
        self._table = WordTable(bundle / WORD_TABLE)
        install(self._table)
        self._application = _application(bundle)
        self._loop = asyncio.new_event_loop()
        self._ready: Future[None] = Future()
        self._stop = asyncio.Event()
        self._thread = threading.Thread(target=self._run, name="minos", daemon=True)
        self._thread.start()
        try:
            self._ready.result(START_SECONDS)
        except Exception as error:
            raise EngineError("engine_start_failed:" + type(error).__name__) from None

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._lifespan())
        except Exception as error:  # noqa: BLE001 - reported to the waiting caller
            if not self._ready.done():
                self._ready.set_exception(error)
        finally:
            self._loop.close()

    async def _lifespan(self) -> None:
        messages: asyncio.Queue[Message] = asyncio.Queue()
        started: asyncio.Future[None] = self._loop.create_future()

        async def send(message: Message) -> None:
            if message["type"] == "lifespan.startup.complete":
                started.set_result(None)
            elif message["type"] == "lifespan.startup.failed":
                started.set_exception(EngineError("startup_failed"))

        await messages.put({"type": "lifespan.startup"})
        scope: Message = {"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}
        lifespan = asyncio.ensure_future(self._application(scope, messages.get, send))
        _ = await asyncio.wait({lifespan, started}, return_when="FIRST_COMPLETED")
        if lifespan.done() and not started.done():
            _ = started.cancel()
            await lifespan
            raise EngineError("startup_failed")
        await started
        self._ready.set_result(None)
        _ = await self._stop.wait()
        await messages.put({"type": "lifespan.shutdown"})
        await lifespan

    def request(self, method: str, target: str, body: bytes = b"") -> Answer:
        """Serve one same-origin request; the caller passes no headers or host."""
        if method not in ("GET", "POST") or len(body) > MAX_BODY_BYTES:
            raise EngineError("request_refused")
        parts = urlsplit(target)
        if parts.scheme or parts.netloc or not parts.path.startswith("/"):
            raise EngineError("request_refused")
        call = asyncio.run_coroutine_threadsafe(
            self._call(method, parts.path, parts.query, body), self._loop
        )
        try:
            return call.result(REQUEST_SECONDS)
        except TimeoutError:
            _ = call.cancel()
            raise EngineError("request_timeout") from None

    async def _call(self, method: str, path: str, query: str, body: bytes) -> Answer:
        status = 500
        headers: dict[bytes, bytes] = {}
        chunks: list[bytes] = []
        sent = False

        async def receive() -> Message:
            nonlocal sent
            if sent:
                # Why: a disconnect here would cancel the handler; the caller always waits for its answer.
                _ = await asyncio.Event().wait()
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = cast(int, message["status"])
                headers.update(cast(list[tuple[bytes, bytes]], message["headers"]))
            elif message["type"] == "http.response.body":
                chunks.append(cast(bytes, message.get("body", b"")))

        await self._application(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": method,
                "scheme": "https",
                "path": unquote(path),
                "raw_path": path.encode(),
                "query_string": query.encode(),
                "root_path": "",
                "headers": [
                    (b"host", b"minoshealth.pl"),
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
                "client": None,
                "server": ("minoshealth.pl", 443),
                "state": {},
            },
            receive,
            send,
        )
        return Answer(
            status,
            headers.get(b"content-type", b"application/octet-stream").decode("latin-1"),
            headers.get(b"location", b"").decode("latin-1"),
            b"".join(chunks),
        )

    def close(self) -> None:
        if self._thread.is_alive():
            _ = self._loop.call_soon_threadsafe(self._stop.set)
            self._thread.join(STOP_SECONDS)
        self._table.close()
