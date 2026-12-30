"""The build's conditions receipt and the checks it may and may not replace (#477).

``DECIDING`` names every module whose code or constants decide what the full
check answers; the pinned digest covers exactly those.
"""

import ast
import hashlib
import json
import sqlite3
import sys
from argparse import Namespace
from collections.abc import Iterator
from pathlib import Path
from types import FrameType
from typing import cast

import pytest
from fastapi.testclient import TestClient

from minos.domain.reference import ArtifactError
from minos.http.app import create_app
from minos.ingest import reference_artifact
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store import (
    conditions_receipt,
    jgp_conditions_build,
    reference,
    reference_build,
)
from minos.store.artifact import canonical_json, file_identity
from minos.store.reference import (
    conditions_check,
    open_reference_bundle,
    read_artifact_manifest,
)
from scripts import deploy_validation
from tests.integration.test_jgp_api import lineage_bundle
from tests.integration.test_jgp_condition_consumers import consumer_bundle
from tests.integration.test_jgp_conditions_reference import conditions_manifest

SOURCE = Path(__file__).parents[2] / "src"
CHECK = "minos.store.jgp_conditions_build"

DECIDING = frozenset(
    {
        CHECK,
        "minos.domain.jgp_conditions",
        "minos.domain.jgp_conditions_validation",
        "minos.domain.reference",
        "minos.ingest.jgp_catalog",
        "minos.ingest.jgp_condition_phrases",
        "minos.ingest.jgp_conditions",
        "minos.ingest.jgp_conditions_codec",
        "minos.ingest.jgp_conditions_manifest",
        "minos.ingest.manifest_types",
        "minos.ingest.reference_manifest",
        "minos.store.artifact",
        "minos.store.jgp_conditions_catalog",
    }
)
# Why: these only parse sources or validate the manifest, which has its own digest.
NOT_DECIDING = frozenset(
    {
        "minos.domain",
        "minos.domain.jgp_catalog",
        "minos.domain.jgp_modifiers",
        "minos.domain.jgp_ruleset",
        "minos.domain.normalization",
        "minos.domain.search",
        "minos.ingest.archive_source",
        "minos.ingest.grouping_dictionaries_manifest",
        "minos.ingest.icd11_maps_manifest",
        "minos.ingest.jgp_catalog_layout",
        "minos.ingest.jgp_catalog_manifest",
        "minos.ingest.jgp_modifier_binding_manifest",
        "minos.ingest.jgp_modifiers_manifest",
        "minos.ingest.jgp_statistics_manifest",
        "minos.ingest.komunikat_manifest",
        "minos.ingest.product_catalogs_manifest",
        "minos.ingest.search_synonyms",
        "minos.ingest.workbook_archive",
    }
)

WRONG_CONDITIONS = """UPDATE evidence_text SET source_text='unreviewed magic' WHERE id IN
    (SELECT text_id FROM evidence_record WHERE category='label' AND context='A01')"""
NO_RECEIPT = "DELETE FROM build_metadata WHERE key='conditions_check'"
UNTRUSTED = ("absent", "other_validator", "other_dataset")


def reseal(bundle: Path, *statements: str) -> None:
    """Change the database, then recompute the checksums as a careful editor would."""
    with sqlite3.connect(bundle / "minos.db") as connection:
        for statement in statements:
            assert connection.execute(statement).rowcount > 0
    connection.close()
    checksum, size = file_identity(bundle / "minos.db")
    changed = read_artifact_manifest(bundle).model_copy(
        update={"database_sha256": checksum, "database_size_bytes": size}
    )
    _ = (bundle / "manifest.json").write_bytes(canonical_json(changed))


@pytest.fixture(autouse=True)
def fresh_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """No earlier test may have checked these bundles already."""
    monkeypatch.setattr(reference, "_VALIDATED_CONDITIONS", {})


