"""Free-text names to dictionary codes, JGP groups and base points (#403).

Every index here comes from one verified bundle and enters the pool's
BundleCache once, before readiness; from schema 13 the word indexes are stored
in the bundle. A request analyses only its own words; no query is cached or
logged.
"""

import json
import math
import sqlite3
import sys
from bisect import bisect_left
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import cast

from minos.domain.morphology import PolishMorphology
from minos.domain.normalization import normalize_description
from minos.domain.reference import ArtifactError, QueryLimitError
from minos.domain.search import (
    Correction,
    SearchQuery,
    text_tokens,
)
from minos.domain.wards import WARDS, wards_of
from minos.ingest.jgp_conditions_manifest import ConditionsManifest
from minos.store.bundle_cache import BundleCache
from minos.store.jgp_ruleset import POINTS_KIND, POINTS_LABEL, points_display
from minos.store.jgp_search import GroupIndex, search_groups
from minos.store.name_dictionary import (
    Candidate,
    Dictionary,
    dictionary_for,
    has_table,
    name_query,
    prepare_dictionaries,
    rank_query,
    spelling_answer,
)
from minos.store.name_index import load_index, stores_name_indexes
from minos.store.query_budget import QueryBudget, query_budget
from minos.store.search_jgp import conditions_on
from minos.store.word_index import WordIndex

MAX_LIST_ROWS = 600_000
MAX_CONDITIONS = 20_000
# Why: 20,000 rows by 68 scope columns would be 1.36 million; a release has about 4,000 marks.
MAX_SCOPE_MARKS = 200_000
CANDIDATES = 30
GROUPS_PER_CODE = 20
CHILDREN_PER_CODE = 10
# Why: weights measured on the development half of the price-list set (#403).
_DIAGNOSIS_WEIGHT = 0.5
_NAME_WEIGHT = 1.0
_RANK_DECAY = 0.97
_INHERITED_WEIGHT = 0.9
# Why: a procedure far below the best one matched a stray word, so its groups follow the rest (#403).
_LEAD_SHARE = 0.6
_INHERITED_LEAD_SHARE = 0.9
_MAX_INHERITED = 30
_NON_HOSPITAL_MARGIN = 0.8
_FULL_COVERAGE_WINDOW = 5
_MAX_OPTIONS = 64
# Why: group search and hydration keep the rest of the request deadline.
_EVIDENCE_SECONDS = 1.5
_FIRST_NON_OPERATIVE = 87
_CHILD_WORDS = ("dzieck", "dzieci", "pediatr", "noworod", "niemowl", "pz")
_PROCEDURE_KINDS = frozenset(
    (
        "procedure_presence",
        "procedure_all_members",
        "procedure_list_coverage",
        "procedure_date_relation",
        "procedure_duration",
        "procedure_laterality",
    )
)


@dataclass(frozen=True)
class CatalogGroup:
    code: str
    name: str
    catalog: str
    start: str
    end: str | None
    procedural: bool
    hospitalization: int | None
    wards: tuple[str, ...]


@dataclass(frozen=True)
class Catalog:
    names: WordIndex
    groups: tuple[CatalogGroup, ...]


@dataclass(frozen=True)
class GroupLists:
    procedures: Mapping[str, tuple[str, ...]]
    diagnoses: Mapping[str, tuple[str, ...]]
    defining: Mapping[str, tuple[str, ...]]
    listed: tuple[str, ...]
    defining_listed: tuple[str, ...]
    under_18: frozenset[str]


def _catalog(
    connection: sqlite3.Connection, release: str, analyzer: PolishMorphology
) -> Catalog:
    groups = catalog_groups(connection, release)
    if not stores_name_indexes(connection):
        return Catalog(catalog_names(groups, analyzer), groups)
    names = WordIndex(load_index(connection, "catalog", release, "pl").columns)
    if names.size != len(groups):
        raise ArtifactError("stored name index has mismatched lengths")
    return Catalog(names, groups)


