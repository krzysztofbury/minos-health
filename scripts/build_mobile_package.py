"""Pack one verified reference bundle into the data package the mobile app installs.

    uv run python -m scripts.build_mobile_package --bundle /path/to/bundle \
        --output /path/to/minos-data.zip --signing-key /path/to/key.pem

The package holds the unchanged bundle files, what the phone needs beside them,
and `release.json` naming every file by SHA-256. `morphology.db` has the word forms
in place of the native Polish analyzer, and each dictionary's names as columns the
phone reads whole, because asking SQLite for them took most of every search. `release.sig` is an ECDSA P-256 signature over the exact bytes of
`release.json`; without a key the package is unsigned and only debug builds of
the app accept it.
"""

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from array import array
from collections.abc import Iterable, Iterator
from importlib import import_module
from pathlib import Path
from typing import Protocol, cast

from minos.domain.morphology import DICTIONARY_ID, PolishMorphology
from minos.domain.normalization import normalize_description
from minos.domain.search import text_tokens
from minos.store.artifact import (
    ARTIFACT_MANIFEST_NAME,
    DATABASE_NAME,
    REVIEW_SUMMARY_NAME,
    dataset_identity,
)
from minos.store.name_vocabulary import vocabulary
from minos.store.reference import open_reference_bundle

FORMAT = 2
MORPHOLOGY_FORMAT = "minos-morphology-2"
MORPHOLOGY_NAME = "morphology.db"
RELEASE_NAME = "release.json"
SIGNATURE_NAME = "release.sig"
MAX_FORMS = 3_000_000


class _Generator(Protocol):
    def generate(
        self, lemma: str
    ) -> list[tuple[str, str, str, list[str], list[str]]]: ...
    def dict_id(self) -> str: ...


def _generator() -> _Generator:
    module = cast(dict[str, object], vars(import_module("morfeusz2")))
    create = cast(type, module["Morfeusz"])
    found = cast(_Generator, create(dict_name="sgjp", generate=True))
    if found.dict_id() != DICTIONARY_ID:
        raise ValueError("the generator and the analyzer use different dictionaries")
    return found


def bundle_words(connection: sqlite3.Connection) -> set[str]:
    """Every word the search can match: indexed text, group names and vocabulary."""
    words = {
        word
        for (word,) in cast(
            Iterable[tuple[str]],
            connection.execute("SELECT DISTINCT word FROM search_word"),
        )
    }
    for (name,) in cast(
        Iterable[tuple[str]],
        connection.execute("SELECT DISTINCT name FROM group_definition"),
    ):
        words.update(text_tokens(normalize_description(name)))
    tables = vocabulary()
    entries = (
        *tables.prefixes.values(),
        *tables.stems.values(),
        *(entry for _stem, entry in tables.finals),
    )
    for entry in entries:
        for text in (entry.form, *entry.words):
            words.update(text_tokens(text))
    for term in tables.terms.values():
        words.update(text_tokens(term.term))
        words.update(text_tokens(term.means))
    return {word for word in words if len(word) <= 64}


