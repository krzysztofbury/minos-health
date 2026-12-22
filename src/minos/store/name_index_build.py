"""Store the word index of every searchable dictionary and JGP catalog."""

import sqlite3
from typing import cast

from minos.domain.morphology import PolishMorphology
from minos.domain.reference import ArtifactError
from minos.store.name_dictionary import build_dictionary, searchable_releases
from minos.store.name_index import store_index
from minos.store.name_search import catalog_groups, catalog_names


def build_name_indexes(connection: sqlite3.Connection) -> None:
    if not connection.in_transaction:
        raise ArtifactError("name indexing requires the build transaction")
    for release in searchable_releases(connection):
        dictionary = build_dictionary(connection, release, "pl")
        store_index(
            connection,
            "dictionary",
            release,
            dictionary.words.columns,
            dictionary.rows(),
        )
    analyzer = PolishMorphology()
    for (catalog,) in cast(
        list[tuple[str]],
        connection.execute("SELECT id FROM catalog_release ORDER BY id").fetchall(),
    ):
        names = catalog_names(catalog_groups(connection, catalog), analyzer)
        store_index(connection, "catalog", catalog, names.columns)
