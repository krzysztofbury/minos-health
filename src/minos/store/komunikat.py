"""Exact-code rank evidence, never a fallback rule or an inferred rank zero."""

import sqlite3
from datetime import date
from typing import cast

from minos.domain.komunikat import first_reporting_month
from minos.domain.search import SearchInputError
from minos.ingest.komunikat_manifest import KomunikatManifest
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.query_budget import query_budget
from minos.store.reference_build import reference_sql


def procedure_rank_evidence(
    connection: sqlite3.Connection,
    manifest: DatasetManifest,
    icd9_release_id: str,
    code: str,
) -> dict[str, object]:
    source = next(
        (source for source in manifest.sources if source.release_id == icd9_release_id),
        None,
    )
    if source is None or (source.system, source.origin) != ("icd9-pl", "czs"):
        raise SearchInputError(
            "rank reference requires a selected canonical ICD-9 catalog"
        )
    if not code or len(code) > 16:
        raise SearchInputError("invalid procedure code")
    with query_budget(connection):
        canonical = cast(
            tuple[int] | None,
            connection.execute(
                "SELECT 1 FROM concept WHERE source_release_id=? AND lookup_code=?",
                (icd9_release_id, code),
            ).fetchone(),
        )
    if canonical is None:
        raise SearchInputError("code is not in the selected canonical ICD-9 catalog")
    evidence = manifest.rank_list(icd9_release_id)
    result: dict[str, object] = {
        "code": code,
        "icd9_release_id": icd9_release_id,
        "grouper_type": "SZP",
        "rank": None,
        "status": "not_selected",
        "ruleset_binding": "not_bound",
    }
    if evidence is None:
        return result
    with query_budget(connection):
        row = cast(
            tuple[int, str, str, int] | None,
            connection.execute(
                reference_sql("queries/procedure_rank.sql"), (evidence.release_id, code)
            ).fetchone(),
        )
    result["status"] = "recorded" if row else "not_listed"
    result.update(_source_metadata(evidence))
    if row is not None:
        result.update(
            {
                "rank": row[0],
                "source_title": row[1],
                "worksheet": row[2],
                "source_row": row[3],
            }
        )
    return result


def page_rank_sample(
    connection: sqlite3.Connection, manifest: DatasetManifest, day: date
) -> tuple[str, int] | None:
    """The first SZP rank shown by a code page of the ICD-9 release in force.

    None when that release has no rank list, so its pages show no rank.
    """
    release = manifest.release_in_force("icd9-pl", day)
    evidence = manifest.rank_list(release.release_id) if release else None
    if release is None or evidence is None:
        return None
    with query_budget(connection):
        return cast(
            tuple[str, int] | None,
            connection.execute(
                """SELECT rank.code, rank.rank FROM procedure_rank AS rank
                JOIN concept ON concept.source_release_id = ?
                  AND concept.lookup_code = rank.code
                WHERE rank.release_id = ? AND rank.grouper_type = 'SZP'
                ORDER BY rank.code LIMIT 1""",
                (release.release_id, evidence.release_id),
            ).fetchone(),
        )


def _source_metadata(evidence: KomunikatManifest) -> dict[str, object]:
    reporting_from = first_reporting_month(evidence.algorithm_version)
    return {
        "pairing": evidence.pairing,
        "algorithm_release_id": evidence.release_id,
        "algorithm_version": evidence.algorithm_version,
        "first_reporting_month": reporting_from.strftime("%Y-%m"),
        "publisher": evidence.publisher,
        "license": evidence.license,
        "notices": evidence.notices,
        "algorithm_source": evidence.algorithm.model_dump(mode="json"),
        "rank_source": evidence.ranks.model_dump(mode="json"),
    }
