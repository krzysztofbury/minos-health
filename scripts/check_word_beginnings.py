"""Search every beginning of every dictionary word and fail on a wrong correction.

Takes the words of the ICD-9, ICD-10 and JGP names of a bundle, as spelled and
without Polish letters, and searches each beginning from four letters up to the
whole word in all three dictionaries. Exit 1 when a search reports a correction
to a word that does not start that way, or refuses one. Run it after a change to
spelling correction (#525). It needs a licensed bundle, so CI runs it on a
synthetic one only.
"""

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date
from functools import partial
from itertools import batched
from multiprocessing import get_context
from pathlib import Path
from typing import cast, final

from minos.domain.morphology import PolishMorphology
from minos.domain.reference import ReferenceError
from minos.domain.search import (
    SearchInputError,
    SearchRequest,
    fold_polish,
    prepare_query,
)
from minos.store.bundle_cache import BundleCache
from minos.store.jgp_search import build_group_index
from minos.store.name_dictionary import dictionary_for, searchable_releases
from minos.store.name_index import load_index
from minos.store.name_search import answer_name, prepare
from minos.store.reference import open_reference_bundle
from minos.store.search import search_reference
from minos.store.search_jgp import conditions_on

SHORTEST = 4
BATCH = 500
SYSTEMS = ("icd9-pl", "icd10-pl")


@dataclass(frozen=True)
class Wrong:
    system: str
    typed: str
    used: str


@dataclass(frozen=True)
class Outcome:
    wrong: tuple[Wrong, ...]
    refused: tuple[tuple[str, str], ...]


def beginnings(words: Iterable[str]) -> list[str]:
    spellings = {spelling for word in words for spelling in (word, fold_polish(word))}
    return sorted(
        {
            word[:length]
            for word in spellings
            for length in range(SHORTEST, len(word) + 1)
        }
    )


def starts(used: str, typed: str) -> bool:
    return used.startswith(typed) or (
        fold_polish(typed) == typed and fold_polish(used).startswith(typed)
    )


def vocabulary(bundle: Path) -> set[str]:
    """Words of every ICD-9 and ICD-10 release and JGP catalog of the bundle."""
    found: set[str] = set()
    cache = BundleCache()
    with open_reference_bundle(bundle) as (connection, _manifest):
        for system in SYSTEMS:
            for release in searchable_releases(connection, system):
                dictionary = dictionary_for(connection, cache, release, "pl")
                found.update(dictionary.words.columns.words)
        for (catalog,) in cast(
            list[tuple[str]],
            connection.execute("SELECT id FROM catalog_release ORDER BY id").fetchall(),
        ):
            found.update(load_index(connection, "catalog", catalog, "pl").columns.words)
    return found


def search_all(bundle: Path, day: date, typed: Iterable[str]) -> Outcome:
    wrong: list[Wrong] = []
    refused: list[tuple[str, str]] = []
    analyzer = PolishMorphology()
    cache = BundleCache()
    with open_reference_bundle(bundle) as (connection, _manifest):
        conditions = conditions_on(connection, day, cache)
        if conditions is None:
            raise ValueError("no JGP lists are in force on that day")
        releases = {
            "icd9-pl": conditions.icd9_release_id,
            "icd10-pl": conditions.icd10_release_id,
        }
        groups = build_group_index(connection, analyzer)
        prepare(connection, cache)
        for text in typed:
            try:
                query = prepare_query(text)
            except SearchInputError:
                continue
            for system in (*SYSTEMS, "jgp"):
                try:
                    if system == "jgp":
                        answer = answer_name(
                            connection, groups, query, day, analyzer, cache
                        )
                        spelling = cast(dict[str, object] | None, answer["spelling"])
                        items = cast(
                            list[dict[str, object]],
                            spelling["corrections"] if spelling else [],
                        )
                        used = [
                            cast(str, item["used"])
                            for item in items
                            if item["source"] == "spelling"
                        ]
                    else:
                        result = search_reference(
                            connection,
                            SearchRequest(system, query, releases[system]),
                            analyzer=analyzer,
                            cache=cache,
                        )
                        used = [
                            item.used
                            for item in result.corrections
                            if item.source == "spelling"
                        ]
                except ReferenceError:
                    refused.append((system, text))
                    continue
                wrong.extend(
                    Wrong(system, text, word) for word in used if not starts(word, text)
                )
    return Outcome(tuple(wrong), tuple(refused))


def check(bundle: Path, day: date, workers: int = 1) -> dict[str, object]:
    words = vocabulary(bundle)
    typed = beginnings(words)
    whole = words | {fold_polish(word) for word in words}
    work = partial(search_all, bundle, day)
    if workers == 1:
        outcomes = [work(typed)]
    else:
        with ProcessPoolExecutor(workers, get_context("spawn")) as pool:
            outcomes = list(pool.map(work, batched(typed, BATCH, strict=False)))
    wrong = [item for outcome in outcomes for item in outcome.wrong]
    refused = [item for outcome in outcomes for item in outcome.refused]
    corrected = {item.typed for item in wrong}
    return {
        "event": "word_beginnings_checked",
        "service_date": day.isoformat(),
        "words": len(words),
        "typed": len(typed),
        "typed_whole_words": len(whole.intersection(typed)),
        "wrongly_corrected": len(corrected),
        "wrongly_corrected_whole_words": len(corrected & whole),
        "wrong_by_dictionary": dict(
            sorted(Counter(item.system for item in wrong).items())
        ),
        "refused": [list(item) for item in refused],
        "wrong": [[item.system, item.typed, item.used] for item in wrong],
    }


@final
class Arguments(argparse.Namespace):
    bundle: Path = Path()
    day: date = date.min
    workers: int = 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("bundle", type=Path)
    _ = parser.add_argument(
        "--date", dest="day", type=date.fromisoformat, default=date.today()
    )
    _ = parser.add_argument("--workers", type=int, default=4)
    args = Arguments()
    _ = parser.parse_args(namespace=args)
    report = check(args.bundle, args.day, args.workers)
    print(json.dumps(report, ensure_ascii=False))
    sys.exit(1 if report["wrong"] or report["refused"] else 0)


if __name__ == "__main__":
    main()
