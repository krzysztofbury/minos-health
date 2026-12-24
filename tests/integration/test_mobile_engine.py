"""The phone's in-process engine answers exactly as the website's API does.

The engine replaces modules for its whole process (the native Polish analyzer,
the MCP server, the cloud SDK), so it runs in a child process here.
"""
# pyright: reportAny=false

import base64
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from minos.domain.morphology import PolishMorphology
from minos.http.app import create_app
from scripts.build_mobile_package import build_package, word_forms
from tests.fixtures.grouping_interface import grouping_bundle

ROOT = Path(__file__).parents[2]
CASES = ROOT / "tests" / "golden" / "grouping-cases.json"
# Why: the phone has no native analyzer, MCP, cloud SDK or compiled rapidfuzz.
HOST = """
import base64, json, os, sys
from importlib.abc import MetaPathFinder
from pathlib import Path

class Absent(MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in ("mcp", "openpyxl", "_morfeusz2", "uvicorn", "cryptography"):
            raise ImportError(name)
        return None

sys.meta_path.insert(0, Absent())
os.environ["RAPIDFUZZ_IMPLEMENTATION"] = "python"

def refuse(event, arguments):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise RuntimeError("network used")

sys.addaudithook(refuse)
from minos_mobile.engine import Engine

engine = Engine(Path(sys.argv[1]))

import time
from minos.grouper.budget import evaluation_budget
from minos.store.query_budget import QueryBudget

# Why: a slow phone must take longer, never lose hits to a deadline set for a busy server.
search = QueryBudget(seconds=0.05)
with evaluation_budget(seconds=0.05):
    time.sleep(0.2)
search.check()

answers = []
for method, path, body in json.load(sys.stdin):
    answer = engine.request(method, path, b"" if body is None else json.dumps(body).encode())
    answers.append([answer.status, answer.content_type, base64.b64encode(answer.body).decode()])
engine.close()
json.dump(answers, sys.stdout)
"""
type Call = tuple[str, str, dict[str, object] | None]


@pytest.fixture(scope="module")
def bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return grouping_bundle(tmp_path_factory.mktemp("mobile"), products=True)


@pytest.fixture(scope="module")
def installed(bundle: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("installed")
    build_package(bundle, root / "data.zip", None)
    with zipfile.ZipFile(root / "data.zip") as package:
        package.extractall(root / "data")
    return root / "data"


def _on_phone(installed: Path, calls: list[Call]) -> list[tuple[int, str, bytes]]:
    process = subprocess.run(
        [sys.executable, "-c", HOST, str(installed)],
        input=json.dumps(calls),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env={"PYTHONPATH": f"{ROOT / 'src'}:{ROOT / 'apps/mobile/engine'}"},
    )
    assert process.returncode == 0, process.stderr[-2000:]
    return [
        (status, media, base64.b64decode(body))
        for status, media, body in json.loads(process.stdout)
    ]


def test_every_page_and_lookup_matches_the_site(bundle: Path, installed: Path) -> None:
    search: list[Call] = [
        (
            "POST",
            "/api/v1/search",
            {"system": system, "query": query, "limit": 10, **extra},
        )
        for system, extra in (
            ("icd10-pl", {"release_id": "icd10-synthetic-v1"}),
            ("icd9-pl", {"release_id": "icd9-czs-synthetic-v1"}),
            ("jgp", {}),
        )
        for query in ("G60", "choroby", "synthetic", "neuropatii", "grupa", "A01")
    ]
    pages: list[Call] = [
        ("GET", path, None)
        for path in (
            "/api/v1/releases",
            "/api/v1/tree/icd10-synthetic-v1/0",
            "/api/v1/tree/icd9-czs-synthetic-v1/0",
            "/api/v1/grouping/dictionaries",
            "/api/v1/jgp/2026-10-05/sections",
            "/api/v1/jgp/2026-10-05/groups/A01",
            "/slowniki/icd-10",
            "/slowniki/icd-9",
            "/slowniki/icd-10/NOPE",
            "/jgp",
            "/jgp/A01",
            "/jgp/2026-10-05/A01",
            "/zrodla",
        )
    ]
    calls = search + pages
    phone = _on_phone(installed, calls)
    with TestClient(create_app(bundle)) as client:
        for (method, path, body), (status, media, content) in zip(
            calls, phone, strict=True
        ):
            site = client.request(method, path, json=body)
            assert (status, media) == (site.status_code, site.headers["content-type"])
            if path != "/api/v1/search":
                assert content == site.content, path
                continue
            # Why: a word no bundle text shares a lemma with has no packaged lemmas to report.
            found, expected = json.loads(content), site.json()
            for answer in (found, expected):
                _ = answer.pop("morphology", None)
            assert found == expected, body


def test_golden_cases_keep_the_same_answer_and_trace(
    bundle: Path, installed: Path
) -> None:
    cases = [
        case
        for case in json.loads(CASES.read_text(encoding="utf-8"))["cases"]
        if case["bundle"] == "synthetic"
    ]
    assert cases
    for case in cases:
        # Why: a fresh engine per case, since the admission limiter is not under test here.
        call: Call = ("POST", "/api/v1/group", case["request"])
        [(status, _media, content)] = _on_phone(installed, [call])
        with TestClient(create_app(bundle)) as client:
            site = client.post("/api/v1/group", json=case["request"])
        assert (status, content) == (200, site.content), case["id"]
        groups = {g["group"]: g["status"] for g in json.loads(content)["groups"]}
        for group, expected in case["expected"].get("groups", {}).items():
            if expected != "not_candidate":
                assert groups[group] == expected, case["id"]


def test_an_altered_database_never_starts(installed: Path, tmp_path: Path) -> None:
    altered = tmp_path / "altered"
    altered.mkdir()
    for file in installed.iterdir():
        content = file.read_bytes()
        if file.name == "minos.db":
            content = content[:-1] + bytes([content[-1] ^ 1])
        _ = (altered / file.name).write_bytes(content)
    process = subprocess.run(
        [sys.executable, "-c", HOST, str(altered)],
        input="[]",
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env={"PYTHONPATH": f"{ROOT / 'src'}:{ROOT / 'apps/mobile/engine'}"},
    )
    assert process.returncode != 0
    assert "engine_start_failed" in process.stderr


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
