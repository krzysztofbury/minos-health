"""Free-text names to dictionary codes, JGP groups and base points (#403).

Every index here comes from one verified bundle and is built once per pool,
before readiness, into its BundleCache. A request analyses only its own words;
no query is cached or logged.
"""

import json
import math
import sqlite3
import sys
from array import array
from bisect import bisect_left
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import cast

from minos.domain.morphology import PolishMorphology
from minos.domain.normalization import normalize_description
from minos.domain.reference import ArtifactError
from minos.domain.search import (
    Correction,
    MatchType,
    SearchQuery,
    SearchRequest,
    text_tokens,
)
from minos.ingest.jgp_conditions_manifest import ConditionsManifest
from minos.store.bundle_cache import BundleCache
from minos.store.jgp_ruleset import POINTS_KIND, POINTS_LABEL, points_display
from minos.store.jgp_search import GroupIndex, search_groups
from minos.store.query_budget import QueryBudget
from minos.store.search_jgp import conditions_on
from minos.store.word_index import Ranked, WordIndex

MAX_DICTIONARY_ROWS = 400_000
MAX_LIST_ROWS = 600_000
MAX_CONDITIONS = 20_000
CANDIDATES = 30
GROUPS_PER_CODE = 20
# Why: weights measured on the development half of the price-list set (#403).
_DIAGNOSIS_WEIGHT = 0.5
_NAME_WEIGHT = 1.0
_RANK_DECAY = 0.97
_INHERITED_WEIGHT = 0.9
_MAX_INHERITED = 30
_NON_HOSPITAL_MARGIN = 0.8
_FULL_COVERAGE_WINDOW = 5
_TITLE_DEPTH = 3
_CONTEXT_WEIGHT = 0.9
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
class Candidate:
    """One concept a name reached, best document first."""

    ordinal: int
    document: int
    code: str
    score: float
    matched: int
    match_type: MatchType


@dataclass(frozen=True)
class NameMatches:
    candidates: tuple[Candidate, ...]
    corrections: tuple[Correction, ...]


@dataclass(frozen=True)
class _Dictionary:
    words: WordIndex
    documents: array[int]
    owners: array[int]
    shared: Mapping[int, tuple[int, ...]]
    codes: Mapping[int, str]

    def owners_of(self, position: int) -> tuple[int, ...]:
        return self.shared.get(position) or (self.owners[position],)


@dataclass(frozen=True)
class _Group:
    code: str
    name: str
    catalog: str
    start: str
    end: str | None
    procedural: bool
    hospitalization: int | None


@dataclass(frozen=True)
class _Catalog:
    names: WordIndex
    groups: tuple[_Group, ...]


@dataclass(frozen=True)
class _Lists:
    procedures: Mapping[str, tuple[str, ...]]
    diagnoses: Mapping[str, tuple[str, ...]]
    defining: Mapping[str, tuple[str, ...]]
    listed: tuple[str, ...]
    defining_listed: tuple[str, ...]
    under_18: frozenset[str]


def match_type(hit: Ranked, tokens: int) -> MatchType:
    if hit.kind == "corrected":
        return "corrected_tokens"
    if hit.matched < tokens:
        return "partial_tokens"
    if hit.kind == "inner":
        return "substring"
    if hit.kind == "folded":
        return "folded_tokens"
    if hit.kind == "form":
        return "morphology_tokens"
    return "prefix_tokens"


def _has_table(connection: sqlite3.Connection, name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        is not None
    )


