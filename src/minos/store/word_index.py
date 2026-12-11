"""Rank one release's names by words: partial, inflected, inner and misspelt words.

Built once per release from verified bundle rows; a query only reads it.
"""

import math
from array import array
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, final

from rapidfuzz.distance import Levenshtein
from rapidfuzz.process import extract

from minos.domain.reference import ArtifactError, QueryLimitError
from minos.domain.search import Correction, fold_polish, text_tokens
from minos.store.query_budget import QueryBudget

MAX_DOCUMENTS = 400_000
MAX_POSTINGS = 4_000_000
MAX_VISITS = 1_500_000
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

type TermKind = Literal["exact", "form", "folded", "stem", "inner", "corrected"]
type _Adder = Callable[[int, float, TermKind], None]
# Why: a weaker kind explains a hit less directly; a hit reports its weakest.
_STRENGTH: dict[str, int] = {
    "exact": 0,
    "form": 1,
    "folded": 2,
    "stem": 3,
    "inner": 4,
    "corrected": 5,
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
class _Term:
    word: int
    similarity: float
    kind: TermKind


def _qualifier(tokens: Sequence[str]) -> tuple[bool, bool, frozenset[str]]:
    words = frozenset(tokens)
    return (
        not words.isdisjoint(_WITH),
        not words.isdisjoint(_WITHOUT),
        frozenset(word for word in words if word.isdecimal()),
    )


def _contradicts(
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


@final
class _Runs:
    """Integer runs under integer keys, in one flat array per index."""

    def __init__(self, pairs: Iterable[tuple[int, int]]) -> None:
        starts: array[int] = array("i", (0,))
        values: array[int] = array("i")
        for key, value in pairs:
            while len(starts) <= key + 1:
                starts.append(len(values))
            values.append(value)
            starts[key + 1] = len(values)
        self._starts = starts
        self._values = values

    def get(self, key: int) -> array[int]:
        if key + 1 >= len(self._starts):
            return array("i")
        return self._values[self._starts[key] : self._starts[key + 1]]


@final
class _Keyed:
    """Integer runs under sorted string keys, with no object per key."""

    def __init__(self, pairs: Iterable[tuple[str, int]]) -> None:
        keys: list[str] = []
        ordered = sorted(set(pairs))
        runs: list[tuple[int, int]] = []
        for key, value in ordered:
            if not keys or keys[-1] != key:
                keys.append(key)
            runs.append((len(keys) - 1, value))
        self._keys: tuple[str, ...] = tuple(keys)
        self._runs = _Runs(runs)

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

    def __init__(
        self,
        documents: Sequence[tuple[str, float]],
        lemmas: Mapping[str, Iterable[str]],
    ) -> None:
        if len(documents) > MAX_DOCUMENTS:
            raise ArtifactError("word index exceeds document bound")
        ids: dict[str, int] = {}
        postings: list[array[int]] = []
        for position, (text, _weight) in enumerate(documents):
            for word in dict.fromkeys(text_tokens(text)):
                if len(word) > 64:
                    continue
                identity = ids.setdefault(word, len(ids))
                if identity == len(postings):
                    postings.append(array("i"))
                postings[identity].append(position)
        if sum(len(items) for items in postings) > MAX_POSTINGS:
            raise ArtifactError("word index exceeds posting bound")
        order = sorted(ids)
        count = len(documents) or 1
        self._blob = "\n" + "\n".join(order) + "\n"
        # Why: fresh copies let the scattered first-seen token strings be freed.
        self._words: tuple[str, ...] = (
            tuple(self._blob[1:-1].split("\n")) if order else ()
        )
        rank_of: array[int] = array("i", bytes(4 * len(ids)))
        for position, word in enumerate(order):
            rank_of[ids[word]] = position
        self._postings = _Runs(
            (position, document)
            for position, word in enumerate(order)
            for document in postings[ids[word]]
        )
        self._idf: array[float] = array(
            "d",
            (
                math.log((count + 1) / (len(postings[ids[word]]) + 1)) + 1.0
                for word in order
            ),
        )
        # Why: a partial match must never reverse a typed qualifier (#403).
        self._flags = bytearray(len(documents))
        self._numbers: dict[int, frozenset[str]] = {}
        self._norms: array[float] = array("d")
        for position, (text, weight) in enumerate(documents):
            tokens = tuple(dict.fromkeys(text_tokens(text)))
            with_word, without_word, numbers = _qualifier(tokens)
            self._flags[position] = int(with_word) | int(without_word) << 1
            if numbers:
                self._numbers[position] = numbers
            total = sum(
                self._idf[rank_of[ids[word]]] ** 2 for word in tokens if word in ids
            )
            self._norms.append(math.sqrt(total) / weight if total else 1.0)
        starts: array[int] = array("i")
        offset = 1
        for word in self._words:
            starts.append(offset)
            offset += len(word) + 1
        self._starts = starts
        known = {word: position for position, word in enumerate(self._words)}
        self._by_lemma = _Keyed(
            (lemma, known[word])
            for word, forms in lemmas.items()
            if word in known
            for lemma in set(forms)
        )
        self._by_fold = _Keyed(
            (fold_polish(word), position)
            for position, word in enumerate(self._words)
            if fold_polish(word) != word
        )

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

    def _source(self, document: int) -> tuple[bool, bool, frozenset[str]]:
        flags = self._flags[document]
        return (
            bool(flags & 1),
            bool(flags & 2),
            self._numbers.get(document, frozenset()),
        )

    def rank(
        self,
        tokens: Sequence[str],
        variants: Sequence[Sequence[str]],
        *,
        limit: int,
        budget: QueryBudget | None = None,
    ) -> Ranking:
        """Best documents first; ties keep source order."""
        if len(tokens) != len(variants) or not 1 <= limit <= 1000:
            raise ValueError("invalid word ranking request")
        forms = dict(zip(tokens, variants, strict=True))
        unique = tuple(forms)
        corrections: list[Correction] = []
        weights: list[float] = []
        scores: dict[int, float] = {}
        matched: dict[int, int] = {}
        meaningful: set[int] = set()
        kinds: dict[int, TermKind] = {}
        negated = _negated(tokens)
        reversed_meaning: set[int] = set()
        visits = 0
        for token in unique:
            terms, correction = self._terms(token, tuple(forms[token]))
            if correction is not None:
                corrections.append(correction)
            weight = max((self._idf[term.word] for term in terms), default=0.0)
            weights.append(weight or self._max_idf())
            best: dict[int, tuple[float, _Term]] = {}
            for term in terms:
                value = term.similarity * self._idf[term.word]
                items = self._postings.get(term.word)
                visits += len(items)
                if visits > MAX_VISITS:
                    raise QueryLimitError("word ranking exceeds posting limit")
                for document in items:
                    current = best.get(document)
                    if current is None or current[0] < value:
                        best[document] = (value, term)
                if budget is not None:
                    budget.check()
            for document, (value, term) in best.items():
                scores[document] = scores.get(document, 0.0) + weight * value
                matched[document] = matched.get(document, 0) + 1
                if not literal_word(token):
                    meaningful.add(document)
                known = kinds.get(document, "exact")
                kinds[document] = (
                    term.kind if _STRENGTH[term.kind] > _STRENGTH[known] else known
                )
            negation = negated.get(token)
            if negation is not None:
                carried = self._word(negation)
                keeps = (
                    frozenset(self._postings.get(carried))
                    if carried is not None
                    else frozenset[int]()
                )
                reversed_meaning.update(
                    document for document in best if document not in keeps
                )
        norm = math.sqrt(sum(value * value for value in weights)) or 1.0
        typed = _qualifier(tuple(tokens))
        ranked = sorted(
            (
                item
                for item in scores.items()
                if item[0] in meaningful
                and item[0] not in reversed_meaning
                and not _contradicts(typed, self._source(item[0]))
            ),
            key=lambda item: (-item[1] / self._norms[item[0]], item[0]),
        )[:limit]
        return Ranking(
            len(unique),
            tuple(
                Ranked(
                    document,
                    value / (norm * self._norms[document]),
                    matched[document],
                    kinds[document],
                )
                for document, value in ranked
            ),
            tuple(corrections),
        )

    def _max_idf(self) -> float:
        return max(self._idf, default=1.0)

    def _terms(
        self, token: str, variants: tuple[str, ...]
    ) -> tuple[list[_Term], Correction | None]:
        terms = self._expand(token, variants)
        if literal_word(token) or any(
            term.kind not in ("stem", "inner") for term in terms
        ):
            return terms, None
        used = self._misspelling(token)
        if used is None:
            return terms, None
        factor = _TYPO[min(Levenshtein.distance(token, used), 2)]
        corrected = [
            _Term(term.word, term.similarity * factor, "corrected")
            for term in self._expand(used, (used,))
        ]
        return corrected + [term for term in terms if term.kind == "inner"], Correction(
            token, used
        )

    def _expand(self, token: str, variants: tuple[str, ...]) -> list[_Term]:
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
        self._stems(token, add)
        self._inner(token, add)
        return list(found.values())

    def _stems(self, token: str, add: _Adder) -> None:
        stem = token[: max(4, math.ceil(len(token) * 0.6))]
        low = bisect_left(self._words, stem)
        high = bisect_right(self._words, stem + _LAST)
        for position in range(low, high):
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
                add(position, similarity, "stem")

    def _inner(self, token: str, add: _Adder) -> None:
        if len(token) < 5:
            return
        for length in range(len(token), max(5, len(token) - 2) - 1, -1):
            piece = token[:length]
            start = self._blob.find(piece)
            while start != -1:
                if self._blob[start - 1] != "\n":
                    word = bisect_right(self._starts, start) - 1
                    add(word, _INNER * length / len(token), "inner")
                start = self._blob.find(piece, start + 1)

    def _misspelling(self, token: str) -> str | None:
        if len(token) < 5:
            return None
        maximum = 1 if len(token) < 8 else 2
        matches = extract(
            token,
            self._words,
            scorer=Levenshtein.distance,
            processor=None,
            score_cutoff=maximum,
            limit=20,
        )
        if not matches:
            return None
        best = min(
            matches,
            key=lambda item: (item[1], -len(self._postings.get(item[2])), item[0]),
        )
        return best[0]
