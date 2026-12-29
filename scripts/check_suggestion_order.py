"""Rank what the home page suggests for every word beginning and fail on a wrong order.

Types each beginning that `scripts.check_word_beginnings` types, takes four hits
from ICD-10, ICD-9 and JGP and ranks them with the page's own `request.js`, which
needs Node. Exit 1 when a name reached only by a similar word stands above a name
with a word that begins as typed, among the suggestions or the procedures of the
JGP answer (#529). Another case of a finished word ("wagotomii", "wagotomia") is
no similar word. The report also counts how often the genitive of an ICD-9 name
("wagotomii selektywnej") leads to a name with all its words, as spelled and typed
without its Polish letters; compare those counts before and after a change. Run it
after a change to match types or to the ranking of suggestions. The full count needs
a licensed bundle.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date
from functools import partial
from itertools import batched
from multiprocessing import get_context
from pathlib import Path
from typing import cast, final

from minos.domain.inflection import same_bare_declension, same_declension
from minos.domain.morphology import PolishMorphology
from minos.domain.search import (
    SearchInputError,
    SearchRequest,
    fold_polish,
    prepare_query,
    text_tokens,
)
from minos.store.bundle_cache import BundleCache
from minos.store.jgp_search import build_group_index
from minos.store.known_words import known_words
from minos.store.name_search import answer_name, prepare
from minos.store.reference import open_reference_bundle
from minos.store.search import search_reference
from minos.store.search_jgp import conditions_on
from scripts.check_word_beginnings import beginnings, starts, vocabulary

PER_SOURCE = 4
SHOWN = 8
BATCH = 500
# Why: prefix_tokens is here too, so the check also fails on code that gives it to a similar word.
WEAK = frozenset(("prefix_tokens", "partial_tokens"))
PAGE_SCRIPT = Path(__file__).resolve().parents[1] / "apps/web/request.js"
OPERATION = re.compile(r"(tomia|skopia|grafia|terapia|plastyka)$")
_RANK = """
const window = {};
require("node:vm").runInNewContext(
  require("node:fs").readFileSync(process.argv[1], "utf8"), { window });
