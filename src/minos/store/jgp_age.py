"""Groups that ask for a patient below 18, read from their typed age conditions."""

import sqlite3
from typing import cast

MAX_AGE_CONDITIONS = 20_000


def groups_under_18(connection: sqlite3.Connection, release: str) -> frozenset[str]:
    """Every group of a characteristics release with an upper age bound below 18."""
    return frozenset(
        group
        for group, comparison, threshold in cast(
            list[tuple[str, str, int]],
            connection.execute(
                """SELECT group_code, json_extract(payload_json,'$.payload.comparison'),
                    json_extract(payload_json,'$.payload.threshold')
                FROM group_condition
                WHERE release_id=? AND kind='patient_age' LIMIT ?""",
                (release, MAX_AGE_CONDITIONS + 1),
            ).fetchall(),
        )
        if (comparison == "lt" and threshold <= 18)
        or (comparison == "le" and threshold <= 17)
    )
