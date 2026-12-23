import sqlite3
from collections.abc import Callable

import pytest

from minos.store import search
from minos.store.query_budget import query_budget, remaining_operations


def sql(text: str) -> Callable[[sqlite3.Connection, str], str]:
    def read(_connection: sqlite3.Connection, _name: str) -> str:
        return text

    return read


HEAVY = (
    "WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL SELECT x+1 FROM n WHERE x<200000)"
    " SELECT x, x FROM n"
)


def test_a_stage_past_its_share_yields_no_rows_and_keeps_the_reserve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(search, "release_sql", sql(HEAVY))
    with sqlite3.connect(":memory:") as connection:
        with query_budget(
            connection, operations=search.RESERVED_OPERATIONS + 50_000
        ) as budget:
            assert search.stage_rows(connection, "stage.sql", {}) == []
            assert budget.remaining >= search.RESERVED_OPERATIONS - 1000
            assert connection.execute("SELECT 1").fetchone() == (1,)


def test_a_capped_stage_stops_at_its_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(search, "release_sql", sql(HEAVY))
    with sqlite3.connect(":memory:") as connection:
        with query_budget(connection) as budget:
            assert search.stage_rows(connection, "stage.sql", {}, cap=50_000) == []
            assert budget.operations <= 52_000


def test_a_stage_within_its_share_returns_its_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(search, "release_sql", sql("SELECT 1, 2"))
    with sqlite3.connect(":memory:") as connection, query_budget(connection):
        assert search.stage_rows(connection, "stage.sql", {}) == [(1, 2)]


def test_remaining_operations_is_the_tightest_enclosing_budget() -> None:
    with sqlite3.connect(":memory:") as connection:
        with query_budget(connection, operations=5000):
            with query_budget(connection, operations=9000):
                assert remaining_operations(connection) == 5000