const lists = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify(lists.map(window.MinosRankSuggestions)));
"""


@dataclass(frozen=True)
class Shown:
    code: str
    match_type: str
    label: str
    matched: str
    above: str = ""

    def begins(self, typed: str) -> bool:
        return any(starts(word, typed) for word in _words(self.label, self.matched))

    def inflects(self, typed: str) -> bool:
        return any(
            same_declension(typed, word) or same_bare_declension(typed, word)
            for word in _words(self.label, self.matched, self.above)
        )

    def names(self, stems: Iterable[str]) -> bool:
        words = _words(self.label, self.matched)
        return all(any(word.startswith(stem) for word in words) for stem in stems)

    def holds(self, typed: str) -> bool:
        return any(
            typed in word or typed in fold_polish(word)
            for word in _words(self.label, self.matched, self.above)
        )


def _words(*texts: str) -> tuple[str, ...]:
    return text_tokens(" ".join(texts).lower())


@dataclass(frozen=True)
class Answer:
    typed: str
    suggestions: tuple[Shown, ...]
    procedures: tuple[Shown, ...]
    unfinished: bool = True


def genitives(names: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """The genitive of an operation's name, alone and with the word after it, and
    the stems a name has to hold to be the one asked for."""
    found: dict[str, tuple[str, ...]] = {}
    for name in names:
        words = text_tokens(name.lower())
        if not words or OPERATION.search(words[0]) is None:
            continue
        operation = f"{words[0][:-1]}i"
        found[operation] = (words[0][:-1],)
        if len(words) > 1 and len(words[1]) >= 4:
            second = words[1]
            case = f"{second[:-1]}ej" if second.endswith("a") else second
            found[f"{operation} {case}"] = (words[0][:-1], second[:-1])
    return found


def misplaced(
    typed: str, items: Sequence[Shown], *, unfinished: bool = True
) -> Shown | None:
    """The first name reached only by a similar word above one beginning as typed.

    Another case of the typed word is a similar word only while it is unfinished.
    """
    begun = [item.begins(typed) for item in items]
    return next(
        (
            item
            for position, item in enumerate(items)
            if item.match_type in WEAK
            and not item.holds(typed)
            and (unfinished or not item.inflects(typed))
            and any(begun[position:])
        ),
        None,
    )


def ranked(lists: list[list[list[dict[str, object]]]]) -> list[list[dict[str, object]]]:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("Node is required to rank suggestions as the page does")
    completed = subprocess.run(
        [node, "-e", _RANK, str(PAGE_SCRIPT)],
        input=json.dumps(lists),
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return cast(list[list[dict[str, object]]], json.loads(completed.stdout))


def _shown(item: dict[str, object]) -> Shown:
    match = cast(dict[str, str], item.get("match") or {})
    return Shown(
        cast(str, item["code"]),
        cast(str, item["match_type"]),
        cast(str, item["label"]),
        match.get("text", ""),
        cast(str, item.get("above", "")),
    )


def suggest_all(bundle: Path, day: date, typed: Iterable[str]) -> list[Answer]:
    words: list[str] = []
    lists: list[list[list[dict[str, object]]]] = []
    procedures: list[tuple[Shown, ...]] = []
    unfinished: list[bool] = []
    analyzer = PolishMorphology()
    cache = BundleCache()
    with open_reference_bundle(bundle) as (connection, _manifest):
        conditions = conditions_on(connection, day, cache)
        if conditions is None:
            raise ValueError("no JGP lists are in force on that day")
        groups = build_group_index(connection, analyzer)
        prepare(connection, cache)
        known = known_words(connection, cache)
        for text in typed:
            try:
                query = prepare_query(text)
            except SearchInputError:
                continue
            sources: list[list[dict[str, object]]] = [
                [
                    {
                        "code": hit.code,
                        "match_type": hit.match_type,
                        "label": hit.label,
                        "match": {"text": hit.matched_text},
                        "above": " ".join(node.label for node in hit.context_nodes),
                    }
                    for hit in search_reference(
                        connection,
                        SearchRequest(system, query, release, limit=PER_SOURCE),
                        analyzer=analyzer,
                        cache=cache,
                    ).hits
                    if hit.code
                ]
                for system, release in (
                    ("icd10-pl", conditions.icd10_release_id),
                    ("icd9-pl", conditions.icd9_release_id),
                )
            ]
            answer = answer_name(
                connection, groups, query, day, analyzer, cache, limit=PER_SOURCE
            )
            sources.append(
                [
                    {key: group[key] for key in ("code", "match_type", "label")}
                    for group in cast(list[dict[str, object]], answer["results"])
                ]
            )
            rows = cast(dict[str, object], answer["procedures"])["results"]
            words.append(text)
            unfinished.append(known.unfinished(text.lower()))
            lists.append(sources)
            procedures.append(
                tuple(_shown(row) for row in cast(list[dict[str, object]], rows))
            )
    return [
        Answer(text, tuple(_shown(item) for item in order[:SHOWN]), rows, part)
        for text, order, rows, part in zip(
            words, ranked(lists), procedures, unfinished, strict=True
        )
    ]


def operation_names(bundle: Path, day: date) -> list[str]:
    with open_reference_bundle(bundle) as (connection, _manifest):
        conditions = conditions_on(connection, day, BundleCache())
        if conditions is None:
            raise ValueError("no JGP lists are in force on that day")
        rows = connection.execute(
            """SELECT DISTINCT normalized_text FROM search_document
            WHERE source_release_id=? AND language='pl' ORDER BY normalized_text""",
            (conditions.icd9_release_id,),
        )
        return [name for (name,) in cast(Iterable[tuple[str]], rows)]


def check_genitives(bundle: Path, day: date) -> dict[str, object]:
    spelled = genitives(operation_names(bundle, day))
    bare = {
        fold_polish(typed): stems
        for typed, stems in spelled.items()
        if fold_polish(typed) != typed
    }
    return {
        "as_spelled": _led(bundle, day, spelled),
        "without_polish_letters": _led(bundle, day, bare),
    }


def _led(
    bundle: Path, day: date, asked: dict[str, tuple[str, ...]]
) -> dict[str, object]:
    answers = suggest_all(bundle, day, asked)
    lost = [
        item.typed
        for item in answers
        if not any(shown.names(asked[item.typed]) for shown in item.suggestions[:1])
    ]
    absent = [
        item.typed
        for item in answers
        if not any(shown.names(asked[item.typed]) for shown in item.suggestions[:3])
    ]
    return {
        "typed": len(answers),
        "first_holds_every_word": len(answers) - len(lost),
        "one_of_three_does": len(answers) - len(absent),
        "first_does_not": lost,
    }


def check(bundle: Path, day: date, workers: int = 1) -> dict[str, object]:
    typed = beginnings(vocabulary(bundle))
    work = partial(suggest_all, bundle, day)
    if workers == 1:
        answers = work(typed)
    else:
        with ProcessPoolExecutor(workers, get_context("spawn")) as pool:
            answers = [
                answer
                for batch in pool.map(work, batched(typed, BATCH, strict=False))
                for answer in batch
            ]
    unrelated = [
        item
        for item in answers
        if item.suggestions and not item.suggestions[0].begins(item.typed)
    ]
    passed_over = [
        item
        for item in unrelated
        if any(shown.begins(item.typed) for shown in item.suggestions)
    ]
    lists = {
        "suggestions": [(item, item.suggestions) for item in answers],
        "procedures": [(item, item.procedures) for item in answers],
    }
    wrong = {
        name: [
            [item.typed, weak.code, weak.label]
            for item, shown in listed
            if (weak := misplaced(item.typed, shown, unfinished=item.unfinished))
            is not None
        ]
        for name, listed in lists.items()
    }
    return {
        "event": "suggestion_order_checked",
        "service_date": day.isoformat(),
        "typed": len(answers),
        "first_does_not_begin_as_typed": len(unrelated),
        "while_another_suggestion_does": len(passed_over),
        "by_match_type": dict(
            sorted(
                Counter(item.suggestions[0].match_type for item in passed_over).items()
            )
        ),
        "misplaced": {name: len(items) for name, items in wrong.items()},
        "misplaced_items": wrong,
        "genitives": check_genitives(bundle, day),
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
    sys.exit(1 if any(cast(dict[str, int], report["misplaced"]).values()) else 0)


if __name__ == "__main__":
    main()