def catalog_groups(
    connection: sqlite3.Connection, release: str
) -> tuple[CatalogGroup, ...]:
    rows = cast(
        list[tuple[str, str, str, str, str | None, int, int | None, int]],
        connection.execute(
            """SELECT grouped.code, grouped.name, grouped.catalog,
                grouped.service_from, grouped.service_to, grouped.procedural,
                (SELECT value.amount FROM group_base_value AS value
                 WHERE value.release_id=grouped.release_id
                   AND value.catalog=grouped.catalog
                   AND value.source_row=grouped.source_row
                   AND value.measure='hospitalization'), grouped.source_row
            FROM group_definition AS grouped
            WHERE grouped.release_id=?
            ORDER BY grouped.catalog, grouped.source_row LIMIT 20001""",
            (release,),
        ).fetchall(),
    )
    if len(rows) > 20_000:
        raise ArtifactError("name index exceeds group bound")
    marks = _scope_marks(connection, release)
    return tuple(
        CatalogGroup(
            code,
            name,
            catalog,
            start,
            end,
            bool(procedural),
            amount,
            wards_of(marks.get((catalog, row), ())),
        )
        for code, name, catalog, start, end, procedural, amount, row in rows
    )


def catalog_names(
    groups: Sequence[CatalogGroup], analyzer: PolishMorphology
) -> WordIndex:
    texts = [normalize_description(group.name) for group in groups]
    lemmas: dict[str, tuple[str, ...]] = {}
    for text in texts:
        for token in text_tokens(text):
            if token not in lemmas and len(token) <= 64:
                lemmas[token] = analyzer.variants(token)
    return WordIndex.build([(text, 1.0) for text in texts], lemmas)


def _scope_marks(
    connection: sqlite3.Connection, release: str
) -> dict[tuple[str, int], list[tuple[str, int]]]:
    """Each catalog row's "Zakresy świadczeń" labels with their markers."""
    rows = cast(
        list[tuple[str, int, str, int]],
        connection.execute(
            """SELECT mark.catalog, mark.source_row, scope.label, mark.marker
            FROM group_scope AS mark JOIN catalog_scope AS scope
              ON scope.release_id=mark.release_id AND scope.catalog=mark.catalog
             AND scope.position=mark.position
            WHERE mark.release_id=? LIMIT ?""",
            (release, MAX_SCOPE_MARKS + 1),
        ).fetchall(),
    )
    if len(rows) > MAX_SCOPE_MARKS:
        raise ArtifactError("name index exceeds scope bound")
    marks: dict[tuple[str, int], list[tuple[str, int]]] = {}
    for catalog, row, label, marker in rows:
        marks.setdefault((catalog, row), []).append((label, marker))
    return marks


def procedure_options(
    nodes: Mapping[int, tuple[str, dict[str, object]]], identity: int, depth: int
) -> list[frozenset[int | None]]:
    """Alternative sets of procedure selectors that satisfy a condition tree.

    None stands for a procedure requirement that one listed code cannot meet
    alone (a count). Diagnosis, age and other facts need no procedure.
    """
    if depth > 32:
        raise ArtifactError("group condition tree exceeds depth bound")
    kind, payload = nodes[identity]
    children = [
        child
        for child in cast(list[int], payload.get("children") or [])
        if child in nodes
    ]
    if kind in _PROCEDURE_KINDS:
        return [frozenset((cast(int, payload.get("selector_id")),))]
    if kind == "procedure_count":
        return [frozenset((None,))]
    if kind == "all":
        options: list[frozenset[int | None]] = [frozenset()]
        for child in children:
            alternatives = procedure_options(nodes, child, depth + 1)
            options = [left | right for left in options for right in alternatives]
            if len(options) > _MAX_OPTIONS:
                raise ArtifactError("group condition exceeds option bound")
        return options
    if kind == "any":
        options = []
        for child in children:
            options.extend(procedure_options(nodes, child, depth + 1))
            if len(options) > _MAX_OPTIONS:
                raise ArtifactError("group condition exceeds option bound")
        return options or [frozenset()]
    return [frozenset()]


