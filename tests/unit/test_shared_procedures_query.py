"""Both shared-procedure queries against a plain model of dated memberships (#497)."""

import json
import random
import sqlite3
from typing import NamedTuple, cast

import pytest

from minos.store.reference_build import reference_sql

OPEN = 1_000_000
CATALOGS = {1: "1a", 2: "1ae"}
VERSIONS = (1, 2, 3)
LIMIT = 21

type Row = tuple[str, str, list[str]]


class Member(NamedTuple):
    line: int
    start: int
    end: int
    procedure: int
    code: str
    group: str


def _members(seed: int) -> set[Member]:
    """Three acts of two attachments, where some codes exist in both dictionaries."""
    chance = random.Random(seed)
    procedures = [f"{number:02}.1" for number in range(45)]
    members: set[Member] = set()
    for line in CATALOGS:
        for group in range(8):
            for procedure, codes in ((0, ("DX", "00.1")), (1, (*procedures, "DX"))):
                for code in codes:
                    if chance.random() < 0.6:
                        start = chance.choice(VERSIONS)
                        end = chance.choice([*range(start + 1, 4), OPEN])
                        members.add(
                            Member(line, start, end, procedure, code, f"G{group}")
                        )
    return members


def _expected(members: set[Member], line: int, version: int, code: str) -> list[Row]:
    listed = {
        (item.procedure, item.code, item.group)
        for item in members
        if item.line == line and item.start <= version < item.end
    }
    groups = {group for system, name, group in listed if (system, name) == (0, code)}
    shared: dict[str, list[str]] = {}
    for system, name, group in sorted(listed):
        # Why: the dictionary of the act does not know this one.
        if system == 1 and group in groups and name != "03.1":
            shared.setdefault(name, []).append(group)
    ranked = sorted(shared.items(), key=lambda item: (-len(item[1]), item[0]))
    return [(name, f"Name {name}", found) for name, found in ranked[:LIMIT]]


@pytest.fixture(params=range(6))
def model(request: pytest.FixtureRequest) -> tuple[sqlite3.Connection, set[Member]]:
    members = _members(cast(int, request.param))
    connection = sqlite3.connect(":memory:")
    request.addfinalizer(connection.close)
    _ = connection.executescript(
        """CREATE TABLE concept (source_release_id, lookup_code, node_ordinal);
        CREATE TABLE reference_node (source_release_id, ordinal, source_text);
        CREATE TABLE characteristics_sheet (id, release_id, catalog, line, version);
        CREATE TABLE jgp_life (line, from_version, to_version);
        CREATE TABLE jgp_member_record
            (line, from_version, to_version, procedure, code, group_code);
        CREATE TABLE group_procedure_set (set_id, code);
        CREATE TABLE group_procedure_record (sheet_id, group_code, set_id);
        CREATE TABLE search_jgp_member (release_id, catalog, system, code, group_code);"""
    )
    codes = sorted({item.code for item in members if item.procedure == 1})
    for release, prefix in (("icd9", "Name"), ("icd9-old", "Old name")):
        for ordinal, code in enumerate(codes):
            if (release, code) != ("icd9", "03.1"):
                _ = connection.execute(
                    "INSERT INTO concept VALUES (?, ?, ?)", (release, code, ordinal)
                )
            _ = connection.execute(
                "INSERT INTO reference_node VALUES (?, ?, ?)",
                (release, ordinal, f"{prefix} {code}"),
            )
    _ = connection.executemany(
        "INSERT INTO jgp_member_record VALUES (?, ?, ?, ?, ?, ?)", sorted(members)
    )
    _ = connection.execute(
        """INSERT INTO jgp_life
        SELECT DISTINCT line, from_version, to_version FROM jgp_member_record"""
    )
    sets: dict[tuple[str, ...], int] = {}
    for line, catalog in CATALOGS.items():
        for version in VERSIONS:
            sheet = line * 10 + version
            _ = connection.execute(
                "INSERT INTO characteristics_sheet VALUES (?, ?, ?, ?, ?)",
                (sheet, f"act-{version}", catalog, line, version),
            )
            owned: dict[str, list[str]] = {}
            for item in sorted(members):
                if item.line == line and item.start <= version < item.end:
                    if item.procedure:
                        owned.setdefault(item.group, []).append(item.code)
            _ = connection.executemany(
                "INSERT INTO group_procedure_record VALUES (?, ?, ?)",
                [
                    (sheet, name, sets.setdefault(tuple(listed), len(sets) + 1))
                    for name, listed in owned.items()
                ],
            )
            _ = connection.executemany(
                "INSERT INTO search_jgp_member VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        f"act-{version}",
                        catalog,
                        "icd9-pl" if item.procedure else "icd10-pl",
                        item.code,
                        item.group,
                    )
                    for item in sorted(members)
                    if item.line == line and item.start <= version < item.end
                ],
            )
    _ = connection.executemany(
        "INSERT INTO group_procedure_set VALUES (?, ?)",
        [(number, code) for listed, number in sets.items() for code in listed],
    )
    return connection, members


@pytest.mark.parametrize("query", ["", "shared/"], ids=["copied", "shared"])
def test_shared_procedures_are_ranked_filtered_and_bounded(
    model: tuple[sqlite3.Connection, set[Member]], query: str
) -> None:
    connection, members = model
    sql = reference_sql(f"queries/{query}jgp_shared_procedures.sql")
    full = 0
    for line, catalog in CATALOGS.items():
        for version in VERSIONS:
            for code in ("DX", "00.1", "absent"):
                rows = cast(
                    list[tuple[str, str, str]],
                    connection.execute(
                        sql,
                        {
                            "release": f"act-{version}",
                            "catalog": catalog,
                            "code": code,
                            "icd9_release": "icd9",
                        },
                    ).fetchall(),
                )
                found = [
                    (name, label, cast(list[str], json.loads(groups)))
                    for name, label, groups in rows
                ]
                if not query:
                    # Why: only the key order of a real bundle sorts these groups.
                    found = [(name, label, sorted(item)) for name, label, item in found]
                assert found == _expected(members, line, version, code)
                full += len(found) == LIMIT
    assert full
