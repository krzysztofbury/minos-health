# Name Search And Name To Points (#403)

A free-text name, such as a price-list entry, answers with ranked procedures,
each with the JGP groups its attachment 9 lists name, and with ranked groups
carrying their catalog base points on the service date. One module serves the
ICD-10, ICD-9 and ICD-11 dictionary search and the JGP search:
`src/minos/store/word_index.py` ranks names by words and
`src/minos/store/name_search.py` turns ranked names into groups. Both are
deterministic. There is no model, embedding, network call or per-procedure rule.

## What A Query Reaches

The strict stages of [offline search](offline-search.md) and of the
[JGP home search](jgp-home-search.md) run first and keep their order: exact
code, exact description, every-word prefix, morphology and folded matches.
Name ranking then fills the rest of the page with names that match some of the
words, fuller matches first. Each query word reaches a source word when they
are equal, share a pinned Morfeusz2/SGJP lemma, differ only in Polish
diacritics the user did not type, or share a long common beginning; a word of
five or more letters also reaches a longer word containing it
("kolonoskopia" finds "Fiberokolonoskopia"). A word that reaches nothing in
any of those ways and is one edit away (two from eight letters) from a source
word is corrected, and the answer says so: `spelling` holds the query as
searched and each `typed`/`used` pair, the "showing results for" notice.

Partial matches never reverse a typed qualifier:

- numbers, words under four letters and `bez`/`nie`/`z`/`typ` match only
  literally and never make a match on their own;
- a word typed right after `bez` or `nie` only counts in a name that also
  carries that negation;
- a name saying "bez" never answers a typed "z" (or the reverse), and a name
  whose numbers differ from every typed number is left out.

A subcategory title that shares no word with its parent and whose code extends
the parent's code is ranked together with the parent's title: E10.9 "Bez
powikłań" is ranked as "Cukrzyca insulinozależna bez powikłań", so it no longer
ties with every other "Bez powikłań".

Match types are labelled: `partial_tokens` (some words), `corrected_tokens`
(a reported correction), `substring` (a word inside a longer word),
`folded_tokens`, `morphology_tokens` and `prefix_tokens`.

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
under-18 age condition (PZ groups). Each group carries
`hospitalization_hundredths`, `hospitalization_display` (catalog base points
without modifiers), `under_18`, `href` and the act number.

A consultation, imaging or laboratory name opens no hospital group. The rule is
generic: groups are withheld (`groups_withheld: "procedure_opens_no_group"`)
when the best procedure explains more than a third of the words and neither it
nor any well-scoring full match is "defining", that is, on a list that alone
satisfies an in-force procedural group's procedure requirement.

## Index And Bounds

The word indexes, catalog name indexes, list memberships and settlement counts
are built once from the verified bundle before readiness and kept per pool
(`prepare`). No schema change or migration is needed. A request never builds
one: a release's index reads the whole release, far past one query's budget.
The CLI and the evaluators build the indexes of the searched system before
their query budget starts.

Bounds: 400,000 documents, 4,000,000 postings and 1,500,000 posting visits per
query; 400,000 dictionary rows, 600,000 list rows and 20,000 conditions per
build; 30 procedure candidates and 20 groups per procedure; 16 words per
query (price-list names run to fifteen words; 256 characters still bound it).
The query budget and deadline cover the whole ranking.

Measured on the production selector bundle (`bundle-6104127`, database
`09e371a7...`) on a workstation, four-lease pool:

| | Without name indexes | With name indexes |
| --- | --- | --- |
| Pool start | 3.4 to 3.6 s | 6.6 to 6.7 s |
| Process anonymous memory after start | 153 to 155 MiB | 206 MiB |

The production API runs at 512 MiB and the load acceptance ceiling is 400 MiB of
anonymous memory after load ([API load](../validation/api-load.md)); about
52 MiB more must be confirmed there before a release.

## The Gate

`tests/evaluation/name-to-points-v1.json` holds 295 price-list names with the
expected ICD-9 codes and JGP groups, a confidence and a note. Even positions are the development half, odd positions held out.

```sh
uv run python -m scripts.evaluate_name_search --bundle PATH [--output REPORT] [--gate]
```

The report names cases by position, never by text: group first/top 3/top 5 for
high and medium confidence names and for high only, per half and overall, how
many consultation, imaging and lab names return groups, misses by category and
per-query time. `--gate` exits 1 below the floors in the script (top 5 0.77,
first 0.56, at most 9 non-hospital names with groups), set from the result
below rounded down.

Result on 2026-12-11 (high and medium, overall n=213):

| | First | Top 3 | Top 5 |
| --- | --- | --- | --- |
| Overall | 121 (56.8%) | 154 (72.3%) | 167 (78.4%) |
| Development half (n=104) | 60 (57.7%) | 78 (75.0%) | 85 (81.7%) |
| Held-out half (n=109) | 61 (56.0%) | 76 (69.7%) | 82 (75.2%) |
| High only (n=89) | 52 (58.4%) | 65 (73.0%) | 71 (79.8%) |

The prototype reached 50% first and 71% top 5; the issue's bar is 95%. Misses:
the right procedure is not among the candidates (35, mostly colloquial, Latin
or English names and abbreviations the dictionaries do not hold), the groups
were withheld as non-hospital (7), the right group ranked below five (3), the
right procedure ranked below five (1). Nine of 24 consultation, imaging and lab
names still return groups. Median query 6 ms, p95 10 ms, maximum 14 ms.

### Effect On The Existing Search Sets

Same bundle, `main` at `6104127` against this change, both engines alike:

- Search gold set (44 cases): top 1 from 37 to 38, top 5 from 42 to 43, no
  baseline regressions.
- JGP gold set: 11 of 12 still pass; the known `endoproteza` gap remains.
- Search budget check: no term over the margin.
- Safety probes (observation only): `main` returned no contradictory code
  because qualified queries with no full match returned nothing. Partial
  matches now list siblings that differ in a qualifier after the right code:
  S01, S02 at rank 5; S05, S08 at rank 2; S06 at rank 3; S09 (the appendix
  ambiguity) at ranks 4, 5 and 8. For S03 the right code ranks 4, after a
  contradicting sibling at rank 3; for S04 it ranks 2, with one at rank 3. Both
  name diabetes by type, while the source names E10 and E11 by insulin
  dependence, which the query does not use. The typo probe S14 now answers its code first
  with the correction reported. Every such result is labelled `partial_tokens`.

### How CI Gets A Bundle

Ordinary PR CI has no licensed bundle and stays as it is. The manual
"Evaluate pinned offline search" job (`.github/workflows/search-acceptance.yml`)
is the model: it composes the pinned manifest, fetches the pinned sources into
`$RUNNER_TEMP`, builds the bundle, runs the evaluators, uploads only query-free
reports and deletes the inputs. The gate would be one more step there:

```sh
uv run python -m scripts.evaluate_name_search \
  --bundle "$RUNNER_TEMP/search-bundle" --gate \
  --output "$RUNNER_TEMP/search-reports/name-to-points.json" || status=1
```

with `tests/evaluation/name-to-points-v1.json` added to the fixture identity
record. The floors were measured on the production selector
(`reference-conditions-public-validation.json`, with settlement statistics);
the composed manifest of that job must be checked to carry the same releases
and statistics, or the floors re-measured on it, before the step gates.