"""Rank one release's names by words: partial, inflected, inner and misspelt words.

Built once per release by the bundle build; a query only reads it.
"""

import math
from array import array
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import compress, filterfalse, pairwise, repeat
from os.path import commonprefix
from typing import Literal, Self, final

from rapidfuzz.distance import Levenshtein
from rapidfuzz.process import extract

from minos.domain.inflection import same_bare_declension, same_declension
from minos.domain.reference import ArtifactError, QueryLimitError
from minos.domain.search import Correction, fold_polish, text_tokens
from minos.store.name_vocabulary import vocabulary
from minos.store.query_budget import QueryBudget

MAX_DOCUMENTS = 400_000
MAX_POSTINGS = 4_000_000
MAX_VISITS = 1_500_000
MAX_SLOTS = 48
MAX_WORD = 64
_CHECK_EVERY = 256
_LAST = chr(0x10FFFF)
_EXACT = 1.0
_LEMMA = 0.95
_FOLDED = 0.95
_COMPLETION = 0.85
_INNER = 0.8
_STEM_FLOOR = 0.6
_TYPO = (1.0, 0.8, 0.7)
_LITERAL_WORDS = frozenset(("bez", "nie", "z", "typ", "without", "with", "not", "type"))
_WITH = frozenset(("z", "ze", "with"))
_WITHOUT = frozenset(("bez", "without"))
_NEGATIONS = frozenset(("bez", "nie", "without", "not"))

type TermKind = Literal[
    "exact",
    "form",
    "folded",
    "inflected",
    "bare_inflected",
    "stem",
    "inner",
    "expanded",
    "corrected",
]
type _Adder = Callable[[int, float, TermKind], None]
# Why: none of these reads the typed word for certain, so it may still be a misspelling.
_GUESSES = frozenset(("inflected", "bare_inflected", "stem", "inner"))
# Why: a weaker kind explains a hit less directly; a hit reports its weakest.
_STRENGTH: dict[str, int] = {
    "exact": 0,
    "form": 1,
    "folded": 2,
    "inflected": 3,
    "bare_inflected": 4,
    "stem": 5,
    "inner": 6,
    "expanded": 7,
    "corrected": 8,
}


@dataclass(frozen=True)
class Ranked:
    position: int
    score: float
    matched: int
    kind: TermKind


@dataclass(frozen=True)
class Ranking:
    tokens: int
    hits: tuple[Ranked, ...]
    corrections: tuple[Correction, ...]


@dataclass(frozen=True)
class Slot:
    """One query position: the typed word, or a piece of what it stands for.

    Each alternative is (word, its lemmas, similarity factor). Only the typed
    word itself, listed first, may be read as a misspelling, or, when
    `inflectable`, as another case of a source word it shares a stem with.
    """

    token: str
    words: tuple[tuple[str, tuple[str, ...], float], ...]
    correctable: bool
    inflectable: bool = False


@dataclass(frozen=True)
class _Term:
    word: int
    similarity: float
    kind: TermKind


def qualifier(tokens: Sequence[str]) -> tuple[bool, bool, frozenset[str]]:
    words = frozenset(tokens)
    return (
        not words.isdisjoint(_WITH),
        not words.isdisjoint(_WITHOUT),
        frozenset(word for word in words if word.isdecimal()),
    )


def contradicts(
    typed: tuple[bool, bool, frozenset[str]],
    source: tuple[bool, bool, frozenset[str]] | None,
) -> bool:
    """A source name says "without" where the query typed "with" (or the
    reverse), or carries numbers none of which the query typed."""
    if source is None:
        return False
    with_typed, without_typed, numbers = typed
    with_source, without_source, source_numbers = source
    return (
        (with_typed and not without_typed and without_source and not with_source)
        or (without_typed and not with_typed and with_source and not without_source)
        or bool(numbers and source_numbers and numbers.isdisjoint(source_numbers))
    )


def _negated(tokens: Sequence[str]) -> dict[str, str]:
    """Each word typed right after a negation, mapped to that negation."""
    return {
        word: negation
        for negation, word in zip(tokens, tokens[1:], strict=False)
        if negation in _NEGATIONS and word not in _NEGATIONS
    }


def literal_word(token: str) -> bool:
    return (
        len(token) < 4
        or token in _LITERAL_WORDS
        or any(character.isdecimal() for character in token)
    )


