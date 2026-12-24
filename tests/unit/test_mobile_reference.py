"""What the Kotlin reader fixes in its source must follow the site."""

import re
from pathlib import Path

import pytest

from minos.domain.reference import ArtifactError
from minos.domain.wards import WARDS
from minos.grouper import szp_2026
from minos.store.reference_build import migrations_for

ROOT = Path(__file__).resolve().parents[2]
READER = ROOT / "apps/mobile/android/reference/src/main"


def _constant(name: str, file: str) -> str:
    text = (READER / f"kotlin/pl/minoshealth/reference/{file}.kt").read_text()
    found = re.search(rf"const val {name} = \"?([0-9a-f]+)", text)
    assert found
    return str(found[1])


def test_the_app_reads_the_newest_schema_the_site_builds() -> None:
    schema = int(_constant("SCHEMA", "Reference"))
    assert migrations_for(schema)
    with pytest.raises(ArtifactError):
        _ = migrations_for(schema + 1)


def test_the_app_implements_the_algorithm_the_site_does() -> None:
    assert _constant("ALGORITHM_SHA256", "Grouper") == szp_2026.ALGORITHM_SHA256


def test_the_app_offers_the_same_wards() -> None:
    lines = (READER / "resources/minos/wards.tsv").read_text().splitlines()
    assert lines == [f"{ward.specialty}\t{ward.name}" for ward in WARDS]