@pytest.fixture
def full_checks(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Every full check of the test, counted without replacing it."""
    calls: list[str] = []
    real = jgp_conditions_build.validate_conditions_bindings

    def counted(connection: sqlite3.Connection, dataset: DatasetManifest) -> None:
        calls.append("full")
        real(connection, dataset)

    monkeypatch.setattr(jgp_conditions_build, "validate_conditions_bindings", counted)
    return calls


def _bundle(root: Path) -> Path:
    bundle = root / "bundle"
    _ = build_reference_artifact(conditions_manifest(root), root, bundle)
    return bundle


def _untrusted(root: Path, receipt: str, *statements: str) -> Path:
    """A bundle whose receipt does not vouch for it, changed by the statements."""
    with pytest.MonkeyPatch.context() as patch:
        if receipt == "other_validator":
            patch.setattr(conditions_receipt, "CONDITIONS_VALIDATOR_SHA256", "a" * 64)
        bundle = _bundle(root)
    if receipt == "absent":
        statements = (NO_RECEIPT, *statements)
    elif receipt == "other_dataset":
        other = root / "other"
        _ = build_reference_artifact(
            conditions_manifest(root, original=True), root, other
        )
        statements = (
            f"UPDATE build_metadata SET value='{_stored_receipt(other)}'"  # nosec B608 - fixed test SQL
            + " WHERE key='conditions_check'",
            *statements,
        )
    if statements:
        reseal(bundle, *statements)
    return bundle


def _stored_receipt(bundle: Path) -> str:
    with open_reference_bundle(bundle) as (connection, _):
        [value] = cast(
            tuple[str],
            connection.execute(
                "SELECT value FROM build_metadata WHERE key='conditions_check'"
            ).fetchone(),
        )
    return value


def _startup(bundle: Path, caplog: pytest.LogCaptureFixture) -> object:
    caplog.clear()
    with caplog.at_level("INFO", logger="minos.http.startup"):
        with TestClient(create_app(bundle, pool_capacity=2)):
            pass
    [event] = [
        cast(dict[str, object], json.loads(record.getMessage()))
        for record in caplog.records
        if record.name == "minos.http.startup"
    ]
    assert event["event"] == "api_startup"
    return event["conditions_check"]


def test_startup_trusts_a_matching_receipt_instead_of_checking_again(
    tmp_path: Path, full_checks: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    bundle = _bundle(tmp_path)
    assert full_checks == ["full"]

    assert _startup(bundle, caplog) == "receipt"
    assert full_checks == ["full"]


@pytest.mark.parametrize("receipt", UNTRUSTED)
def test_startup_without_a_matching_receipt_runs_the_full_check_once(
    tmp_path: Path,
    full_checks: list[str],
    caplog: pytest.LogCaptureFixture,
    receipt: str,
) -> None:
    bundle = _untrusted(tmp_path, receipt)
    full_checks.clear()

    assert _startup(bundle, caplog) == "full"
    assert full_checks == ["full"]


@pytest.mark.parametrize("receipt", UNTRUSTED)
def test_wrong_conditions_without_a_matching_receipt_are_refused(
    tmp_path: Path, receipt: str
) -> None:
    bundle = _untrusted(tmp_path, receipt, WRONG_CONDITIONS)

    with pytest.raises(ArtifactError, match="structure is invalid"):
        with open_reference_bundle(bundle):
            pass


def test_a_bundle_without_conditions_has_a_receipt_too(
    tmp_path: Path, full_checks: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    bundle = lineage_bundle(tmp_path)
    assert full_checks == ["full"]

    assert _startup(bundle, caplog) == "receipt"
    assert full_checks == ["full"]


@pytest.mark.parametrize("receipt", ["matching", "absent"])
def test_a_database_changed_after_the_build_is_refused_by_its_digest(
    tmp_path: Path, receipt: str
) -> None:
    bundle = _bundle(tmp_path)
    if receipt == "absent":
        reseal(bundle, NO_RECEIPT)
    with sqlite3.connect(bundle / "minos.db") as connection:
        _ = connection.execute(WRONG_CONDITIONS)
    connection.close()

    with pytest.raises(ArtifactError, match="checksum or byte count"):
        with open_reference_bundle(bundle):
            pass


def test_the_forced_check_ignores_a_receipt_this_process_already_trusted(
    tmp_path: Path, full_checks: list[str]
) -> None:
    bundle = _bundle(tmp_path)
    reseal(bundle, WRONG_CONDITIONS)
    with open_reference_bundle(bundle) as (_, manifest):
        assert conditions_check(manifest) == "receipt"
    full_checks.clear()

    # Why: twice, since a failed check must not be remembered as passed.
    for _ in range(2):
        with pytest.raises(ArtifactError, match="structure is invalid"):
            with open_reference_bundle(bundle, full_conditions_check=True):
                pass
    assert full_checks == ["full", "full"]


def test_the_build_checks_the_finished_rows_before_it_writes_a_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = reference_build.finalize_reference

    def altered(connection: sqlite3.Connection) -> dict[str, int]:
        counts = real(connection)
        _ = connection.execute(WRONG_CONDITIONS)
        return counts

    monkeypatch.setattr(reference_artifact, "finalize_reference", altered)

    with pytest.raises(ArtifactError, match="structure is invalid"):
        _ = _bundle(tmp_path)
    assert not (tmp_path / "bundle").exists()


def test_deploy_plan_refuses_wrong_conditions_behind_a_valid_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle(tmp_path)
    reseal(bundle, WRONG_CONDITIONS)

    def release(_revision: str, _run_id: int) -> None:
        return None

    def on_main(revision: str) -> list[str]:
        return [revision]

    def host() -> None:
        raise AssertionError("a refused bundle must not reach the host")

    monkeypatch.setattr(deploy_validation, "reviewed_source", on_main)
    monkeypatch.setattr(deploy_validation, "resolve_release", release)
    monkeypatch.setattr(deploy_validation, "Host", host)
    arguments = cast(
        deploy_validation.Arguments,
        cast(object, Namespace(revision="a" * 40, run_id=1, bundle=bundle)),
    )

    with pytest.raises(deploy_validation.DeployError, match="structure is invalid"):
        _ = deploy_validation.plan(arguments)


def _path(module: str) -> Path | None:
    path = SOURCE.joinpath(*module.split("."))
    for candidate in (path.with_suffix(".py"), path / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _imports(module: str) -> Iterator[str]:
    path = _path(module)
    assert path is not None
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            assert node.level == 0
            names = [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
        for name in names:
            if name.split(".")[0] == "minos" and _path(name) is not None:
                yield name


def test_every_module_the_check_can_reach_is_classified() -> None:
    reached: set[str] = set()
    pending = [CHECK]
    while pending:
        module = pending.pop()
        if module not in reached:
            reached.add(module)
            pending.extend(_imports(module))

    assert reached == DECIDING | NOT_DECIDING
    assert not DECIDING & NOT_DECIDING


def test_the_check_runs_no_code_outside_the_deciding_modules(tmp_path: Path) -> None:
    ran: set[str] = set()

    def record(frame: FrameType, event: str, _argument: object) -> None:
        if event == "call":
            ran.add(cast(str, frame.f_globals.get("__name__", "")))

    bundle = consumer_bundle(tmp_path)
    with open_reference_bundle(bundle, full_conditions_check=True) as opened:
        connection, manifest = opened
        sys.setprofile(record)
        try:
            jgp_conditions_build.validate_conditions_bindings(
                connection, manifest.dataset
            )
        finally:
            sys.setprofile(None)

    executed = {name for name in ran if name.split(".")[0] == "minos"}
    assert CHECK in executed
    assert executed <= DECIDING


def test_the_pinned_digest_covers_the_deciding_modules() -> None:
    digest = hashlib.sha256()
    for module in sorted(DECIDING):
        path = _path(module)
        assert path is not None
        digest.update(f"{module}\n{file_identity(path)[0]}\n".encode())

    assert digest.hexdigest() == conditions_receipt.CONDITIONS_VALIDATOR_SHA256, (
        "code that decides the conditions check changed: set "
        "CONDITIONS_VALIDATOR_SHA256 to the first digest"
    )