@dataclass(frozen=True)
class WordColumns:
    """The flat values a word index is made of; the rest derives from them.

    Words and lemmas are sorted and unique. The run of key `n` in `postings`
    (document positions) or `lemma_words` (word positions) lies between
    entries `n` and `n + 1` of its starts, and is never empty.
    """

    words: tuple[str, ...]
    posting_starts: array[int]
    postings: array[int]
    norms: array[float]
    lemmas: tuple[str, ...]
    lemma_starts: array[int]
    lemma_words: array[int]


def _idf(starts: array[int], documents: int) -> array[float]:
    count = documents or 1
    return array(
        "d",
        (
            math.log((count + 1) / (end - start + 1)) + 1.0
            for start, end in pairwise(starts)
        ),
    )


def word_columns(
    documents: Sequence[tuple[str, float]],
    lemmas: Mapping[str, Iterable[str]],
) -> WordColumns:
    """Tokenise weighted names; the costly step a stored index saves."""
    if len(documents) > MAX_DOCUMENTS:
        raise ArtifactError("word index exceeds document bound")
    ids: dict[str, int] = {}
    found: list[array[int]] = []
    for position, (text, _weight) in enumerate(documents):
        for word in dict.fromkeys(text_tokens(text)):
            if len(word) > MAX_WORD:
                continue
            identity = ids.setdefault(word, len(ids))
            if identity == len(found):
                found.append(array("i"))
            found[identity].append(position)
    if sum(len(items) for items in found) > MAX_POSTINGS:
        raise ArtifactError("word index exceeds posting bound")
    # Why: fresh copies let the scattered first-seen token strings be freed.
    words = tuple("\n".join(sorted(ids)).split("\n")) if ids else ()
    starts: array[int] = array("i", (0,))
    postings: array[int] = array("i")
    for word in words:
        postings.extend(found[ids[word]])
        starts.append(len(postings))
    known = {word: position for position, word in enumerate(words)}
    idf = _idf(starts, len(documents))
    norms: array[float] = array("d")
    for text, weight in documents:
        total = sum(
            idf[known[word]] ** 2
            for word in dict.fromkeys(text_tokens(text))
            if word in known
        )
        norms.append(math.sqrt(total) / weight if total else 1.0)
    return WordColumns(
        words,
        starts,
        postings,
        norms,
        *_keyed(
            (lemma, known[word])
            for word, forms in lemmas.items()
            if word in known
            for lemma in set(forms)
        ),
    )


def _keyed(
    pairs: Iterable[tuple[str, int]],
) -> tuple[tuple[str, ...], array[int], array[int]]:
    """Sorted unique keys, with the starts and values of their runs."""
    keys: list[str] = []
    starts: array[int] = array("i")
    values: array[int] = array("i")
    for key, value in sorted(set(pairs)):
        if not keys or keys[-1] != key:
            keys.append(key)
            starts.append(len(values))
        values.append(value)
    starts.append(len(values))
    return tuple(keys), starts, values


@final
class _Runs:
    """Integer runs under integer keys, in one flat array per index."""

    def __init__(self, starts: array[int], values: array[int]) -> None:
        self._starts = starts
        self._values = values

    def get(self, key: int) -> array[int]:
        if key + 1 >= len(self._starts):
            return array("i")
        return self._values[self._starts[key] : self._starts[key + 1]]


@final
class _Keyed:
    """Integer runs under sorted string keys, with no object per key."""

    def __init__(
        self, keys: tuple[str, ...], starts: array[int], values: array[int]
    ) -> None:
        self._keys = keys
        self._runs = _Runs(starts, values)

    def get(self, key: str) -> array[int]:
        position = bisect_left(self._keys, key)
        if position == len(self._keys) or self._keys[position] != key:
            return array("i")
        return self._runs.get(position)


