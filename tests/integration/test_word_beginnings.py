import json
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import cast

import pytest

from minos.domain.reference import ArtifactError, QueryLimitError
from minos.ingest.reference_artifact import build_reference_artifact
from minos.store import name_index
from minos.store.bundle_cache import BundleCache
from minos.store.known_words import KnownWords, known_words
from minos.store.name_dictionary import dictionary_for, searchable_releases
from minos.store.name_index import NAME_INDEX_VERSION, load_words
from minos.store.reference import open_reference_bundle, read_artifact_manifest
from scripts import check_word_beginnings
from scripts.check_word_beginnings import beginnings, check, starts
from tests.fixtures.icd9_xml import XML
from tests.fixtures.icd9_xml import source_manifest as icd9_manifest
from tests.integration.test_icd11_reference import icd11_bundle
from tests.integration.test_search_jgp import ranked_bundle

__all__ = ["ranked_bundle"]
DAY = date(2026, 10, 4)


def _never(*_arguments: object) -> bool:
    return False


@pytest.fixture
def beginning_bundle(ranked_bundle: Path, tmp_path: Path) -> Path:
    """ICD-9 holds "kategorizacja" and "kategorja", ICD-10 only "kategoria"."""
    content = XML.replace(b"Synthetic parent", b"Kategorizacja kategorja")
    icd9 = icd9_manifest(content)
    _ = (tmp_path / "blobs/sha256" / icd9.sha256).write_bytes(content)
    dataset = read_artifact_manifest(ranked_bundle).dataset
    sources = tuple(
        icd9 if source.release_id == icd9.release_id else source
        for source in dataset.sources
    )
    bundle = tmp_path / "beginnings"
    _ = build_reference_artifact(
        dataset.model_copy(update={"sources": sources}), tmp_path, bundle
    )
    return bundle


def test_no_search_corrects_the_beginning_of_a_word_another_dictionary_holds(
    beginning_bundle: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    report = check(beginning_bundle, DAY)
    assert report["wrong"] == [] and report["refused"] == []
    monkeypatch.setattr(KnownWords, "begins", _never)
    without = check(beginning_bundle, DAY)
    assert without["wrong"] == [
        [system, typed, "kategoria"]
        for typed in ("kategoriz", "kategoriza", "kategorizac", "kategorj")
        for system in ("icd10-pl", "jgp")
    ] + [["icd10-pl", "kategorja", "kategoria"]]
    assert without["wrongly_corrected"] == 5
    assert without["wrongly_corrected_whole_words"] == 1


def test_a_word_only_a_jgp_catalog_holds_is_known_and_checked(
    ranked_bundle: Path,
) -> None:
    cache = BundleCache()
    with open_reference_bundle(ranked_bundle) as (connection, _):
        in_dictionaries = {
            word
            for release in searchable_releases(connection)
            for word in dictionary_for(
                connection, cache, release, "pl"
            ).words.columns.words
        }
        known = known_words(connection, cache)
    assert "zachowawcze" not in in_dictionaries
    assert known.begins("zachowawcz")
    assert "zachowawcze" in check_word_beginnings.vocabulary(ranked_bundle)


def test_a_word_only_icd11_holds_is_known(tmp_path: Path) -> None:
    bundle = icd11_bundle(tmp_path)
    with open_reference_bundle(bundle) as (connection, _):
        known = known_words(connection, BundleCache())
    elsewhere = check_word_beginnings.vocabulary(bundle)
    assert not any(word.startswith("włączeni") for word in elsewhere)
    assert known.begins("włączeni")


def test_the_check_searches_each_beginning_as_spelled_and_without_polish_letters() -> (
    None
):
    assert beginnings(("żołąd", "ran", "rana")) == ["rana", "zola", "zolad"] + [
        "żołą",
        "żołąd",
    ]


@pytest.mark.parametrize(
    ("used", "typed", "expected"),
    [
        ("kolano", "kola", True),
        ("żołądek", "zola", True),
        ("żołądek", "żołą", True),
        ("zoladek", "żoła", False),
        ("kolano", "kolo", False),
    ],
)
def test_a_correction_that_completes_the_typed_word_is_not_wrong(
    used: str, typed: str, expected: bool
) -> None:
    assert starts(used, typed) is expected


def _refuse(*_arguments: object, **_options: object) -> None:
    raise QueryLimitError("synthetic")


@pytest.mark.parametrize(
    ("target", "name", "replacement", "code", "wrong", "refused"),
    [
        (KnownWords, "unchanged", _never, 0, False, False),
        (KnownWords, "begins", _never, 1, True, False),
        (check_word_beginnings, "search_reference", _refuse, 1, False, True),
    ],
    ids=["passes", "wrong correction", "refused search"],
)
def test_the_check_fails_on_a_wrong_correction_and_on_a_refused_search(
    beginning_bundle: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    target: object,
    name: str,
    replacement: object,
    code: int,
    wrong: bool,
    refused: bool,
) -> None:
    arguments = [str(beginning_bundle), "--date", "2026-10-04", "--workers", "1"]
    monkeypatch.setattr(sys, "argv", ["check", *arguments])
    monkeypatch.setattr(target, name, replacement, raising=False)
    with pytest.raises(SystemExit) as ended:
        check_word_beginnings.main()
    report = cast(dict[str, object], json.loads(capsys.readouterr().out))
    assert ended.value.code == code
    assert (bool(report["wrong"]), bool(report["refused"])) == (wrong, refused)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (f"UPDATE name_index SET version={NAME_INDEX_VERSION + 1}", "another version"),
        ("UPDATE name_index SET words=zeroblob(8193)", "exceeds its bound"),
        ("UPDATE name_index SET words=x'620a61'", "sorted and unique"),
    ],
)
def test_words_of_an_unreadable_index_are_refused(
    ranked_bundle: Path, monkeypatch: pytest.MonkeyPatch, change: str, message: str
) -> None:
    monkeypatch.setattr(name_index, "_MAX_TEXT_BYTES", 8192)
    with (
        open_reference_bundle(ranked_bundle) as (source, _),
        closing(sqlite3.connect(":memory:")) as connection,
    ):
        source.backup(connection)
        assert "kategoria" in load_words(connection)
        _ = connection.execute("PRAGMA ignore_check_constraints = ON")
        _ = connection.execute(change)
        with pytest.raises(ArtifactError, match=message):
            _ = load_words(connection)
