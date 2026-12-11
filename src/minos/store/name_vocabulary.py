"""Pinned word formation and glossary for names the dictionaries spell differently (#403).

Price lists name procedures with Greek and Latin compounds, abbreviations and
eponyms where the dictionaries use Polish descriptive titles. Two versioned
tables, shipped with the package and checked against pinned digests, map a
form or a term to Polish words. They never name a code or a group; ranking
stays with the word index. Each entry carries its review status, which every
answer that uses it reports.
"""

import hashlib
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field

from minos.domain.reference import ArtifactError
from minos.domain.search import fold_polish, text_tokens

WORD_FORMATION_FILE = "search-word-formation-v1.json"
GLOSSARY_FILE = "search-glossary-v1.json"
WORD_FORMATION_SHA256 = (
    "dc27e6df40863d814456a6da724d71641580f73268578ce49ad9ce5090ffa46e"
)
GLOSSARY_SHA256 = "21af7f1e34f913a6790f8b6f696e5ffe91e0fbe45e349e8402f217dc681adb60"
MAX_TERM_TOKENS = 3
MIN_SEGMENTED_LENGTH = 6
MAX_PARTS = 6
# Why: Polish case endings a final form takes (ektomia, ektomii, ektomię).
_ENDINGS = ("", "a", "i", "y", "e", "ę", "ą", "ie", "om", "ami", "ach")
_LINKS = ("", "o", "i")

type Status = Literal["proposed", "reviewed"]
type Role = Literal["prefix", "stem", "final"]


class FormationEntry(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid", strict=True, frozen=True
    )
    form: str = Field(pattern=r"^[a-ząćęłńóśźż]{2,24}$")
    role: Role
    words: tuple[str, ...] = Field(max_length=8)
    status: Status
    reviewer: str | None = None


class GlossaryEntry(BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid", strict=True, frozen=True
    )
    term: str = Field(pattern=r"^[a-ząćęłńóśźż]{2,24}( [a-ząćęłńóśźż]{1,24}){0,2}$")
    means: str = Field(min_length=2, max_length=128)
    status: Status
    reviewer: str | None = None


class _Table[EntryT: BaseModel](BaseModel):
    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid", strict=True, frozen=True
    )
    version: Literal[1]
    kind: str
    review_status: str
    proposed_by: str
    description: str
    entries: tuple[EntryT, ...] = Field(min_length=1, max_length=2000)


@dataclass(frozen=True)
class Part:
    """One piece of a query word, with the Polish words it stands for."""

    form: str
    words: tuple[str, ...]
    status: Status


@dataclass(frozen=True)
class Meaning:
    """What a typed term or compound stands for, piece by piece."""

    typed: tuple[str, ...]
    parts: tuple[Part, ...]
    source: Literal["word_formation", "glossary"]

    @property
    def status(self) -> Status:
        return (
            "reviewed"
            if all(part.status == "reviewed" for part in self.parts)
            else "proposed"
        )

    @property
    def used(self) -> str:
        return " ".join(part.words[0] for part in self.parts if part.words)


def _read(name: str, digest: str) -> bytes:
    content = files("minos.store").joinpath("data", name).read_bytes()
    if hashlib.sha256(content).hexdigest() != digest:
        raise ArtifactError("search vocabulary differs from its pinned digest")
    return content


@dataclass(frozen=True)
class Vocabulary:
    prefixes: dict[str, FormationEntry]
    stems: dict[str, FormationEntry]
    finals: tuple[tuple[str, FormationEntry], ...]
    terms: dict[tuple[str, ...], GlossaryEntry]

    def final_of(self, word: str) -> str | None:
        """The final form a word ends in (ektomia, tomia), if any."""
        for stem, entry in self.finals:
            for ending in _ENDINGS:
                if word.endswith(stem + ending):
                    return entry.form
        return None

    def segment(self, word: str) -> tuple[Part, ...] | None:
        """Split a compound into known forms ending in a final form."""
        if len(word) < MIN_SEGMENTED_LENGTH or not word.isalpha():
            return None
        for stem, entry in self.finals:
            for ending in _ENDINGS:
                tail = stem + ending
                if not word.endswith(tail) or len(word) == len(tail):
                    continue
                head = self._head(word[: -len(tail)], 0)
                if head is not None:
                    return (*head, Part(entry.form, entry.words, entry.status))
        return None

    def _head(self, text: str, depth: int) -> tuple[Part, ...] | None:
        """Prefixes and stems that spell `text` exactly, fewest pieces first."""
        if depth >= MAX_PARTS:
            return None
        for link in _LINKS:
            if link and not text.endswith(link):
                continue
            body = text[: len(text) - len(link)] if link else text
            if not body:
                continue
            for length in range(len(body), 1, -1):
                form = body[-length:]
                entry = self.stems.get(form) or self.prefixes.get(form)
                if entry is None:
                    continue
                rest = body[:-length]
                part = Part(entry.form, entry.words, entry.status)
                if not rest:
                    return (part,)
                head = self._head(rest, depth + 1)
                if head is not None:
                    return (*head, part)
        return None

    def glossary(
        self, tokens: tuple[str, ...], start: int
    ) -> tuple[int, Meaning] | None:
        """The longest glossary term typed at `start`, and its token count."""
        for size in range(min(MAX_TERM_TOKENS, len(tokens) - start), 0, -1):
            key = tuple(fold_polish(token) for token in tokens[start : start + size])
            entry = self.terms.get(key)
            if entry is not None:
                return size, Meaning(
                    tokens[start : start + size],
                    tuple(
                        Part(word, (word,), entry.status)
                        for word in text_tokens(entry.means)
                    ),
                    "glossary",
                )
        return None


@cache
def vocabulary() -> Vocabulary:
    """Both pinned tables, validated once per process."""
    formation = _Table[FormationEntry].model_validate_json(
        _read(WORD_FORMATION_FILE, WORD_FORMATION_SHA256)
    )
    glossary = _Table[GlossaryEntry].model_validate_json(
        _read(GLOSSARY_FILE, GLOSSARY_SHA256)
    )
    by_role: dict[str, dict[str, FormationEntry]] = {
        "prefix": {},
        "stem": {},
        "final": {},
    }
    for entry in formation.entries:
        if entry.form in by_role[entry.role]:
            raise ArtifactError("search vocabulary repeats a form")
        by_role[entry.role][entry.form] = entry
    finals = sorted(
        (
            (form[:-1] if form.endswith("a") else form, entry)
            for form, entry in by_role["final"].items()
        ),
        key=lambda item: (-len(item[0]), item[0]),
    )
    terms: dict[tuple[str, ...], GlossaryEntry] = {}
    for term in glossary.entries:
        key = tuple(fold_polish(token) for token in term.term.split())
        if key in terms:
            raise ArtifactError("search glossary repeats a term")
        terms[key] = term
    return Vocabulary(by_role["prefix"], by_role["stem"], tuple(finals), terms)
