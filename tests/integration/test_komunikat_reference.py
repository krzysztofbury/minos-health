import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import TypedDict, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from minos.domain.jgp_ruleset import today_in_poland
from minos.domain.reference import ArtifactError, SourceError
from minos.domain.search import SearchRequest, prepare_query
from minos.http.app import create_app
from minos.ingest.reference_artifact import build_reference_artifact
from minos.ingest.reference_manifest import DatasetManifest
from minos.store.artifact import canonical_json
from minos.store.komunikat import page_rank_sample, procedure_rank_evidence
from minos.store.reference import open_reference_bundle
from minos.store.release_diff import compare_bundles
from minos.store.search import search_reference
from tests.fixtures.icd9_xml import XML
from tests.fixtures.komunikat import stage_komunikat
from tests.integration.test_canonical_reference import canonical_manifest


class MutableDataset(TypedDict):
    komunikaty: list[dict[str, object]]


class MutableArtifact(TypedDict):
    dataset: MutableDataset


def rank_manifest(root: Path) -> DatasetManifest:
    base = canonical_manifest(root)
    evidence = stage_komunikat(root, base.sources[1].release_id)
    data = base.model_dump(mode="json")
    data["komunikaty"] = [evidence.model_dump(mode="json")]
    return DatasetManifest.model_validate_json(json.dumps(data))


