"""The one rule behind "poniżej 18 r.ż." in the search and on the code pages."""

import json
import sqlite3

import pytest

from minos.store.jgp_age import groups_under_18


@pytest.mark.parametrize(
    ("comparison", "threshold", "under"),
    [
        ("lt", 18, True),
        ("lt", 19, False),
        ("le", 17, True),
        ("le", 18, False),
        ("ge", 1, False),
    ],
)
def test_only_an_upper_age_bound_below_18_marks_a_group(
    comparison: str, threshold: int, under: bool
) -> None:
    connection = sqlite3.connect(":memory:")
    _ = connection.execute(
        "CREATE TABLE group_condition (release_id, group_code, kind, payload_json)"
    )
    payload = json.dumps(
        {"payload": {"comparison": comparison, "threshold": threshold}}
    )
    _ = connection.executemany(
        "INSERT INTO group_condition VALUES (?, ?, ?, ?)",
        [
            ("asked", "A01", "patient_age", payload),
            ("asked", "B02", "episode_duration", payload),
            ("other", "C03", "patient_age", payload),
        ],
    )

    assert groups_under_18(connection, "asked") == ({"A01"} if under else set())
