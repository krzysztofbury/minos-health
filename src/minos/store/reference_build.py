"""Fresh immutable reference database construction; no watcher state access."""

import hashlib
import json
import platform
import sqlite3
from collections.abc import Iterable
from functools import cache
from importlib.resources import files
from typing import Literal, cast

from minos.domain.normalization import NORMALIZATION_VERSION, normalize_description
from minos.domain.reference import (
    ArtifactError,
    ConceptDescription,
    ReferenceNode,
    ReferenceRelation,
    SourceHeader,
)
from minos.ingest.reference_manifest import DatasetManifest, SourceManifest, utc_text
from minos.store.search_build import build_search_index

REFERENCE_SCHEMA_VERSION: Literal[15] = 15
# Why: a bundle records the digest of each file, so a released one never changes.
MIGRATIONS = (
    "001_reference.sql",
    "002_search.sql",
    "003_komunikat.sql",
    "004_jgp_catalog.sql",
    "005_jgp_conditions.sql",
    "006_jgp_modifiers.sql",
    "007_jgp_modifier_binding.sql",
    "008_folded_search.sql",
    "009_grouping_dictionaries.sql",
    "010_product_catalogs.sql",
    "011_icd11_maps.sql",
    "012_jgp_statistics.sql",
    "013_name_index.sql",
    "014_shared_records.sql",
    "015_modifier_years.sql",
)
REFERENCE_APPLICATION_ID = 0x4D494E52
# Every table and view whose rows a bundle's manifest counts.
TABLES = (
    "source_release",
    "reference_node",
    "reference_node_attribute",
    "reference_relation",
    "concept",
    "concept_description",
    "search_document",
    "search_owner",
    "search_word",
    "search_token",
    "search_word_lemma",
    "algorithm_release",
    "procedure_rank",
    "department_specialty",
    "catalog_knowledge",
    "catalog_release",
    "catalog_sheet",
    "catalog_scope",
    "group_definition",
    "group_base_value",
    "group_scope",
    "characteristics_release",
    "characteristics_knowledge",
    "characteristics_sheet",
    "characteristics_evidence",
    "characteristics_group",
    "characteristics_group_catalog",
    "characteristics_catalog_row",
    "directional_list",
    "characteristics_code",
    "characteristics_code_evidence",
    "directional_member",
    "condition_selector",
    "group_condition",
    "modifier_release",
    "tariff_modifier",
    "modifier_period",
    "modifier_group",
    "modifier_candidate",
    "modifier_binding",
    "modifier_binding_window",
    "search_word_folded",
    "search_jgp_member",
    "search_jgp_count",
    "search_synonym",
    "grouping_dictionary_release",
    "specialty_code",
    "discharge_mode",
    "product_catalog_release",
    "product_catalog_member",
    "icd11_map_release",
    "icd11_map_row",
    "jgp_statistics_release",
    "jgp_statistics_report",
    "jgp_group_statistic",
    "jgp_section_statistic",
    "name_index",
    "release_version",
    "terminology_item",
    "node_position",
    "node_record",
    "attribute_record",
    "relation_record",
    "description_record",
    "search_document_record",
    "search_life",
    "search_owner_item",
    "search_word_record",
    "search_token_record",
    "search_lemma_record",
    "search_folded_record",
    "catalog_scope_record",
    "group_definition_record",
    "group_base_value_record",
    "group_scope_record",
    "modifier_number",
    "tariff_modifier_record",
    "modifier_period_record",
    "modifier_group_record",
    "evidence_text",
    "evidence_record",
    "characteristics_group_record",
    "group_catalog_record",
    "catalog_row_record",
    "list_content",
    "directional_list_record",
    "characteristics_code_record",
    "selector_code_record",
    "condition_selector_record",
    "group_condition_record",
    "jgp_member_record",
    "jgp_count_record",
    "jgp_life",
    "group_procedure_set",
    "group_procedure_record",
    "jgp_statistics_section",
    "jgp_statistics_level",
    "jgp_group_statistic_record",
    "jgp_section_statistic_record",
    "icd11_map_table",
    "icd11_map_icd10",
    "icd11_map_icd11",
    "icd11_map_record",
)


@cache
def reference_sql(relative_path: str) -> str:
    # Packaged SQL is immutable; rereading it per query cost more than the SQL.
    packaged = files("minos").joinpath("database/reference/sqlite", relative_path)
    if packaged.is_file():
        return packaged.read_text(encoding="utf-8")
    from pathlib import Path

    repository = Path(__file__).resolve().parents[3]
    return (repository / "database/reference/sqlite" / relative_path).read_text(
        encoding="utf-8"
    )


def release_numbers(
    connection: sqlite3.Connection, release_id: str
) -> dict[str, object]:
    """A release as the shared records name it, for the parameters of a query."""
    row = cast(
        tuple[int, int, int] | None,
        connection.execute(
            "SELECT id, line, version FROM release_version WHERE release_id = ?",
            (release_id,),
        ).fetchone(),
    )
    if row is None:
        raise ArtifactError("release has no version number")
    return dict(zip(("version_id", "line", "version"), row, strict=True))


