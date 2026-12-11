# Name Search And Name To Points (#403)

A free-text name, such as a price-list entry, answers with ranked procedures,
each with the JGP groups its attachment 9 lists name, and with ranked groups
carrying their catalog base points on the service date. One engine serves the
ICD-10, ICD-9 and ICD-11 dictionary search and the JGP search:
`src/minos/store/word_index.py` ranks names by words,
`src/minos/store/name_vocabulary.py` reads the pinned word tables,
`src/minos/store/name_dictionary.py` builds the per-release dictionaries and
`src/minos/store/name_search.py` turns ranked names into groups. All of it is
deterministic. There is no model, embedding, network call or per-procedure rule.

## What A Query Reaches

The strict stages of [offline search](offline-search.md) and of the
[JGP home search](jgp-home-search.md) run first and keep their order: exact
code, exact description, every-word prefix, morphology and folded matches.
Name ranking then fills the rest of the page with names that match some of the
words, fuller matches first. Each query word is one slot, reached when a source
word is equal, shares a pinned Morfeusz2/SGJP lemma, differs only in Polish
diacritics the user did not type, or shares a long common beginning (also a
shorter source word the typed word begins with, as a genitive plural drops its
ending); a word of five or more letters also reaches a longer word containing
it ("kolonoskopia" finds "Fiberokolonoskopia").

### Word Formation And Glossary

Two pinned tables in `src/minos/store/data/` widen a slot to the Polish words a
typed term stands for. An entry maps a term to words, never to a code or a
group; ranking stays with the engine.

- `search-word-formation-v1.json`: 262 prefixes, stems and finals of
  medical word formation (`cholecyst` to `pęcherzyk żółciowy`, `ektomia` to
  `wycięcie usunięcie resekcja`). A word no index or dictionary knows is split into
  prefix, stems and one final ("cholecystektomia" searches "pęcherzyk
  żółciowy" and "wycięcie usunięcie resekcja"). Words under six letters are not split.
  No form is shorter than four letters: shorter forms ("ot", "mi", "ten")
  read as pieces of ordinary words.
- `search-glossary-v1.json`: 141 abbreviations, eponyms, Latin terms and Polish
  equivalents of procedure words (`usg`, `tk`, `ercp`, `hallux`, `usunięcie` to
  `wycięcie resekcja ekstrakcja`), up to three words a term, matched folded
  and by lemma. An abbreviation or eponym is left out when the same letters
  are also an ordinary Polish or English word with a non-medical meaning
  (`echo`, `port`, `tips`, `scarf`) or another established medical
  abbreviation (`icd` is also the classification, `mr` also mitral
  regurgitation, `pta` also tone audiometry).

A term an index already spells is searched as typed and widened in place; an
expansion weighs 0.9 of a typed word. Both files are pinned by SHA-256 in
`name_vocabulary.py`; a changed file fails closed until the pin moves with it.

**Review status.** Each file has a `review_status` and `proposed_by` header,
and every entry has its own `status`. All entries are `proposed`: written by
a coding agent from general medical word formation for #403 and not clinically
reviewed. The status travels with each use: an expansion is reported in
`spelling.corrections` with `source` (`word_formation` or `glossary`) and
`review_status` (`proposed` or `reviewed`). A reviewer changes an entry's
`status` to `reviewed` (and the header once all are) and moves the pin; who
reviews is the owner's decision.

The tables were written with the whole name fixture visible. The reviewer
counted 100 of the first 283 forms and 61 of the first 165 terms in fixture
names; of the current tables, 59 of 262 forms and 31 of 141 terms occur
(folded) in a fixture name. The held-out half is therefore not independent
evidence for the vocabulary change.

### Spelling Correction

A word is corrected only when nothing else reaches it: no index, dictionary,
Morfeusz analysis, word-formation split or glossary term knows it. It is then
searched as the nearest source word, one edit away below eight letters and two
from eight, and only when:

- one word is nearest, or every nearest word is a form of one word (a common
  beginning to within two letters);
- the correction keeps the word's final class (`-ektomia` is never corrected
  to `-stomia` or `-tomia`).

