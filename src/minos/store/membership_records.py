"""Memberships of all JGP acts, each stored once from its first act to its end (#497).

A membership says that a group lists a code. It follows from the conditions of
each act, so it is derived once all acts are stored, by the packaged query given
here, and derived again to check what a bundle stores.
"""

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from typing import cast

from minos.domain.reference import ArtifactError

# Why: a version less its rank stays the same while an act repeats a fact and grows at a gap.
_LIVES = """SELECT line, min(version) AS from_version,
    iif(max(version) = (SELECT max(version) FROM characteristics_sheet AS sheet
                        WHERE sheet.line = fact.line), 1000000, max(version) + 1) AS to_version,
    procedure, code, {value} AS value
    FROM (SELECT *, version - row_number() OVER (
        PARTITION BY line, procedure, code, {value} ORDER BY version) AS stretch
        FROM ({facts})) AS fact
    GROUP BY line, procedure, code, {value}, stretch
    ORDER BY line, from_version, to_version, procedure, code, {value}"""
_MEMBERSHIPS = (
    "SELECT line, version, procedure, code, group_code FROM temp.act_membership"
)
_COUNTS = """SELECT line, version, procedure, code, count(*) AS group_count
    FROM temp.act_membership GROUP BY line, version, procedure, code"""

# Why: equal sets get one number, and every build of the same acts gives the same one.
_PROCEDURE_SETS = """SELECT line, version, group_code, codes,
    dense_rank() OVER (ORDER BY codes) AS set_id
    FROM (SELECT line, version, group_code, json_group_array(code ORDER BY code) AS codes
          FROM temp.act_membership WHERE procedure = 1
          GROUP BY line, version, group_code)"""


def _records() -> tuple[tuple[str, str], ...]:
    """Each table with the rows that the stored conditions give it."""
    return (
        ("jgp_member_record", _LIVES.format(value="group_code", facts=_MEMBERSHIPS)),
        ("jgp_count_record", _LIVES.format(value="group_count", facts=_COUNTS)),
        (
            "jgp_life",
            """SELECT line, from_version, to_version FROM jgp_member_record
            UNION SELECT line, from_version, to_version FROM jgp_count_record
            ORDER BY 1, 2, 3""",
        ),
        (
            "group_procedure_set",
            f"""SELECT DISTINCT owned.set_id, item.value
            FROM ({_PROCEDURE_SETS}) AS owned, json_each(owned.codes) AS item
            ORDER BY 1, 2""",  # nosec B608
        ),
        (
            "group_procedure_record",
            f"""SELECT sheet.id, owned.group_code, owned.set_id
            FROM ({_PROCEDURE_SETS}) AS owned
            JOIN characteristics_sheet AS sheet
              ON sheet.line = owned.line AND sheet.version = owned.version
            ORDER BY 1, 2""",  # nosec B608
        ),
    )


@contextmanager
def _memberships(connection: sqlite3.Connection, sql: str) -> Generator[None]:
    """The memberships that each act's own conditions name."""
    _ = connection.execute(f"CREATE TEMP TABLE act_membership AS {sql}")
    yield
    _ = connection.execute("DROP TABLE temp.act_membership")


def build_membership_records(connection: sqlite3.Connection, sql: str) -> None:
    with _memberships(connection, sql):
        for table, rows in _records():
            _ = connection.execute(f"INSERT INTO {table} {rows}")  # nosec B608


def validate_membership_records(connection: sqlite3.Connection, sql: str) -> None:
    with _memberships(connection, sql):
        for table, rows in _records():
            stored = f"SELECT * FROM {table}"  # nosec B608
            different = cast(
                tuple[int],
                connection.execute(
                    f"""SELECT EXISTS (SELECT * FROM ({rows}) EXCEPT {stored})
                        OR EXISTS ({stored} EXCEPT SELECT * FROM ({rows}))"""  # nosec B608
                ).fetchone(),
            )[0]
            if different:
                raise ArtifactError(f"shared records are inconsistent: {table}")
