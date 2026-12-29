"""Every word the bundle's dictionaries and JGP catalogs hold (#525).

A search looks only at its own vocabulary, so the start of a word another
dictionary holds ("kolono" for "kolonoskopia") would look like a misspelling.
"""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Self

from minos.domain.search import fold_polish
from minos.store.bundle_cache import BundleCache
from minos.store.name_index import load_words

# Why: the page suggests names of these and of JGP, so an ICD-11 word completes nothing (#529).
SUGGESTED_SYSTEMS = ("icd10-pl", "icd9-pl")


@dataclass(frozen=True)
class _Lines:
    """Words as spelled and without Polish letters, each between line breaks."""

    spelled: str
    bare: str

    @classmethod
    def of(cls, words: Iterable[str]) -> Self:
        spelled = "".join(f"\n{word}" for word in sorted(set(words))) + "\n"
        return cls(spelled, fold_polish(spelled))

    def begins(self, token: str) -> bool:
        start = f"\n{token}"
        return start in self.spelled or start in self.bare

    def holds(self, token: str) -> bool:
        whole = f"\n{token}\n"
        return whole in self.spelled or whole in self.bare


@dataclass(frozen=True)
class KnownWords:
    """The words of the suggested names, and those only other dictionaries hold."""

    suggested: _Lines
    others: _Lines

    @classmethod
    def of(cls, suggested: Iterable[str], others: Iterable[str] = ()) -> Self:
        words = set(suggested)
        return cls(_Lines.of(words), _Lines.of(set(others) - words))

    def begins(self, token: str) -> bool:
        """The token is a known word or the beginning of one.

        A typed Polish letter is deliberate: words stripped of theirs hold none,
        so only a token without one can match them.
        """
        return self.suggested.begins(token) or self.others.begins(token)

    def unfinished(self, token: str) -> bool:
        """The token begins a word of a suggested name and is no known word itself."""
        return self.suggested.begins(token) and not (
            self.suggested.holds(token) or self.others.holds(token)
        )


def known_words(connection: sqlite3.Connection, cache: BundleCache) -> KnownWords:
    return cache.get(
        ("known_words",),
        lambda: KnownWords.of(
            load_words(connection, SUGGESTED_SYSTEMS), load_words(connection)
        ),
    )
