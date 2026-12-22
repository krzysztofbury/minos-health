"""Propose name-search vocabulary with a local language model, offline (#403).

`generate` asks a local language model behind a chat-completions endpoint
for the other names of every billable ICD-9 PL procedure (a code on any
attachment 9 list), from dictionary titles only, in resumable batches
checkpointed under `--work`. `filter` turns the answers into a glossary of
terms mapped to title words, dropping ambiguous, ordinary and conflicting
terms. Search never calls a model, and no generated table ships: the one
measured gained nothing (docs/v0.0.1/name-search.md).

Run `uv run python -m scripts.generate_name_vocabulary generate --bundle PATH
--work DIR --endpoint URL --model ID --key-file PATH`, then `filter --bundle
PATH --work DIR --output FILE`. The endpoint, model id and key file may come
from MINOS_VOCABULARY_ENDPOINT, MINOS_VOCABULARY_MODEL and
MINOS_VOCABULARY_KEY_FILE instead. See docs/v0.0.1/name-search.md.
"""

import argparse
import hashlib
import ipaddress
import json
import os
import re
import sqlite3
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

import httpx

from minos.domain.morphology import PolishMorphology
from minos.domain.normalization import normalize_description
from minos.domain.search import fold_polish, text_tokens
from minos.store.artifact import dataset_identity
from minos.store.bundle_cache import BundleCache
from minos.store.name_dictionary import dictionary_for
from minos.store.name_vocabulary import GLOSSARY_FILE, MAX_TERM_TOKENS, vocabulary
from minos.store.reference import open_reference_bundle
from minos.store.word_index import Slot, WordIndex, contradicts, literal_word, qualifier

PROMPT = """Pomagasz wyszukiwarce rozliczeń szpitalnych. Dla każdej procedury ICD-9 PL podaj inne nazwy tej samej procedury, których używa cennik szpitala albo pacjent: nazwy potoczne, terminy greckie lub łacińskie w polskiej pisowni, skróty i eponimy (nazwiska chirurgów). Nie powtarzaj tytułu ani jego fragmentów. Najwyżej cztery nazwy, krótkie, bez nawiasów. Gdy nie znasz innej nazwy, napisz "-".

Przykład:
47.09: Inne wycięcie wyrostka robaczkowego
47.09: appendektomia; usunięcie wyrostka; operacja wyrostka
81.51: Całkowita wymiana stawu biodrowego
81.51: endoprotezoplastyka biodra; endoproteza stawu biodrowego; alloplastyka biodra

Procedury:
{codes}

Odpowiedź, jedna linia na kod, w tej samej kolejności:"""
SEED = 403
BATCH = 8
TOKENS_PER_CODE = 60
ANSWER_CHARS_PER_CODE = 1000
_LINE = re.compile(r"^\s*([A-Z]?\d{2}(?:\.\d+)?)\s*:\s*(.*)$")
_TERM = re.compile(r"^[a-ząćęłńóśźż]{2,24}( [a-ząćęłńóśźż]{1,24}){0,2}$")
_ABBREVIATION = re.compile(r"^[A-ZĄĆĘŁŃÓŚŹŻ]{2,6}$")
MEANS_WORDS = 4
COMMON_SHARE = 10
PROPOSED_BY = "language-model"


@dataclass(frozen=True)
class Procedure:
    code: str
    title: str
    parent: str