def _dictionary(
    connection: sqlite3.Connection, release: str, language: str
) -> _Dictionary:
    cursor = connection.execute(
        """SELECT document.id, document.normalized_text,
            document.description_type, owner.concept_ordinal
        FROM search_document AS document
        JOIN search_owner AS owner
          ON owner.source_release_id=document.source_release_id
         AND owner.document_id=document.id
        WHERE document.source_release_id=? AND document.language=?
        ORDER BY document.id, owner.concept_ordinal LIMIT ?""",
        (release, language, MAX_DICTIONARY_ROWS + 1),
    )
    texts: list[tuple[str, float]] = []
    documents: array[int] = array("i")
    owners: array[int] = array("i")
    shared: dict[int, tuple[int, ...]] = {}
    own: dict[int, str] = {}
    preferred: list[bool] = []
    count = 0
    for document, text, kind, owner in cast(
        Iterable[tuple[int, str, str, int]], cursor
    ):
        count += 1
        if count > MAX_DICTIONARY_ROWS:
            raise ArtifactError("name index exceeds dictionary row bound")
        if kind == "preferred":
            _ = own.setdefault(owner, text)
        if documents and documents[-1] == document:
            position = len(documents) - 1
            shared[position] = (*shared.get(position, (owners[position],)), owner)
            continue
        documents.append(document)
        owners.append(owner)
        preferred.append(kind == "preferred")
        texts.append((text, _CONTEXT_WEIGHT if kind == "context" else 1.0))
    codes = dict(
        cast(
            Iterable[tuple[int, str]],
            connection.execute(
                """SELECT node_ordinal, lookup_code FROM concept
                WHERE source_release_id=? LIMIT ?""",
                (release, MAX_DICTIONARY_ROWS + 1),
            ),
        )
    )
    titles = _titles(connection, release, own, codes)
    texts = [
        (titles.get(owners[position], text), weight)
        if preferred[position] and position not in shared
        else (text, weight)
        for position, (text, weight) in enumerate(texts)
    ]
    lemmas: dict[str, list[str]] = {}
    if _has_table(connection, "search_word_lemma"):
        for lemma, word in cast(
            Iterable[tuple[str, str]],
            connection.execute(
                """SELECT lemma, word FROM search_word_lemma
                WHERE source_release_id=? AND language=? LIMIT ?""",
                (release, language, MAX_DICTIONARY_ROWS + 1),
            ),
        ):
            lemmas.setdefault(word, []).append(lemma)
        if sum(len(items) for items in lemmas.values()) > MAX_DICTIONARY_ROWS:
            raise ArtifactError("name index exceeds lemma bound")
    return _Dictionary(WordIndex(texts, lemmas), documents, owners, shared, codes)


def _titles(
    connection: sqlite3.Connection,
    release: str,
    own: Mapping[int, str],
    codes: Mapping[int, str],
) -> dict[int, str]:
    """Each concept's own title, prefixed by its parent's when it refines it.

    A subcategory such as E10.9 "Bez powikłań" only means something under
    E10 "Cukrzyca insulinozależna"; ranked alone it ties with every sibling
    of the same wording under other parents. A child refines its parent when
    its code extends the parent's code and its title shares no word with it.
    """
    parents = dict(
        cast(
            list[tuple[int, int]],
            connection.execute(
                """SELECT relation.child_ordinal, min(relation.parent_ordinal)
                FROM reference_relation AS relation
                JOIN concept AS parent
                  ON parent.source_release_id=relation.source_release_id
                 AND parent.node_ordinal=relation.parent_ordinal
                WHERE relation.source_release_id=?
                GROUP BY relation.child_ordinal LIMIT ?""",
                (release, MAX_DICTIONARY_ROWS + 1),
            ).fetchall(),
        )
    )
    titles: dict[int, str] = {}

    def title(owner: int, depth: int) -> str:
        known = titles.get(owner)
        if known is not None:
            return known
        text = own.get(owner, "")
        parent = parents.get(owner)
        if (
            depth < _TITLE_DEPTH
            and parent is not None
            and parent in own
            and codes.get(owner, "").startswith(codes.get(parent, "\0"))
        ):
            above = title(parent, depth + 1)
            if text and set(text_tokens(text)).isdisjoint(text_tokens(above)):
                text = f"{above} {text}"
        titles[owner] = text
        return text

    for owner in own:
        _ = title(owner, 0)
    return {owner: text for owner, text in titles.items() if text != own.get(owner)}


def _dictionary_for(
    connection: sqlite3.Connection, cache: BundleCache, release: str, language: str
) -> _Dictionary:
    return cache.get(
        ("name_dictionary", release, language),
        lambda: _dictionary(connection, release, language),
    )


def _variants(
    tokens: Sequence[str], analyzer: PolishMorphology
) -> tuple[tuple[str, ...], ...]:
    return tuple(analyzer.variants(token) for token in tokens)


def _rank(
    dictionary: _Dictionary,
    tokens: Sequence[str],
    variants: Sequence[Sequence[str]],
    budget: QueryBudget,
    *,
    limit: int,
    exclude: frozenset[int] | None = None,
) -> NameMatches:
    ranking = dictionary.words.rank(tokens, variants, limit=1000, budget=budget)
    seen: set[int] = set(exclude or ())
    found: list[Candidate] = []
    for hit in ranking.hits:
        for owner in dictionary.owners_of(hit.position):
            if owner in seen:
                continue
            seen.add(owner)
            found.append(
                Candidate(
                    owner,
                    dictionary.documents[hit.position],
                    dictionary.codes[owner],
                    hit.score,
                    hit.matched,
                    match_type(hit, ranking.tokens),
                )
            )
        if len(found) >= limit:
            break
    return NameMatches(tuple(found[:limit]), ranking.corrections)


