"""Counts MCP sessions and tool calls per Polish day, in memory between writes.

A call never waits for the file and never fails because of it: counts are
added every FLUSH_SECONDS and at shutdown, and a failed write keeps them.
"""

import asyncio
import json
import logging
import sqlite3
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from minos.domain.jgp_ruleset import today_in_poland
from minos.store.mcp_usage import SESSION, UsageCount, UsageKey, add_usage

LOGGER = logging.getLogger("minos.http.usage")
FLUSH_SECONDS = 30.0


class UsageCounter:
    def __init__(self, database: Path | None) -> None:
        self._database: Path | None = database
        self._pending: dict[UsageKey, UsageCount] = {}

    def session(self) -> None:
        self._add(SESSION, UsageCount(1, 0))

    def call(self, name: str, *, failed: bool) -> None:
        self._add(name, UsageCount(1, int(failed)))

    def _add(self, name: str, count: UsageCount) -> None:
        if self._database is not None:
            self._merge(UsageKey(today_in_poland(), name), count)

    def _merge(self, key: UsageKey, count: UsageCount) -> None:
        calls, errors = self._pending.get(key, UsageCount(0, 0))
        self._pending[key] = UsageCount(calls + count.calls, errors + count.errors)

    async def _flush(self, database: Path) -> None:
        if not self._pending:
            return
        counts, self._pending = self._pending, {}
        try:
            await asyncio.to_thread(add_usage, database, counts)
        except (sqlite3.Error, OSError) as error:
            for key, count in counts.items():
                self._merge(key, count)
            LOGGER.warning(
                json.dumps(
                    {
                        "event": "mcp_usage_write_failed",
                        "error_class": type(error).__name__,
                    }
                )
            )

    async def _write(self, database: Path, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                _ = await asyncio.wait_for(stop.wait(), FLUSH_SECONDS)
            except TimeoutError:
                pass
            await self._flush(database)
        # Why: calls may arrive during the write that a stop interrupts.
        await self._flush(database)

    @asynccontextmanager
    async def running(self) -> AsyncGenerator[None]:
        """Write periodically inside the block and once more when it ends."""
        if self._database is None:
            yield
            return
        stop = asyncio.Event()
        # Why: a stop event, not cancellation, which could count a finished write twice.
        writer = asyncio.create_task(self._write(self._database, stop))
        try:
            yield
        finally:
            stop.set()
            await writer