class UnsupportedSchemaError(ArtifactError):
    """The bundle was built in a format that this version does not read."""


def require_schema(version: int) -> None:
    if version != REFERENCE_SCHEMA_VERSION:
        raise UnsupportedSchemaError(
            f"reference bundle has schema {version}, "
            + f"but this version reads only schema {REFERENCE_SCHEMA_VERSION}"
        )


def schema_checksum() -> str:
    return hashlib.sha256(
        "".join(reference_sql("migrations/" + name) for name in MIGRATIONS).encode()
    ).hexdigest()


def migration_identities() -> list[tuple[int, str]]:
    return [
        (
            index,
            hashlib.sha256(reference_sql("migrations/" + name).encode()).hexdigest(),
        )
        for index, name in enumerate(MIGRATIONS, 1)
    ]


def initialize_reference(
    connection: sqlite3.Connection, manifest: DatasetManifest
) -> None:
    """Apply reviewed migrations only inside a fresh-build transaction."""
    if not connection.in_transaction:
        raise ArtifactError("reference schema requires a build transaction")
    for name, identity in zip(MIGRATIONS, migration_identities(), strict=True):
        for statement in reference_sql("migrations/" + name).split(";"):
            if statement.strip():
                _ = connection.execute(statement)
        _ = connection.execute("INSERT INTO schema_migration VALUES (?, ?)", identity)
    metadata = {
        "schema_version": str(REFERENCE_SCHEMA_VERSION),
        "normalization_version": NORMALIZATION_VERSION,
        "code_conversion_version": "rsk-icd10-1",
        "transform_version": manifest.transform_version,
        "lockfile_sha256": manifest.lockfile_sha256,
        "python_version": platform.python_version(),
        "sqlite_version": sqlite3.sqlite_version,
    }
    supporting_sources = {
        source.release_id: source.context_for
        for source in manifest.sources
        if source.context_for is not None
    }
    if supporting_sources:
        metadata["supporting_sources"] = json.dumps(
            supporting_sources, sort_keys=True, separators=(",", ":")
        )
    if any(source.system == "icd9-pl" for source in manifest.sources):
        versions = {"czs": "czs-icd9-1", "nfz-workbook": "nfz-icd9-workbook-1"}
        metadata["icd9_conversion_version"] = ",".join(
            sorted(
                {
                    versions.get(source.origin, "source-defined")
                    for source in manifest.sources
                    if source.system == "icd9-pl"
                }
            )
        )
    _ = connection.executemany(
        "INSERT INTO build_metadata VALUES (?, ?)", sorted(metadata.items())
    )
    _ = connection.execute(f"PRAGMA application_id = {REFERENCE_APPLICATION_ID}")
    _ = connection.execute(f"PRAGMA user_version = {REFERENCE_SCHEMA_VERSION}")


def import_release(
    connection: sqlite3.Connection,
    source: SourceManifest,
    events: Iterable[SourceHeader | ReferenceNode | ReferenceRelation],
) -> None:
    if not connection.in_transaction:
        raise ArtifactError("source import requires a build transaction")
    header_seen = False
    for event_count, event in enumerate(events, start=1):
        if event_count > 300_001:
            raise ArtifactError("source event count exceeds limit")
        if isinstance(event, SourceHeader):
            if header_seen or event_count != 1:
                raise ArtifactError("duplicate or misplaced source header")
            _insert_release(connection, source, event)
            header_seen = True
        elif not header_seen:
            raise ArtifactError("missing source header")
        elif isinstance(event, ReferenceNode):
            _insert_node(connection, source.release_id, event)
        else:
            _ = connection.execute(
                "INSERT INTO reference_relation VALUES (?, ?, ?, ?)",
                (
                    source.release_id,
                    event.parent_ordinal,
                    event.child_ordinal,
                    event.relation_type,
                ),
            )
    if not header_seen:
        raise ArtifactError("empty source event stream")
    _validate_release(connection, source)


def _insert_release(
    connection: sqlite3.Connection, source: SourceManifest, header: SourceHeader
) -> None:
    _ = connection.execute(
        "INSERT INTO source_release VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            source.release_id,
            source.system,
            source.origin,
            source.source_version,
            source.source_file_id,
            source.source_url,
            source.publisher,
            utc_text(source.fetched_at),
            utc_text(source.source_created_at),
            utc_text(source.valid_from),
            utc_text(source.valid_to),
            source.sha256,
            source.size_bytes,
            source.license,
            json.dumps(source.notices, ensure_ascii=False, separators=(",", ":")),
            json.dumps(
                {"attributes": dict(header.attributes), "fields": dict(header.fields)},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        ),
    )