@final
class WordIndex:
    """Soft TF-IDF cosine over whole words of short source names.

    A query word reaches a source word when they are equal, share a pinned
    lemma, differ only in Polish diacritics the user did not type, share a
    long common beginning (inflection), when the query word sits inside a
    longer source word, or, failing all of those, when it is one or two edits
    away (a likely misspelling, reported back as a correction).
    """

    def __init__(self, columns: WordColumns) -> None:
        self.columns = columns
        self._words = columns.words
        self._blob = "\n" + "\n".join(columns.words) + "\n"
        self._postings = _Runs(columns.posting_starts, columns.postings)
        self._norms = columns.norms
        self._idf = _idf(columns.posting_starts, len(columns.norms))
        # Why: a partial match must never reverse a typed qualifier (#403).
        self._flags = bytearray(len(columns.norms))
        numbers: dict[int, set[str]] = {}
        for position, word in enumerate(columns.words):
            flag = int(word in _WITH) | int(word in _WITHOUT) << 1
            if flag:
                for document in self._postings.get(position):
                    self._flags[document] |= flag
            elif word.isdecimal():
                for document in self._postings.get(position):
                    numbers.setdefault(document, set()).add(word)
        self._numbers = {
            document: frozenset(found) for document, found in numbers.items()
        }
        starts: array[int] = array("i")
        offset = 1
        for word in columns.words:
            starts.append(offset)
            offset += len(word) + 1
        self._starts = starts
        self._by_lemma = _Keyed(
            columns.lemmas, columns.lemma_starts, columns.lemma_words
        )
        self._by_fold = _Keyed(
            *_keyed(
                (fold_polish(word), position)
                for position, word in enumerate(columns.words)
                if fold_polish(word) != word
            )
        )

    @classmethod
    def build(
        cls,
        documents: Sequence[tuple[str, float]],
        lemmas: Mapping[str, Iterable[str]],
    ) -> Self:
        return cls(word_columns(documents, lemmas))

    @property
    def size(self) -> int:
        return len(self._norms)

    def __contains__(self, word: str) -> bool:
        return self._word(word) is not None

    def _word(self, word: str) -> int | None:
        position = bisect_left(self._words, word)
        if position < len(self._words) and self._words[position] == word:
            return position
        return None

    def rank(
        self,
        tokens: Sequence[str],
        variants: Sequence[Sequence[str]],
        *,
        limit: int,
        budget: QueryBudget | None = None,
        fixed: frozenset[str] | None = None,
    ) -> Ranking:
        """Best documents first; ties keep source order.

        A word in `fixed` is known elsewhere (to the Polish dictionary or a
        sibling index), so it is never read as a misspelling here.
        """
        if len(tokens) != len(variants):
            raise ValueError("invalid word ranking request")
        forms = dict(zip(tokens, variants, strict=True))
        return self.rank_slots(
            tuple(
                Slot(
                    token,
                    ((token, tuple(forms[token]), 1.0),),
                    token not in (fixed or ()),
                )
                for token in forms
            ),
            tokens,
            limit=limit,
            budget=budget,
        )

    def rank_slots(
        self,
        slots: Sequence[Slot],
        typed: Sequence[str],
        *,
        limit: int,
        budget: QueryBudget | None = None,
    ) -> Ranking:
        """Rank by slots: each slot is one typed word, or one piece of what a
        typed word stands for, reached by any of its alternative words."""
        if not slots or len(slots) > MAX_SLOTS or not 1 <= limit <= 1000:
            raise ValueError("invalid word ranking request")
        check = _Checker(budget)
        corrections: list[Correction] = []
        weights: list[float] = []
        scores: dict[int, float] = {}
        matched: Counter[int] = Counter()
        meaningful: set[int] = set()
        by_kind: dict[TermKind, set[int]] = {}
        negated = _negated(typed)
        reversed_meaning: set[int] = set()
        visits = 0
        for slot in slots:
            terms, correction = self._slot_terms(slot, check)
            if correction is not None:
                corrections.append(correction)
            weight = max((self._idf[term.word] for term in terms), default=0.0)
            weights.append(weight or self._max_idf())
            values = [term.similarity * self._idf[term.word] for term in terms]
            reached: set[int] = set()
            # Why: best value first, so each document keeps its first, best term.
            for position in sorted(range(len(terms)), key=lambda at: -values[at]):
                term = terms[position]
                items = self._postings.get(term.word)
                visits += len(items)
                if visits > MAX_VISITS:
                    raise QueryLimitError("word ranking exceeds posting limit")
                fresh = set(items)
                fresh.difference_update(reached)
                reached.update(fresh)
                amount = weight * values[position]
                fresh_documents = list(fresh)
                scores.update(
                    zip(
                        fresh_documents,
                        map(
                            amount.__add__,
                            map(scores.get, fresh_documents, repeat(0.0)),
                        ),
                        strict=True,
                    )
                )
                by_kind.setdefault(term.kind, set()).update(fresh)
                check.tick(len(items))
            matched.update(reached)
            if any(not literal_word(word) for word, _, _ in slot.words):
                meaningful.update(reached)
            check.tick(len(reached))
            negation = negated.get(slot.token)
            if negation is not None:
                carried = self._word(negation)
                if carried is not None:
                    reached.difference_update(self._postings.get(carried))
                reversed_meaning.update(reached)
        check.tick(len(scores))
        norm = math.sqrt(sum(value * value for value in weights)) or 1.0
        dropped = reversed_meaning | self._contradicted(qualifier(tuple(typed)), scores)
        norms = self._norms
        documents = list(
            filterfalse(
                dropped.__contains__,
                scores if len(meaningful) == len(scores) else meaningful,
            )
        )
        keys: list[float] = list(
            map(
                float.__truediv__,
                map(float.__neg__, map(scores.__getitem__, documents)),
                map(norms.__getitem__, documents),
                strict=True,
            )
        )
        pairs: Iterable[tuple[float, int]] = zip(keys, documents, strict=True)
        if len(keys) > limit:
            pairs = compress(pairs, map(sorted(keys)[limit - 1].__ge__, keys))
        ranked = sorted(pairs)[:limit]
        strengths = sorted(by_kind, key=lambda kind: -_STRENGTH[kind])

        def weakest(document: int) -> TermKind:
            for kind in strengths:
                if document in by_kind[kind]:
                    return kind
            return "exact"

        return Ranking(
            len(slots),
            tuple(
                Ranked(
                    document,
                    scores[document] / (norm * norms[document]),
                    matched[document],
                    weakest(document),
                )
                for _key, document in ranked
            ),
            tuple(corrections),
        )

    def _contradicted(
        self, typed: tuple[bool, bool, frozenset[str]], documents: Iterable[int]
    ) -> set[int]:
        """The documents `contradicts` would leave out, without a call each."""
        with_typed, without_typed, numbers = typed
        flag = (
            2
            if with_typed and not without_typed
            else 1
            if without_typed and not with_typed
            else None
        )
        if flag is None and not numbers:
            return set()
        flags = self._flags
        found = self._numbers
        return {
            document
            for document in documents
            if flags[document] == flag
            or (
                numbers
                and (source := found.get(document)) is not None
                and numbers.isdisjoint(source)
            )
        }

    def knows(self, token: str, variants: Sequence[str]) -> bool:
        """The word, one of its lemmas or its undiacritised form is indexed."""
        return (
            self._word(token) is not None
            or any(len(self._by_lemma.get(lemma)) for lemma in variants)
            or (fold_polish(token) == token and len(self._by_fold.get(token)) > 0)
        )

    def _max_idf(self) -> float:
        return max(self._idf, default=1.0)

    def _slot_terms(
        self, slot: Slot, check: _Checker
    ) -> tuple[list[_Term], Correction | None]:
        found: dict[int, _Term] = {}
        correction: Correction | None = None
        for position, (word, variants, factor) in enumerate(slot.words):
            if position == 0 and word == slot.token:
                terms, correction = self._terms(
                    word,
                    variants,
                    fixed=not slot.correctable,
                    inflectable=slot.inflectable,
                    check=check,
                )
            else:
                terms = [
                    _Term(term.word, term.similarity * factor, "expanded")
                    for term in self._expand(word, variants, check)
                ]
            for term in terms:
                current = found.get(term.word)
                if current is None or current.similarity < term.similarity:
                    found[term.word] = term
        return list(found.values()), correction

    def _terms(
        self,
        token: str,
        variants: tuple[str, ...],
        *,
        fixed: bool,
        inflectable: bool,
        check: _Checker,
    ) -> tuple[list[_Term], Correction | None]:
        terms = self._expand(token, variants, check, inflectable=inflectable)
        if (
            fixed
            or literal_word(token)
            or any(term.kind not in _GUESSES for term in terms)
        ):
            return terms, None
        used = self._misspelling(token, check)
        if used is None:
            return terms, None
        factor = _TYPO[min(Levenshtein.distance(token, used), 2)]
        corrected = [
            _Term(term.word, term.similarity * factor, "corrected")
            for term in self._expand(used, (used,), check)
        ]
        return corrected + [term for term in terms if term.kind == "inner"], Correction(
            token, used
        )

    def _expand(
        self,
        token: str,
        variants: tuple[str, ...],
        check: _Checker,
        *,
        inflectable: bool = False,
    ) -> list[_Term]:
        found: dict[int, _Term] = {}

        def add(word: int, similarity: float, kind: TermKind) -> None:
            current = found.get(word)
            if current is None or current.similarity < similarity:
                found[word] = _Term(word, similarity, kind)

        exact = self._word(token)
        if exact is not None:
            add(exact, _EXACT, "exact")
        if literal_word(token):
            return list(found.values())
        for lemma in variants:
            for word in self._by_lemma.get(lemma):
                add(word, _LEMMA, "form")
        # Why: a typed diacritic is deliberate, so only bare input is widened.
        if fold_polish(token) == token:
            for word in self._by_fold.get(token):
                add(word, _FOLDED, "folded")
        self._stems(token, add, check, inflectable=inflectable)
        self._inner(token, add, check)
        return list(found.values())

    def _stems(
        self, token: str, add: _Adder, check: _Checker, *, inflectable: bool
    ) -> None:
        def similar(word: str) -> TermKind:
            if inflectable and same_declension(token, word):
                return "inflected"
            if inflectable and same_bare_declension(token, word):
                return "bare_inflected"
            return "stem"

        # Why: Polish genitive plurals drop the ending (żyła, żył; rana, ran).
        for length in range(max(3, math.ceil(len(token) * 0.65)), len(token)):
            shorter = self._word(token[:length])
            if shorter is not None:
                add(shorter, _LEMMA * length / len(token), similar(token[:length]))
        stem = token[: max(4, math.ceil(len(token) * 0.6))]
        low = bisect_left(self._words, stem)
        high = bisect_right(self._words, stem + _LAST)
        for position in range(low, high):
            check.tick(1)
            word = self._words[position]
            shared = 0
            for left, right in zip(token, word, strict=False):
                if left != right:
                    break
                shared += 1
            if shared == len(token) and len(word) > len(token):
                add(position, _COMPLETION, "form")
                continue
            similarity = _LEMMA * shared / max(len(token), len(word))
            if similarity >= _STEM_FLOOR:
                begins = fold_polish(word).startswith(token)
                add(position, similarity, "folded" if begins else similar(word))

    def _inner(self, token: str, add: _Adder, check: _Checker) -> None:
        if len(token) < 5:
            return
        for length in range(len(token), max(5, len(token) - 2) - 1, -1):
            piece = token[:length]
            start = self._blob.find(piece)
            while start != -1:
                check.tick(1)
                if self._blob[start - 1] != "\n":
                    word = bisect_right(self._starts, start) - 1
                    add(word, _INNER * length / len(token), "inner")
                start = self._blob.find(piece, start + 1)

    def _misspelling(self, token: str, check: _Checker) -> str | None:
        """The indexed word a few edits away, if one word is closest.

        A tie between different words is ambiguous, and a word the pinned vocabulary can read, or a
        candidate that swaps one operation ending for another (ektomia,
        tomia, stomia), would change the procedure rather than its spelling.
        """
        if len(token) < 5:
            return None
        words = vocabulary()
        if words.segment(token) is not None or words.glossary((token,), 0):
            return None
        check.tick(len(self._words) // 64)
        maximum = 1 if len(token) < 8 else 2
        matches = extract(
            token,
            self._words,
            scorer=Levenshtein.distance,
            processor=None,
            score_cutoff=maximum,
            limit=None,
        )
        check.tick(len(self._words) // 64)
        if not matches:
            return None
        closest = min(distance for _word, distance, _position in matches)
        best = sorted(
            (-len(self._postings.get(position)), word)
            for word, distance, position in matches
            if distance == closest
        )
        words_tied = [word for _count, word in best]
        shared = len(commonprefix(words_tied))
        # Why: a tie between forms of one word (cukrzyca, cukrzycy) is no ambiguity.
        if shared < min(len(word) for word in words_tied) - 2:
            return None
        used = words_tied[0]
        if words.final_of(used) != words.final_of(token):
            return None
        return used


@final
class _Checker:
    """Checks the request deadline every few hundred steps of Python work."""

    def __init__(self, budget: QueryBudget | None) -> None:
        self._budget = budget
        self._steps = 0

    def tick(self, steps: int) -> None:
        if self._budget is None:
            return
        self._steps += steps
        if self._steps >= _CHECK_EVERY:
            self._steps = 0
            self._budget.check()
