"""Free-text names to dictionary concepts: partial, inflected, misspelt and
expanded words (#403).

Each release's word index comes from one verified bundle, stored there from
schema 13 and built from its rows before that. It enters the pool's BundleCache
before readiness. A request analyses only its own words; no query is cached or
logged.
"""

import re
import sqlite3
from array import array
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import islice
from operator import eq
from typing import cast

from minos.domain.morphology import PolishMorphology
from minos.domain.reference import ArtifactError
from minos.domain.search import (
    Correction,
    MatchType,
    SearchQuery,
    SearchRequest,
    text_tokens,
)
from minos.store.bundle_cache import BundleCache
from minos.store.name_index import (
    MAX_DICTIONARY_ROWS,
    ascending,
    load_index,
    shares_documents,
    stores_name_indexes,
)
from minos.store.name_vocabulary import Meaning, Part, vocabulary
from minos.store.query_budget import QueryBudget
from minos.store.word_index import MAX_SLOTS, Ranked, Slot, WordIndex, literal_word

_TITLE_DEPTH = 3
_CONTEXT_WEIGHT = 0.9
# Why: an expanded word stands for the typed one, a little less surely (#403).
_EXPANDED_WEIGHT = 0.9


_ENDS = """SELECT count(*) FROM search_document
    WHERE source_release_id = :release_id AND id IN (:first, :last)"""
# Why: releases of a line share documents, so an end may belong to another release.
_SHARED_ENDS = """SELECT count(*) FROM search_document_record
    WHERE line = (SELECT line FROM release_version WHERE release_id = :release_id)
      AND id IN (:first, :last)"""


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
class Dictionary:
    words: WordIndex
    documents: array[int]
    owners: array[int]
    shared: Mapping[int, tuple[int, ...]]
    codes: Mapping[int, str]

    def owners_of(self, position: int) -> tuple[int, ...]:
        return self.shared.get(position) or (self.owners[position],)

    def rows(self) -> tuple[array[int], array[int]]:
        """Each (document, owner) pair in order, as `_owned` reads them back."""
        documents: array[int] = array("i")
        owners: array[int] = array("i")
        for position, document in enumerate(self.documents):
            for owner in self.owners_of(position):
                documents.append(document)
                owners.append(owner)
        return documents, owners


def _owned(
    documents: array[int], owners: array[int], *, numbered: bool
) -> tuple[array[int], array[int], dict[int, tuple[int, ...]]]:
    """Documents once each, with their first owner and any shared owners.

    Rows follow the order of the release. Before schema 14 its documents are
    numbered in that order; shared documents keep one number in every release.
    """
    if numbered and ascending(documents):
        return documents, owners, {}
    if not numbered and not any(
        map(eq, documents, islice(documents, 1, None), strict=False)
    ):
        return documents, owners, {}
    unique: array[int] = array("i")
    first: array[int] = array("i")
    shared: dict[int, tuple[int, ...]] = {}
    for document, owner in zip(documents, owners, strict=True):
        if unique and unique[-1] == document:
            position = len(unique) - 1
            shared[position] = (*shared.get(position, (first[position],)), owner)
        elif numbered and unique and unique[-1] > document:
            raise ArtifactError("name index documents are not in order")
        else:
            unique.append(document)
            first.append(owner)
    return unique, first, shared


def match_type(hit: Ranked, tokens: int) -> MatchType:
    if hit.kind == "corrected":
        return "corrected_tokens"
    if hit.kind == "expanded":
        return "expanded_tokens"
    if hit.matched < tokens:
        return "partial_tokens"
    if hit.kind == "inner":
        return "substring"
    if hit.kind == "folded":
        return "folded_tokens"
    if hit.kind == "form":
        return "morphology_tokens"
    return "prefix_tokens"


def has_table(connection: sqlite3.Connection, name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name=?",
            (name,),
        ).fetchone()
        is not None
    )


def _codes(connection: sqlite3.Connection, release: str) -> dict[int, str]:
    return dict(
        cast(
            Iterable[tuple[int, str]],
            connection.execute(
                """SELECT node_ordinal, lookup_code FROM concept
                WHERE source_release_id=? LIMIT ?""",
                (release, MAX_DICTIONARY_ROWS + 1),
            ),
        )
    )


