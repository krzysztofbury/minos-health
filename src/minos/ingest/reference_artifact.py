"""Build a complete local bundle from reviewed content-addressed archive bytes."""

import hashlib
import os
import platform
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, cast

from minos.domain.reference import ArtifactError, SourceError
from minos.ingest.archive_source import verified_source as verified_source
from minos.ingest.icd9 import parse_icd9_xml
from minos.ingest.icd10 import ReferenceEvent, parse_icd10
from minos.ingest.reference_manifest import DatasetManifest, SourceManifest
from minos.store.artifact import (
    ARTIFACT_MANIFEST_NAME,
    DATABASE_NAME,
    MAX_DATABASE_BYTES,
    MAX_MANIFEST_BYTES,
    REVIEW_SUMMARY_NAME,
    ArtifactManifest,
    canonical_json,
    file_identity,
)
from minos.store.reference_build import (
    finalize_reference,
    import_release,
    initialize_reference,
    schema_checksum,
    schema_version_for,
)


def build_reference_artifact(
    manifest: DatasetManifest,
    archive_root: Path,
    output: Path,
    *,
    previous_bundle: Path | None = None,
) -> ArtifactManifest:
    """Publish a fresh directory containing a validated DB and checksum manifest.

    No output is overwritten. A complete nonempty bundle is renamed only after
    all work succeeds. Concurrent publication to the same output is unsupported;
    an existing valid bundle also prevents directory replacement at rename time.
    """
    if output.exists() or output.is_symlink():
        raise ArtifactError("reference output already exists")
    try:
        manifest.validate_characteristics()
    except ValueError as error:
        raise SourceError(
            "characteristics manifest or supersession is incompatible"
        ) from error
    for source in manifest.sources:
        if (source.system, source.origin) not in (
            ("icd10-pl", "rsk"),
            ("icd9-pl", "czs"),
            ("icd9-pl", "nfz-workbook"),
            ("icd11-pl", "rsk"),
        ):
            raise SourceError("unsupported source adapter")
    try:
        with tempfile.TemporaryDirectory(
            prefix=".minos-reference-", dir=output.parent
        ) as temporary:
            candidate = Path(temporary)
            database_path = candidate / DATABASE_NAME
            counts, options = _build_database(database_path, manifest, archive_root)
            database_path.chmod(0o600)
            checksum, size_bytes = file_identity(database_path)
            summary = _review_summary(manifest, counts, previous_bundle, database_path)
            _write_synced(candidate / REVIEW_SUMMARY_NAME, summary)
            result = ArtifactManifest(
                schema_version=schema_version_for(manifest),
                database_sha256=checksum,
                database_size_bytes=size_bytes,
                schema_sha256=schema_checksum(schema_version_for(manifest)),
                review_summary_sha256=hashlib.sha256(summary).hexdigest(),
                dataset=manifest,
                row_counts=counts,
                python_version=platform.python_version(),
                sqlite_version=sqlite3.sqlite_version,
                sqlite_compile_options=options,
                built_at=datetime.now(UTC),
            )
            _write_synced(candidate / ARTIFACT_MANIFEST_NAME, canonical_json(result))
            with database_path.open("rb") as database:
                os.fsync(database.fileno())
            # Existing nonempty directories cannot be replaced by os.rename.
            if output.exists() or output.is_symlink():
                raise ArtifactError("reference output appeared during construction")
            os.rename(candidate, output)
            return result
    except sqlite3.Error as error:
        raise ArtifactError("reference database construction failed") from error
    except OSError as error:
        raise ArtifactError(
            "reference bundle construction or publication failed"
        ) from error