def _defining(
    connection: sqlite3.Connection, release: str, catalog: str
) -> dict[str, set[str]]:
    """ICD-9 codes whose list alone meets a group's procedure requirement."""
    conditions = cast(
        list[tuple[str, str]],
        connection.execute(
            """SELECT group_code, payload_json FROM group_condition
            WHERE release_id=? AND catalog=? AND kind IS NOT NULL LIMIT ?""",
            (release, catalog, MAX_CONDITIONS + 1),
        ).fetchall(),
    )
    if len(conditions) > MAX_CONDITIONS:
        raise ArtifactError("name index exceeds condition bound")
    nodes: dict[int, tuple[str, dict[str, object]]] = {}
    groups: dict[str, list[int]] = {}
    children: set[int] = set()
    for group, payload_json in conditions:
        payload = cast(dict[str, object], json.loads(payload_json))
        body = cast(dict[str, object], payload.get("payload") or {})
        identity = cast(int, payload["identity"])
        nodes[identity] = (cast(str, payload["kind"]), body)
        groups.setdefault(group, []).append(identity)
        children.update(cast(list[int], body.get("children") or []))
    selectors: dict[int, tuple[int, ...]] = {}
    for identity, payload_json in cast(
        list[tuple[int, str]],
        connection.execute(
            """SELECT id, payload_json FROM condition_selector
            WHERE release_id=? AND catalog=? LIMIT ?""",
            (release, catalog, MAX_CONDITIONS + 1),
        ).fetchall(),
    ):
        body = cast(dict[str, object], json.loads(payload_json)["body"])
        if body.get("system") == "icd9-pl":
            selectors[identity] = tuple(cast(list[int], body.get("list_ids") or []))
    members: dict[int, list[str]] = {}
    for list_id, code in cast(
        list[tuple[int, str]],
        connection.execute(
            """SELECT list_id, code FROM directional_member
            WHERE release_id=? AND catalog=? AND system='icd9-pl' LIMIT ?""",
            (release, catalog, MAX_LIST_ROWS + 1),
        ).fetchall(),
    ):
        members.setdefault(list_id, []).append(code)
    defining: dict[str, set[str]] = {}
    for group, identities in groups.items():
        for root in identities:
            if root in children:
                continue
            for option in procedure_options(nodes, root, 0):
                if len(option) != 1:
                    continue
                (selector,) = tuple(option)
                if selector is None:
                    continue
                for list_id in selectors.get(selector, ()):
                    for code in members.get(list_id, ()):
                        defining.setdefault(code, set()).add(group)
    return defining


def _lists(connection: sqlite3.Connection, release: str) -> GroupLists:
    procedures: dict[str, set[str]] = {}
    diagnoses: dict[str, set[str]] = {}
    catalogs: set[str] = set()
    count = 0
    for catalog, system, code, group in cast(
        Iterable[tuple[str, str, str, str]],
        connection.execute(
            """SELECT catalog, system, code, group_code FROM search_jgp_member
            WHERE release_id=? LIMIT ?""",
            (release, MAX_LIST_ROWS + 1),
        ),
    ):
        count += 1
        if count > MAX_LIST_ROWS:
            raise ArtifactError("name index exceeds list bound")
        catalogs.add(catalog)
        target = procedures if system == "icd9-pl" else diagnoses
        target.setdefault(sys.intern(code), set()).add(sys.intern(group))
    defining: dict[str, set[str]] = {}
    for catalog in sorted(catalogs):
        for code, groups in _defining(connection, release, catalog).items():
            defining.setdefault(code, set()).update(groups)
    under_18: set[str] = set()
    for group, comparison, threshold in cast(
        list[tuple[str, str, int]],
        connection.execute(
            """SELECT group_code, json_extract(payload_json,'$.payload.comparison'),
                json_extract(payload_json,'$.payload.threshold')
            FROM group_condition
            WHERE release_id=? AND kind='patient_age' LIMIT ?""",
            (release, MAX_CONDITIONS + 1),
        ).fetchall(),
    ):
        if (comparison == "lt" and threshold <= 18) or (
            comparison == "le" and threshold <= 17
        ):
            under_18.add(group)
    return GroupLists(
        _shared(procedures),
        _shared(diagnoses),
        _shared(defining),
        tuple(sorted(procedures)),
        tuple(sorted(defining)),
        frozenset(under_18),
    )


def _shared(members: Mapping[str, set[str]]) -> dict[str, tuple[str, ...]]:
    """Codes to sorted groups, each string held once across releases."""
    return {
        sys.intern(code): tuple(sorted(sys.intern(group) for group in groups))
        for code, groups in members.items()
    }