def _stored_dictionary(
    connection: sqlite3.Connection, release: str, language: str
) -> Dictionary:
    stored = load_index(connection, "dictionary", release, language)
    shared_documents = shares_documents(connection)
    documents, owners, shared = _owned(
        stored.documents, stored.owners, numbered=not shared_documents
    )
    codes = _codes(connection, release)
    if len(documents) != len(stored.columns.norms):
        raise ArtifactError("stored name index has mismatched lengths")
    if documents:
        # Why: a release or a line numbers its documents without gaps.
        first, last = min(documents), max(documents)
        (named,) = cast(
            tuple[int],
            connection.execute(
                _SHARED_ENDS if shared_documents else _ENDS,
                {"release_id": release, "first": first, "last": last},
            ).fetchone(),
        )
        if named != len({first, last}) or not codes.keys() >= set(stored.owners):
            raise ArtifactError("stored name index names another release's rows")
    return Dictionary(WordIndex(stored.columns), documents, owners, shared, codes)


def build_dictionary(
    connection: sqlite3.Connection, release: str, language: str
) -> Dictionary:
    order = (
        "document.node_ordinal, document.description_type"
        if shares_documents(connection)
        else "document.id"
    )
    cursor = connection.execute(
        f"""SELECT document.id, document.normalized_text,
            document.description_type, owner.concept_ordinal
        FROM search_document AS document
        JOIN search_owner AS owner
          ON owner.source_release_id=document.source_release_id
         AND owner.document_id=document.id
        WHERE document.source_release_id=? AND document.language=?
        ORDER BY {order}, owner.concept_ordinal LIMIT ?""",  # nosec B608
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
    codes = _codes(connection, release)
    refined = titles(connection, release, own, codes)
    texts = [
        (refined.get(owners[position], text), weight)
        if preferred[position] and position not in shared
        else (text, weight)
        for position, (text, weight) in enumerate(texts)
    ]
    lemmas: dict[str, list[str]] = {}
    if has_table(connection, "search_word_lemma"):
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
    return Dictionary(WordIndex.build(texts, lemmas), documents, owners, shared, codes)


def titles(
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


def dictionary_for(
    connection: sqlite3.Connection, cache: BundleCache, release: str, language: str
) -> Dictionary:
    return cache.get(
        ("name_dictionary", release, language),
        lambda: (
            _stored_dictionary(connection, release, language)
            if stores_name_indexes(connection)
            else build_dictionary(connection, release, language)
        ),
    )


def word_variants(
    tokens: Sequence[str], analyzer: PolishMorphology
) -> tuple[tuple[str, ...], ...]:
    return tuple(analyzer.variants(token) for token in tokens)


@dataclass(frozen=True)
class NameQuery:
    """A name's typed words and the slots they are ranked by."""

    typed: tuple[str, ...]
    slots: tuple[Slot, ...]
    expansions: tuple[Correction, ...]


def name_query(
    tokens: Sequence[str],
    analyzer: PolishMorphology,
    indexes: Sequence[WordIndex],
) -> NameQuery:
    """Slots for a name: typed words, glossary terms and segmented compounds.

    A glossary term, or a compound no index knows that splits into pinned
    word-formation pieces, becomes one slot per piece. Its first slot keeps
    the typed words too, so a source that spells the term the same way is
    still reached. A word is read as a misspelling only when the Polish
    dictionary, every index and the pinned vocabulary all fail to read it.
    """
    words = vocabulary()
    typed = tuple(tokens)
    variants = dict(zip(typed, word_variants(typed, analyzer), strict=True))
    slots: list[Slot] = []
    expansions: list[Correction] = []
    seen: set[str] = set()
    position = 0
    while position < len(typed):
        token = typed[position]
        size, meaning = words.glossary(typed, position) or (1, None)
        if meaning is None:
            meaning = next(
                (
                    found[1]
                    for lemma in variants[token]
                    if lemma != token
                    and (found := words.glossary((lemma,), 0)) is not None
                ),
                None,
            )
            if meaning is not None:
                meaning = Meaning((token,), meaning.parts, meaning.source)
        if (
            meaning is None
            and not literal_word(token)
            and not any(index.knows(token, variants[token]) for index in indexes)
        ):
            parts = words.segment(token)
            if parts is not None:
                meaning = Meaning((token,), parts, "word_formation")
        if meaning is None:
            if token not in seen:
                seen.add(token)
                correctable = not (
                    analyzer.known(token)
                    or any(index.knows(token, variants[token]) for index in indexes)
                )
                slots.append(Slot(token, ((token, variants[token], 1.0),), correctable))
            position += 1
            continue
        typed_words = set(typed)
        pieces = [
            part
            for part in meaning.parts
            if part.words and typed_words.isdisjoint(part.words)
        ]
        kept = False
        # Why: a term an index already spells is searched as typed, widened in place.
        if len(meaning.typed) == 1 and any(
            index.knows(token, variants[token]) for index in indexes
        ):
            kept = True
            pieces = [
                Part(
                    meaning.typed[0],
                    tuple(word for part in pieces for word in part.words),
                    meaning.status,
                )
            ]
        for number, part in enumerate(pieces):
            alternatives = tuple(
                (word, analyzer.variants(word), _EXPANDED_WEIGHT) for word in part.words
            )
            if number == 0:
                alternatives = (
                    *((word, variants[word], 1.0) for word in meaning.typed),
                    *alternatives,
                )
            slots.append(Slot(meaning.typed[0], alternatives, False))
        expansions.append(
            Correction(
                " ".join(meaning.typed),
                " ".join(word for part in pieces for word in part.words)
                if not kept
                else " ".join(pieces[0].words)
                if pieces
                else meaning.used,
                meaning.source,
                meaning.status,
                kept,
            )
        )
        seen.update(meaning.typed)
        position += size
    return NameQuery(typed, tuple(slots[:MAX_SLOTS]), tuple(expansions))


def rank_query(
    dictionary: Dictionary,
    query: NameQuery,
    budget: QueryBudget,
    *,
    limit: int,
    exclude: frozenset[int] | None = None,
) -> NameMatches:
    ranking = dictionary.words.rank_slots(
        query.slots, query.typed, limit=1000, budget=budget
    )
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
    return NameMatches(tuple(found[:limit]), (*ranking.corrections, *query.expansions))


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
    dictionary = dictionary_for(connection, cache, request.release_id, request.language)
    query = name_query(request.query.tokens, analyzer, (dictionary.words,))
    return rank_query(dictionary, query, budget, limit=limit, exclude=exclude)


def searchable_releases(
    connection: sqlite3.Connection, system: str | None = None
) -> list[str]:
    rows = cast(
        list[tuple[str]],
        connection.execute(
            """SELECT id FROM source_release
            WHERE id NOT IN (SELECT key FROM json_each(coalesce(
                (SELECT value FROM build_metadata WHERE key='supporting_sources'), '{}')))
              AND (? IS NULL OR system=?)
            ORDER BY id LIMIT 33""",
            (system, system),
        ).fetchall(),
    )
    return [release for (release,) in rows]


def prepare_dictionaries(
    connection: sqlite3.Connection, cache: BundleCache, *, system: str | None = None
) -> None:
    """Ready the word index of each searchable release (of one system, if given).

    Dictionary search ranks partial and misspelt names only from these: before
    schema 13 one build reads a whole release, far past a request's budget.
    """
    for release in searchable_releases(connection, system):
        _ = dictionary_for(connection, cache, release, "pl")


def spelling_answer(
    query: SearchQuery, corrections: Sequence[Correction]
) -> dict[str, object] | None:
    """The query as searched, for a "showing results for" line.

    Spelling corrections and vocabulary expansions are listed alike, each
    with its source; an expansion also carries its entry's review status.
    """
    if not corrections:
        return None
    searched = " ".join(query.tokens)
    shown: dict[str, list[str]] = {}
    for item in corrections:
        text = f"{item.typed} ({item.used})" if item.kept else item.used
        if text not in shown.setdefault(item.typed, []):
            shown[item.typed].append(text)
    for typed, texts in shown.items():
        found = re.search(r"(?<!\w)" + re.escape(typed) + r"(?!\w)", searched)
        if found is not None:
            searched = (
                searched[: found.start()] + " / ".join(texts) + searched[found.end() :]
            )
    return {
        "query": searched,
        "corrections": [
            {
                "typed": item.typed,
                "used": item.used,
                "source": item.source,
                "review_status": item.review_status,
                "typed_kept": item.kept,
            }
            for item in corrections
        ],
    }