def _build_database(
    database: Path,
    manifest: DatasetManifest,
    archive_root: Path,
) -> tuple[dict[str, int], tuple[str, ...]]:
    connection = sqlite3.connect(database, autocommit=True)
    try:
        _ = connection.execute("PRAGMA foreign_keys = ON")
        _ = connection.execute("PRAGMA journal_mode = DELETE")
        _ = connection.execute("PRAGMA synchronous = FULL")
        _ = connection.execute("PRAGMA page_size = 4096")
        _ = connection.execute(f"PRAGMA max_page_count = {MAX_DATABASE_BYTES // 4096}")
        _ = connection.execute("PRAGMA cache_size = -8192")
        _ = connection.execute("PRAGMA mmap_size = 0")
        _ = connection.execute("PRAGMA temp_store = FILE")
        options = tuple(
            row[0]
            for row in cast(
                list[tuple[str]],
                connection.execute("PRAGMA compile_options").fetchall(),
            )
        )
        _ = connection.execute("BEGIN IMMEDIATE")
        initialize_reference(connection, manifest)
        if manifest.record_storage is None:
            for source in sorted(manifest.sources, key=lambda item: item.release_id):
                with verified_source(
                    archive_root, source, staging_directory=database.parent
                ) as snapshot:
                    import_release(connection, source, _source_events(snapshot, source))
        else:
            _import_shared(connection, manifest, archive_root, database.parent)
        from minos.store.komunikat_build import import_komunikat

        for komunikat in sorted(manifest.komunikaty, key=lambda item: item.release_id):
            import_komunikat(connection, komunikat, archive_root, database.parent)
        from minos.store.jgp_catalog_build import (
            import_catalog,
            record_catalog_knowledge,
        )
        from minos.store.shared_conditions import (
            known_conditions,
            sharing_catalog,
            sharing_conditions,
            sharing_modifiers,
        )
        from minos.store.shared_figures import sharing_maps, sharing_statistics

        shares = manifest.record_storage is not None
        # Publication order inserts every superseded release before its successor.
        for catalog in sorted(
            manifest.catalogs, key=lambda item: (item.published_on, item.release_id)
        ):
            with sharing_catalog(connection) if shares else nullcontext():
                import_catalog(connection, catalog, archive_root, database.parent)
        record_catalog_knowledge(connection, manifest)
        from minos.store.jgp_conditions_build import (
            import_characteristics,
            record_conditions_knowledge,
        )

        with known_conditions(connection) if shares else nullcontext():
            for item in sorted(
                manifest.characteristics,
                key=lambda item: (item.published_on, item.release_id),
            ):
                with sharing_conditions(connection) if shares else nullcontext():
                    import_characteristics(
                        connection, item, archive_root, database.parent
                    )
        if manifest.characteristics:
            record_conditions_knowledge(connection, manifest)
        from minos.store.jgp_modifiers_build import (
            import_modifiers,
            record_modifier_candidates,
        )

        for modifier in sorted(manifest.modifiers, key=lambda item: item.release_id):
            with sharing_modifiers(connection) if shares else nullcontext():
                import_modifiers(connection, modifier, archive_root, database.parent)
        if manifest.modifiers:
            record_modifier_candidates(connection, manifest)
        if manifest.modifier_bindings:
            from minos.store.jgp_modifier_binding import import_modifier_bindings

            import_modifier_bindings(
                connection, manifest, archive_root, database.parent
            )
        if manifest.search_profile is not None:
            from minos.store.search_synonyms import (
                import_search_synonyms,
                validate_search_synonyms,
            )

            import_search_synonyms(connection, manifest.search_synonyms)
            if not shares:
                validate_search_synonyms(connection, manifest.search_synonyms)
        if manifest.product_catalogs:
            from minos.store.product_catalogs import import_product_catalogs

            import_product_catalogs(
                connection, manifest.product_catalogs, archive_root, database.parent
            )
        if manifest.jgp_statistics is not None:
            from minos.store.jgp_statistics import import_jgp_statistics

            with sharing_statistics(connection) if shares else nullcontext():
                import_jgp_statistics(
                    connection, manifest.jgp_statistics, archive_root, database.parent
                )
        if manifest.icd11_maps is not None:
            from minos.store.icd11_maps import import_icd11_maps

            with sharing_maps(connection) if shares else nullcontext():
                import_icd11_maps(
                    connection, manifest.icd11_maps, archive_root, database.parent
                )
        if manifest.grouping_dictionaries is not None:
            from minos.store.grouping_dictionaries import import_grouping_dictionaries

            import_grouping_dictionaries(
                connection,
                manifest.grouping_dictionaries,
                archive_root,
                database.parent,
            )
        counts = finalize_reference(connection)
        if manifest.record_storage is not None:
            from minos.store.shared_records import validate_shared_records

            validate_shared_records(connection, manifest)
            if manifest.search_profile is not None:
                from minos.store.search_synonyms import validate_search_synonyms

                # Why: a shared description's search key exists only once the search index does.
                validate_search_synonyms(connection, manifest.search_synonyms)
        if schema_version_for(manifest) >= 5:
            from minos.store.conditions_receipt import record_conditions_receipt
            from minos.store.jgp_conditions_build import validate_conditions_bindings

            # Why: importers check each release before the later rows exist.
            validate_conditions_bindings(connection, manifest)
            record_conditions_receipt(connection, manifest)
        _ = connection.execute("COMMIT")
        if shares:
            _pack(connection, database)
        return counts, options
    finally:
        try:
            if connection.in_transaction:
                _ = connection.execute("ROLLBACK")
        finally:
            connection.close()


