"""A shared deadline covers SQL and Python work across a whole search request."""

import sqlite3
import time
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import final

from minos.domain.reference import ArtifactError, QueryLimitError, QueryTimeoutError

# A slow read is an answer, not a failure: a cold page on the host's disk can take
# over a second once and milliseconds afterwards. The operation limit stops runaway
# work; this only stops a stall. It is also the whole request's limit, set where the
# lease is borrowed, so with the 0.5 s lease wait a lease is free again before the
# edge gives up at 3 s.
DEFAULT_SECONDS = 2.4
DEFAULT_OPERATIONS = 2_000_000


@final
class QueryBudget:
    def __init__(
        self, *, seconds: float = DEFAULT_SECONDS, operations: int = DEFAULT_OPERATIONS
    ) -> None:
        self._deadline = time.monotonic() + seconds
        self._maximum_operations = operations
        self._operations = 0

    @property
    def operations(self) -> int:
        return self._operations

    @property
    def remaining(self) -> int:
        return self._maximum_operations - self._operations

    def within(self, other: QueryBudget) -> None:
        """Never outlive an enclosing budget's deadline."""
        self._deadline = min(self._deadline, other._deadline)

    def check(self) -> None:
        if time.monotonic() > self._deadline:
            raise QueryTimeoutError("search exceeded elapsed deadline")
        if self._operations > self._maximum_operations:
            raise QueryLimitError("search exceeded operation limit")

    def interrupted(self) -> int:
        self._operations += 1000
        return int(
            self._operations > self._maximum_operations
            or time.monotonic() > self._deadline
        )


_ACTIVE: ContextVar[tuple[tuple[sqlite3.Connection, QueryBudget], ...]] = ContextVar(
    "reference_query_budgets", default=()
)


def remaining_operations(connection: sqlite3.Connection) -> int:
    """Operations left before any budget enclosing this connection stops it."""
    return min(
        (item.remaining for owner, item in _ACTIVE.get() if owner is connection),
        default=DEFAULT_OPERATIONS,
    )


@contextmanager
def query_budget(
    connection: sqlite3.Connection,
    *,
    seconds: float = DEFAULT_SECONDS,
    operations: int = DEFAULT_OPERATIONS,
    shared: QueryBudget | None = None,
) -> Generator[QueryBudget]:
    budget = (
        shared
        if shared is not None
        else QueryBudget(seconds=seconds, operations=operations)
    )
    previous = _ACTIVE.get()
    if shared is None:
        for owner, item in previous:
            if owner is connection:
                budget.within(item)
    active = (*previous, (connection, budget))
    token = _ACTIVE.set(active)

    def interrupted() -> int:
        return int(
            any(item.interrupted() for owner, item in active if owner is connection)
        )

    connection.set_progress_handler(interrupted, 1000)
    try:
        for owner, item in active:
            if owner is connection:
                item.check()
        yield budget
        for owner, item in active:
            if owner is connection:
                item.check()
    except sqlite3.OperationalError as error:
        if error.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:
            for owner, item in active:
                if owner is connection:
                    item.check()
            raise QueryLimitError("search exceeded execution limit") from error
        raise ArtifactError("reference search storage failed") from error
    finally:
        _ACTIVE.reset(token)
        parents = tuple(item for owner, item in previous if owner is connection)
        if parents:
            connection.set_progress_handler(
                lambda: int(any(item.interrupted() for item in parents)), 1000
            )
        else:
            connection.set_progress_handler(None, 0)