def _settled(connection: sqlite3.Connection) -> Mapping[str, int]:
    """Stays NFZ settled per group in the bundle's monthly reports."""
    if not has_table(connection, "jgp_group_statistic"):
        return {}
    rows = cast(
        list[tuple[str, int]],
        connection.execute(
            """SELECT code, sum(coalesce(hospitalizations, 0))
            FROM jgp_group_statistic WHERE age_months=0
            GROUP BY code ORDER BY code LIMIT 20001"""
        ).fetchall(),
    )
    if len(rows) > 20_000:
        raise ArtifactError("name index exceeds statistics bound")
    return dict(rows)


def _descendants(listed: tuple[str, ...], code: str) -> list[str]:
    """Listed codes below `code` in the code hierarchy (45.23 above 45.231)."""
    found: list[str] = []
    position = bisect_left(listed, code)
    while position < len(listed) and listed[position].startswith(code):
        other = listed[position]
        if other != code and ("." in code or other[len(code)] == "."):
            found.append(other)
        position += 1
    return found


def procedure_groups(lists: GroupLists, code: str) -> tuple[frozenset[str], bool]:
    """A code's own groups, else its listed descendants' (inherited)."""
    own = lists.procedures.get(code)
    if own:
        return frozenset(own), False
    inherited: set[str] = set()
    for other in _descendants(lists.listed, code):
        inherited.update(lists.procedures[other])
        if len(inherited) > _MAX_INHERITED:
            return frozenset(), True
    return frozenset(inherited), True


def _defines(lists: GroupLists, code: str, hospital: frozenset[str]) -> bool:
    """The code's own list, or a descendant's, alone opens a procedural group."""
    return any(
        not hospital.isdisjoint(lists.defining[other])
        for other in (code, *_descendants(lists.defining_listed, code))
        if other in lists.defining
    )


def operative(code: str) -> bool:
    """ICD-9 PL categories 00 to 86 are operations; 87 to 99, anaesthesia
    (100) and the lettered laboratory codes are diagnostic or non-operative."""
    category = code.split(".", 1)[0]
    return category.isdecimal() and int(category) < _FIRST_NON_OPERATIVE


def _hospital_capable(lists: GroupLists, code: str, hospital: frozenset[str]) -> bool:
    return operative(code) or _defines(lists, code, hospital)


def non_hospital(
    lists: GroupLists,
    procedures: Sequence[Candidate],
    tokens: int,
    hospital: frozenset[str],
) -> bool:
    """The best explanation of the name is a non-operative procedure that
    opens no group.

    It must explain more than a third of the words; a weaker match says
    nothing about what the name is.

    Consultations, imaging and laboratory tests sit on attachment 9 lists, if
    at all, only beside another required procedure; their own list never
    makes a hospital group. An operation is a hospital procedure even when
    its own code is not listed (a finer code than the lists use).
    """
    if (
        not procedures
        or procedures[0].matched * 3 <= tokens
        or _hospital_capable(lists, procedures[0].code, hospital)
    ):
        return False
    window = procedures[:_FULL_COVERAGE_WINDOW]
    full = [item for item in window if item.matched >= tokens]
    if full and not any(_hospital_capable(lists, item.code, hospital) for item in full):
        return True
    best = procedures[0].score
    runner = next(
        (item.score for item in procedures if _defines(lists, item.code, hospital)), 0.0
    )
    return runner < best * _NON_HOSPITAL_MARGIN


def _catalog_for(
    connection: sqlite3.Connection,
    cache: BundleCache,
    release: str,
    analyzer: PolishMorphology,
) -> Catalog:
    return cache.get(
        ("group_names", release), lambda: _catalog(connection, release, analyzer)
    )


def _lists_for(
    connection: sqlite3.Connection, cache: BundleCache, release: str
) -> GroupLists:
    return cache.get(("group_lists", release), lambda: _lists(connection, release))


def _settled_for(
    connection: sqlite3.Connection, cache: BundleCache
) -> Mapping[str, int]:
    return cache.get(("group_settlements",), lambda: _settled(connection))


