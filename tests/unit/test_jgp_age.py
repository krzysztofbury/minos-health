"""The one rule behind "poniżej 18 r.ż." in the search and on the code pages."""

import json
import sqlite3
from typing import cast

import pytest

from minos.domain.reference import ArtifactError
from minos.store import jgp_age
from minos.store.jgp_age import groups_under_18

type Node = tuple[str | None, dict[str, object], tuple[int, ...]]

PROCEDURE: Node = ("procedure_presence", {"selector_id": 1}, ())


def age(comparison: str, threshold: int, unit: str = "completed_years") -> Node:
    payload: dict[str, object] = {"comparison": comparison, "threshold": threshold}
    return ("patient_age", payload | {"unit": unit}, ())


def parent(kind: str | None, *children: int) -> Node:
    return (kind, {}, children)


def sheet(
    connection: sqlite3.Connection,
    group: str,
    section: str,
    nodes: list[Node],
    *,
    roots: list[int] | None = None,
    release: str = "asked",
    catalog: str = "1a",
    title: str = "Choroby",
) -> None:
    """One group whose nodes count from 1 in `nodes` and on through the sheet, the
    last one its root unless `roots` says otherwise."""
    _ = connection.executescript(
        """CREATE TABLE IF NOT EXISTS group_condition
            (release_id, catalog, id, source_order, group_code, kind, payload_json);
        CREATE TABLE IF NOT EXISTS characteristics_group
            (release_id, catalog, code, title_row, roots_json);
        CREATE TABLE IF NOT EXISTS characteristics_evidence
            (release_id, catalog, row, section, source_text);"""
    )
    (row,) = cast(
        tuple[int],
        connection.execute("SELECT count(*) + 1 FROM characteristics_group").fetchone(),
    )
    (before,) = cast(
        tuple[int],
        connection.execute(
            "SELECT count(*) FROM group_condition WHERE release_id=? AND catalog=?",
            (release, catalog),
        ).fetchone(),
    )
    for identity, (kind, payload, children) in enumerate(nodes, before + 1):
        key = "fragments" if kind is None else "children"
        moved = {key: [before + child for child in children]} if children else {}
        _ = connection.execute(
            "INSERT INTO group_condition VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                *(release, catalog, identity, identity, group, kind),
                json.dumps({"payload": payload | moved}),
            ),
        )
    _ = connection.execute(
        "INSERT INTO characteristics_group VALUES (?, ?, ?, ?, ?)",
        (
            release,
            catalog,
            group,
            row,
            json.dumps(
                [before + root for root in ([len(nodes)] if roots is None else roots)]
            ),
        ),
    )
    _ = connection.execute(
        "INSERT INTO characteristics_evidence VALUES (?, ?, ?, ?, ?)",
        (release, catalog, row, section, f"{group} {title}"),
    )


@pytest.mark.parametrize(
    ("condition", "under"),
    [
        (age("lt", 18), True),
        (age("lt", 19), False),
        (age("le", 17), True),
        (age("le", 18), False),
        (age("ge", 1), False),
        (age("gt", 17), False),
        (age("lt", 8, "elapsed_weeks"), True),
        (age("lt", 26, "elapsed_weeks"), True),
        (age("lt", 939, "elapsed_weeks"), True),
        (age("lt", 940, "elapsed_weeks"), False),
        (age("lt", 216, "calendar_months"), True),
        (age("lt", 217, "calendar_months"), False),
        (PROCEDURE, False),
    ],
)
@pytest.mark.parametrize("section", ["N", "P"])
def test_only_an_upper_age_bound_below_18_marks_a_group(
    condition: Node, under: bool, section: str
) -> None:
    connection = sqlite3.connect(":memory:")
    sheet(connection, "A01", section, [condition])
    sheet(connection, "C03", section, [age("lt", 18)], release="other")

    assert groups_under_18(connection, "asked") == ({"A01"} if under else set())


