"""Groups for patients below 18, read from their typed age conditions."""

import json
import sqlite3
from typing import Final, cast

from minos.domain.reference import ArtifactError

MAX_CONDITIONS: Final = 20_000
# Why: 18 years are at least 6574 days, so 939 whole weeks (6573 days) are still below 18.
EIGHTEEN_YEARS: Final = {
    "completed_years": 18,
    "calendar_months": 18 * 12,
    "elapsed_weeks": 939,
}
CHILDREN_SECTIONS: Final = frozenset({"P", "PZ"})
NEWBORN: Final = "noworod"


def groups_under_18(connection: sqlite3.Connection, release: str) -> frozenset[str]:
    """Every group of a characteristics release that is for patients below 18.

    Either every way into the group needs an age below 18, or one does and NFZ
    lists the group in a section for children (P, PZ) or names a newborn in its
    title.
    """
    rows = cast(
        list[tuple[str, str, str, str, int, str | None, str]],
        connection.execute(
            """SELECT condition.catalog, condition.group_code, title.section,
                title.source_text, condition.id, condition.kind,
                json_extract(condition.payload_json,'$.payload')
            FROM group_condition AS condition
            JOIN characteristics_group AS owner ON owner.release_id=condition.release_id
                AND owner.catalog=condition.catalog AND owner.code=condition.group_code
            JOIN characteristics_evidence AS title ON title.release_id=owner.release_id
                AND title.catalog=owner.catalog AND title.row=owner.title_row
            WHERE condition.release_id=?
            ORDER BY condition.catalog, condition.source_order LIMIT ?""",
            (release, MAX_CONDITIONS + 1),
        ).fetchall(),
    )
    if len(rows) > MAX_CONDITIONS:
        raise ArtifactError("age conditions exceed the condition bound")
    marked: set[str] = set()
    bounded: set[tuple[str, int]] = set()
    # Why: a sheet stores every child before its parent, so one pass settles the tree.
    for catalog, group, section, title, identity, kind, text in rows:
        payload = cast(dict[str, object], json.loads(text))
        if kind == "patient_age":
            needs = _below_18(payload)
            if needs and (section in CHILDREN_SECTIONS or NEWBORN in title.casefold()):
                marked.add(group)
        else:
            needs = _needs_below_18(kind, payload, catalog, bounded)
        if needs:
            bounded.add((catalog, identity))
    roots = cast(
        list[tuple[str, str, str]],
        connection.execute(
            """SELECT catalog, code, roots_json FROM characteristics_group
            WHERE release_id=? LIMIT ?""",
            (release, MAX_CONDITIONS),
        ).fetchall(),
    )
    marked.update(
        group
        for catalog, group, identities in roots
        if (ways := cast(list[int], json.loads(identities)))
        and all((catalog, way) in bounded for way in ways)
    )
    return frozenset(marked)


def _below_18(age: dict[str, object]) -> bool:
    """Whether an age condition admits no patient of 18 or older."""
    limit = EIGHTEEN_YEARS[cast(str, age["unit"])]
    threshold = cast(int, age["threshold"])
    return (age["comparison"] == "lt" and threshold <= limit) or (
        age["comparison"] == "le" and threshold < limit
    )


def _needs_below_18(
    kind: str | None,
    payload: dict[str, object],
    catalog: str,
    bounded: set[tuple[str, int]],
) -> bool:
    """Whether an expression cannot hold without one of its age conditions below 18."""
    if kind == "any":
        return all(
            (catalog, child) in bounded
            for child in cast(list[int], payload["children"])
        )
    # Why: the fragments of an unread row are its stated requirements, so an age among them binds the row.
    parts = payload["children"] if kind == "all" else payload.get("fragments", [])
    return any((catalog, part) in bounded for part in cast(list[int], parts))
