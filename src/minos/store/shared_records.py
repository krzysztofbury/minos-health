"""Store each terminology fact once, however many releases carry it (#497).

A release is imported into temporary tables with the layout and names of the
views that later show it. It is then compared with the open records of its
line: what the release repeats stays open, what it no longer holds ends at its
version, and what is new starts there. Because temporary tables hide the views
of the same name, the staging tables must be dropped before anything else reads
terminology.

A record belongs to an item, the same line of the source across releases. A
coded line is its code. An uncoded line has no identity in the source, so it is
the same item while its text and everything above it stay the same; the n-th of
several identical lines matches the n-th. Another text is therefore another
item, not a guessed correspondence.
"""

import hashlib
import json
import sqlite3
from collections import Counter
from collections.abc import Iterable
from itertools import groupby
from typing import cast

from minos.domain.normalization import normalize_description
from minos.domain.reference import ArtifactError
from minos.domain.search import fold_polish, index_tokens
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.reference_build import reference_sql
from minos.store.shared_conditions import validate_condition_records
from minos.store.shared_figures import validate_figure_records

OPEN_VERSION = 1_000_000
_STAGED = (
    "reference_relation",
    "reference_node_attribute",
    "concept_description",
    "concept",
    "reference_node",
    "staged_identity",
)
_IDENTITY_BYTES = 16

type _NodeRow = tuple[int, str, str, str, str | None, int | None, str | None]


def begin_sharing(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        """CREATE TEMP TABLE known_identity (
            line INTEGER NOT NULL, identity BLOB NOT NULL, item_id INTEGER NOT NULL,
            PRIMARY KEY (line, identity)
        ) STRICT, WITHOUT ROWID"""
    )


def end_sharing(connection: sqlite3.Connection) -> None:
    _ = connection.execute("DROP TABLE temp.known_identity")


def stage_release(connection: sqlite3.Connection) -> None:
    _run(connection, "queries/stage_release.sql", {})


def share_release(
    connection: sqlite3.Connection, release_id: str, line: int, version: int
) -> None:
    """Move the staged release into the shared records and drop the staging."""
    if connection.execute("PRAGMA temp.foreign_key_check").fetchone() is not None:
        raise ArtifactError("unresolved reference hierarchy or concept link")
    version_id = cast(
        int,
        connection.execute(
            "INSERT INTO release_version (release_id, line, version) VALUES (?, ?, ?)",
            (release_id, line, version),
        ).lastrowid,
    )
    _identify(connection, release_id)
    _run(
        connection,
        "queries/share_release.sql",
        {
            "release_id": release_id,
            "version_id": version_id,
            "line": line,
            "version": version,
            "open": OPEN_VERSION,
        },
    )
    _require_same_release(connection, release_id)
    for table in _STAGED:
        _ = connection.execute(f"DROP TABLE temp.{table}")


def _run(connection: sqlite3.Connection, path: str, values: dict[str, object]) -> None:
    for statement in reference_sql(path).split(";"):
        if statement.strip():
            _ = connection.execute(statement, values)


def _identify(connection: sqlite3.Connection, release_id: str) -> None:
    rows = cast(
        Iterable[_NodeRow],
        connection.execute(
            """SELECT node.ordinal, node.kind, node.source_code, node.source_text,
                concept.lookup_code, relation.parent_ordinal, relation.relation_type
            FROM temp.reference_node AS node
            LEFT JOIN temp.concept AS concept
              ON concept.source_release_id = node.source_release_id
             AND concept.node_ordinal = node.ordinal
            LEFT JOIN temp.reference_relation AS relation
              ON relation.source_release_id = node.source_release_id
             AND relation.child_ordinal = node.ordinal
            WHERE node.source_release_id = ?
            ORDER BY node.ordinal, relation.parent_ordinal, relation.relation_type""",
            (release_id,),
        ),
    )
    _ = connection.executemany(
        "INSERT INTO temp.staged_identity VALUES (?, ?, ?)", _identities(rows)
    )


