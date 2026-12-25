"""Write a full-size synthetic bundle and the engine's answers for the Kotlin tests.

The Android app searches in Kotlin. Its tests ask the same questions of the same
bundle and must give the answers recorded here from the site's own Python.

    uv run python -m scripts.build_mobile_parity --output DIRECTORY
"""

import argparse
import hashlib
import itertools
import json
import random
import re
import shutil
import sqlite3
import statistics
import tempfile
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from typing import cast, final
from xml.sax.saxutils import quoteattr

from minos.domain import morphology
from minos.domain.morphology import Analysis
from minos.domain.search import SearchInputError, fold_polish
from minos.grouper.pipeline import PreparedSources
from minos.http import app as http
from minos.http.grouping import evaluate
from minos.http.reference import ReferencePool
from scripts import mobile_parity_groups as parity
from scripts import mobile_parity_pages
from scripts.build_mobile_package import build_package
from tests.fixtures.icd9_xml import XML as ICD9
from tests.fixtures.jgp_acts import build_acts
from tests.integration.test_jgp_statistics_reference import (
    _dataset as dataset,  # pyright: ignore[reportPrivateUsage]
)

ROOT = Path(__file__).resolve().parents[1]
DAY = date(2026, 12, 24)
DIAGNOSES = 12_000
PROCEDURES = 9_000
ENCOUNTERS = 2_000
STAY = "oddzial-1"
SHOWN = (
    "catalog", "group", "title", "product_code", "status", "conditions", "reasons",
    "explanations", "roots", "trace", "base_points", "final_points", "catalog_row", "ward_listing", "ward_notice",
)  # fmt: skip
QUALIFIERS = (
    "", "ostra", "przewlekła", "nieokreślona", "wrodzona", "pourazowa", "bez powikłań",
    "z powikłaniami", "obustronna", "lewostronna", "prawostronna", "u dziecka",
    "typu 1", "typu 2", "w przebiegu innych chorób", "nawracająca", "ze śpiączką",
)  # fmt: skip


def names(path: str) -> list[str]:
    text = (ROOT / "tests/evaluation" / path).read_text()
    cases = cast(dict[str, list[dict[str, str]]], json.loads(text))["cases"]
    return [case["name"][:90] for case in cases]


def titles(source: list[str], count: int, chance: random.Random) -> Iterator[str]:
    pairs = itertools.cycle(itertools.product(QUALIFIERS, source))
    for qualifier, name in itertools.islice(pairs, count):
        other = chance.choice(source).split()
        yield " ".join((name, qualifier, *other[: chance.randrange(3)])).strip()


def diagnoses(original: str, chance: random.Random) -> tuple[bytes, dict[str, int]]:
    texts = titles(names("icd10-lay-names-v1.json"), DIAGNOSES, chance)
    nodes: list[str] = []
    count = 0
    for letter, number in itertools.product("ABCDFHIJKLNOPQRST", range(100)):
        rows = list(itertools.islice(texts, chance.randrange(4, 11)))
        if not rows:
            break
        count += len(rows)
        children = "".join(
            f'<node code=".{digit}"><name>{_text(text)}</name></node>'
            for digit, text in enumerate(rows[1:])
        )
        nodes.append(
            f'<node code="{letter}{number:02}"><name>{_text(rows[0])}</name>'
            + f"<nodes>{children}</nodes></node>"
        )
    content = original.replace("</nodes>\n</hcd>", "".join(nodes) + "</nodes>\n</hcd>")
    if content == original:
        raise ValueError("the synthetic ICD-10 fixture has another shape")
    added = {"nodes": count, "relations": count - len(nodes), "concepts": count}
    return content.encode(), {**added, "descriptions": count}


def _text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;")


def procedures(chance: random.Random) -> tuple[bytes, dict[str, int]]:
    texts = titles(names("name-to-points-v1.json"), PROCEDURES, chance)
    rows = "".join(
        f' <pozycja_slownika kod="{number // 100:02}.{number % 100:02}'
        + f'{chance.randrange(10)}" nazwa={quoteattr(text)} status="A"/>\n'
        for number, text in enumerate(texts, 100)
    )
    content = ICD9.decode().replace("</komunikat>", rows + "</komunikat>")
    return content.encode(), {"nodes": PROCEDURES, "concepts": PROCEDURES,
                              "descriptions": PROCEDURES, "relations": 0}  # fmt: skip


