"""The build's proof that the full JGP conditions check passed (#477).

An API start trusts the receipt only on bytes whose SHA-256 it verified, and
only when it names this dataset and exactly this checking code. The digest
covers the modules listed in `tests/integration/test_conditions_receipt.py`, which
fails, naming the new digest, whenever one of them changes.
"""

import sqlite3
from typing import cast

from minos.ingest.reference_manifest import DatasetManifest
from minos.store.artifact import canonical_json, dataset_identity

CONDITIONS_VALIDATOR_SHA256 = (
    "d8b284df3f6bc2c50b62ca88def551891528a1af633bcc814af14e2336524d60"
)
_KEY = "conditions_check"


def _receipt(dataset: DatasetManifest) -> str:
    return (
        canonical_json(
            {
                "dataset_sha256": dataset_identity(dataset),
                "validator_sha256": CONDITIONS_VALIDATOR_SHA256,
            }
        )
        .decode()
        .strip()
    )


def record_conditions_receipt(
    connection: sqlite3.Connection, dataset: DatasetManifest
) -> None:
    """Call only right after `validate_conditions_bindings` passed on final rows."""
    _ = connection.execute(
        "INSERT INTO build_metadata VALUES (?, ?)", (_KEY, _receipt(dataset))
    )


def has_conditions_receipt(
    connection: sqlite3.Connection, dataset: DatasetManifest
) -> bool:
    stored = cast(
        tuple[str] | None,
        connection.execute(
            "SELECT value FROM build_metadata WHERE key=?", (_KEY,)
        ).fetchone(),
    )
    return stored == (_receipt(dataset),)