def offered_wards(
    connection: sqlite3.Connection, cache: BundleCache, analyzer: PolishMorphology
) -> tuple[str, ...]:
    """Wards at least one group of the bundle's catalog falls in, in picker
    order; a ward no group falls in would only hide everything."""
    if not has_table(connection, "group_definition"):
        return ()
    named: set[str] = set()
    for (catalog,) in cast(
        list[tuple[str]],
        connection.execute("SELECT id FROM catalog_release ORDER BY id").fetchall(),
    ):
        for group in _catalog_for(connection, cache, catalog, analyzer).groups:
            named.update(group.wards)
    return tuple(ward.slug for ward in WARDS if ward.slug in named)


def prepare(
    connection: sqlite3.Connection, cache: BundleCache, analyzer: PolishMorphology
) -> None:
    """Ready every name index of the bundle's searchable releases up front."""
    prepare_dictionaries(connection, cache)
    _ = _settled_for(connection, cache)
    if not has_table(connection, "group_definition"):
        return
    for (catalog,) in cast(
        list[tuple[str]],
        connection.execute("SELECT id FROM catalog_release ORDER BY id").fetchall(),
    ):
        _ = _catalog_for(connection, cache, catalog, analyzer)
    if has_table(connection, "search_jgp_member"):
        for (conditions,) in cast(
            list[tuple[str]],
            connection.execute(
                "SELECT id FROM characteristics_release ORDER BY id"
            ).fetchall(),
        ):
            _ = _lists_for(connection, cache, conditions)


def _labels(
    connection: sqlite3.Connection, release: str, codes: Sequence[str]
) -> dict[str, str]:
    rows = cast(
        list[tuple[str, str]],
        connection.execute(
            """SELECT concept.lookup_code, description.source_text
            FROM json_each(?) AS wanted
            JOIN concept ON concept.source_release_id=? AND concept.lookup_code=wanted.value
            JOIN concept_description AS description
              ON description.source_release_id=concept.source_release_id
             AND description.node_ordinal=concept.node_ordinal
             AND description.language='pl' AND description.description_type='preferred'""",
            (json.dumps(list(codes)), release),
        ).fetchall(),
    )
    return dict(rows)


@dataclass(frozen=True)
class Day:
    """What one service date makes of the bundle's catalog and lists."""

    date_text: str
    act: object
    catalog: Catalog
    in_force: Mapping[str, CatalogGroup]
    hospital: frozenset[str]
    settled: Mapping[str, int]
    conditions: ConditionsManifest | None
    lists: GroupLists | None

    def under_18(self, code: str) -> bool:
        return self.lists is not None and code in self.lists.under_18

    def entry(self, group: CatalogGroup) -> dict[str, object]:
        return {
            "code": group.code,
            "label": group.name,
            "catalog": group.catalog,
            "act_number": self.act,
            "under_18": self.under_18(group.code),
            "hospitalization_hundredths": group.hospitalization,
            "hospitalization_display": None
            if group.hospitalization is None
            else points_display(group.hospitalization),
            "href": f"/jgp/{self.date_text}/{group.code}",
            "wards": list(group.wards),
        }


@dataclass(frozen=True)
class Evidence:
    procedures: tuple[Candidate, ...]
    corrections: tuple[Correction, ...]
    scores: Mapping[str, float]
    reached: Mapping[str, str]
    withheld: bool


def _day(
    connection: sqlite3.Connection,
    cache: BundleCache,
    analyzer: PolishMorphology,
    ruleset: Mapping[str, object],
    day: date,
) -> Day:
    date_text = day.isoformat()
    catalog = _catalog_for(
        connection, cache, cast(str, ruleset["release_id"]), analyzer
    )
    in_force = {
        group.code: group
        for group in catalog.groups
        if group.start <= date_text and (group.end is None or date_text <= group.end)
    }
    conditions = conditions_on(connection, day, cache)
    return Day(
        date_text,
        ruleset["act_number"],
        catalog,
        in_force,
        frozenset(code for code, group in in_force.items() if group.procedural),
        _settled_for(connection, cache),
        conditions,
        None
        if conditions is None or not has_table(connection, "search_jgp_member")
        else _lists_for(connection, cache, conditions.release_id),
    )