def full_size(root: Path) -> dict[str, object]:
    """The synthetic dataset with dictionaries, groups and rules of a real size."""
    chance = random.Random(20261224)  # noqa: S311 # nosec B311 - synthetic names only
    value = cast(dict[str, object], json.loads(dataset(root)))
    blobs = root / "blobs/sha256"
    coded: dict[str, list[str]] = {}
    for source in cast(list[dict[str, object]], value["sources"]):
        if source["release_id"] == "icd10-synthetic-v1":
            original = (blobs / cast(str, source["sha256"])).read_text()
            content, added = diagnoses(original, chance)
            coded["icd10"] = new_codes(content, "icd10", added["concepts"])
        elif source["origin"] == "czs":
            content, added = procedures(chance)
            coded["icd9"] = new_codes(content, "icd9", PROCEDURES)
        else:
            continue
        digest = hashlib.sha256(content).hexdigest()
        _ = (blobs / digest).write_bytes(content)
        expected = cast(dict[str, int], source["expected"])
        for name, more in added.items():
            expected[name] += more
        source.update(sha256=digest, size_bytes=len(content))
    [notice] = cast(list[dict[str, object]], value["komunikaty"])
    return (
        value
        | parity.act(
            root,
            chance,
            names("name-to-points-v1.json"),
            lambda place: coded["icd9"][place % 295 :: 295][:10],
            lambda place: coded["icd10"][place % 297 :: 297][:12],
        )
        | {
            "name_index": "stored",
            "komunikaty": [parity.notice(root, notice, chance, coded["icd9"])],
            "search_synonyms": parity.synonyms(),
        }
    )


def new_codes(content: bytes, system: str, count: int) -> list[str]:
    """Codes this script added, in the order of the names they were given."""
    text = content.decode()
    if system == "icd9":
        return re.findall(r'^ <pozycja_slownika kod="([0-9.]+)"', text, re.M)[-count:]
    found: list[str] = []
    parent = ""
    for code in cast(
        list[str], re.findall(r'<node code="([A-Z][0-9]{2}|\.[0-9])"', text)
    ):
        parent = code if code[0] != "." else parent
        found.append(parent + code if code[0] == "." else code)
    return found[-count:]


def questions() -> list[tuple[str, str]]:
    """Whole names, bare letters, misspellings, fragments, codes and odd input."""
    chance = random.Random(7)  # noqa: S311 # nosec B311 - synthetic queries only
    texts: list[str] = []
    for name in names("icd10-lay-names-v1.json") + names("name-to-points-v1.json"):
        words = name.split()
        texts += [name, fold_polish(name.lower())]
        texts.append(" ".join(chance.sample(words, min(2, len(words)))))
        longest = max(words, key=len)
        place = chance.randrange(1, max(2, len(longest)))
        texts += [longest[:place] + longest[place + 1 :], longest[: max(3, place)]]
    texts += [
        "E11", "e11.", "E11.0", "A01", "100.01", "J4", "45.23", "A01 zabieg", "X99",
        "cukrzyca typu 2", "cukrzyca bez powikłań", "tk głowy", "usg", "appendektomia",
        "cholecystektomia laparoskopowa", "zabiegi wewnatrzczaszkowe", "z", "nie", "-",
        "pokaż kody dla cukrzyca", "Łódź", "lodz", "ŻÓŁĆ", "zolc", "straße", "  astma ",
        "zator tętnicy płucnej", "ostry zator tętnicy płucnej", "slabe nerki", "słabe nerki",
        "chłoniak typu 2", "chłoniak typu 1 ostra", "wycięcie woreczka metodą klasyczną",
        "tętniak mózgu", "tetniak mozgu", "tętniak mózgu ostry", "45.2", "45", "A0", "E1",
        "przepuklina u dziecka", "żylaki dzieci", "usg jamy brzusznej", "konsultacja lekarska",
        "choroba", "choroba choroba", "leczenie choroby u dzieci z powikłaniami typu 1",
    ]  # fmt: skip
    unique = list(dict.fromkeys(texts))
    return [(s, t) for t in unique for s in ("icd10-pl", "icd9-pl", "jgp")]


