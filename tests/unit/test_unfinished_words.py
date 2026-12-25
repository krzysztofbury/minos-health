import json
from pathlib import Path
from typing import TypedDict, cast

import pytest
from hypothesis import given
from hypothesis import strategies as st

from minos.domain.morphology import PolishMorphology
from minos.domain.search import fold_polish, prepare_query, text_tokens
from minos.store.known_words import KnownWords
from minos.store.name_dictionary import name_query
from minos.store.word_index import WordIndex


class Case(TypedDict):
    system: str
    typed: str
    used: str | None


class Recorded(TypedDict):
    names: dict[str, list[str]]
    cases: list[Case]


RECORDED = cast(
    Recorded,
    json.loads(
        (Path(__file__).parents[1] / "evaluation/unfinished-words-v1.json").read_bytes()
    ),
)
WORDS = st.text(alphabet="alłoó", min_size=1, max_size=6)


@pytest.mark.parametrize(
    "case",
    RECORDED["cases"],
    ids=[f"{case['system']}-{case['typed']}" for case in RECORDED["cases"]],
)
def test_a_recorded_word_is_corrected_only_when_no_dictionary_begins_so(
    case: Case,
) -> None:
    names = RECORDED["names"]
    index = WordIndex.build([(name, 1.0) for name in names[case["system"]]], {})
    known = KnownWords.of(
        word for group in names.values() for name in group for word in text_tokens(name)
    )
    query = name_query(
        prepare_query(case["typed"]).tokens, PolishMorphology(), (index,), known
    )
    ranking = index.rank_slots(query.slots, query.typed, limit=10)
    used = case["used"]
    assert [item.used for item in ranking.corrections] == ([used] if used else [])


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("żołądk", True),
        ("zoladk", True),
        ("żołądkowy", True),
        ("zoladkowy", True),
        ("żoladk", False),
        ("ołądk", False),
        ("żołądkowyy", False),
        ("żołądkowyrana", False),
    ],
)
def test_a_known_beginning_needs_its_typed_polish_letters(
    token: str, expected: bool
) -> None:
    assert KnownWords.of(("żołądkowy", "rana")).begins(token) is expected


@given(st.sets(WORDS, max_size=8), WORDS)
def test_a_token_begins_a_known_word_exactly_when_one_starts_with_it(
    words: set[str], token: str
) -> None:
    expected = any(
        word.startswith(token)
        or (fold_polish(token) == token and fold_polish(word).startswith(token))
        for word in words
    )
    assert KnownWords.of(words).begins(token) is expected


@given(WORDS, st.integers(1, 6))
def test_every_beginning_of_a_known_word_is_known_with_and_without_polish_letters(
    word: str, length: int
) -> None:
    known = KnownWords.of((word,))
    assert known.begins(word[:length])
    assert known.begins(fold_polish(word)[:length])
