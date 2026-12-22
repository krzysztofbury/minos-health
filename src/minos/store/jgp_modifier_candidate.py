"""Pending MODTAR research pointer for one catalog release; never a binding."""

import sqlite3
from typing import cast

from minos.store.bundle_cache import BundleCache
from minos.store.jgp_modifier_display import modifier_display
from minos.store.query_budget import query_budget


def modifier_review_candidate(
    connection: sqlite3.Connection,
    catalog_release_id: str,
    cache: BundleCache | None = None,
) -> dict[str, object] | None:
    with query_budget(connection):
        row = cast(
            tuple[str, str, str] | None,
            connection.execute(
                """SELECT modifier_release_id,status,evidence FROM modifier_candidate
                WHERE catalog_release_id=?""",
                (catalog_release_id,),
            ).fetchone(),
        )
    if row is None:
        return None
    display = modifier_display(connection, row[0], cache)
    return {
        "release_id": row[0],
        "year": display.year,
        "generation": display.generation,
        "independently_observed_display_version": display.label,
        "status": row[1],
        "evidence": row[2],
    }