def answers(bundle: Path) -> dict[str, object]:
    setattr(http, "today_in_poland", lambda: DAY)  # noqa: B010 # Why: the module imports it
    releases = {"icd10-pl": "icd10-synthetic-v1", "icd9-pl": "icd9-czs-synthetic-v1"}
    cases: list[dict[str, object]] = []
    spent: list[float] = []
    with closing(ReferencePool(bundle, capacity=1)) as pool:
        for system, query in questions():
            payload = {"system": system, "query": query, "limit": 20}
            if system in releases:
                payload["release_id"] = releases[system]
            case: dict[str, object] = {"system": system, "query": query}
            began = time.perf_counter()
            try:
                answer = http.lookup(pool, http.Lookup.model_validate(payload))
            except SearchInputError:
                cases.append(case | {"refused": True})
                continue
            spent.append((time.perf_counter() - began) * 1000)
            spelling = cast(dict[str, object] | None, answer.get("spelling"))
            cases.append(
                case
                | {
                    "truncated": answer["truncated"],
                    "spelling": spelling and spelling["query"],
                    "results": [
                        [
                            hit.get("code"),
                            hit["label"],
                            hit["match_type"],
                            hit.get("synonym_source_wording"),
                            hit.get("hospitalization_hundredths"),
                        ]
                        for hit in cast(list[dict[str, object]], answer["results"])
                    ],
                }
            )
    ninety = statistics.quantiles(spent, n=20)[-1]
    print(
        f"{len(spent)} searches, median {statistics.median(spent):.1f} ms, p95 {ninety:.1f} ms"
    )
    return {"day": DAY.isoformat(), "releases": releases, "cases": cases}


def encounters(bundle: Path) -> Iterator[dict[str, object]]:
    """Cases near one group's lists, so that every kind of rule is met and missed."""
    chance = random.Random(11)  # noqa: S311 # nosec B311 - synthetic cases only
    with sqlite3.connect(bundle / "minos.db") as connection:
        listed: dict[tuple[str, str], list[str]] = {}
        for group, system, code in cast(
            list[tuple[str, str, str]],
            connection.execute(
                # Why: a parent code reaches these two in every list; they rank nowhere.
                """SELECT group_code, system, code FROM search_jgp_member
                WHERE code NOT LIKE '45.23_' ORDER BY 1, 2, 3"""
            ).fetchall(),
        ):
            listed.setdefault((group, system), []).append(code)
    names = list(dict.fromkeys(group for group, _ in listed))
    for number in range(ENCOUNTERS):
        group = names[number % len(names)]
        near = [group, chance.choice(names)]
        diagnoses = [c for g in near for c in listed.get((g, "icd10-pl"), ["Z99"])]
        operations = [c for g in near for c in listed.get((g, "icd9-pl"), ["99.99"])]
        days = chance.choice((0, 0, 1, 1, 2, 3, 4, 5, 8, 40))
        start = date(2026, 7, 1) + timedelta(days=chance.randrange(215 - days))
        end = start + timedelta(days=days)
        done: list[dict[str, object]] = []
        for _ in range(chance.choice((0, 1, 1, 2, 2, 3, 6))):
            fact: dict[str, object] = {
                "code": chance.choice(operations),
                "stay_id": STAY,
            }
            if chance.random() < 0.5:
                day = start + timedelta(days=chance.randrange(days + 1))
                fact["performed_on"] = day.isoformat()
            done.append(fact)
            if chance.random() < 0.2:
                done.append(dict(fact))
        encounter: dict[str, object] = {
            "admitted_on": start.isoformat(),
            "discharged_on": end.isoformat(),
            "age_completed_years": chance.choice(
                (0, 1, 2, 3, 8, 9, 17, 18, 19, 40, 71)
            ),
            "hospitalization_type": chance.choice(
                (
                    "hospitalization",
                    "hospitalization",
                    "hospitalization",
                    "planned",
                    "one_day",
                )
            ),
            "principal_diagnosis": _diagnosis(chance.choice(diagnoses)),
            "secondary_diagnoses": [
                _diagnosis(chance.choice(diagnoses))
                for _ in range(chance.choice((0, 0, 1, 3)))
            ],
            "procedures": done,
            "stays": [
                {
                    "identifier": STAY,
                    "department": chance.choice(
                        ("4000",) * 5 + ("4500",) * 3 + ("4401", "4300", "0010", "1000")
                    ),
                    "admitted_on": start.isoformat(),
                    "discharged_on": end.isoformat(),
                }
            ],
            "product_reporting": "complete",
            "settlement_products": [],
        }
        if chance.random() < 0.4:
            encounter["discharge_mode"] = chance.choice((1, 9))
        yield {
            "schema_version": 1,
            "encounter": encounter,
            "service_date": end.isoformat(),
            "reporting_month": end.replace(day=1).isoformat(),
            "declared_modifiers": sorted(
                chance.sample(
                    ("M1", "M5", "M6a", "17.1", "manual-17-6a", "X"),
                    chance.choice((0, 0, 1, 2)),
                )
            ),
        }