def rank_dictionary(
    connection: sqlite3.Connection,
    request: SearchRequest,
    analyzer: PolishMorphology,
    cache: BundleCache,
    budget: QueryBudget,
    *,
    exclude: frozenset[int],
    limit: int,
) -> NameMatches:
    """Concepts a name reaches by some of its words, fuller matches first."""
    if request.release_id is None:
        raise ValueError("name ranking needs a resolved release")
    dictionary = _dictionary_for(
        connection, cache, request.release_id, request.language
    )
    tokens = request.query.tokens
    return _rank(
        dictionary,
        tokens,
        _variants(tokens, analyzer),
        budget,
        limit=limit,
        exclude=exclude,
    )


def _catalog(
    connection: sqlite3.Connection, release: str, analyzer: PolishMorphology
) -> _Catalog:
    rows = cast(
        list[tuple[str, str, str, str, str | None, int, int | None]],
        connection.execute(
            """SELECT grouped.code, grouped.name, grouped.catalog,
                grouped.service_from, grouped.service_to, grouped.procedural,
                value.amount
            FROM group_definition AS grouped
            LEFT JOIN group_base_value AS value
              ON value.release_id=grouped.release_id
             AND value.catalog=grouped.catalog
             AND value.source_row=grouped.source_row
             AND value.measure='hospitalization'
            WHERE grouped.release_id=?
            ORDER BY grouped.catalog, grouped.source_row LIMIT 20001""",
            (release,),
        ).fetchall(),
    )
    if len(rows) > 20_000:
        raise ArtifactError("name index exceeds group bound")
    groups = tuple(
        _Group(code, name, catalog, start, end, bool(procedural), amount)
        for code, name, catalog, start, end, procedural, amount in rows
    )
    texts = [normalize_description(group.name) for group in groups]
    lemmas: dict[str, tuple[str, ...]] = {}
    for text in texts:
        for token in text_tokens(text):
            if token not in lemmas and len(token) <= 64:
                lemmas[token] = analyzer.variants(token)
    return _Catalog(WordIndex([(text, 1.0) for text in texts], lemmas), groups)


def _dnf(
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
            alternatives = _dnf(nodes, child, depth + 1)
            options = [left | right for left in options for right in alternatives][:64]
        return options
    if kind == "any":
        options = []
        for child in children:
            options.extend(_dnf(nodes, child, depth + 1))
        return options[:64] or [frozenset()]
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
            for option in _dnf(nodes, root, 0):
                if len(option) != 1:
                    continue
                (selector,) = tuple(option)
                if selector is None:
                    continue
                for list_id in selectors.get(selector, ()):
                    for code in members.get(list_id, ()):
                        defining.setdefault(code, set()).add(group)
    return defining


def _lists(connection: sqlite3.Connection, release: str) -> _Lists:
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
    return _Lists(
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
    if not _has_table(connection, "jgp_group_statistic"):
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


def _procedure_groups(lists: _Lists, code: str) -> tuple[frozenset[str], bool]:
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


def _defines(lists: _Lists, code: str, hospital: frozenset[str]) -> bool:
    """The code's own list, or a descendant's, alone opens a procedural group."""
    return any(
        not hospital.isdisjoint(lists.defining[other])
        for other in (code, *_descendants(lists.defining_listed, code))
        if other in lists.defining
    )


def _non_hospital(
    lists: _Lists,
    procedures: Sequence[Candidate],
    tokens: int,
    hospital: frozenset[str],
) -> bool:
    """The best explanation of the name is a procedure that opens no group.

    It must explain more than a third of the words; a weaker match says
    nothing about what the name is.

    Consultations, imaging and laboratory tests sit on attachment 9 lists, if
    at all, only beside another required procedure; their own list never
    makes a hospital group.
    """
    if (
        not procedures
        or procedures[0].matched * 3 <= tokens
        or _defines(lists, procedures[0].code, hospital)
    ):
        return False
    window = procedures[:_FULL_COVERAGE_WINDOW]
    full = [item for item in window if item.matched >= tokens]
    if full and not any(_defines(lists, item.code, hospital) for item in full):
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
) -> _Catalog:
    return cache.get(
        ("group_names", release), lambda: _catalog(connection, release, analyzer)
    )


def _lists_for(
    connection: sqlite3.Connection, cache: BundleCache, release: str
) -> _Lists:
    return cache.get(("group_lists", release), lambda: _lists(connection, release))


def _settled_for(
    connection: sqlite3.Connection, cache: BundleCache
) -> Mapping[str, int]:
    return cache.get(("group_settlements",), lambda: _settled(connection))


def prepare_dictionaries(
    connection: sqlite3.Connection, cache: BundleCache, *, system: str | None = None
) -> None:
    """Build the word index of each searchable release (of one system, if given).

    Dictionary search ranks partial and misspelt names only from these: one
    build reads a whole release, far past one request's query budget.
    """
    for (release,) in cast(
        list[tuple[str]],
        connection.execute(
            """SELECT id FROM source_release
            WHERE id NOT IN (SELECT key FROM json_each(coalesce(
                (SELECT value FROM build_metadata WHERE key='supporting_sources'), '{}')))
              AND (? IS NULL OR system=?)
            ORDER BY id LIMIT 33""",
            (system, system),
        ).fetchall(),
    ):
        _ = _dictionary_for(connection, cache, release, "pl")


def prepare(
    connection: sqlite3.Connection, cache: BundleCache, analyzer: PolishMorphology
) -> None:
    """Build every name index of the bundle's searchable releases up front."""
    prepare_dictionaries(connection, cache)
    _ = _settled_for(connection, cache)
    if not _has_table(connection, "group_definition"):
        return
    for (catalog,) in cast(
        list[tuple[str]],
        connection.execute("SELECT id FROM catalog_release ORDER BY id").fetchall(),
    ):
        _ = _catalog_for(connection, cache, catalog, analyzer)
    if _has_table(connection, "search_jgp_member"):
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
class _Day:
    """What one service date makes of the bundle's catalog and lists."""

    date_text: str
    act: object
    catalog: _Catalog
    in_force: Mapping[str, _Group]
    hospital: frozenset[str]
    settled: Mapping[str, int]
    conditions: ConditionsManifest | None
    lists: _Lists | None

    def under_18(self, code: str) -> bool:
        return self.lists is not None and code in self.lists.under_18

    def entry(self, group: _Group) -> dict[str, object]:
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
        }