def _pack(connection: sqlite3.Connection, database: Path) -> None:
    """Replace the built file by one whose pages are full: rows arrive out of key order."""
    packed = database.with_name(f"{database.name}.packed")
    _ = connection.execute("VACUUM INTO ?", (str(packed),))
    with closing(sqlite3.connect(packed, autocommit=True)) as copy:
        if copy.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ArtifactError("packed reference database integrity check failed")
    os.replace(packed, database)


def _import_shared(
    connection: sqlite3.Connection,
    manifest: DatasetManifest,
    archive_root: Path,
    staging: Path,
) -> None:
    """Oldest release of each line first: a record starts and ends in that order."""
    from minos.store.shared_records import (
        begin_sharing,
        end_sharing,
        share_release,
        stage_release,
    )

    begin_sharing(connection)
    for line, releases in enumerate(manifest.release_lines(), 1):
        for version, source in enumerate(releases, 1):
            stage_release(connection)
            with verified_source(
                archive_root, source, staging_directory=staging
            ) as snapshot:
                import_release(connection, source, _source_events(snapshot, source))
            share_release(connection, source.release_id, line, version)
    end_sharing(connection)


def _source_events(
    snapshot: BinaryIO, source: SourceManifest
) -> Iterator[ReferenceEvent]:
    if (source.system, source.origin) == ("icd10-pl", "rsk"):
        return parse_icd10(snapshot)
    if (source.system, source.origin) == ("icd9-pl", "czs"):
        return parse_icd9_xml(snapshot, source)
    if (source.system, source.origin) == ("icd9-pl", "nfz-workbook"):
        from minos.ingest.icd9_workbook import parse_icd9_workbook

        return parse_icd9_workbook(snapshot, source)
    if (source.system, source.origin) == ("icd11-pl", "rsk"):
        from minos.ingest.icd11 import parse_icd11

        return parse_icd11(snapshot)
    raise SourceError("unsupported source adapter")