def procedures(connection: sqlite3.Connection) -> tuple[str, list[Procedure]]:
    """Billable ICD-9 PL codes with their titles in the latest lists' release."""
    row = cast(
        tuple[str] | None,
        connection.execute(
            """SELECT icd9_release_id FROM characteristics_release
            ORDER BY valid_from DESC, id DESC LIMIT 1"""
        ).fetchone(),
    )
    if row is None:
        raise SystemExit("the bundle has no attachment 9 lists")
    release = row[0]
    titles = dict(
        cast(
            list[tuple[str, str]],
            connection.execute(
                """SELECT concept.lookup_code, description.source_text
                FROM concept JOIN concept_description AS description
                  ON description.source_release_id=concept.source_release_id
                 AND description.node_ordinal=concept.node_ordinal
                 AND description.language='pl'
                 AND description.description_type='preferred'
                WHERE concept.source_release_id=? AND concept.lookup_code IS NOT NULL""",
                (release,),
            ).fetchall(),
        )
    )
    codes = [
        code
        for (code,) in cast(
            list[tuple[str]],
            connection.execute(
                """SELECT DISTINCT code FROM search_jgp_member
                WHERE system='icd9-pl' ORDER BY code"""
            ).fetchall(),
        )
        if code in titles
    ]
    return release, [
        Procedure(code, " ".join(titles[code].split()), _parent(code, titles))
        for code in codes
    ]


def _parent(code: str, titles: dict[str, str]) -> str:
    current = code
    while len(current) > 2:
        current = current[:-1].rstrip(".")
        if current in titles:
            return " ".join(titles[current].split())
    return ""


def prompt(batch: Sequence[Procedure]) -> str:
    lines = "\n".join(
        f"{item.code}: {item.title} (nadrzędna: {item.parent or '-'})" for item in batch
    )
    return PROMPT.replace("{codes}", lines)


def parse(batch: Sequence[Procedure], text: str) -> dict[str, list[str]]:
    """Names per code from "code: name; name" lines; other lines are ignored."""
    wanted = {item.code for item in batch}
    found: dict[str, list[str]] = {}
    for line in text.splitlines():
        matched = _LINE.match(line)
        while matched is not None and _LINE.match(matched.group(2)):
            matched = _LINE.match(matched.group(2))
        if matched is None or matched.group(1) not in wanted:
            continue
        names = [name.strip() for name in matched.group(2).split(";")]
        found.setdefault(matched.group(1), []).extend(
            name for name in names if name and name != "-"
        )
    return found


def finished(batch: Sequence[Procedure], text: str) -> bool:
    """Every code has a complete line, or the model starts repeating itself."""
    wanted = {item.code for item in batch}
    seen: set[str] = set()
    for line in text.split("\n")[:-1]:
        matched = _LINE.match(line)
        if matched is None:
            continue
        code = matched.group(1)
        if code in seen or code not in wanted:
            return True
        seen.add(code)
    return seen == wanted


def complete(
    client: httpx.Client,
    endpoint: str,
    headers: dict[str, str],
    model: str,
    batch: Sequence[Procedure],
) -> tuple[str, int]:
    """Stream one batch and stop reading once `finished`; the server then stops."""
    text = batch[0].code + ":"
    chunks = 0
    idle = 0
    with client.stream(
        "POST",
        endpoint + "/chat/completions",
        headers=headers,
        json={
            "model": model,
            "messages": [
                {"role": "user", "content": prompt(batch)},
                {"role": "assistant", "content": text},
            ],
            "temperature": 0,
            "seed": SEED,
            "max_tokens": TOKENS_PER_CODE * len(batch),
            "stream": True,
        },
    ) as response:
        _ = response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            event = cast(
                dict[str, list[dict[str, dict[str, str]]]], json.loads(line[6:])
            )
            delta = "".join(
                choice.get("delta", {}).get("content") or ""
                for choice in event.get("choices", [])
            )
            text += delta
            if len(text) > ANSWER_CHARS_PER_CODE * len(batch):
                raise SystemExit("an answer ran past its length cap")
            chunks += 1
            idle = 0 if delta else idle + 1
            if finished(batch, text) or (idle >= 3 and finished(batch, text + "\n")):
                break
    return text, chunks