def test_real_build_query_api_page_and_cli_keep_ranks_separate_from_catalog(
    tmp_path: Path,
) -> None:
    manifest = rank_manifest(tmp_path)
    bundle = tmp_path / "bundle"
    built = build_reference_artifact(manifest, tmp_path, bundle)
    assert built.schema_version == 3
    assert built.row_counts["procedure_rank"] == 4
    assert built.row_counts["department_specialty"] == 3
    selected = manifest.sources[1].release_id
    with open_reference_bundle(bundle) as (connection, _):
        rank = procedure_rank_evidence(connection, manifest, selected, "A01")
        assert rank["rank"] == 4
        assert rank["grouper_type"] == "SZP"
        assert rank["source_title"] == "  Synthetic rank title  "
        assert rank["ruleset_binding"] == "not_bound"
        assert rank["first_reporting_month"] == "2026-01"
        assert rank["pairing"] == "reference-only"
        assert (
            procedure_rank_evidence(connection, manifest, selected, "00.00001")["rank"]
            == 0
        )
        missing = procedure_rank_evidence(connection, manifest, selected, "A")
        assert missing["status"] == "not_listed" and missing["rank"] is None
        hit = search_reference(
            connection, SearchRequest("icd9-pl", prepare_query("A01"))
        ).hits[0]
        assert hit.label == "  Badanie moczu  "
        assert not search_reference(
            connection, SearchRequest("icd9-pl", prepare_query("05.01"))
        ).hits
        assert connection.execute(
            "SELECT code,service_codes FROM department_specialty WHERE grouper_type='SZP'"
        ).fetchall() == [("0010", "4")]
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            _ = connection.execute("DELETE FROM procedure_rank")
    with TestClient(create_app(bundle)) as client:
        response = client.get(f"/api/v1/procedure-ranks/{selected}/A01")
        assert response.status_code == 200
        assert response.json()["evidence"]["rank"] == 4
        assert (
            response.json()["evidence"]["rank_source"]["sha256"]
            == manifest.komunikaty[0].ranks.sha256
        )
        page = client.get("/slowniki/icd-9/A01")
        assert page.status_code == 200
        assert "Ranga 4" in page.text and "Badanie moczu" in page.text
        assert "nie dobór rulesetu dla daty świadczenia" in page.text
        assert "Pierwszy okres sprawozdawczy wersji" in page.text
        assert 'href="/slowniki/icd-9#kod=A01"' in page.text
        assert 'href="/site.css"' in page.text
        assert "Ranga 0" in client.get("/slowniki/icd-9/00.00001").text
        assert "Nie oznacza to rangi 0" in client.get("/slowniki/icd-9/A").text
        assert "procedure-rank" not in client.get("/slowniki/icd-10/E11.0").text
        assert (
            client.get(f"/api/v1/procedure-ranks/{selected}/05.01").status_code == 404
        )
        assert (
            client.get(
                f"/api/v1/procedure-ranks/{selected}/A01?query=private"
            ).status_code
            == 400
        )
    source = tmp_path / "dataset.json"
    _ = source.write_bytes(canonical_json(manifest))
    output = subprocess.run(
        [
            sys.executable,
            "-m",
            "minos",
            "data",
            "build",
            "--manifest",
            str(source),
            "--archive-root",
            str(tmp_path),
            "--output",
            str(tmp_path / "cli-bundle"),
            "--json",
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert json.loads(output.stdout)["row_counts"]["procedure_rank"] == 4
    repeated = build_reference_artifact(manifest, tmp_path, tmp_path / "repeat")
    assert repeated.database_sha256 == built.database_sha256


def test_schema_two_bundles_stay_readable_and_rank_evidence_is_explicitly_absent(
    tmp_path: Path,
) -> None:
    manifest = canonical_manifest(tmp_path)
    assert "komunikaty" not in manifest.model_dump(mode="json")
    bundle = tmp_path / "legacy"
    built = build_reference_artifact(manifest, tmp_path, bundle)
    assert built.schema_version == 2
    with open_reference_bundle(bundle) as (connection, _):
        assert procedure_rank_evidence(
            connection, manifest, manifest.sources[1].release_id, "A01"
        ) == {
            "code": "A01",
            "icd9_release_id": manifest.sources[1].release_id,
            "grouper_type": "SZP",
            "rank": None,
            "status": "not_selected",
            "ruleset_binding": "not_bound",
        }
    with TestClient(create_app(bundle)) as client:
        assert "Nie wybrano wykazu rang" in client.get("/slowniki/icd-9/A01").text


def test_corrupt_companion_leaves_no_publishable_bundle(tmp_path: Path) -> None:
    manifest = rank_manifest(tmp_path)
    digest = manifest.komunikaty[0].ranks.sha256
    _ = (tmp_path / "blobs/sha256" / digest).write_bytes(b"corrupt")
    with pytest.raises(SourceError, match="byte count"):
        _ = build_reference_artifact(manifest, tmp_path, tmp_path / "failed")
    assert not (tmp_path / "failed").exists()


def test_komunikat_manifest_and_database_correspondence_fail_closed(
    tmp_path: Path,
) -> None:
    manifest = rank_manifest(tmp_path)
    bundle = tmp_path / "bundle"
    _ = build_reference_artifact(manifest, tmp_path, bundle)
    manifest_file = bundle / "manifest.json"
    value = cast(MutableArtifact, json.loads(manifest_file.read_bytes()))
    value["dataset"]["komunikaty"][0]["algorithm_version"] = "2.1.2026"
    _ = manifest_file.write_bytes(
        canonical_json(cast(dict[str, object], cast(object, value)))
    )
    with pytest.raises(ArtifactError, match="komunikat source policy"):
        with open_reference_bundle(bundle):
            pass


def test_binding_cannot_select_supporting_workbook_or_duplicate_catalog_correspondence(
    tmp_path: Path,
) -> None:
    manifest = rank_manifest(tmp_path)
    for target in (
        manifest.sources[0].release_id,
        manifest.sources[2].release_id,
        "missing-catalog",
    ):
        value = manifest.model_dump(mode="json")
        value["komunikaty"][0]["icd9_release_id"] = target
        with pytest.raises(ValidationError, match="canonical CZS"):
            _ = DatasetManifest.model_validate_json(json.dumps(value))
    duplicated = cast(MutableDataset, cast(object, manifest.model_dump(mode="json")))
    second = dict(duplicated["komunikaty"][0])
    second["release_id"] = "second-komunikat"
    duplicated["komunikaty"].append(second)
    with pytest.raises(ValidationError, match="ambiguous"):
        _ = DatasetManifest.model_validate_json(json.dumps(duplicated))


BOUNDARY_DAY = date(2026, 1, 1)


def later_release_manifest(root: Path, *, ranked: bool) -> DatasetManifest:
    """The same CZS bytes as a newer release from 2026-01-01, as 5.91 follows 5.90."""
    data = rank_manifest(root).model_dump(mode="json")
    earlier = cast(dict[str, object], data["sources"][1])
    later = {
        **earlier,
        "release_id": "icd9-czs-synthetic-v2",
        "valid_from": "2025-12-31T23:00:00Z",
    }
    cast(list[dict[str, object]], data["sources"]).append(later)
    if ranked:
        data["komunikaty"][0]["additional_icd9_release_ids"] = [later["release_id"]]
    return DatasetManifest.model_validate_json(json.dumps(data))


def test_the_page_of_a_later_icd9_release_shows_the_rank_list_reviewed_against_it(
    tmp_path: Path,
) -> None:
    manifest = later_release_manifest(tmp_path, ranked=True)
    bundle = tmp_path / "bundle"
    _ = build_reference_artifact(manifest, tmp_path, bundle)
    earlier, later = manifest.sources[1].release_id, "icd9-czs-synthetic-v2"
    with open_reference_bundle(bundle) as (connection, _):
        for release in (earlier, later):
            rank = procedure_rank_evidence(connection, manifest, release, "A01")
            assert (rank["status"], rank["rank"]) == ("recorded", 4)
            assert rank["icd9_release_id"] == release
        absent = procedure_rank_evidence(connection, manifest, later, "A")
        assert (absent["status"], absent["rank"]) == ("not_listed", None)
        assert page_rank_sample(connection, manifest, BOUNDARY_DAY) == ("00.00001", 0)
        assert algorithm_pairing(connection) == (earlier,)
    review = (bundle / "review.txt").read_text()
    assert f"Canonical ICD-9 reference: {earlier}\n" in review
    assert f"Additional ICD-9 reference: {later}\n" in review
    with TestClient(create_app(bundle)) as client:
        governing = manifest.release_in_force("icd9-pl", today_in_poland())
        assert governing is not None and governing.release_id == later
        assert "Ranga 4" in client.get("/slowniki/icd-9/A01").text
        assert "Ranga 0" in client.get("/slowniki/icd-9/00.00001").text
        unlisted = client.get("/slowniki/icd-9/A").text
        assert "Brak w wykazie rang SZP" in unlisted
        assert re.search(r"Ranga \d", unlisted) is None
        answer = cast(
            dict[str, dict[str, object]],
            client.get(f"/api/v1/procedure-ranks/{later}/A01").json(),
        )
        assert answer["evidence"]["rank"] == 4


def test_a_later_icd9_release_without_a_reviewed_rank_list_shows_no_rank(
    tmp_path: Path,
) -> None:
    manifest = later_release_manifest(tmp_path, ranked=False)
    assert "additional_icd9_release_ids" not in canonical_json(manifest).decode()
    bundle = tmp_path / "bundle"
    _ = build_reference_artifact(manifest, tmp_path, bundle)
    assert "Additional ICD-9 reference" not in (bundle / "review.txt").read_text()
    with open_reference_bundle(bundle) as (connection, _):
        assert page_rank_sample(connection, manifest, BOUNDARY_DAY) is None
        assert page_rank_sample(
            connection, manifest, BOUNDARY_DAY - timedelta(days=1)
        ) == ("00.00001", 0)
        assert (
            procedure_rank_evidence(
                connection, manifest, "icd9-czs-synthetic-v2", "A01"
            )["status"]
            == "not_selected"
        )
    with TestClient(create_app(bundle)) as client:
        assert "Nie wybrano wykazu rang" in client.get("/slowniki/icd-9/A01").text


@pytest.mark.parametrize(
    "ranked,day,unranked",
    [
        (True, BOUNDARY_DAY, ()),
        (False, BOUNDARY_DAY, ("icd9-czs-synthetic-v2",)),
        (False, BOUNDARY_DAY - timedelta(days=1), ("icd9-czs-synthetic-v2",)),
        (True, BOUNDARY_DAY - timedelta(days=1), ()),
    ],
    ids=["bound", "unbound_in_force", "unbound_from_tomorrow", "bound_from_tomorrow"],
)
def test_an_icd9_release_shown_from_a_day_on_without_a_rank_list_is_named(
    tmp_path: Path, ranked: bool, day: date, unranked: tuple[str, ...]
) -> None:
    manifest = later_release_manifest(tmp_path, ranked=ranked)
    assert manifest.releases_without_rank_list(day) == unranked
    data = manifest.model_dump(mode="json")
    data["komunikaty"] = []
    without = DatasetManifest.model_validate_json(json.dumps(data))
    assert without.releases_without_rank_list(day) == ()


def _add_icd9_release(
    data: dict[str, object], release_id: str, valid_from: str
) -> None:
    sources = cast(list[dict[str, object]], data["sources"])
    sources.append({**sources[1], "release_id": release_id, "valid_from": valid_from})


def test_a_superseded_release_without_a_rank_list_is_not_named(
    tmp_path: Path,
) -> None:
    data = later_release_manifest(tmp_path, ranked=False).model_dump(mode="json")
    cast(list[dict[str, object]], data["komunikaty"])[0]["icd9_release_id"] = (
        "icd9-czs-synthetic-v2"
    )
    manifest = DatasetManifest.model_validate_json(json.dumps(data))
    assert manifest.rank_list(manifest.sources[1].release_id) is None
    assert manifest.releases_without_rank_list(BOUNDARY_DAY) == ()


@pytest.mark.parametrize(
    "bound,unranked",
    [
        ("icd9-czs-synthetic-v3b", ()),
        ("icd9-czs-synthetic-v3a", ("icd9-czs-synthetic-v3b",)),
    ],
    ids=["shown_one_bound", "hidden_one_bound"],
)
def test_of_later_releases_starting_one_day_only_the_one_shown_counts(
    tmp_path: Path, bound: str, unranked: tuple[str, ...]
) -> None:
    data = later_release_manifest(tmp_path, ranked=True).model_dump(mode="json")
    for release_id in ("icd9-czs-synthetic-v3b", "icd9-czs-synthetic-v3a"):
        _add_icd9_release(data, release_id, "2026-01-31T23:00:00Z")
    komunikat = cast(list[dict[str, object]], data["komunikaty"])[0]
    komunikat["additional_icd9_release_ids"] = ["icd9-czs-synthetic-v2", bound]
    manifest = DatasetManifest.model_validate_json(json.dumps(data))
    shown = manifest.release_in_force("icd9-pl", date(2026, 2, 1))
    assert shown is not None and shown.release_id == "icd9-czs-synthetic-v3b"
    assert manifest.releases_without_rank_list(BOUNDARY_DAY) == unranked


def test_additional_rank_releases_must_be_distinct_canonical_czs_releases(
    tmp_path: Path,
) -> None:
    manifest = later_release_manifest(tmp_path, ranked=True)
    for target in (
        manifest.sources[2].release_id,
        "missing-catalog",
    ):
        value = manifest.model_dump(mode="json")
        value["komunikaty"][0]["additional_icd9_release_ids"] = [target]
        with pytest.raises(ValidationError, match="canonical CZS"):
            _ = DatasetManifest.model_validate_json(json.dumps(value))
    repeated = manifest.model_dump(mode="json")
    repeated["komunikaty"][0]["additional_icd9_release_ids"] = [
        manifest.sources[1].release_id
    ]
    with pytest.raises(ValidationError, match="twice"):
        _ = DatasetManifest.model_validate_json(json.dumps(repeated))
    shared = cast(MutableDataset, cast(object, manifest.model_dump(mode="json")))
    second = dict(shared["komunikaty"][0])
    second.update(
        release_id="second-komunikat",
        icd9_release_id="icd9-czs-synthetic-v2",
        additional_icd9_release_ids=[],
    )
    shared["komunikaty"].append(second)
    with pytest.raises(ValidationError, match="ambiguous"):
        _ = DatasetManifest.model_validate_json(json.dumps(shared))


def algorithm_pairing(connection: sqlite3.Connection) -> tuple[str, ...]:
    rows = cast(
        list[tuple[str]],
        connection.execute("SELECT icd9_release_id FROM algorithm_release").fetchall(),
    )
    return tuple(row[0] for row in rows)


@pytest.mark.parametrize("ranked", [True, False])
def test_comparing_the_bound_icd9_releases_keeps_or_drops_their_algorithm_pairing(
    tmp_path: Path, ranked: bool
) -> None:
    manifest = later_release_manifest(tmp_path, ranked=ranked)
    bundle = tmp_path / "bundle"
    _ = build_reference_artifact(manifest, tmp_path, bundle)
    pair = f"terminology:{manifest.sources[1].release_id}:icd9-czs-synthetic-v2"
    pairing = [
        (change.before, change.after)
        for change in compare_bundles(bundle, bundle, (pair,)).changes
        if change.category == "algorithm_pairing"
    ]
    if ranked:
        assert pairing == []
    else:
        assert len(pairing) == 1 and pairing[0][1] == "[]"
        assert '"release_id":"jgp-komunikat-synthetic"' in str(pairing[0][0])


DROPPED_XML = re.sub(
    rb'\n <pozycja_slownika kod="00\.00001".*?</pozycja_slownika>', b"", XML, flags=re.S
)


def release_without_first_rank(root: Path, *, later_paired: bool) -> DatasetManifest:
    """A later CZS release from 2026-01-01 without the first ranked code."""
    data = rank_manifest(root).model_dump(mode="json")
    earlier = cast(dict[str, object], data["sources"][1])
    digest = hashlib.sha256(DROPPED_XML).hexdigest()
    _ = (root / "blobs/sha256" / digest).write_bytes(DROPPED_XML)
    later = {
        **earlier,
        "release_id": "icd9-czs-synthetic-v2",
        "valid_from": "2025-12-31T23:00:00Z",
        "sha256": digest,
        "size_bytes": len(DROPPED_XML),
        "expected": {"nodes": 3, "relations": 0, "concepts": 3, "descriptions": 3},
    }
    cast(list[dict[str, object]], data["sources"]).append(later)
    komunikat = cast(list[dict[str, object]], data["komunikaty"])[0]
    if later_paired:
        komunikat["icd9_release_id"] = later["release_id"]
        komunikat["additional_icd9_release_ids"] = [earlier["release_id"]]
    else:
        komunikat["additional_icd9_release_ids"] = [later["release_id"]]
    return DatasetManifest.model_validate_json(json.dumps(data))


def test_a_rank_list_cannot_be_bound_to_a_release_missing_a_ranked_code(
    tmp_path: Path,
) -> None:
    manifest = release_without_first_rank(tmp_path, later_paired=False)
    with pytest.raises(
        ArtifactError,
        match="1 ranked codes are absent from icd9-czs-synthetic-v2, first 00.00001",
    ):
        _ = build_reference_artifact(manifest, tmp_path, tmp_path / "refused")
    assert not (tmp_path / "refused").exists()


def test_the_rank_sample_skips_a_ranked_code_the_release_in_force_lacks(
    tmp_path: Path,
) -> None:
    manifest = release_without_first_rank(tmp_path, later_paired=True)
    bundle = tmp_path / "bundle"
    _ = build_reference_artifact(manifest, tmp_path, bundle)
    eve = BOUNDARY_DAY - timedelta(days=1)
    with open_reference_bundle(bundle) as (connection, _):
        assert page_rank_sample(connection, manifest, eve) == ("00.00001", 0)
        assert page_rank_sample(connection, manifest, BOUNDARY_DAY) == ("A01", 4)