def _review_summary(
    manifest: DatasetManifest,
    counts: dict[str, int],
    previous_bundle: Path | None,
    database_path: Path,
) -> bytes:
    from minos.store.reference import open_reference_connection, read_artifact_manifest

    previous: ArtifactManifest | None = None
    if previous_bundle is not None:
        with open_reference_connection(previous_bundle):
            previous = read_artifact_manifest(previous_bundle)
    lines = [
        "Minos reference artifact review",
        "",
        "Count/provenance summary only, not a semantic or legal applicability diff.",
        "Source containment is not is_a or billability.",
        "Dotted suffixes use explicit parent context; markers remain in source fields.",
        "Numeric modifiers and uncoded text are preserved, not invented diagnosis codes.",
        "",
    ]
    if previous is None:
        lines.append("Initial build; no previous artifact selected.")
    else:
        lines.append(f"Previous database SHA-256: {previous.database_sha256}")
    for table, count in sorted(counts.items()):
        old_count = previous.row_counts.get(table, 0) if previous else 0
        lines.append(f"{table}: {old_count} -> {count} ({count - old_count:+d})")
    lines.append("")
    for source in sorted(manifest.sources, key=lambda item: item.release_id):
        lines.append(
            f"Source: {source.system} / {source.release_id} / {source.source_version}"
        )
        lines.append(f"Pinned bytes: {source.sha256} / {source.size_bytes}")
        lines.append(f"License: {source.license}")
        lines.extend(f"Notice: {notice}" for notice in source.notices)
    from minos.ingest.reference_reconciliation import (
        conditions_reconciliation_lines,
        reconciliation_lines,
    )

    lines.extend(reconciliation_lines(database_path, manifest))
    lines.extend(conditions_reconciliation_lines(database_path, manifest))
    from minos.store.jgp_modifiers import modifier_reconciliation_lines

    lines.extend(modifier_reconciliation_lines(database_path, manifest))
    for item in manifest.komunikaty:
        lines.append(
            f"Algorithm evidence: {item.release_id} / {item.algorithm_version}"
        )
        lines.append(
            "Reference-only code correspondence; not service-date ruleset pairing."
        )
        lines.append(f"Canonical ICD-9 reference: {item.icd9_release_id}")
        lines.extend(
            f"Additional ICD-9 reference: {release}"
            for release in item.additional_icd9_release_ids
        )
        for label, file in (
            ("algorithm", item.algorithm),
            ("ranks", item.ranks),
            ("specialties", item.specialties),
        ):
            lines.append(f"Pinned {label}: {file.sha256} / {file.size_bytes}")
    for catalog in manifest.catalogs:
        identity = (catalog.release_id, catalog.act_number, catalog.baw_document_id)
        lines.append("JGP catalog: {} / {} / BAW {}".format(*identity))
        lines.append("Catalog base points without modifiers; no service-date binding.")
        lines.append(
            f"Pinned workbook: {catalog.workbook.sha256} / {catalog.workbook.size_bytes}"
        )
        for name, sheet in sorted(catalog.sheets.items()):
            reviewed = (sheet.expected_groups, sheet.expected_repeated_codes)
            lines.append(
                "Catalog {}: {}, {} groups, {} repeated codes".format(
                    name, sheet.layout, *reviewed
                )
            )
    for characteristic in manifest.characteristics:
        lines.append(
            f"Characteristics: {characteristic.release_id} / {characteristic.act_number} / BAW {characteristic.baw_document_id}"
        )
        lines.append(
            f"Pinned attachment 9: {characteristic.workbook.sha256} / {characteristic.workbook.size_bytes}"
        )
        lines.append(
            "NFZ-local identities, separate exact dictionary correspondence. Not an executable ruleset."
        )
        lines.append(
            f"Publisher: {characteristic.publisher}; license: {characteristic.license}"
        )
        lines.extend(f"Notice: {notice}" for notice in characteristic.notices)
        lines.append(
            f"Exact reference pins: {characteristic.icd9_release_id}, {characteristic.icd10_release_id}; catalog: {characteristic.catalog_release_id}"
        )
        lines.append(
            f"Applicability: {characteristic.valid_from} through {characteristic.valid_to}; published {characteristic.published_on}"
        )
        for context, expected in sorted(characteristic.sheets.items()):
            lines.append(f"Characteristics {context}: {expected.model_dump_json()}")
    if manifest.characteristics:
        lines.append(
            f"Characteristics knowledge horizon: {manifest.characteristics_knowledge_as_of}; {manifest.characteristics_knowledge_evidence}"
        )
    if manifest.icd11_maps is not None:
        lines.append(f"WHO ICD-10/ICD-11 maps: {manifest.icd11_maps.release_id}")
        lines.extend(
            f"Pinned {item.kind}: {item.sha256} / {item.size_bytes} / {item.expected_rows} rows"
            for item in manifest.icd11_maps.files
        )
    if manifest.jgp_statistics is not None:
        lines.append(f"NFZ monthly JGP reports: {manifest.jgp_statistics.release_id}")
        lines.extend(
            f"Pinned report {item.month}: {item.sha256} / {item.size_bytes} / "
            + f"{item.group_rows} group rows / {item.section_rows} section rows"
            for item in manifest.jgp_statistics.reports
        )
    from minos.ingest.search_synonyms import dictionary_notice

    notice = dictionary_notice(manifest.search_synonyms)
    if notice:
        lines.extend(("", "Reviewed dictionary source licence:", notice))
    return ("\n".join(lines) + "\n").encode()


def _write_synced(path: Path, content: bytes) -> None:
    if len(content) > MAX_MANIFEST_BYTES:
        raise ArtifactError("reference manifest exceeds size limit")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as target:
        if target.write(content) != len(content):
            raise ArtifactError("reference manifest write was incomplete")
        target.flush()
        os.fsync(target.fileno())