@dataclass(frozen=True)
class _Evidence:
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
) -> _Day:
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
    return _Day(
        date_text,
        ruleset["act_number"],
        catalog,
        in_force,
        frozenset(code for code, group in in_force.items() if group.procedural),
        _settled_for(connection, cache),
        conditions,
        None
        if conditions is None or not _has_table(connection, "search_jgp_member")
        else _lists_for(connection, cache, conditions.release_id),
    )


def _through_procedures(
    today: _Day, procedures: Sequence[Candidate]
) -> dict[str, float]:
    through: dict[str, float] = {}
    if today.lists is None:
        return through
    for rank, item in enumerate(procedures):
        groups, inherited = _procedure_groups(today.lists, item.code)
        weight = item.score * _RANK_DECAY**rank
        weight *= _INHERITED_WEIGHT if inherited else 1.0
        for group in groups & today.hospital:
            through[group] = max(through.get(group, 0.0), weight)
    return through


def _through_diagnoses(today: _Day, diagnoses: Sequence[Candidate]) -> dict[str, float]:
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


def _evidence(
    connection: sqlite3.Connection,
    cache: BundleCache,
    today: _Day,
    query: SearchQuery,
    analyzer: PolishMorphology,
    budget: QueryBudget,
) -> _Evidence:
    tokens = query.tokens
    variants = _variants(tokens, analyzer)
    procedures: tuple[Candidate, ...] = ()
    diagnoses: tuple[Candidate, ...] = ()
    corrections: tuple[Correction, ...] = ()
    if today.conditions is not None:
        ranked = _rank(
            _dictionary_for(connection, cache, today.conditions.icd9_release_id, "pl"),
            tokens,
            variants,
            budget,
            limit=CANDIDATES,
        )
        procedures, corrections = ranked.candidates, ranked.corrections
        diagnoses = _rank(
            _dictionary_for(connection, cache, today.conditions.icd10_release_id, "pl"),
            tokens,
            variants,
            budget,
            limit=CANDIDATES,
        ).candidates
    names = today.catalog.names.rank(tokens, variants, limit=200, budget=budget)
    named: dict[str, float] = {}
    for hit in names.hits:
        code = today.catalog.groups[hit.position].code
        if code in today.in_force:
            named[code] = max(named.get(code, 0.0), hit.score)
    withheld = today.lists is not None and _non_hospital(
        today.lists, procedures, len(dict.fromkeys(tokens)), today.hospital
    )
    if withheld:
        return _Evidence(procedures, corrections or names.corrections, {}, {}, True)
    through = _through_procedures(today, procedures)
    listed = _through_diagnoses(today, diagnoses)
    ceiling = math.log1p(max(today.settled.values(), default=0))
    scores: dict[str, float] = {}
    reached: dict[str, str] = {}
    for code in set(through) | set(named):
        value = (
            through.get(code, 0.0)
            + _DIAGNOSIS_WEIGHT * listed.get(code, 0.0)
            + _NAME_WEIGHT * named.get(code, 0.0)
        )
        if ceiling:
            value *= 1 + math.log1p(today.settled.get(code, 0)) / ceiling
        scores[code] = value
        reached[code] = (
            "procedure_list"
            if through.get(code, 0.0) >= named.get(code, 0.0)
            else "partial_tokens"
        )
    return _Evidence(
        procedures, corrections or names.corrections, scores, reached, False
    )