def word_forms(words: Iterable[str]) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Each inflected form that shares a lemma with a bundle word, with its lemmas."""
    analyzer = PolishMorphology()
    generator = _generator()
    lemmas: set[str] = set()
    forms = set(words)
    for word in forms:
        lemmas.update(analyzer.variants(word))
    for lemma in lemmas:
        for item in generator.generate(lemma):
            forms.add(normalize_description(item[0]))
    if len(forms) > MAX_FORMS:
        raise ValueError("word table exceeds its bound")
    for form in sorted(forms):
        if not 4 <= len(form) <= 64 or text_tokens(form) != (form,):
            continue
        # Why: digits stay literal in the search and never reach the analyzer.
        if any(character.isdecimal() for character in form):
            continue
        if analyzer.known(form):
            yield form, analyzer.variants(form)


def write_word_table(output: Path, words: Iterable[str], version: str) -> int:
    with sqlite3.connect(output) as connection:
        _ = connection.execute(
            "CREATE TABLE identity (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT"
        )
        _ = connection.execute(
            "CREATE TABLE word (form TEXT PRIMARY KEY, lemmas TEXT NOT NULL)"
            + " STRICT, WITHOUT ROWID"
        )
        _ = connection.executemany(
            "INSERT INTO identity VALUES (?, ?)",
            (
                ("format", MORPHOLOGY_FORMAT),
                ("analyzer_version", version),
                ("dictionary_id", DICTIONARY_ID),
            ),
        )
        _ = connection.executemany(
            "INSERT INTO word VALUES (?, ?)",
            (
                (form, json.dumps(lemmas, ensure_ascii=False, separators=(",", ":")))
                for form, lemmas in word_forms(words)
            ),
        )
        [count] = cast(
            tuple[int], connection.execute("SELECT count(*) FROM word").fetchone()
        )
    connection.close()
    return count


def _integers(values: Iterable[int]) -> bytes:
    content = array("i", values)
    if sys.byteorder == "big":
        content.byteswap()
    return content.tobytes()


def _runs[T](runs: Iterable[Iterable[T]]) -> tuple[list[int], list[T]]:
    starts, values = [0], list[T]()
    for run in runs:
        values.extend(run)
        starts.append(len(values))
    return starts, values


def write_shelves(output: Path, bundle: sqlite3.Connection) -> None:
    """Each release's Polish names, their words and the concepts they belong to.

    `owners` are what a name's text finds: usually its own concept, and for an
    attribute the concepts that carry it. Integers are 32-bit and little-endian.
    """
    with sqlite3.connect(output) as connection:
        _ = connection.execute(
            """CREATE TABLE shelf (
                release_id TEXT PRIMARY KEY, texts TEXT NOT NULL, kinds TEXT NOT NULL,
                documents BLOB NOT NULL, places BLOB NOT NULL,
                owner_starts BLOB NOT NULL, owners BLOB NOT NULL,
                words TEXT NOT NULL, word_starts BLOB NOT NULL, postings BLOB NOT NULL,
                lemmas TEXT NOT NULL, lemma_starts BLOB NOT NULL, lemma_words BLOB NOT NULL
            ) STRICT"""
        )
        releases = cast(
            list[tuple[str, int]],
            bundle.execute("SELECT release_id, id FROM release_version").fetchall(),
        )
        for release, version in releases:
            _ = connection.execute(
                "INSERT INTO shelf VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (release, *_shelf(bundle, release, version)),
            )
    connection.close()


def _shelf(
    bundle: sqlite3.Connection, release: str, version: int
) -> tuple[str | bytes, ...]:
    names = cast(
        list[tuple[int, int, str, str]],
        bundle.execute(
            """SELECT id, node_ordinal, description_type, normalized_text
            FROM search_document WHERE source_release_id=? AND language='pl'
            ORDER BY node_ordinal, description_type, id""",
            (release,),
        ).fetchall(),
    )
    owned: dict[int, list[int]] = {}
    for document, owner in cast(
        Iterable[tuple[int, int]],
        bundle.execute(
            """SELECT document.id, place.ordinal
            FROM search_document AS named
            JOIN search_document_record AS document ON document.id=named.id
            LEFT JOIN search_owner_item AS owner ON owner.item_id=document.item_id
            JOIN node_position AS place ON place.version_id=:version
             AND place.item_id=coalesce(owner.owner_id, document.item_id)
            WHERE named.source_release_id=:release AND named.language='pl'
            ORDER BY document.id, place.ordinal""",
            {"release": release, "version": version},
        ),
    ):
        owned.setdefault(document, []).append(owner)
    position = {name[0]: at for at, name in enumerate(names)}
    holding: dict[str, list[int]] = {}
    for word, document in cast(
        Iterable[tuple[str, int]],
        bundle.execute(
            """SELECT word, document_id FROM search_token
            WHERE source_release_id=? AND language='pl'""",
            (release,),
        ),
    ):
        holding.setdefault(word, []).append(position[document])
    words = sorted(holding)
    numbered = {word: at for at, word in enumerate(words)}
    forms: dict[str, list[int]] = {}
    for lemma, word in cast(
        Iterable[tuple[str, str]],
        bundle.execute(
            """SELECT lemma, word FROM search_word_lemma
            WHERE source_release_id=? AND language='pl'""",
            (release,),
        ),
    ):
        forms.setdefault(lemma, []).append(numbered[word])
    if any("\n" in name[3] for name in names):
        raise ValueError("a name spans lines")
    lemmas = sorted(forms)
    owner_starts, owners = _runs(owned.get(name[0], []) for name in names)
    word_starts, postings = _runs(sorted(holding[word]) for word in words)
    lemma_starts, lemma_words = _runs(sorted(forms[lemma]) for lemma in lemmas)
    return (
        "\n".join(name[3] for name in names),
        "".join(name[2][0] for name in names),
        _integers(name[0] for name in names),
        _integers(name[1] for name in names),
        _integers(owner_starts),
        _integers(owners),
        "\n".join(words),
        _integers(word_starts),
        _integers(postings),
        "\n".join(lemmas),
        _integers(lemma_starts),
        _integers(lemma_words),
    )


def _identity(path: Path) -> dict[str, object]:
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    return {"sha256": digest, "size_bytes": path.stat().st_size}


def _sign(content: Path, key: Path) -> bytes:
    return subprocess.run(  # noqa: S603
        ["openssl", "dgst", "-sha256", "-sign", str(key), str(content)],  # noqa: S607
        check=True,
        capture_output=True,
        timeout=60,
    ).stdout


def build_package(bundle: Path, output: Path, signing_key: Path | None) -> None:
    if output.exists():
        raise FileExistsError(output)
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        words = work / MORPHOLOGY_NAME
        with open_reference_bundle(bundle) as (connection, manifest):
            _ = write_word_table(
                words,
                bundle_words(connection),
                cast(str, vars(import_module("morfeusz2"))["__version__"]),
            )
            write_shelves(words, connection)
        members = {
            name: bundle / name
            for name in (DATABASE_NAME, ARTIFACT_MANIFEST_NAME, REVIEW_SUMMARY_NAME)
        } | {MORPHOLOGY_NAME: words}
        release = work / RELEASE_NAME
        _ = release.write_text(
            json.dumps(
                {
                    "format": FORMAT,
                    "dataset_id": dataset_identity(manifest.dataset),
                    "schema_version": manifest.schema_version,
                    "built_at": manifest.built_at.isoformat().replace("+00:00", "Z"),
                    "files": {name: _identity(path) for name, path in members.items()},
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        )
        # Why: a phone reads the descriptor before it decides to copy the rest.
        with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as package:
            package.write(release, RELEASE_NAME)
            if signing_key is not None:
                package.writestr(SIGNATURE_NAME, _sign(release, signing_key))
            for name, path in members.items():
                package.write(path, name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--bundle", type=Path, required=True)
    _ = parser.add_argument("--output", type=Path, required=True)
    _ = parser.add_argument("--signing-key", type=Path)
    arguments = cast(dict[str, Path | None], vars(parser.parse_args()))
    build_package(
        cast(Path, arguments["bundle"]),
        cast(Path, arguments["output"]),
        arguments["signing_key"],
    )


if __name__ == "__main__":
    main()