def _diagnosis(code: str) -> dict[str, object]:
    return {"code": code, "hospitalization_level": True}


def shown(answer: dict[str, object]) -> dict[str, object]:
    """The parts of an answer that the app shows."""
    groups = cast(list[dict[str, object]], answer["groups"])
    return {
        name: answer[name]
        for name in (
            "status",
            "tariff_status",
            "tariff_notice",
            "limitations",
            "ranking",
            "near_misses",
        )
    } | {"groups": [{name: group[name] for name in SHOWN} for group in groups]}


def grouped(bundle: Path) -> list[object]:
    prepared = PreparedSources()
    cases: list[object] = []
    spent: list[float] = []
    statuses: Counter[str] = Counter()
    with closing(ReferencePool(bundle, capacity=1)) as pool:
        for request in encounters(bundle):
            body = json.dumps(request).encode()
            began = time.perf_counter()
            answer = cast(dict[str, object], json.loads(evaluate(pool, body, prepared)))
            spent.append((time.perf_counter() - began) * 1000)
            cases.append({"request": request, "answer": shown(answer)})
            groups = cast(list[dict[str, str]], answer["groups"])
            statuses.update(group["status"] for group in groups)
    print(
        f"{len(spent)} encounters, median {statistics.median(spent):.1f} ms, {dict(statuses)}"
    )
    return cases


@final
class PackagedWords:
    """The pinned analyzer's answers as the phone has them, from the package."""

    def __init__(self, package: Path) -> None:
        with closing(sqlite3.connect(package / "morphology.db")) as connection:
            rows = connection.execute("SELECT form, lemmas FROM word").fetchall()
        self._lemmas = dict(cast(list[tuple[str, str]], rows))

    def analyse(self, text: str) -> list[Analysis]:
        found = self._lemmas.get(text)
        if found is None:
            return [(0, 1, (text, text, "ign", [], []))]
        lemmas = cast(list[str], json.loads(found))
        return [(0, 1, (text, lemma, "known", [], [])) for lemma in lemmas]

    def dict_id(self) -> str:
        return morphology.DICTIONARY_ID


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--output", type=Path, required=True)
    output = cast(Path, parser.parse_args().output)
    shutil.rmtree(output, ignore_errors=True)
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        bundle = build_acts(root, full_size(root), "shared")
        build_package(bundle, output / "data.zip", None)
        _ = shutil.copytree(bundle, output / "bundle")
    shutil.unpack_archive(output / "data.zip", output / "package")
    # Why: an idle analyzer is what the engine reuses, so it now asks the package.
    morphology._IDLE[:] = [PackagedWords(output / "package")] * 4  # pyright: ignore[reportPrivateUsage]
    recorded = answers(output / "bundle")
    _ = (output / "groups.json").write_text(
        json.dumps(grouped(output / "bundle"), ensure_ascii=False)
    )
    with closing(ReferencePool(output / "bundle", capacity=1)) as pool:
        shown_pages = mobile_parity_pages.pages(pool, DAY)
    _ = (output / "pages.json").write_text(json.dumps(shown_pages, ensure_ascii=False))
    _ = (output / "search.json").write_text(json.dumps(recorded, ensure_ascii=False))


if __name__ == "__main__":
    main()