def local_endpoint(url: str) -> str:
    """The endpoint, if it is on this machine or a private network.

    The key and the dictionary titles never leave for a public host or a proxy.
    """
    refused = "--endpoint must be http or https to a loopback or private IP address"
    parsed = httpx.URL(url)
    if (
        parsed.scheme not in ("http", "https")
        or parsed.userinfo
        or parsed.query
        or parsed.fragment
    ):
        raise SystemExit(refused)
    if parsed.host == "localhost":
        return url.rstrip("/")
    try:
        address = ipaddress.ip_address(parsed.host)
    except ValueError:
        raise SystemExit(refused) from None
    if (
        not (address.is_loopback or address.is_private)
        or address.is_link_local
        or address.is_unspecified
    ):
        raise SystemExit(refused)
    return url.rstrip("/")


def local_client() -> httpx.Client:
    """A client that ignores proxy settings, so a request never leaves through one."""
    return httpx.Client(timeout=900, trust_env=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def generate(args: argparse.Namespace) -> None:
    endpoint = local_endpoint(cast(str, args.endpoint))
    key = Path(cast(str, args.key_file)).expanduser().read_text().strip()
    work = cast(Path, args.work)
    batches = work / "batches"
    batches.mkdir(parents=True, exist_ok=True)
    with open_reference_bundle(cast(Path, args.bundle)) as (connection, manifest):
        release, items = procedures(connection)
        identity = dataset_identity(manifest.dataset)
    template = _sha256(PROMPT)
    model = cast(str, args.model)
    headers = {"Authorization": "Bearer " + key}
    started = time.time()
    with local_client() as client:
        run = {
            "dataset": identity,
            "icd9_release": release,
            "procedures": len(items),
            "batch": BATCH,
            "prompt": PROMPT,
            "prompt_sha256": template,
            "endpoint": endpoint,
            "model": model,
            "sampling": {"temperature": 0, "seed": SEED},
            "assistant_prefill": "the first code of the batch and a colon",
        }
        _ = (work / "run.json").write_text(
            json.dumps(run, ensure_ascii=False, indent=1)
        )
        for number, start in enumerate(range(0, len(items), BATCH)):
            batch = items[start : start + BATCH]
            path = batches / f"{number:04d}.json"
            codes = [item.code for item in batch]
            if path.exists():
                done = cast(dict[str, object], json.loads(path.read_text()))
                if (done.get("codes"), done.get("prompt_sha256")) == (codes, template):
                    continue
            began = time.time()
            text, chunks = complete(client, endpoint, headers, model, batch)
            names = parse(batch, text)
            for item in batch:
                if item.code not in names:
                    alone, more = complete(client, endpoint, headers, model, [item])
                    names.update(parse([item], alone))
                    text += "\n" + alone
                    chunks += more
            record = {
                "codes": codes,
                "prompt_sha256": template,
                "text": text,
                "names": names,
                "chunks": chunks,
                "seconds": round(time.time() - began, 2),
            }
            temporary = path.with_suffix(".tmp")
            _ = temporary.write_text(json.dumps(record, ensure_ascii=False, indent=1))
            _ = temporary.replace(path)
            print(
                json.dumps({"batch": number, "seconds": record["seconds"]}),
                file=sys.stderr,
                flush=True,
            )
    print(
        json.dumps({"generated": len(items), "seconds": round(time.time() - started)})
    )


@dataclass(frozen=True)
class Proposal:
    term: str
    codes: frozenset[str]
    abbreviation: bool


def batch_answers(work: Path) -> dict[str, list[str]]:
    """The names `generate` checkpointed, per code."""
    answers: dict[str, list[str]] = {}
    for path in sorted((work / "batches").glob("*.json")):
        record = cast(dict[str, object], json.loads(path.read_text()))
        codes = cast(list[str], record["codes"])
        answered = parse(
            [Procedure(code, "", "") for code in codes], cast(str, record["text"])
        )
        for code, names in answered.items():
            answers.setdefault(code, []).extend(names)
    return answers


def proposals(answers: Mapping[str, Sequence[str]]) -> list[Proposal]:
    """Every proposed name, normalised, with the codes it was proposed for."""
    found: dict[str, set[str]] = {}
    capitals: set[str] = set()
    for code, names in answers.items():
        for name in names:
            term = normal_term(name)
            if term is None:
                continue
            found.setdefault(term, set()).add(code)
            if _ABBREVIATION.fullmatch(name.strip()) is not None:
                capitals.add(term)
    return [
        Proposal(term, frozenset(codes), term in capitals)
        for term, codes in sorted(found.items())
    ]


def normal_term(name: str) -> str | None:
    """A glossary key: Polish letters only, one to three words, else nothing."""
    term = " ".join(name.replace("-", " ").split()).strip(" .;,").casefold()
    if _TERM.fullmatch(term) is None or len(term.split()) > MAX_TERM_TOKENS:
        return None
    return term


@dataclass(frozen=True)
class Context:
    """What the filter reads: the proposing codes' titles and name index, every
    dictionary, and Polish morphology. A family is an ICD-9 two-digit chapter
    or a JGP section letter."""

    titles: dict[str, str]
    frequency: dict[str, int]
    documents: int
    index: WordIndex
    indexes: tuple[WordIndex, ...]
    codes_of: dict[int, tuple[str, ...]]
    family: Callable[[str], str]
    analyzer: PolishMorphology
    curated: frozenset[tuple[str, ...]]
    renames_read_words: bool = False


def _reads(context: Context, token: str, indexes: Sequence[WordIndex]) -> bool:
    variants = context.analyzer.variants(token)
    return any(index.knows(token, variants) for index in indexes)


def _polish(context: Context, token: str) -> bool:
    """Polish morphology or a dictionary reads the word, or it splits into or
    ends in medical word-formation forms."""
    return (
        context.analyzer.known(token)
        or _reads(context, token, context.indexes)
        or vocabulary().segment(token) is not None
        or vocabulary().final_of(token) is not None
    )


def _lemmas(context: Context, word: str) -> set[str]:
    return {word, fold_polish(word), *context.analyzer.variants(word)}


def _title_lemmas(context: Context, codes: frozenset[str]) -> set[str]:
    """Forms of the titles' words and of the pieces their compounds split into."""
    titled: set[str] = set()
    for code in codes:
        for word in text_tokens(context.titles[code].casefold()):
            titled.update(_lemmas(context, word))
            for part in vocabulary().segment(word) or ():
                for piece in part.words:
                    titled.update(_lemmas(context, piece))
    return titled


def _repeats_title(
    context: Context, tokens: tuple[str, ...], codes: frozenset[str]
) -> bool:
    """Every word of the term is a form of a word in a proposing code's title."""
    titled = _title_lemmas(context, codes)
    return all(not titled.isdisjoint(_lemmas(context, token)) for token in tokens)


def _formation_disagrees(
    context: Context, tokens: tuple[str, ...], codes: frozenset[str]
) -> bool:
    """A compound the word-formation table splits names a stem or final the
    title lacks; a prefix (a technique such as video or laparo) may be new."""
    titled = _title_lemmas(context, codes)
    for token in tokens:
        for part in vocabulary().segment(token) or ():
            if part.form in vocabulary().prefixes:
                continue
            if not any(
                not titled.isdisjoint(_lemmas(context, word)) for word in part.words
            ):
                return True
    return False


def _means(context: Context, codes: frozenset[str]) -> str | None:
    """The rarest title words every proposing code shares, in title order."""
    shared: list[str] | None = None
    for code in sorted(codes):
        words = [
            word
            for word in dict.fromkeys(text_tokens(context.titles[code].casefold()))
            if not literal_word(word)
        ]
        shared = words if shared is None else [w for w in shared if w in words]
    if not shared:
        return None
    common = context.documents / COMMON_SHARE
    shared = [word for word in shared if context.frequency.get(word, 0) <= common]
    if not shared:
        return None
    rarest = sorted(shared, key=lambda word: (context.frequency.get(word, 0), word))
    keep = set(rarest[:MEANS_WORDS])
    return " ".join(word for word in shared if word in keep)


def _family_read(context: Context, text: str) -> str | None:
    """The family the proposing codes' name index ranks first for these words."""
    words = text_tokens(text)
    slots = tuple(
        Slot(word, ((word, context.analyzer.variants(word), 1.0),), False)
        for word in words
    )
    ranking = context.index.rank_slots(slots, words, limit=1)
    if not ranking.hits:
        return None
    codes = context.codes_of.get(ranking.hits[0].position, ())
    return context.family(codes[0]) if codes else None


def judge(context: Context, proposal: Proposal) -> tuple[str, str | None]:
    """A reason the proposal is left out, or "kept" and the words it means."""
    tokens = tuple(proposal.term.split())
    if tuple(fold_polish(token) for token in tokens) in context.curated:
        return "curated_term", None
    # Why: a single word is also searched in ICD-10 and ICD-11, so no dictionary may know it.
    if not proposal.abbreviation and not all(
        _polish(context, token) for token in tokens
    ):
        return "not_polish", None
    if (
        not context.renames_read_words
        and len(tokens) == 1
        and _reads(context, tokens[0], context.indexes)
    ):
        return "dictionary_reads_it", None
    if _repeats_title(context, tokens, proposal.codes):
        return "repeats_title", None
    if len(tokens) == 1 and context.analyzer.known(tokens[0]) and len(tokens[0]) < 6:
        return "ordinary_word", None
    if _formation_disagrees(context, tokens, proposal.codes):
        return "word_formation_disagrees", None
    families = {context.family(code) for code in proposal.codes}
    if len(families) > 1:
        return "several_families", None
    titles = [
        qualifier(text_tokens(context.titles[code].casefold()))
        for code in proposal.codes
    ]
    if any(contradicts(left, right) for left in titles for right in titles):
        return "contradicting_qualifiers", None
    means = _means(context, proposal.codes)
    if means is None:
        return "no_shared_words", None
    if _family_read(context, means) not in families:
        return "other_family", None
    if (
        not context.renames_read_words
        and all(_reads(context, token, (context.index,)) for token in tokens)
        and _family_read(context, proposal.term) not in {None, *families}
    ):
        return "dictionary_reads_other_family", None
    return "kept", means


def _chapter(code: str) -> str:
    return code[:2]


def _section(code: str) -> str:
    return code[:1]


def _group_context(connection: sqlite3.Connection, shared: Context) -> Context | None:
    """JGP group names of the latest catalog, as the filter reads them."""
    row = cast(
        tuple[str] | None,
        connection.execute(
            """SELECT id FROM catalog_release
            ORDER BY service_from DESC, published_on DESC, id DESC LIMIT 1"""
        ).fetchone(),
    )
    if row is None:
        return None
    titles: dict[str, str] = {}
    for code, name in cast(
        list[tuple[str, str]],
        connection.execute(
            """SELECT code, name FROM group_definition WHERE release_id=?
            ORDER BY catalog, source_row""",
            (row[0],),
        ).fetchall(),
    ):
        _ = titles.setdefault(code, " ".join(name.split()))
    codes = list(titles)
    texts = [normalize_description(titles[code]) for code in codes]
    lemmas: dict[str, tuple[str, ...]] = {}
    frequency: dict[str, int] = {}
    for text in texts:
        for token in dict.fromkeys(text_tokens(text)):
            frequency[token] = frequency.get(token, 0) + 1
            if token not in lemmas:
                lemmas[token] = shared.analyzer.variants(token)
    index = WordIndex.build([(text, 1.0) for text in texts], lemmas)
    return replace(
        shared,
        titles=titles,
        frequency=frequency,
        documents=len(codes),
        index=index,
        indexes=(*shared.indexes, index),
        codes_of={position: (code,) for position, code in enumerate(codes)},
        family=_section,
    )


def _category(code: str) -> str:
    return code[:3]


def _diagnosis_context(
    connection: sqlite3.Connection, cache: BundleCache, shared: Context
) -> Context | None:
    """ICD-10 titles of the release in force last, as the filter reads them."""
    row = cast(
        tuple[str] | None,
        connection.execute(
            """SELECT id FROM source_release WHERE system='icd10-pl'
            ORDER BY coalesce(valid_from, '') DESC, id DESC LIMIT 1"""
        ).fetchone(),
    )
    if row is None:
        return None
    release = row[0]
    titles = dict(
        cast(
            list[tuple[str, str]],
            connection.execute(
                """SELECT concept.lookup_code, description.source_text
                FROM concept JOIN concept_description AS description
                  ON description.source_release_id=concept.source_release_id
                 AND description.node_ordinal=concept.node_ordinal
                 AND description.language='pl'
                 AND description.description_type='preferred'
                WHERE concept.source_release_id=? AND concept.lookup_code IS NOT NULL""",
                (release,),
            ).fetchall(),
        )
    )
    frequency = dict(
        cast(
            list[tuple[str, int]],
            connection.execute(
                """SELECT word, count(*) FROM search_token
                WHERE source_release_id=? AND language='pl' GROUP BY word""",
                (release,),
            ).fetchall(),
        )
    )
    dictionary = dictionary_for(connection, cache, release, "pl")
    return replace(
        shared,
        titles={code: " ".join(title.split()) for code, title in titles.items()},
        frequency=frequency,
        documents=dictionary.words.size,
        index=dictionary.words,
        codes_of={
            position: tuple(
                dictionary.codes[owner] for owner in dictionary.owners_of(position)
            )
            for position in range(dictionary.words.size)
        },
        family=_category,
        renames_read_words=True,
    )


def _answers(paths: Sequence[Path]) -> dict[str, list[str]]:
    answers: dict[str, list[str]] = {}
    for path in paths:
        for code, names in cast(
            dict[str, list[str]], json.loads(path.read_text())
        ).items():
            answers.setdefault(code, []).extend(names)
    return answers


def filter_terms(args: argparse.Namespace) -> None:
    work = cast(Path, args.work)
    with open_reference_bundle(cast(Path, args.bundle)) as (connection, _manifest):
        release, items = procedures(connection)
        titles = {item.code: item.title for item in items}
        frequency = dict(
            cast(
                list[tuple[str, int]],
                connection.execute(
                    """SELECT word, count(*) FROM search_token
                    WHERE source_release_id=? AND language='pl' GROUP BY word""",
                    (release,),
                ).fetchall(),
            )
        )
        cache = BundleCache()
        icd9 = dictionary_for(connection, cache, release, "pl")
        others = [
            dictionary_for(connection, cache, other, "pl").words
            for (other,) in cast(
                list[tuple[str]],
                connection.execute(
                    """SELECT id FROM source_release
                    WHERE system IN ('icd10-pl', 'icd11-pl') ORDER BY id"""
                ).fetchall(),
            )
        ]
        codes_of = {
            position: tuple(icd9.codes[owner] for owner in icd9.owners_of(position))
            for position in range(icd9.words.size)
        }
        curated = frozenset(
            tuple(fold_polish(token) for token in str(entry["term"]).split())
            for entry in cast(
                list[dict[str, str]],
                json.loads((Path("src/minos/store/data") / GLOSSARY_FILE).read_text())[
                    "entries"
                ],
            )
        )
        procedure_context = Context(
            titles,
            frequency,
            icd9.words.size,
            icd9.words,
            (icd9.words, *others),
            codes_of,
            _chapter,
            PolishMorphology(),
            curated,
        )
        group_context = _group_context(connection, procedure_context)
        diagnosis_answers = _answers(cast(list[Path], args.icd10_answers))
        diagnosis_context = (
            _diagnosis_context(connection, cache, procedure_context)
            if diagnosis_answers
            else None
        )
    sources: list[tuple[Context, dict[str, list[str]]]] = [
        (
            procedure_context,
            {
                **batch_answers(work),
                **_answers(cast(list[Path], args.answers)),
            },
        )
    ]
    group_answers = _answers(cast(list[Path], args.group_answers))
    if group_answers:
        if group_context is None:
            raise SystemExit("the bundle has no JGP catalog for --group-answers")
        sources.append((group_context, group_answers))
    if diagnosis_answers:
        if diagnosis_context is None:
            raise SystemExit("the bundle has no ICD-10 release for --icd10-answers")
        sources.append((diagnosis_context, diagnosis_answers))
    reasons: dict[str, int] = {}
    entries: dict[str, dict[str, str]] = {}
    judged: list[dict[str, object]] = []
    for context, answers in sources:
        unknown = [code for code in answers if code not in context.titles]
        if unknown:
            reasons["unknown_code"] = reasons.get("unknown_code", 0) + len(unknown)
        known = {code: answers[code] for code in answers if code in context.titles}
        for proposal in proposals(known):
            reason, means = judge(context, proposal)
            key = " ".join(fold_polish(token) for token in proposal.term.split())
            if means is not None and key in entries:
                reason, means = "proposed_twice", None
            reasons[reason] = reasons.get(reason, 0) + 1
            judged.append(
                {
                    "term": proposal.term,
                    "codes": sorted(proposal.codes),
                    "reason": reason,
                }
            )
            if means is not None:
                entries[key] = {
                    "term": proposal.term,
                    "means": means,
                    "status": "proposed",
                }
    table = {
        "version": 1,
        "kind": "glossary",
        "review_status": "proposed",
        "proposed_by": PROPOSED_BY,
        "description": (
            "Other names of billable ICD-9 PL procedures, ICD-10 diagnoses and JGP"
            " groups, proposed"
            " offline by a language model from the dictionary titles and filtered"
            " by scripts/generate_name_vocabulary.py. An entry maps a term to"
            " title words only, never to a code or a group."
        ),
        "entries": [entries[key] for key in sorted(entries)],
    }
    output = cast(Path, args.output)
    _ = output.write_text(json.dumps(table, ensure_ascii=False, indent=1) + "\n")
    work.mkdir(parents=True, exist_ok=True)
    _ = (work / "judged.json").write_text(
        json.dumps(judged, ensure_ascii=False, indent=1)
    )
    print(json.dumps({"entries": len(entries), "reasons": reasons}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("generate")
    _ = run.add_argument("--bundle", type=Path, required=True)
    _ = run.add_argument("--work", type=Path, required=True)
    for flag, variable in (
        ("--endpoint", "MINOS_VOCABULARY_ENDPOINT"),
        ("--model", "MINOS_VOCABULARY_MODEL"),
        ("--key-file", "MINOS_VOCABULARY_KEY_FILE"),
    ):
        value = os.environ.get(variable)
        _ = run.add_argument(flag, default=value, required=value is None)
    keep = commands.add_parser("filter")
    _ = keep.add_argument("--bundle", type=Path, required=True)
    _ = keep.add_argument("--work", type=Path, required=True)
    _ = keep.add_argument("--output", type=Path, required=True)
    _ = keep.add_argument(
        "--answers",
        type=Path,
        action="append",
        default=[],
        help="a JSON object of ICD-9 PL code to proposed names",
    )
    _ = keep.add_argument(
        "--group-answers",
        type=Path,
        action="append",
        default=[],
        help="a JSON object of JGP group code to proposed names",
    )
    _ = keep.add_argument(
        "--icd10-answers",
        type=Path,
        action="append",
        default=[],
        help="a JSON object of ICD-10 code to proposed names",
    )
    args = parser.parse_args()
    if cast(str, args.command) == "generate":
        generate(args)
    else:
        filter_terms(args)


if __name__ == "__main__":
    main()
