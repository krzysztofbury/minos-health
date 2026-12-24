"""Derived search projections reference the existing source graph, not a new tree."""

import sqlite3

from minos.domain.morphology import MORPHOLOGY_VERSION
from minos.domain.reference import ArtifactError
from minos.domain.search import SEARCH_VERSION
from minos.store.membership_records import build_membership_records
from minos.store.search_records_build import build_search_records


def build_search_index(
    connection: sqlite3.Connection, sources_sql: str, owners_sql: str, jgp_sql: str
) -> None:
    if not connection.in_transaction:
        raise ArtifactError("search indexing requires the build transaction")
    _ = connection.executemany(
        "INSERT INTO build_metadata VALUES (?, ?)",
        (
            ("search_version", SEARCH_VERSION),
            ("morphology_version", MORPHOLOGY_VERSION),
        ),
    )
    build_search_records(connection, sources_sql, owners_sql)
    build_membership_records(connection, jgp_sql)
    _ = connection.execute(
        "INSERT INTO search_document_fts(search_document_fts) VALUES ('rebuild')"
    )
    _ = connection.execute(
        "INSERT INTO search_document_fts(search_document_fts, rank) VALUES ('integrity-check', 1)"
    )
