"""What an answer names of one MODTAR release, kept once per bundle."""

import sqlite3
from typing import NamedTuple, cast

from minos.domain.reference import ArtifactError
from minos.store.bundle_cache import BundleCache
from minos.store.query_budget import query_budget


class ModifierDisplay(NamedTuple):
    year: int
    generation: int
    label: str | None


def modifier_display(
    connection: sqlite3.Connection, release_id: str, cache: BundleCache | None
) -> ModifierDisplay:
    """SQLite reads the release's whole manifest, over a megabyte, to reach these."""
    if cache is not None:
        return cache.get(
            ("modifier_display", release_id),
            lambda: modifier_display(connection, release_id, None),
        )
    with query_budget(connection):
        row = cast(
            tuple[int, int, str | None] | None,
            connection.execute(
                """SELECT year,generation,json_extract(manifest_json,'$.display.label')
                FROM modifier_release WHERE id=?""",
                (release_id,),
            ).fetchone(),
        )
    if row is None:
        raise ArtifactError("MODTAR release is missing")
    return ModifierDisplay(*row)