def _identities(rows: Iterable[_NodeRow]) -> Iterable[tuple[int, bytes, str | None]]:
    """Parents come before their children, so each is known when it is needed."""
    known = [b""]
    seen: Counter[bytes] = Counter()
    for ordinal, group in groupby(rows, key=lambda row: row[0]):
        lines = list(group)
        _, kind, source_code, text, lookup_code, _, _ = lines[0]
        if lookup_code is not None:
            identity = _digest("code", lookup_code)
        else:
            above = [
                (known[parent].hex(), relation)
                for *_, parent, relation in lines
                if parent is not None
            ]
            base = _digest("line", kind, source_code, text, above)
            seen[base] += 1
            identity = _digest("occurrence", base.hex(), seen[base])
        known.append(identity)
        yield ordinal, identity, lookup_code


def _digest(*parts: object) -> bytes:
    content = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.blake2b(content.encode(), digest_size=_IDENTITY_BYTES).digest()


_SAME = {
    "reference_node": "ordinal, source_code, source_text, kind",
    "reference_node_attribute": "node_ordinal, source_order, name, source_text",
    "reference_relation": "parent_ordinal, child_ordinal, relation_type",
    "concept": "node_ordinal, lookup_code",
    "concept_description": "node_ordinal, language, description_type, source_text",
}


def _require_same_release(connection: sqlite3.Connection, release_id: str) -> None:
    """The views must show the release exactly as it was read from its source."""
    for table, columns in _SAME.items():
        rows = f"SELECT {columns} FROM {{}}.{table} WHERE source_release_id = :release"  # nosec B608
        staged, shared = rows.format("temp"), rows.format("main")
        different = cast(
            tuple[int],
            connection.execute(
                f"""SELECT (SELECT count(*) FROM ({staged}))
                    <> (SELECT count(*) FROM ({shared}))
                    OR EXISTS ({staged} EXCEPT {shared})""",  # nosec B608
                {"release": release_id},
            ).fetchone(),
        )[0]
        if different:
            raise ArtifactError(f"shared records do not reproduce a release: {table}")


def _indexed(text: str) -> str:
    return " ".join(index_tokens(text))


def validate_shared_records(
    connection: sqlite3.Connection, manifest: DatasetManifest
) -> None:
    """Every release still has its reviewed counts, and no record is at fault."""
    connection.create_function(
        "normalized", 1, normalize_description, deterministic=True
    )
    connection.create_function("folded", 1, fold_polish, deterministic=True)
    connection.create_function("indexed", 1, _indexed, deterministic=True)
    fault = cast(
        tuple[str] | None,
        connection.execute(
            reference_sql("queries/shared_record_faults.sql").rstrip().rstrip(";")
        ).fetchone(),
    )
    if fault is not None:
        raise ArtifactError(f"shared records are inconsistent: {fault[0]}")
    sources = reference_sql("queries/shared/search_sources.sql").rstrip().rstrip(";")
    lost = cast(
        tuple[int],
        connection.execute(
            f"""SELECT (SELECT count(*) FROM ({sources}))
                <> (SELECT count(*) FROM search_document_record)"""  # nosec B608
        ).fetchone(),
    )[0]
    if lost:
        raise ArtifactError("shared records lost a searchable text")
    validate_condition_records(connection)
    validate_figure_records(connection)
    for source in manifest.sources:
        for table, expected in (
            ("reference_node", source.expected.nodes),
            ("reference_relation", source.expected.relations),
            ("concept", source.expected.concepts),
            ("concept_description", source.expected.descriptions),
        ):
            found = cast(
                tuple[int],
                connection.execute(
                    f"SELECT count(*) FROM {table} WHERE source_release_id = ?",  # nosec B608
                    (source.release_id,),
                ).fetchone(),
            )
            if found != (expected,):
                raise ArtifactError(f"shared records lost rows of a release: {table}")