def _through_procedures(
    today: Day, procedures: Sequence[Candidate]
) -> dict[str, float]:
    through: dict[str, float] = {}
    if today.lists is None:
        return through
    for rank, item in enumerate(procedures):
        groups, inherited = procedure_groups(today.lists, item.code)
        weight = item.score * _RANK_DECAY**rank
        weight *= _INHERITED_WEIGHT if inherited else 1.0
        for group in groups & today.hospital:
            through[group] = max(through.get(group, 0.0), weight)
    return through


def _through_diagnoses(today: Day, diagnoses: Sequence[Candidate]) -> dict[str, float]:
    through: dict[str, float] = {}
    if today.lists is None:
        return through
    for rank, item in enumerate(diagnoses):
        weight = item.score * _RANK_DECAY**rank
        for group in today.hospital.intersection(
            today.lists.diagnoses.get(item.code, ())
        ):
            through[group] = max(through.get(group, 0.0), weight)
    return through


def group_scores(
    through: Mapping[str, float],
    listed: Mapping[str, float],
    named: Mapping[str, float],
    settled: Mapping[str, int],
) -> tuple[dict[str, float], dict[str, str]]:
    """Each reached group's score and how it was reached.

    Procedure lists and group names reach a group; diagnosis lists only add
    weight. Commonly settled groups gain up to double, by log of their stays.
    """
    ceiling = math.log1p(max(settled.values(), default=0))
    scores: dict[str, float] = {}
    reached: dict[str, str] = {}
    for code in set(through) | set(named):
        value = (
            through.get(code, 0.0)
            + _DIAGNOSIS_WEIGHT * listed.get(code, 0.0)
            + _NAME_WEIGHT * named.get(code, 0.0)
        )
        if ceiling:
            value *= 1 + math.log1p(settled.get(code, 0)) / ceiling
        scores[code] = value
        reached[code] = (
            "procedure_list"
            if through.get(code, 0.0) >= named.get(code, 0.0)
            else "partial_tokens"
        )
    return scores, reached


def _evidence(
    connection: sqlite3.Connection,
    cache: BundleCache,
    today: Day,
    query: SearchQuery,
    analyzer: PolishMorphology,
    budget: QueryBudget,
) -> Evidence:
    procedures: tuple[Candidate, ...] = ()
    diagnoses: tuple[Candidate, ...] = ()
    indexes: list[WordIndex] = [today.catalog.names]
    dictionaries: list[Dictionary] = []
    if today.conditions is not None:
        dictionaries = [
            dictionary_for(connection, cache, release, "pl")
            for release in (
                today.conditions.icd9_release_id,
                today.conditions.icd10_release_id,
            )
        ]
        indexes.extend(dictionary.words for dictionary in dictionaries)
    words = name_query(query.tokens, analyzer, indexes)
    reported: list[Correction] = list(words.expansions)
    if dictionaries:
        ranked = rank_query(dictionaries[0], words, budget, limit=CANDIDATES)
        listed_by = rank_query(dictionaries[1], words, budget, limit=CANDIDATES)
        procedures, diagnoses = ranked.candidates, listed_by.candidates
        reported.extend((*ranked.corrections, *listed_by.corrections))
    names = today.catalog.names.rank_slots(
        words.slots, words.typed, limit=200, budget=budget
    )
    reported.extend(names.corrections)
    unique: dict[tuple[str, str], Correction] = {}
    for item in reported:
        _ = unique.setdefault((item.typed, item.used), item)
    corrections = tuple(unique.values())
    named: dict[str, float] = {}
    for hit in names.hits:
        code = today.catalog.groups[hit.position].code
        if code in today.in_force:
            named[code] = max(named.get(code, 0.0), hit.score)
    withheld = today.lists is not None and non_hospital(
        today.lists, procedures, len(words.slots), today.hospital
    )
    if withheld:
        return Evidence(procedures, corrections, {}, {}, True)
    scores, reached = group_scores(
        _through_procedures(today, procedures),
        _through_diagnoses(today, diagnoses),
        named,
        today.settled,
    )
    return Evidence(procedures, corrections, scores, reached, False)


def asks_for_children(tokens: Sequence[str]) -> bool:
    """The name says the patient is a child, so under-18 groups lead."""
    return any(token.startswith(_CHILD_WORDS) for token in tokens)


