"""A bundle in another format is refused by name, never half read (#497)."""

import json
import re
import sqlite3
from argparse import Namespace
from io import BytesIO, TextIOWrapper
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from minos.cli.main import main
from minos.domain.reference import ArtifactError
from minos.http.app import create_app
from minos.ingest.reference_artifact import build_reference_artifact
from minos.store.artifact import canonical_json
from minos.store.reference import open_reference_bundle, read_artifact_manifest
from minos.store.reference_build import UnsupportedSchemaError
from scripts import deploy_validation
from tests.fixtures.grouping_interface import grouping_body
from tests.integration import test_icd9_candidate as icd9
from tests.integration import test_icd10_candidate as icd10
from tests.integration.test_conditions_receipt import reseal
from tests.integration.test_processor import (
    _Run,  # pyright: ignore[reportPrivateUsage]
)

REASON = "reference bundle has schema 13, but this version reads only schema 14"


def _labelled(bundle: Path, version: int) -> Path:
    """The bundle under the manifest of another schema; its other content is the same."""
    path = bundle / "manifest.json"
    manifest = cast(dict[str, object], json.loads(path.read_bytes()))
    _ = path.write_bytes(canonical_json(manifest | {"schema_version": version}))
    return bundle


@pytest.fixture
def previous(tmp_path: Path) -> Path:
    _, bundle = icd10._live(tmp_path)  # pyright: ignore[reportPrivateUsage]
    return _labelled(bundle, 13)


def test_a_manifest_that_names_no_format_builds_the_only_one(tmp_path: Path) -> None:
    dataset, _ = icd10._live(tmp_path)  # pyright: ignore[reportPrivateUsage]
    assert (dataset.record_storage, dataset.name_index) == (None, None)
    built = build_reference_artifact(dataset, tmp_path, tmp_path / "built")
    assert built.schema_version == 14
    assert built.row_counts["node_record"] > 0


@pytest.mark.parametrize("version", [2, 13])
def test_an_older_bundle_is_refused_by_name(previous: Path, version: int) -> None:
    reason = REASON.replace("13", str(version))
    with pytest.raises(UnsupportedSchemaError, match=f"^{re.escape(reason)}$"):
        with open_reference_bundle(_labelled(previous, version)):
            pytest.fail("a bundle of another schema was opened")


def test_the_format_is_named_before_any_other_fault(previous: Path) -> None:
    path = previous / "manifest.json"
    _ = path.write_bytes(path.read_bytes() + b"\n")
    _ = (previous / "minos.db").write_bytes(b"not a database")
    with pytest.raises(UnsupportedSchemaError):
        _ = read_artifact_manifest(previous)


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ({"schema_sha256": "0" * 64}, "incompatible reference schema checksum"),
        ({"row_counts": {"concept": 3}}, "invalid reference table counts"),
    ],
    ids=["checksum", "tables"],
)
def test_the_right_number_does_not_excuse_another_schema(
    tmp_path: Path, damage: dict[str, object], message: str
) -> None:
    _, bundle = icd10._live(tmp_path)  # pyright: ignore[reportPrivateUsage]
    path = bundle / "manifest.json"
    manifest = cast(dict[str, object], json.loads(path.read_bytes()))
    _ = path.write_bytes(canonical_json(manifest | damage))
    with pytest.raises(ArtifactError, match=f"^{message}$"):
        _ = read_artifact_manifest(bundle)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("PRAGMA user_version = 13", "incompatible reference schema version"),
        (
            "DELETE FROM schema_migration WHERE version = 14",
            "incompatible reference migration checksum",
        ),
        (
            "UPDATE build_metadata SET value = 'lexical-2' WHERE key = 'search_version'",
            "search profile conflicts with reference schema",
        ),
    ],
    ids=["number", "migrations", "search"],
)
def test_a_database_of_another_schema_is_refused_behind_a_new_manifest(
    tmp_path: Path, change: str, message: str
) -> None:
    _, bundle = icd10._live(tmp_path)  # pyright: ignore[reportPrivateUsage]
    with sqlite3.connect(bundle / "minos.db") as connection:
        _ = connection.execute(change)
    connection.close()
    reseal(bundle)
    with pytest.raises(ArtifactError, match=f"^{message}$"):
        with open_reference_bundle(bundle):
            pytest.fail("a database of another schema was opened")