def _ordered(
    today: _Day,
    strict: Sequence[dict[str, object]],
    evidence: _Evidence,
    code_like: bool,
) -> list[dict[str, object]]:
    """Typed codes first; then adult before under-18, whole names before evidence."""
    first = [
        item
        for item in strict
        if item["match_type"] == "exact_code"
        or (code_like and item["match_type"] == "prefix_tokens")
    ]
    taken = {cast(str, item["code"]) for item in strict}
    ranked: list[tuple[tuple[bool, int, float, str], dict[str, object]]] = []
    for position, item in enumerate(item for item in strict if item not in first):
        code = cast(str, item["code"])
        ranked.append(((today.under_18(code), 0, float(position), code), item))
    for code, value in evidence.scores.items():
        if code in taken:
            continue
        entry = today.entry(today.in_force[code])
        entry["match_type"] = evidence.reached[code]
        ranked.append(((today.under_18(code), 1, -value, code), entry))
    ranked.sort(key=lambda pair: pair[0])
    results = [*first, *(item for _key, item in ranked)]
    for result in results:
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
    budget = QueryBudget()
    today = _day(
        connection, cache, analyzer, cast(dict[str, object], answer["ruleset"]), day
    )
    evidence = (
        _Evidence((), (), {}, {}, False)
        if query.code_like
        else _evidence(connection, cache, today, query, analyzer, budget)
    )
    results = _ordered(
        today,
        cast(list[dict[str, object]], answer["results"]),
        evidence,
        query.code_like,
    )
    answer["results"] = results[:limit]
    answer["truncated"] = len(results) > limit
    answer["points_kind"] = POINTS_KIND
    answer["points_label"] = POINTS_LABEL
    answer["groups_withheld"] = (
        "procedure_opens_no_group" if evidence.withheld else None
    )
    answer["spelling"] = spelling_answer(query, evidence.corrections)
    answer["procedures"] = _procedure_answer(
        connection, today, evidence.procedures[:limit]
    )
    budget.check()
    return answer


def spelling_answer(
    query: SearchQuery, corrections: Sequence[Correction]
) -> dict[str, object] | None:
    """The query as searched, for a "showing results for" line."""
    if not corrections:
        return None
    used = {item.typed: item.used for item in corrections}
    return {
        "query": " ".join(used.get(token, token) for token in query.tokens),
        "corrections": [
            {"typed": item.typed, "used": item.used} for item in corrections
        ],
    }


def _procedure_answer(
    connection: sqlite3.Connection, today: _Day, procedures: Sequence[Candidate]
) -> dict[str, object]:
    if today.conditions is None or today.lists is None:
        return {"status": "not_covered", "results": []}
    lists = today.lists
    release = today.conditions.icd9_release_id
    labels = _labels(connection, release, [item.code for item in procedures])
    results: list[dict[str, object]] = []
    for item in procedures:
        groups = sorted(
            (
                today.in_force[code]
                for code in lists.procedures.get(item.code, ())
                if code in today.in_force
            ),
            key=lambda group: (
                today.under_18(group.code),
                -today.settled.get(group.code, 0),
                group.code,
            ),
        )
        results.append(
            {
                "code": item.code,
                "label": labels.get(item.code, ""),
                "match_type": item.match_type,
                "billable": bool(groups),
                "group_count": len(groups),
                "groups": [today.entry(group) for group in groups[:GROUPS_PER_CODE]],
            }
        )
    return {
        "status": "ok",
        "release_id": release,
        "lists_release_id": today.conditions.release_id,
        "results": results,
    }
