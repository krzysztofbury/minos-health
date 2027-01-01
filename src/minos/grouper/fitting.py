"""Codes for the other half of a stay beside a known code.

First the codes NFZ reports most often for the same patients, then those that fit:
one condition of a group asks for both. The order never says what a stay is worth.
"""

import sqlite3
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import final

from minos.domain import jgp_conditions as c
from minos.domain.grouper_candidates import Catalog, DirectionalIndex, FactKind
from minos.domain.jgp_ruleset import NoRulesetForDate
from minos.grouper.pipeline import PreparedSources
from minos.store.bundle_cache import BundleCache
from minos.store.coded_together import CodedTogether, CountsSource, coded_together
from minos.store.grouper_bundle import CharacteristicsGraph
from minos.store.grouper_rules import code_titles, dictionary_codes
from minos.store.search_jgp import selected_manifest

MAX_KNOWN_CODES = 50
# Why: a list of hundreds of codes says nothing about one of them, so its codes only mark what the user searches for.
SPECIFIC_CODES = 100
# Why: ten subcodes of one disease would push every other fitting disease out of the first eight.
CATEGORY_TURN = 2


@dataclass(frozen=True)
class JoinedLists:
    """Two lists of one group of which a stay needs a code each."""

    group: str
    diagnoses: frozenset[str]
    procedures: frozenset[str]

    def sides(self, known: FactKind) -> tuple[frozenset[str], frozenset[str]]:
        if known == "diagnosis":
            return self.diagnoses, self.procedures
        return self.procedures, self.diagnoses


@dataclass(frozen=True)
class FittingCode:
    """`matches` counts the known codes it fits."""

    code: str
    matches: int
    specific: bool
    title: str | None = None


@dataclass(frozen=True)
class FittingCodes:
    """The codes that `patients` counts lead `codes`."""

    kind: FactKind
    service_date: date
    characteristics_release_id: str
    codes: tuple[FittingCode, ...]
    patients: Mapping[str, int]
    counts: CountsSource


type _Leaf = tuple[FactKind, frozenset[str]]


def _secondary(node: c.Condition) -> bool:
    return (
        isinstance(node.payload, c.Presence | c.Count)
        and node.payload.role == "secondary"
    )


def joined_lists(
    graph: CharacteristicsGraph, index: DirectionalIndex
) -> tuple[JoinedLists, ...]:
    listed: dict[int, list[_Leaf]] = {
        item.node: [(item.kind, item.codes)]
        for group in index.groups
        for item in group.requirements
        if item.codes and not _secondary(graph.nodes[item.node])
    }
    found: list[JoinedLists] = []

    def leaves(group: str, identity: int) -> list[_Leaf]:
        node = graph.nodes[identity]
        if not isinstance(node.payload, c.Expression):
            return listed.get(identity, [])
        if node.kind not in ("all", "any"):
            return []
        parts = [leaves(group, child) for child in node.payload.children]
        if node.kind == "all":
            found.extend(
                JoinedLists(group, diagnoses, procedures)
                for i, part in enumerate(parts)
                for kind, diagnoses in part
                if kind == "diagnosis"
                for j, other in enumerate(parts)
                if i != j
                for other_kind, procedures in other
                if other_kind == "procedure"
            )
        return [leaf for part in parts for leaf in part]

    for code, _row, roots in graph.groups:
        for root in roots:
            _ = leaves(code, root)
    return tuple(found)


def rank_fitting(
    sheets: Iterable[Sequence[JoinedLists]], kind: FactKind, known: Sequence[str]
) -> tuple[FittingCode, ...]:
    """Every code of `kind` that fits a known one, the narrowest condition first.

    Codes that fit more of the known ones lead. Then a group is as narrow as the
    longer of its two sides, and equal ones keep the order of the source.
    """
    given: FactKind = "procedure" if kind == "diagnosis" else "diagnosis"
    # Why: broad codes share most lists, so each list is read once for all known codes that reach it, or fifty broad ones take a tenth of a second.
    reached: dict[frozenset[str], tuple[tuple[int, int, int], int]] = {}
    place = 0
    for sheet in sheets:
        groups: dict[str, list[tuple[frozenset[str], frozenset[str]]]] = {}
        for item in sheet:
            groups.setdefault(item.group, []).append(item.sides(given))
        for pairs in groups.values():
            place += 1
            askers: dict[tuple[int, ...], int] = {}
            for bit, code in enumerate(known):
                named = tuple(at for at, (mine, _) in enumerate(pairs) if code in mine)
                if named:
                    askers[named] = askers.get(named, 0) | 1 << bit
            for named, asking in askers.items():
                width = max(
                    len(frozenset[str]().union(*(pairs[at][side] for at in named)))
                    for side in (0, 1)
                )
                for position, at in enumerate(named):
                    others = pairs[at][1]
                    rank = (width, place, position)
                    lowest, before = reached.get(others, (rank, 0))
                    reached[others] = min(lowest, rank), before | asking
    best: dict[str, tuple[int, int, int]] = {}
    askers_of: dict[str, int] = {}
    for others, (rank, asking) in reached.items():
        for other in others:
            best[other] = min(best.get(other, rank), rank)
            askers_of[other] = askers_of.get(other, 0) | asking
    fits = {code: asking.bit_count() for code, asking in askers_of.items()}
    categories = {code.split(".")[0] for code in fits if "." in code}
    # Why: a category whose subcodes also fit is not the code a report carries.
    codes = sorted(
        (code for code in fits if code not in categories),
        key=lambda code: (-fits[code], best[code], code),
    )
    seen: Counter[tuple[int, int, str]] = Counter()
    turns: dict[str, int] = {}
    for code in codes:
        alike = (fits[code], best[code][0], code.split(".")[0])
        turns[code] = seen[alike] // CATEGORY_TURN
        seen[alike] += 1
    codes.sort(
        key=lambda code: (
            -fits[code],
            best[code][0],
            turns[code],
            best[code][1:],
            code,
        )
    )
    return tuple(
        FittingCode(code, fits[code], best[code][0] <= SPECIFIC_CODES) for code in codes
    )