def _insert_node(
    connection: sqlite3.Connection, release_id: str, node: ReferenceNode
) -> None:
    if node.ordinal < 1 or node.ordinal > 200_000:
        raise ArtifactError("source node ordinal exceeds limit")
    if len(node.attributes) > 16:
        raise ArtifactError("source node attributes exceed limit")
    _ = connection.execute(
        "INSERT INTO reference_node VALUES (?, ?, ?, ?, ?)",
        (
            release_id,
            node.ordinal,
            node.source_code,
            node.source_text,
            node.kind,
        ),
    )
    _ = connection.executemany(
        "INSERT INTO reference_node_attribute VALUES (?, ?, ?, ?, ?)",
        (
            (release_id, node.ordinal, order, name, text)
            for order, (name, text) in enumerate(node.attributes, start=1)
        ),
    )
    if node.lookup_code is None:
        if node.kind in ("classification", "range"):
            raise ArtifactError("classification node lacks lookup identity")
        if node.descriptions:
            raise ArtifactError("non-concept node has concept descriptions")
        return
    if node.kind not in ("classification", "range") or not node.source_code:
        raise ArtifactError("non-concept node has lookup identity")
    _ = connection.execute(
        "INSERT INTO concept VALUES (?, ?, ?)",
        (release_id, node.ordinal, node.lookup_code),
    )
    if not 1 <= len(node.descriptions) <= 16:
        raise ArtifactError("concept descriptions exceed limit or are absent")
    if not any(
        description.description_type == "preferred" for description in node.descriptions
    ):
        raise ArtifactError("concept lacks a preferred description")
    for description in node.descriptions:
        _insert_description(connection, release_id, node, description)


def _insert_description(
    connection: sqlite3.Connection,
    release_id: str,
    node: ReferenceNode,
    description: ConceptDescription,
) -> None:
    if description.normalized_text != normalize_description(description.source_text):
        raise ArtifactError("description search key does not match source text")
    _ = connection.execute(
        """INSERT INTO concept_description (source_release_id, node_ordinal, language,
        description_type, source_text, normalized_text) VALUES (?, ?, ?, ?, ?, ?)""",
        (
            release_id,
            node.ordinal,
            description.language,
            description.description_type,
            description.source_text,
            description.normalized_text,
        ),
    )


def _count(connection: sqlite3.Connection, table: str, release_id: str) -> int:
    statements = {
        "reference_node": "SELECT count(*) FROM reference_node WHERE source_release_id = ?",
        "reference_relation": "SELECT count(*) FROM reference_relation WHERE source_release_id = ?",
        "concept": "SELECT count(*) FROM concept WHERE source_release_id = ?",
        "concept_description": "SELECT count(*) FROM concept_description WHERE source_release_id = ?",
    }
    if table not in statements:
        raise ArtifactError("unknown reference table")
    row = cast(
        tuple[int],
        connection.execute(statements[table], (release_id,)).fetchone(),
    )
    return row[0]


def _validate_release(connection: sqlite3.Connection, source: SourceManifest) -> None:
    counts = (
        ("nodes", "reference_node", source.expected.nodes),
        ("relations", "reference_relation", source.expected.relations),
        ("concepts", "concept", source.expected.concepts),
        ("descriptions", "concept_description", source.expected.descriptions),
    )
    for key, table, expected in counts:
        if _count(connection, table, source.release_id) != expected:
            raise ArtifactError(f"reviewed {key} count does not match source")
    bounds = cast(
        tuple[int, int],
        connection.execute(
            "SELECT min(ordinal), max(ordinal) FROM reference_node WHERE source_release_id = ?",
            (source.release_id,),
        ).fetchone(),
    )
    if bounds != (1, source.expected.nodes):
        raise ArtifactError("source ordering is not contiguous")
    # Source containment is preorder. Strict forward edges prove acyclicity
    # without retaining the hierarchy in Python or recursively visiting it twice.
    invalid = cast(
        tuple[int] | None,
        connection.execute(
            """SELECT 1 FROM reference_relation WHERE source_release_id = ? AND
        (relation_type <> 'contains' OR parent_ordinal >= child_ordinal) LIMIT 1""",
            (source.release_id,),
        ).fetchone(),
    )
    if invalid is not None:
        raise ArtifactError("source containment violates preorder or has a cycle")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ArtifactError("unresolved reference hierarchy or concept link")


def finalize_reference(connection: sqlite3.Connection) -> dict[str, int]:
    if not connection.in_transaction:
        raise ArtifactError("reference finalization requires a build transaction")
    build_search_index(
        connection,
        reference_sql("queries/search_sources.sql"),
        reference_sql("queries/search_owners.sql"),
        reference_sql("queries/act_memberships.sql"),
    )
    from minos.store.name_index_build import build_name_indexes

    build_name_indexes(connection)
    # Planner statistics travel with the immutable bundle. Without them SQLite
    # guessed index selectivity and scanned half a table per lookup (#228).
    # ANALYZE reads the final rows only, so the bytes stay deterministic.
    _ = connection.execute("ANALYZE")
    if connection.execute("PRAGMA integrity_check").fetchone() != ("ok",):
        raise ArtifactError("reference database integrity check failed")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ArtifactError("reference foreign key check failed")
    # Identifiers come only from the fixed schema tuple, never input.
    return {
        table: cast(
            tuple[int],
            connection.execute(f"SELECT count(*) FROM {table}").fetchone(),  # nosec B608
        )[0]
        for table in TABLES
    }
