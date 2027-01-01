"""A group page reads what its group needs, not constants of the bundle (#467).

An agent opens a dozen pages at once on a host whose memory cannot hold the
database, so what a page reads decides how long the others wait.
"""

import json
import re
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from time import sleep
from typing import cast

import pytest
from fastapi.testclient import TestClient

from minos.http.app import create_app
from minos.http.reference import ReferencePool
from minos.ingest.reference_artifact import build_reference_artifact
from minos.store.bundle_cache import BundleCache
from minos.store.jgp_condition_reference import group_conditions
from minos.store.jgp_modifier_binding_read import modifier_binding
from minos.store.jgp_ruleset import catalog_calendar, resolve_ruleset
from minos.store.reference import open_reference_bundle
from minos.store.reference_build import MIGRATIONS, reference_sql
from tests.integration.test_jgp_condition_consumers import consumer_bundle
from tests.integration.test_jgp_modifier_binding import binding_dataset


@pytest.fixture(scope="module")
def bound_bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("bound")
    _ = build_reference_artifact(binding_dataset(root), root, root / "bundle")
    return root / "bundle"


def test_a_second_group_page_reads_no_bundle_constant_again(bound_bundle: Path) -> None:
    read: list[str] = []
    app = create_app(bound_bundle, pool_capacity=1)
    with TestClient(app) as client:
        # Why: the start-up warm-up shares the only lease, and its search reads for itself.
        while not cast(bool, app.state.search_warm):
            sleep(0.01)
        first = client.get("/jgp/2026-10-01/A01")
        assert first.status_code == 200
        with cast(ReferencePool, app.state.pool).borrow() as lease:
            lease.connection.set_trace_callback(read.append)
        assert client.get("/jgp/2026-10-01/A01").text == first.text
        assert "Zobacz od 01.01.2027" in client.get("/jgp/2026-10-01/H21").text
    statements = " ".join(read)
    assert "FROM group_definition" in statements
    # Why: the MODTAR manifest and overlay run to a megabyte; the calendar scans every row.
    for constant in (
        r"FROM modifier_release\b",
        r"FROM modifier_binding\b",
        r"\bUNION\b",
    ):
        assert re.search(constant, statements) is None, constant


@pytest.mark.parametrize(
    ("day", "known_on"),
    [
        (date(2026, 10, 1), None),
        (date(2026, 7, 1), date(2026, 8, 19)),
        (date(2026, 7, 1), date(2026, 8, 20)),
        (date(2027, 1, 1), None),
    ],
)
def test_a_warm_cache_answers_each_date_like_the_database(
    bound_bundle: Path, day: date, known_on: date | None
) -> None:
    """2026-08-20 is the first day the binding is known; 2027 is outside its windows."""
    with open_reference_bundle(bound_bundle) as (connection, _):
        cache = BundleCache()
        _ = resolve_ruleset(connection, date(2026, 10, 1), None, cache)
        expected = resolve_ruleset(connection, day, known_on)
        assert resolve_ruleset(connection, day, known_on, cache) == expected
        bound = known_on != date(2026, 8, 19) and day.year == 2026
        assert cast(dict[str, object], expected["modifiers"])["binding"] == (
            "reviewed" if bound else "unbound"
        )


type Bound = tuple[str, str, int, tuple[str, str]]


def write_bindings(connection: sqlite3.Connection, *bindings: Bound) -> None:
    """The fixture bundle binds one release only, so more are written by hand."""
    _ = connection.executescript(
        "".join(reference_sql("migrations/" + name) for name in MIGRATIONS)
    )
    for generation, (catalog, release, year, window) in enumerate(bindings, 1):
        manifest = json.dumps({"display": {"label": release}})
        _ = connection.execute(
            "INSERT INTO modifier_release VALUES (?,?,'{}',?,?,'SZP',?)",
            (release, manifest, year, generation, "0" * 64),
        )
        _ = connection.execute(
            """INSERT INTO modifier_binding
            VALUES (?,?,?,'{}','2026-01-01','2026-01-01',?,?)""",
            (catalog, release, str(generation) * 64, release, release),
        )
        _ = connection.execute(
            "INSERT INTO modifier_binding_window VALUES (?,?,?,?)",
            (catalog, release, *window),
        )


