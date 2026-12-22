"""Manifest text reaches pages, the API and MCP answers through the bundle."""

import json
import re
from pathlib import Path
from typing import cast

ROOT = Path(__file__).parents[2]


def _texts(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        items = list(cast(dict[str, object], value).values())
    elif isinstance(value, list):
        items = cast(list[object], value)
    else:
        return []
    return [text for item in items for text in _texts(item)]


def test_no_manifest_text_calls_minos_or_its_use_noncommercial() -> None:
    manifests = {
        path.relative_to(ROOT).as_posix(): _texts(
            cast(object, json.loads(path.read_bytes()))
        )
        for path in (ROOT / "manifests").rglob("*.json")
    }
    wording = re.compile(r"niekomerc|non.?commercial", re.IGNORECASE)

    assert {
        "manifests/policy/czs-icd9-automatic.json",
        "manifests/policy/rsk-icd10-automatic.json",
        "manifests/sources/reference-conditions-public-validation.json",
    } <= set(manifests)
    assert {
        name: found
        for name, texts in manifests.items()
        if (found := sorted({text for text in texts if wording.search(text)}))
    } == {}