def lead_groups(today: Day, procedures: Sequence[Candidate]) -> frozenset[str] | None:
    """Hospital groups of the procedures that score near the best one, or
    None on a day without procedure lists, which marks no group secondary.

    A code on no list lends its descendants' groups only when it scores
    nearly as well as the best, since a broad code inherits many groups.
    """
    lists = today.lists
    if lists is None:
        return None
    if not procedures:
        return frozenset()
    best = max(item.score for item in procedures)
    found: set[str] = set()
    for item in procedures:
        groups, inherited = procedure_groups(lists, item.code)
        if item.score >= (_INHERITED_LEAD_SHARE if inherited else _LEAD_SHARE) * best:
            found |= groups
    return frozenset(found) & today.hospital


def ordered_groups(
    today: Day,
    strict: Sequence[dict[str, object]],
    evidence: Evidence,
    code_like: bool,
    *,
    children: bool = False,
    listed: frozenset[str] | None = None,
) -> list[dict[str, object]]:
    """Typed codes first; then groups the listed procedures reach before the
    secondary ones; within each, adult before under-18 (the reverse when the
    name asks for children), whole names before evidence.

    A group is secondary when only partly matching group names or procedures
    past the listed ones reach it; `listed` None marks none secondary.
    """
    first = [
        item
        for item in strict
        if item["match_type"] == "exact_code"
        or (code_like and item["match_type"] == "prefix_tokens")
    ]
    taken = {cast(str, item["code"]) for item in strict}
    ranked: list[tuple[tuple[bool, bool, int, float, str], dict[str, object]]] = []
    for position, item in enumerate(item for item in strict if item not in first):
        code = cast(str, item["code"])
        item["secondary"] = False
        ranked.append(
            ((False, today.under_18(code) != children, 0, float(position), code), item)
        )
    for code, value in evidence.scores.items():
        if code in taken:
            continue
        entry = today.entry(today.in_force[code])
        entry["match_type"] = evidence.reached[code]
        secondary = listed is not None and code not in listed
        entry["secondary"] = secondary
        ranked.append(
            (
                (
                    secondary,
                    today.under_18(code) != children,
                    1,
                    -value,
                    code,
                ),
                entry,
            )
        )
    ranked.sort(key=lambda pair: pair[0])
    results = [*first, *(item for _key, item in ranked)]
    for result in results:
        _ = result.setdefault("secondary", False)
        known = today.in_force.get(cast(str, result["code"]))
        if known is not None:
            for key, field in today.entry(known).items():
                _ = result.setdefault(key, field)
    return results


def answer_name(
    connection: sqlite3.Connection,
    index: GroupIndex,
    query: SearchQuery,
    day: date,
    analyzer: PolishMorphology,
    cache: BundleCache,
    *,
    limit: int = 10,
) -> dict[str, object]:
    """Groups and procedures for a name, each group with its base points.

    Group names that match every word keep their place, as before. Groups
    then follow from the procedures and diagnoses whose attachment 9 lists
    name them and from partly matching group names, adult groups before
    under-18 ones and commonly settled groups before rare ones.
    """
    if not 1 <= limit <= 20:
        raise ValueError("invalid name search limit")
    answer = search_groups(connection, index, query, day, analyzer, limit=20)
    today = _day(
        connection, cache, analyzer, cast(dict[str, object], answer["ruleset"]), day
    )
    evidence = Evidence((), (), {}, {}, False)
    limited = False
    if not query.code_like:
        try:
            with query_budget(connection, seconds=_EVIDENCE_SECONDS) as budget:
                evidence = _evidence(connection, cache, today, query, analyzer, budget)
        except QueryLimitError:
            limited = True
    results = ordered_groups(
        today,
        cast(list[dict[str, object]], answer["results"]),
        evidence,
        query.code_like,
        children=asks_for_children(query.tokens),
        listed=lead_groups(today, evidence.procedures),
    )
    answer["results"] = results[:limit]
    answer["truncated"] = len(results) > limit
    answer["points_kind"] = POINTS_KIND
    answer["points_label"] = POINTS_LABEL
    answer["groups_withheld"] = "likely_non_hospital" if evidence.withheld else None
    answer["name_ranking"] = "limit_reached" if limited else "complete"
    answer["spelling"] = spelling_answer(query, evidence.corrections)
    procedures = evidence.procedures[:limit]
    if query.code_like:
        typed = query.code_key.rstrip(".")
        procedures = (Candidate(0, 0, typed, 1.0, 1, "exact_code"),)
    answer["procedures"] = procedure_answer(connection, today, procedures)
    answer["wards"] = number_wards(_entries(answer))
    return answer


