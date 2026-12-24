"""Bounded dated binding metadata, without hydrating the complete legal overlay."""

import sqlite3
from datetime import date
from typing import NamedTuple, cast

from minos.store.bundle_cache import BundleCache
from minos.store.jgp_modifier_display import modifier_display
from minos.store.query_budget import query_budget


class ReviewedBinding(NamedTuple):
    release_id: str
    knowledge_from: str
    overlay_sha256: str
    reviewed_on: str
    reviewer: str
    evidence: str


def _reviewed_binding(
    connection: sqlite3.Connection, catalog_release_id: str, cache: BundleCache | None
) -> ReviewedBinding | None:
    """SQLite reads past the row's whole overlay to reach these."""
    if cache is not None:
        return cache.get(
            ("modifier_binding", catalog_release_id),
            lambda: _reviewed_binding(connection, catalog_release_id, None),
        )
    with query_budget(connection):
        row = cast(
            tuple[str, str, str, str, str, str] | None,
            connection.execute(
                """SELECT modifier_release_id,knowledge_from,overlay_sha256,reviewed_on,
                    reviewer,evidence FROM modifier_binding WHERE catalog_release_id=?""",
                (catalog_release_id,),
            ).fetchone(),
        )
    return None if row is None else ReviewedBinding(*row)


def modifier_binding(
    connection: sqlite3.Connection,
    catalog_release_id: str,
    service_date: date,
    known_on: date,
    cache: BundleCache | None = None,
) -> dict[str, object] | None:
    reviewed = _reviewed_binding(connection, catalog_release_id, cache)
    if reviewed is None or reviewed.knowledge_from > known_on.isoformat():
        return None
    day = service_date.isoformat()
    with query_budget(connection):
        covered = cast(
            tuple[int] | None,
            connection.execute(
                """SELECT 1 FROM modifier_binding_window WHERE catalog_release_id=?
                    AND service_from<=? AND service_to>=? LIMIT 1""",
                (catalog_release_id, day, day),
            ).fetchone(),
        )
    if covered is None:
        return None
    display = modifier_display(connection, reviewed.release_id, cache)
    if display.year != service_date.year:
        return None
    return {
        "binding": "reviewed",
        "release_id": reviewed.release_id,
        "year": display.year,
        "generation": display.generation,
        "independently_observed_display_version": display.label,
        "overlay_sha256": reviewed.overlay_sha256,
        "reviewed_on": reviewed.reviewed_on,
        "reviewer": reviewed.reviewer,
        "evidence": reviewed.evidence,
        "meaning": "Reviewed reference mappings; encounter eligibility and final points are not evaluated.",
    }
