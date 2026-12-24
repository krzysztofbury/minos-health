"""Polish word forms read from the data package instead of the native analyzer.

`minos.domain.morphology` asks the `morfeusz2` module for the analyses of one word.
That module ships no Android or iOS binary, so the package carries the pinned
analyzer's answers for every form of every word the bundle can match. A word
outside that table is answered as unknown: it cannot match by inflection, but
the search may treat it as a misspelling where the full dictionary would not.
"""

import json
import sqlite3
import sys
import threading
from pathlib import Path
from types import ModuleType
from typing import cast, final

type Analysis = tuple[int, int, tuple[str, str, str, list[str], list[str]]]

FORMAT = "minos-morphology-1"


class MorphologyTableError(Exception):
    """The packaged word table is missing, altered or of another format."""


@final
class WordTable:
    """The packaged analyses, shared by every lease of the reference pool."""

    def __init__(self, path: Path) -> None:
        self._connection = sqlite3.connect(
            path.resolve().as_uri() + "?mode=ro&immutable=1",
            uri=True,
            check_same_thread=False,
        )
        self._lock = threading.Lock()
        try:
            identity = dict(
                cast(
                    list[tuple[str, str]],
                    self._connection.execute(
                        "SELECT key, value FROM identity"
                    ).fetchall(),
                )
            )
            if identity["format"] != FORMAT:
                raise MorphologyTableError("incompatible word table format")
            self.version = identity["analyzer_version"]
            self.dictionary = identity["dictionary_id"]
        except (sqlite3.Error, KeyError) as error:
            self._connection.close()
            raise MorphologyTableError("word table cannot be read") from error
        except MorphologyTableError:
            self._connection.close()
            raise

    def analyse(self, word: str) -> list[Analysis]:
        with self._lock:
            row = cast(
                tuple[str] | None,
                self._connection.execute(
                    "SELECT lemmas FROM word WHERE form=?", (word,)
                ).fetchone(),
            )
        if row is None:
            return [(0, 1, (word, word, "ign", [], []))]
        return [
            (0, 1, (word, lemma, "known", [], []))
            for lemma in cast(list[str], json.loads(row[0]))
        ]

    def close(self) -> None:
        with self._lock:
            self._connection.close()


def install(table: WordTable) -> None:
    """Answer `import morfeusz2` from the word table for this process."""

    class Morfeusz:
        def __init__(self, **_options: object) -> None:
            pass

        def analyse(self, text: str) -> list[Analysis]:
            return table.analyse(text)

        def dict_id(self) -> str:
            return table.dictionary

    module = ModuleType("morfeusz2")
    vars(module).update(
        __version__=table.version,
        CONDITIONALLY_CASE_SENSITIVE=100,
        SKIP_WHITESPACES=301,
        Morfeusz=Morfeusz,
    )
    sys.modules["morfeusz2"] = module