def test_startup_logs_which_kind_of_bundle_it_refused(
    previous: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with pytest.raises(UnsupportedSchemaError), TestClient(create_app(previous)):
        pytest.fail("a bundle of another schema was served")
    events = [
        cast(object, json.loads(record.getMessage()))
        for record in caplog.records
        if record.name == "minos.http.startup"
    ]
    assert events == [
        {"event": "api_startup_failed", "error_class": "UnsupportedSchemaError"}
    ]


@pytest.mark.parametrize("output", [["--json"], []], ids=["json", "text"])
def test_the_command_line_names_both_formats(
    previous: Path, capsys: pytest.CaptureFixture[str], output: list[str]
) -> None:
    command = ["search", "--data", str(previous), "--system", "icd10-pl"]
    with pytest.raises(SystemExit) as stopped:
        main([*command, "--query", "E11", *output])
    printed = capsys.readouterr()
    assert (stopped.value.code, printed.out) == (3, "")
    assert REASON in printed.err
    assert str(previous) not in printed.err


@pytest.mark.parametrize(
    ("output", "printed"),
    [
        ([], f"minos: unavailable: {REASON}\n"),
        (
            ["--json"],
            '{"schema": "minos.grouping.v1", "status": "error",'
            + ' "error": {"code": "unavailable"}}\n',
        ),
    ],
    ids=["text", "json"],
)
def test_grouping_names_both_formats_and_keeps_its_json(
    previous: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    output: list[str],
    printed: str,
) -> None:
    request = TextIOWrapper(BytesIO(json.dumps(grouping_body()).encode()))
    monkeypatch.setattr("sys.stdin", request)
    with pytest.raises(SystemExit) as stopped:
        main(["group", "--data", str(previous), *output])
    assert (stopped.value.code, *capsys.readouterr()) == (3, "", printed)


@pytest.mark.parametrize(
    ("command", "printed"),
    [
        (["group"], "minos: unavailable\n"),
        (
            ["search", "--system", "icd10-pl", "--query", "E11"],
            "minos: Reference data could not be verified, built or read.\n",
        ),
    ],
    ids=["group", "search"],
)
def test_any_other_fault_is_printed_without_its_details(
    previous: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: list[str],
    printed: str,
) -> None:
    (previous / "manifest.json").unlink()
    request = TextIOWrapper(BytesIO(json.dumps(grouping_body()).encode()))
    monkeypatch.setattr("sys.stdin", request)
    with pytest.raises(SystemExit) as stopped:
        main([*command, "--data", str(previous)])
    assert (stopped.value.code, *capsys.readouterr()) == (3, "", printed)


def test_a_candidate_is_not_built_beside_an_older_live_bundle(
    tmp_path: Path, previous: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    product = icd10._CHANGED  # pyright: ignore[reportPrivateUsage]
    info = icd10._basic_info(product)  # pyright: ignore[reportPrivateUsage]
    policy = tmp_path / "policy.json"
    _ = policy.write_text(
        icd10._policy().model_dump_json()  # pyright: ignore[reportPrivateUsage]
    )
    archive = icd10._archive  # pyright: ignore[reportPrivateUsage]
    options = {
        "--live-bundle": previous,
        "--archive-root": tmp_path,
        "--product-sha256": archive(tmp_path, product),
        "--basic-info-sha256": archive(tmp_path, json.dumps(info).encode()),
        "--fetched-at": "2025-12-02T08:00:00Z",
        "--policy": policy,
        "--work": tmp_path / "work",
    }
    with pytest.raises(SystemExit) as stopped:
        main(
            ["data", "candidate-icd10"]
            + [str(part) for option in options.items() for part in option]
        )
    printed = capsys.readouterr()
    assert (stopped.value.code, printed.out) == (3, "")
    assert REASON in printed.err


def test_the_processor_reports_an_older_live_bundle_apart_from_a_broken_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, bundle = icd9._live(tmp_path)  # pyright: ignore[reportPrivateUsage]
    run = _Run(tmp_path, _labelled(bundle, 13))
    assert run(capsys) == (1, {"version": 1, "failed": "live_schema"})
    _ = (bundle / "manifest.json").write_text("{}")
    assert run(capsys) == (1, {"version": 1, "failed": "live_bundle"})
    assert run.pushes == [
        ("down", "failed: live_schema"),
        ("down", "failed: live_bundle"),
    ]


def test_a_release_with_an_older_bundle_is_refused_before_the_host(
    previous: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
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
        cast(object, Namespace(revision="a" * 40, run_id=1, bundle=previous)),
    )
    with pytest.raises(
        deploy_validation.DeployError, match=f"^bundle manifest is refused: {REASON}$"
    ):
        _ = deploy_validation.plan(arguments)