def often_together(
    table: CodedTogether, kind: FactKind, known: Sequence[str]
) -> dict[str, int]:
    """Codes of `kind` reported with a known one and their patients, in order.

    The table keeps only the first codes of each known one. A code kept for more of
    them leads, then one with more patients. Of those counts the largest is shown: a
    sum would count a patient twice.
    """
    given: FactKind = "procedure" if kind == "diagnosis" else "diagnosis"
    shared: Counter[str] = Counter()
    patients: dict[str, int] = {}
    for code in known:
        for other, count in table.beside(given, code):
            shared[other] += 1
            patients[other] = max(patients.get(other, 0), count)
    return {
        code: patients[code]
        for code in sorted(
            patients, key=lambda code: (-shared[code], -patients[code], code)
        )
    }


def counted_first(
    counted: Mapping[str, int], ranked: Sequence[FittingCode]
) -> tuple[FittingCode, ...]:
    """Counted codes lead and keep the mark of their fit; the other fits follow."""
    fits = {item.code: item for item in ranked if item.code in counted}
    leading = (fits.get(code, FittingCode(code, 0, specific=False)) for code in counted)
    return *leading, *(item for item in ranked if item.code not in counted)


def unreportable(dictionary: Iterable[str], hospital: Iterable[str]) -> frozenset[str]:
    """Codes that a longer one of the dictionary continues, outside the hospital list."""
    # Why: a report carries the subcode, and a block such as C64-C68 is no subcode of C64.
    continued = {
        code[:end]
        for code in dictionary
        if "-" not in code
        for end in range(1, len(code))
    }
    return frozenset(continued.difference(hospital))


@final
class FittingSources:
    """The joined lists of one verified bundle and their titles, built on first use."""

    def __init__(self, prepared: PreparedSources) -> None:
        self.together = coded_together()
        self._prepared = prepared
        self._joined: dict[tuple[str, Catalog], tuple[JoinedLists, ...]] = {}
        self._titles: dict[tuple[str, str], dict[str, str]] = {}
        self._unreportable: dict[str, frozenset[str]] = {}

    def sheet(
        self, connection: sqlite3.Connection, release: str, catalog: Catalog
    ) -> tuple[JoinedLists, ...]:
        key = (release, catalog)
        if key not in self._joined:
            # Why: two first readers may both build the same value, which costs less than a lock that others wait on.
            self._joined[key] = joined_lists(
                *self._prepared.sheet(connection, release, catalog)
            )
        return self._joined[key]

    def titles(
        self,
        connection: sqlite3.Connection,
        release: str,
        dictionary: str,
        kind: FactKind,
        sheets: Iterable[Sequence[JoinedLists]],
    ) -> dict[str, str]:
        """Titles of every code of `kind` that the sheets of `release` name."""
        key = (release, dictionary)
        if key not in self._titles:
            named = {
                code
                for sheet in sheets
                for item in sheet
                for code in item.sides(kind)[0]
            }
            self._titles[key] = code_titles(connection, dictionary, named)
        return self._titles[key]

    def unreportable(
        self, connection: sqlite3.Connection, dictionary: str, kind: FactKind
    ) -> frozenset[str]:
        """Codes of the dictionary that a report carries only with a longer one."""
        if dictionary not in self._unreportable:
            # Why: the hospital list holds procedures, some spelled like a diagnosis category (F01, K01).
            hospital = (
                self._prepared.algorithm(connection).ranks
                if kind == "procedure"
                else ()
            )
            self._unreportable[dictionary] = unreportable(
                dictionary_codes(connection, dictionary),
                (row.code for row in hospital),
            )
        return self._unreportable[dictionary]


def fitting_codes(
    connection: sqlite3.Connection,
    sources: FittingSources,
    cache: BundleCache,
    kind: FactKind,
    known: Sequence[str],
    service_date: date,
) -> FittingCodes:
    """The caller owns the budget; codes no group links to anything give none."""
    manifest = selected_manifest(connection, service_date, cache)
    if manifest is None:
        raise NoRulesetForDate("no characteristics govern the service date")
    release = manifest.release_id
    catalogs: tuple[Catalog, ...] = ("1a", "1ae")
    sheets = [
        sources.sheet(connection, release, catalog)
        for catalog in catalogs
        if catalog in manifest.sheets
    ]
    named = tuple(dict.fromkeys(known))
    dictionary = (
        manifest.icd10_release_id if kind == "diagnosis" else manifest.icd9_release_id
    )
    left_out = sources.unreportable(connection, dictionary, kind)
    ranked = tuple(
        item for item in rank_fitting(sheets, kind, named) if item.code not in left_out
    )
    titles = sources.titles(connection, release, dictionary, kind, sheets)
    reported = often_together(sources.together, kind, named)
    others = code_titles(connection, dictionary, reported.keys() - titles.keys())
    # Why: a code reported last year may be gone from the dictionary of these characteristics.
    patients = {
        code: count
        for code, count in reported.items()
        if (code in titles or code in others) and code not in left_out
    }
    return FittingCodes(
        kind,
        service_date,
        release,
        tuple(
            FittingCode(
                item.code,
                item.matches,
                item.specific,
                titles.get(item.code) or others.get(item.code),
            )
            for item in counted_first(patients, ranked)
        ),
        patients,
        sources.together.source,
    )
