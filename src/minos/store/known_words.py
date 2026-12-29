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


@dataclass(frozen=True)
class KnownWords:
    """Words as spelled and without Polish letters, each between line breaks."""

    spelled: str
    bare: str

    @classmethod
    def of(cls, words: Iterable[str]) -> Self:
        spelled = "".join(f"\n{word}" for word in sorted(set(words))) + "\n"
        return cls(spelled, fold_polish(spelled))

    def begins(self, token: str) -> bool:
        """The token is a known word or the beginning of one.

        A typed Polish letter is deliberate: words stripped of theirs hold none,
        so only a token without one can match them.
        """
        start = f"\n{token}"
        return start in self.spelled or start in self.bare

    def unfinished(self, token: str) -> bool:
        """The token is the beginning of a known word but not one itself."""
        whole = f"\n{token}\n"
        return (
            self.begins(token) and whole not in self.spelled and whole not in self.bare
        )


def known_words(connection: sqlite3.Connection, cache: BundleCache) -> KnownWords:
    return cache.get(("known_words",), lambda: KnownWords.of(load_words(connection)))