ADULT_WAY_IN: dict[str, list[Node]] = {
    "F11F": [
        *(age("lt", 66), PROCEDURE, parent(None, 1, 2)),
        *(age("lt", 18), PROCEDURE, parent(None, 4, 5)),
        parent("any", 3, 6),
    ],
    "B31": [
        *(PROCEDURE, PROCEDURE, parent("all", 1, 2)),
        *(age("lt", 18), PROCEDURE, parent(None, 4, 5)),
        parent("any", 3, 6),
    ],
}


@pytest.mark.parametrize("shape", ADULT_WAY_IN)
def test_a_group_an_adult_can_get_is_marked_only_in_the_sections_for_children(
    shape: str,
) -> None:
    connection = sqlite3.connect(":memory:")
    for group, section in (("ADULT", shape[0]), ("P05", "P"), ("PZ99", "PZ")):
        sheet(connection, group, section, ADULT_WAY_IN[shape])

    assert groups_under_18(connection, "asked") == {"P05", "PZ99"}


def test_a_group_is_marked_when_every_way_in_needs_an_age_below_18() -> None:
    connection = sqlite3.connect(":memory:")
    ways: list[Node] = [
        *(age("lt", 8, "elapsed_weeks"), PROCEDURE, parent("all", 1, 2)),
        *(age("lt", 26, "elapsed_weeks"), PROCEDURE, parent(None, 4, 5)),
        parent("any", 3, 6),
    ]
    sheet(connection, "N20", "N", ways)
    sheet(connection, "N21", "N", [*ways, age("lt", 18)], roots=[8, 7])
    sheet(connection, "N99", "N", [age("lt", 18), parent("not", 1)])
    sheet(connection, "N98", "N", [age("lt", 18), PROCEDURE, parent("when", 2, 1)])

    assert groups_under_18(connection, "asked") == {"N20", "N21"}


@pytest.mark.parametrize("roots", [[1, 2], [2, 1], []])
def test_a_root_without_an_age_is_a_way_in_for_an_adult(roots: list[int]) -> None:
    connection = sqlite3.connect(":memory:")
    sheet(connection, "A01", "N", [age("lt", 18), PROCEDURE], roots=roots)

    assert groups_under_18(connection, "asked") == set()


@pytest.mark.parametrize(
    "title",
    [
        "Noworodek wymagający szczególnej opieki",
        "Ciężka patologia noworodka > 30 dni",
    ],
)
def test_one_age_below_18_marks_a_group_whose_title_names_a_newborn(title: str) -> None:
    connection = sqlite3.connect(":memory:")
    newborn = age("lt", 8, "elapsed_weeks")
    sheet(connection, "N24", "N", [newborn, PROCEDURE], roots=[1, 2], title=title)
    sheet(connection, "N98", "N", [PROCEDURE], title=title)
    sheet(connection, "N99", "N", [age("lt", 66), PROCEDURE], title=title)

    assert groups_under_18(connection, "asked") == {"N24"}


def test_the_two_catalogs_number_their_conditions_apart() -> None:
    connection = sqlite3.connect(":memory:")
    sheet(connection, "C25", "C", [age("lt", 18)])
    sheet(connection, "CU25", "C", [PROCEDURE], catalog="1ae")

    assert groups_under_18(connection, "asked") == {"C25"}


def test_more_conditions_than_the_bound_are_an_error_not_a_shorter_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connection = sqlite3.connect(":memory:")
    sheet(connection, "C25", "C", [PROCEDURE, age("lt", 18), parent("all", 1, 2)])
    monkeypatch.setattr(jgp_age, "MAX_CONDITIONS", 3)
    assert groups_under_18(connection, "asked") == {"C25"}
    monkeypatch.setattr(jgp_age, "MAX_CONDITIONS", 2)

    with pytest.raises(ArtifactError):
        _ = groups_under_18(connection, "asked")
