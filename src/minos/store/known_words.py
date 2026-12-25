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
    """Words as spelled and without Polish letters, each after a line break."""

    spelled: str
    bare: str

    @classmethod
    def of(cls, words: Iterable[str]) -> Self:
        spelled = "".join(f"\n{word}" for word in sorted(set(words)))
        return cls(spelled, fold_polish(spelled))

    def begins(self, token: str) -> bool:
        """The token is a known word or the beginning of one.

        A typed Polish letter is deliberate, so only a token without one is
        also compared with words stripped of theirs.
        """
        start = f"\n{token}"
        return start in self.spelled or (
            fold_polish(token) == token and start in self.bare
        )


def known_words(connection: sqlite3.Connection, cache: BundleCache) -> KnownWords:
    return cache.get(("known_words",), lambda: KnownWords.of(load_words(connection)))
