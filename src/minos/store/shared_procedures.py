"""Procedures that share JGP groups with a diagnosis, by dated source membership."""

import json
import sqlite3
from datetime import date
from typing import cast

from minos.domain.reference import ArtifactError
from minos.store.query_budget import query_budget
from minos.store.reference_build import release_sql
from minos.store.search_jgp import selected_manifest


def shared_procedures(
    connection: sqlite3.Connection, code: str, day: date, icd10_release: str
) -> list[dict[str, object]]:
    with query_budget(connection):
        return _shared_procedures(connection, code, day, icd10_release)


def _shared_procedures(
    connection: sqlite3.Connection, code: str, day: date, icd10_release: str
) -> list[dict[str, object]]:
    if connection.execute("PRAGMA user_version").fetchone()[0] < 8:
        return []
    result: list[dict[str, object]] = []
    manifest = selected_manifest(connection, day, None)
    if manifest is None or manifest.icd10_release_id != icd10_release:
        return []
    for catalog in ("1a", "1ae"):
        if catalog not in manifest.sheets:
            continue
        identity = manifest.release_id
        rows = cast(
            list[tuple[str, str, str]],
            connection.execute(
                release_sql(connection, "jgp_shared_procedures.sql"),
                {
                    "icd9_release": manifest.icd9_release_id,
                    "release": identity,
                    "catalog": catalog,
                    "code": code,
                },
            ).fetchall(),
        )
        procedures: list[dict[str, object]] = []
        for procedure, label, groups in rows[:20]:
            shared = cast(list[str], json.loads(groups))
            if len(shared) > 2000:
                raise ArtifactError("shared procedure groups exceed bound")
            procedures.append(
                {
                    "code": procedure,
                    "label": label,
                    "shared_groups": shared[:20],
                    "shared_group_count": len(shared),
                }
            )
        result.append(
            {
                "source_release_id": identity,
                "catalog": catalog,
                "service_date": day.isoformat(),
                "truncated": len(rows) > 20,
                "procedures": procedures,
            }
        )
    return result