def test_releases_sharing_a_cache_each_keep_their_own_modifiers() -> None:
    day = date(2026, 7, 1)
    year = ("2026-01-01", "2026-12-31")
    with closing(sqlite3.connect(":memory:")) as connection:
        write_bindings(
            connection,
            ("catalog-a", "modtar-a", 2026, year),
            ("catalog-b", "modtar-b", 2026, year),
        )
        cache = BundleCache()
        for catalog in ("catalog-a", "catalog-b", "catalog-a"):
            expected = modifier_binding(connection, catalog, day, day)
            assert modifier_binding(connection, catalog, day, day, cache) == expected


@pytest.mark.parametrize(
    ("catalog", "day", "release"),
    [
        ("catalog-a", date(2026, 3, 31), None),
        ("catalog-a", date(2026, 4, 1), "modtar-a"),
        ("catalog-a", date(2026, 9, 30), "modtar-a"),
        ("catalog-a", date(2026, 10, 1), None),
        ("catalog-b", date(2026, 12, 31), "modtar-b"),
        ("catalog-b", date(2027, 1, 1), None),
    ],
)
def test_a_binding_covers_only_its_own_window_within_its_year(
    catalog: str, day: date, release: str | None
) -> None:
    """The second window covers both edges of the first and runs past its MODTAR year."""
    with closing(sqlite3.connect(":memory:")) as connection:
        write_bindings(
            connection,
            ("catalog-a", "modtar-a", 2026, ("2026-04-01", "2026-09-30")),
            ("catalog-b", "modtar-b", 2026, ("2026-01-01", "2027-01-31")),
        )
        for cache in (None, BundleCache()):
            bound = modifier_binding(connection, catalog, day, date(2027, 6, 1), cache)
            assert (None if bound is None else bound["release_id"]) == release


def test_the_years_of_one_catalog_sharing_a_cache_keep_their_own_modifiers() -> None:
    """The first window runs past its MODTAR year, so the year decides as well."""
    with closing(sqlite3.connect(":memory:")) as connection:
        write_bindings(
            connection,
            ("catalog-a", "modtar-a", 2026, ("2026-01-01", "2027-01-31")),
            ("catalog-a", "modtar-b", 2027, ("2027-01-01", "2027-12-31")),
        )
        cache = BundleCache()
        for day, release in (
            (date(2026, 12, 31), "modtar-a"),
            (date(2027, 1, 1), "modtar-b"),
            (date(2026, 12, 31), "modtar-a"),
        ):
            bound = modifier_binding(connection, "catalog-a", day, day, cache)
            assert bound == modifier_binding(connection, "catalog-a", day, day)
            assert bound is not None
            assert (bound["release_id"], bound["reviewer"]) == (release, release)


def test_a_caller_cannot_change_the_cached_calendar(bound_bundle: Path) -> None:
    with open_reference_bundle(bound_bundle) as (connection, _):
        cache = BundleCache()
        catalog_calendar(connection, cache).clear()
        assert catalog_calendar(connection, cache) == catalog_calendar(connection) != []


def test_a_groups_codes_are_looked_up_by_key(tmp_path: Path) -> None:
    listed: list[str] = []
    with open_reference_bundle(consumer_bundle(tmp_path)) as (connection, _):
        connection.set_trace_callback(listed.append)
        answer = group_conditions(connection, "1a", "A01", date(2026, 7, 1))
        connection.set_trace_callback(None)
        (statement,) = (item for item in listed if "characteristics_code" in item)
        plan = [
            cast(str, row[3])
            for row in cast(
                list[sqlite3.Row],
                connection.execute("EXPLAIN QUERY PLAN " + statement).fetchall(),
            )
        ]
    codes = cast(list[dict[str, object]], answer["codes"])
    assert codes == sorted(codes, key=lambda item: (item["system"], item["code"]))
    assert any("system=? AND code=?" in step for step in plan), plan
