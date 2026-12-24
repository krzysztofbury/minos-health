"""The data package the Android app installs, built from a synthetic bundle."""

import json
import subprocess
import zipfile
from pathlib import Path
from typing import cast

import pytest

from minos.domain.morphology import PolishMorphology
from scripts.build_mobile_package import build_package, word_forms
from tests.fixtures.grouping_interface import grouping_bundle


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return grouping_bundle(tmp_path_factory.mktemp("mobile"), products=True)


def test_the_word_table_covers_every_inflection_that_could_match() -> None:
    words = {"zapalenie", "płuca", "przepuklina", "leczenie", "sercowy"}
    table = dict(word_forms(words))
    analyzer = PolishMorphology()
    lemmas = {lemma for word in words for lemma in analyzer.variants(word)}
    for form in ("zapaleniem", "płuc", "przepukliny", "leczeniu", "sercowych"):
        assert table[form] == analyzer.variants(form)
    # Why: a word left out of the table must have no lemma in common with the bundle.
    for word in ("nerki", "krzesłami", "operacja", "złamań", "wątroby"):
        assert word not in table
        assert lemmas.isdisjoint(analyzer.variants(word))


def test_a_signed_package_verifies_with_its_public_key(
    bundle: Path, tmp_path: Path
) -> None:
    key, public = tmp_path / "key.pem", tmp_path / "public.pem"
    for command in (
        ["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", str(key)],
        ["ec", "-in", str(key), "-pubout", "-out", str(public)],
    ):
        _ = subprocess.run(["openssl", *command], check=True, capture_output=True)
    build_package(bundle, tmp_path / "data.zip", key)
    with zipfile.ZipFile(tmp_path / "data.zip") as package:
        package.extractall(tmp_path)
        release = cast(dict[str, object], json.loads(package.read("release.json")))
    assert set(cast(dict[str, object], release["files"])) == {
        "minos.db",
        "manifest.json",
        "review.txt",
        "morphology.db",
    }
    verified = subprocess.run(
        ["openssl", "dgst", "-sha256", "-verify", str(public)]
        + ["-signature", str(tmp_path / "release.sig"), str(tmp_path / "release.json")],
        check=False,
        capture_output=True,
    )
    assert verified.returncode == 0