Every correction and expansion is reported. `spelling` holds `query` (the
query as searched, a kept typed word shown as "typed (used)") and
`corrections`, each with `typed`, `used`, `source` (`spelling`,
`word_formation`, `glossary`), `review_status` (null for spelling) and
`typed_kept`; an expansion lists every word it searched. The ICD-9, ICD-10
and catalog rankings behind a JGP answer all contribute, one item per typed
and used pair: when two dictionaries correct a typo to different words, both
are listed and the query shows them as "used / other". MCP `search_codes` carries the same
`spelling`, plus `groups_withheld` and `procedures` for JGP.

### Qualifiers

Partial matches never reverse a typed qualifier:

- numbers, words under four letters and `bez`/`nie`/`z`/`typ` match only
  literally and never make a match on their own;
- a word typed right after `bez` or `nie` only counts in a name that also
  carries that negation;
- a name saying "bez" never answers a typed "z" (or the reverse), and a name
  whose numbers differ from every typed number is left out.

After ranking, a result that contradicts the query is moved below every result
that does not: a "with"/"without" qualifier the other way, numbers that differ
from every typed number, or a sibling of a numbered synonym the query used
("typu 2" demotes the wording behind "typu 1", read from the result's own and
its parents' titles).

A subcategory title that shares no word with its parent and whose code extends
the parent's code is ranked together with the parent's title: E10.9 "Bez
powikłań" is ranked as "Cukrzyca insulinozależna bez powikłań".

Match types are labelled: `partial_tokens` (some words), `corrected_tokens`
(a reported correction), `expanded_tokens` (a reported expansion),
`substring`, `folded_tokens`, `morphology_tokens`, `prefix_tokens`, and for
JGP groups `procedure_list` (reached through a ranked procedure's list).

## From Names To Groups

For `system: "jgp"` the answer adds `procedures`: up to `limit` ICD-9 codes from
the release the governing attachment 9 lists bind, each with `billable` (a
code listed on any list), its groups and their points. Groups come from:

1. group names matching every word (the strict tier, unchanged order);
2. procedural groups of the ranked procedures' lists; a code on no list
   inherits its listed descendants' groups (45.23 from 45.231);
3. groups whose names match some of the words;
4. diagnosis lists of the ranked ICD-10 names, only for groups already reached.

Groups NFZ settled more often rank before rarely settled ones (monthly
statistics in the bundle), and groups for adults rank before groups with an
under-18 age condition, unless the query names children (`dziecko`, `dzieci`,
`pediatryczny`, `noworodek`, `niemowlę`, `PZ`). Each group carries
`hospitalization_hundredths`, `hospitalization_display` (catalog base points
without modifiers), `under_18`, `href` and the act number.

**Non-hospital names.** A consultation, imaging or laboratory name likely opens
no hospital group. Groups are withheld (`groups_withheld:
"likely_non_hospital"`) when the best procedure explains more than a third of
the words, is non-operative in the ICD-9 PL chapters (87 and above, and the
lettered laboratory and service codes) and is on no list that alone satisfies an
in-force procedural group, and no other well-scoring full match is operative or
such a list's code. The signal is the classification's own operative chapter
boundary and the lists' own structure, so it holds for any name.

## Index, Budget And Bounds

The word indexes, catalog name indexes, list memberships and settlement counts
are built once from the verified bundle before readiness and kept per pool
(`prepare`). No schema change or migration is needed. A request never builds
one. The CLI and the evaluators build the indexes of the searched system for
each run.

Every step of a request runs under the request's one query budget (2.4 s,
2,000,000 SQLite operations), and the Python ranking loops check it every 256
steps:

- the every-word morphology stage may use at most 1,300,000 operations, and
  each scanning stage (morphology, substring, folded) only what leaves 200,000
  for loading the hits; a stage that runs out yields no rows, and name ranking
  answers instead of the request failing;
- the dictionary fill has 1.0 s of the deadline; past it the strict results
  stand alone;
- the JGP name evidence (procedure, diagnosis and catalog ranking) has 1.5 s;
  past it the answer keeps the group-name results and says
  `name_ranking: "limit_reached"` (otherwise `"complete"`).

Bounds: 400,000 documents, 4,000,000 postings and 1,500,000 posting visits per
query; 400,000 dictionary rows, 600,000 list rows and 20,000 conditions per
build; 30 procedure candidates, 20 groups per procedure and 64 procedure
options per group condition (more fails closed); 16 words per query
(price-list names run to fifteen words; 256 characters still bound it).

### Measured Cost

Production selector bundle (`bundle-6104127`, database `09e371a7...`), one
workstation, the API's four-lease pool:

| | `main` | This change |
| --- | --- | --- |
| Pool start | 3.5 s | 6.7 to 7.1 s |
| Anonymous memory after start | 181.5 MiB | 231.5 to 233.4 MiB (+50 to 52) |
| Fixture names, per query | | median 7.6 ms, p95 12.4 ms, max 52 ms |
| Cold CLI search, ICD-11 | 3.4 s | 4.9 s (dictionaries built per call) |

Broad queries (the 16 most common words in ICD titles), four threads, five
requests each:

| | `main`, 8 words | This change, 8 words | This change, 16 words |
| --- | --- | --- | --- |
| ICD-11 median, max | 40, 95 ms | 560, 1,558 ms | 832, 1,953 ms |
| JGP median, max | 11, 16 ms | 186, 259 ms | 238, 250 ms |
| JGP alone | 5 ms | 84 ms | 117 ms |
| Python peak per JGP request | 0.1 MiB | 3.4 MiB | 3.9 MiB |
| Anonymous memory after the run | 187 MiB | 311 MiB | 342 MiB |

All broad requests answer. Before the stage shares, 16 broad ICD-11 words failed
with `limit_exceeded` (as `main` already did for four or more undiacritised
broad words). The cost is the Python ranking, which holds the interpreter lock,
so four broad requests queue behind each other. Memory after the broad run is
partly retained per-thread allocator arenas (291 MiB with
`MALLOC_ARENA_MAX=1`). The production API runs at 512 MiB and the load
acceptance ceiling is 400 MiB of anonymous memory after load
([API load](../validation/api-load.md)); the API load check must pass with this
change, including broad queries, before a release.

## The Gate

`tests/evaluation/name-to-points-v1.json` holds 295 procedure names from public
private-hospital price lists with the ICD-9 codes and JGP groups a billing
clerk would expect, a confidence and a note. Even positions are the
development half, odd positions held out; the held-out half is reported only
at the end of each change.

```sh
uv run python -m scripts.evaluate_name_search --bundle PATH [--output REPORT] [--gate]
```

The report names cases by position, never by text: group first/top 3/top 5 for
high and medium confidence names and for high only, per half and overall,
procedure top 5, how many consultation, imaging and lab names return groups,
misses by category and per-query time. `--gate` exits 1 below the floors in
the script: overall top 5 0.82, first 0.53, held-out top 5 0.78, at most 6
non-hospital names with groups. The floors are the result on the bundle the CI
job composes, rounded down.

Results on 2026-12-11, high and medium confidence (n=213: 104 development, 109
held out):

| Bundle | Half | First | Top 3 | Top 5 |
| --- | --- | --- | --- | --- |
| Production selector | Overall | 129 (60.6%) | 169 (79.3%) | 183 (85.9%) |
| | Development | 67 (64.4%) | 86 (82.7%) | 94 (90.4%) |
| | Held out | 62 (56.9%) | 83 (76.1%) | 89 (81.7%) |
| | High only (n=89) | 60 (67.4%) | 73 (82.0%) | 79 (88.8%) |
| CI composed | Overall | 113 (53.1%) | 158 (74.2%) | 176 (82.6%) |
| | Development | 60 | 77 | 90 |
| | Held out | 53 | 81 | 86 |

Procedure top 5 (production): 132 of 254 expected codes. Consultation, imaging
and lab names that still return groups: 6 of 24 (held-out half alone: 4 of
12). Misses (production, top 5): the right procedure is not among the
candidates (24), groups withheld as non-hospital (3), the right group ranked
below five (2), the right procedure ranked below five (1). The CI bundle has no settlement statistics, no ICD-11 and older
ICD-10 releases, so it ranks lower.

Per change, production bundle, first and top 5:

| Change | Development | Held out | Non-hospital with groups |
| --- | --- | --- | --- |
| Round 1 | 60, 85 | 61, 82 | 9 |
| Operative-chapter non-hospital signal | 60, 86 | 62, 84 | 9 |
| Word-formation table and glossary | 63, 93 | 62, 87 | 6 |
| Correction guards, procedure-word equivalents | 68, 95 | 61, 89 | 6 |
| Diagnosis names through ICD-10 lists (reverted) | 68, 95 at best | | |
| Safety demotion and stage shares | 68, 95 | 62, 89 | 6 |
| Ambiguous abbreviations and short forms left out | 67, 94 | 62, 89 | 6 |
| Anaesthesia words never judge non-hospital (rejected) | 67, 94 | 62, 90 | 7 |

Leaving out ambiguous abbreviations and short forms costs one development
name, a compound whose only stem was a three-letter form. Judging the
non-hospital rule without anaesthesia words (`znieczulenie`, `narkoza`,
`sedacja`) gained one held-out name but let one more consultation, imaging or
lab name return groups and gained nothing on the development half, where no
name is wrongly withheld, so it was not kept.

The remaining development misses are names the engine cannot reach from their
words: a diagnosis given as the procedure name (2), a procedure named by a
wording the source does not use (6: a derivational form, a lay or symptom word,
a technique name for a different source wording), a compound whose stem the
tables no longer hold (1), and one whose groups rank 6th to 10th. Reaching them needs knowledge of what a clinician means, not
word matching; the deterministic route's ceiling on these names is about 88 to
90% top 5, below the issue's 95% bar.

### Effect On The Existing Search Sets

Same bundle, `main` at `6104127` against this change:

- Search gold set (44 cases), auto and portable engines: top 1 from 37 to 38,
  top 5 from 42 to 43, no baseline regressions.
- JGP gold set: 12 of 12 pass (`JG11` stays a known gap).
- Search budget check: no term over the margin.
- Safety probes: the right code ranks first in S01, S02, S05 to S09 and S14,
  third in S03 and second in S04, and every contradicting code in S03 and S04
  ranks below every other result (20th and 19th). Partial matches still list
  some siblings that differ in a word the engine cannot read as a qualifier
  after the right code: S01, S02 at rank 5; S05, S08 at rank 2; S06 at rank 3;
  S09 at ranks 4, 5 and 8. The typo probe S14 answers its code first with the
  correction reported.

### How CI Runs It

Ordinary PR CI has no licensed bundle. The manual "Evaluate pinned offline
search" job (`.github/workflows/search-acceptance.yml`) composes the pinned
manifest, fetches the pinned sources into `$RUNNER_TEMP`, builds the bundle,
runs the evaluators including this gate, uploads only query-free reports and
deletes the inputs. `tests/evaluation/name-to-points-v1.json` is part of its
fixture identity record. The composed manifest has the conditions and
attachment 9 lists but not the settlement statistics or ICD-11, so the floors
were measured on that composition (built locally from the same pinned archive).

## Known Limits

- Words under four letters never match alone; negation reaches only the next
  word; the preposition "z" is read as "with" even where it means "from".
- The CLI builds its dictionaries on every call (about 1.4 s for ICD-11); there
  is no on-disk cache. The per-pool cache holds 64 entries, about two per
  release, so a bundle of more than about 30 releases would rebuild inside
  requests.
- A broad query costs far more than on `main` (above); the API load check
  decides whether it is acceptable.