_WARD_ORDER = {ward.slug: position for position, ward in enumerate(WARDS)}


def _entries(answer: Mapping[str, object]) -> list[dict[str, object]]:
    """Every group entry of an answer: results, procedures' and children's groups."""
    found = [
        item
        for item in cast(list[dict[str, object]], answer["results"])
        if "wards" in item
    ]
    procedures = cast(dict[str, object], answer["procedures"])
    for procedure in cast(list[dict[str, object]], procedures["results"]):
        found.extend(cast(list[dict[str, object]], procedure["groups"]))
        for child in cast(list[dict[str, object]], procedure["billable_children"]):
            found.extend(cast(list[dict[str, object]], child.get("groups", [])))
    return found


def number_wards(entries: Sequence[dict[str, object]]) -> list[str]:
    """The wards the entries name, in picker order; each entry's ward slugs
    become positions in that list, so dozens of groups repeat no slug."""
    unique = list({id(entry): entry for entry in entries}.values())
    named = sorted(
        {slug for entry in unique for slug in cast(list[str], entry["wards"])},
        key=_WARD_ORDER.__getitem__,
    )
    position = {slug: index for index, slug in enumerate(named)}
    for entry in unique:
        entry["wards"] = [position[slug] for slug in cast(list[str], entry["wards"])]
    return named


def code_groups(today: Day, code: str) -> list[CatalogGroup]:
    """Groups in force that list the code: adult first, then commonly settled."""
    if today.lists is None:
        return []
    return sorted(
        (
            today.in_force[group]
            for group in today.lists.procedures.get(code, ())
            if group in today.in_force
        ),
        key=lambda group: (
            today.under_18(group.code),
            -today.settled.get(group.code, 0),
            group.code,
        ),
    )


def billable_children(today: Day, code: str) -> list[str]:
    """Codes below a code on no list that a group in force lists that day,
    so 45.23 leads to 45.231 and 45.239."""
    lists = today.lists
    if lists is None or code_groups(today, code):
        return []
    return [
        other
        for other in _descendants(lists.listed, code)
        if not today.in_force.keys().isdisjoint(lists.procedures[other])
    ]


def _child_entry(
    today: Day, child: str, labels: Mapping[str, str], typed: bool
) -> dict[str, object]:
    """A listed child; under a typed code it carries its groups, so the code
    reaches points without a name ranking to bring them."""
    entry: dict[str, object] = {"code": child, "label": labels.get(child, "")}
    if typed:
        groups = code_groups(today, child)
        entry["group_count"] = len(groups)
        entry["groups"] = [today.entry(group) for group in groups[:GROUPS_PER_CODE]]
    return entry


def procedure_answer(
    connection: sqlite3.Connection, today: Day, procedures: Sequence[Candidate]
) -> dict[str, object]:
    if today.conditions is None or today.lists is None:
        return {"status": "not_covered", "results": []}
    release = today.conditions.icd9_release_id
    children = {item.code: billable_children(today, item.code) for item in procedures}
    wanted = [item.code for item in procedures]
    wanted.extend(
        child for codes in children.values() for child in codes[:CHILDREN_PER_CODE]
    )
    with query_budget(connection):
        labels = _labels(connection, release, wanted)
    results: list[dict[str, object]] = []
    for item in procedures:
        if item.match_type == "exact_code" and item.code not in labels:
            continue
        groups = code_groups(today, item.code)
        below = children[item.code]
        results.append(
            {
                "code": item.code,
                "label": labels.get(item.code, ""),
                "match_type": item.match_type,
                "billable": bool(groups),
                "group_count": len(groups),
                "groups": [today.entry(group) for group in groups[:GROUPS_PER_CODE]],
                "billable_child_count": len(below),
                "billable_children": [
                    _child_entry(today, child, labels, item.match_type == "exact_code")
                    for child in below[:CHILDREN_PER_CODE]
                ],
            }
        )
    return {
        "status": "ok",
        "release_id": release,
        "lists_release_id": today.conditions.release_id,
        "results": results,
    }
