# Name Search And Name To Points (#403)

A free-text name, such as a price-list entry, answers with ranked procedures,
each with the JGP groups its attachment 9 lists name, and with ranked groups
carrying their catalog base points on the service date. One engine serves the
ICD-10, ICD-9 and ICD-11 dictionary search and the JGP search:
`src/minos/store/word_index.py` ranks names by words,
`src/minos/store/name_vocabulary.py` reads the pinned word tables,
`src/minos/store/name_dictionary.py` readies the per-release dictionaries,
`src/minos/store/name_index.py` stores their word indexes in the bundle,
`src/minos/store/known_words.py` holds the words of all of them and
`src/minos/store/name_search.py` turns ranked names into groups. All of it is
deterministic. There is no model, embedding, network call or per-procedure
rule; a local language model tried offline for vocabulary was not kept
([Generated Vocabulary](#generated-vocabulary)).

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
  `wycięcie usunięcie resekcja`). A word no index or dictionary knows is
  split into prefix, stems and one final ("cholecystektomia" searches
  "pęcherzyk żółciowy" and "wycięcie usunięcie resekcja"). Words under six
  letters are not split. No form is shorter than four letters: shorter forms
  ("ot", "mi", "ten") read as pieces of ordinary words.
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
and every entry has its own `status`. All entries are `proposed` and ship
that way: a coding agent wrote them from general medical word formation for
#403, none is clinically reviewed and no review gates a release. The status
travels with each use: an expansion is reported in `spelling.corrections`
with `source` (`word_formation` or `glossary`) and `review_status`
(`proposed` or `reviewed`). An entry someone reviews changes its `status` to
`reviewed` (and the header once all are), and the pin moves with the file.

The tables were written with the whole name fixture visible. The reviewer
counted 100 of the first 283 forms and 61 of the first 165 terms in fixture
names; of the current tables, 59 of 262 forms and 31 of 141 terms occur
(folded) in a fixture name. The held-out half is therefore not independent
evidence for the vocabulary change.

### Generated Vocabulary

A local language model was tried as a source of glossary terms and not kept:
its table did not raise held-out top 5 (below). Search never calls a model.
`scripts/generate_name_vocabulary.py` repeats the trial in two steps. Its
input is the dictionary, never the name fixture: every billable ICD-9 PL code
(a code on any attachment 9 list) with its title and its parent's title, from
the ICD-9 release the latest lists bind.

```sh
export MINOS_VOCABULARY_ENDPOINT=http://127.0.0.1:PORT/v1
export MINOS_VOCABULARY_MODEL=MODEL_ID MINOS_VOCABULARY_KEY_FILE=KEY_PATH
uv run python -m scripts.generate_name_vocabulary generate \
  --bundle BUNDLE --work DIR
uv run python -m scripts.generate_name_vocabulary filter \
  --bundle BUNDLE --work DIR --output DIR/glossary.json
```

`--endpoint`, `--model` and `--key-file` replace the variables; nothing has
a default. `generate` asks a local language model behind a chat-completions
endpoint on the workstation, never a hosted service, and sends only
dictionary titles. The endpoint must be http or https to localhost or a
loopback or private address (not link-local or unspecified), with no user,
query or fragment in the URL; the client ignores proxy settings, and an answer
over 1,000 characters per code stops the run:

- batches of eight codes, with the Polish prompt in the script: two worked
  examples, one "code: name; name" line per code, at most four short
  everyday, colloquial, Greek or Latin, abbreviation and eponym names, "-"
  for none;
- temperature 0 and seed 403;
- the assistant turn prefilled with the batch's first code and a colon, which
  keeps a reasoning model writing answer lines instead of its reasoning;
- the answer streamed and read only until every code has a line or a code
  repeats; a code the batch skipped is asked again alone.

Each batch is checkpointed in `DIR/batches` with the prompt's SHA-256; a rerun
skips batches whose codes and prompt match, so a stopped run resumes.
`DIR/run.json` records the dataset, ICD-9 release, prompt and digest,
endpoint, model id and sampling, and stays out of the repository with the rest
of `DIR`. The same model, prompt, seed and bundle repeat the answers; another
model gives other answers and needs the measurement below.

`filter` keeps a proposed name only when it passes every rule, and writes
each name's codes and the rule that decided it to `DIR/judged.json`:

1. one to three words of Polish letters, without digits, brackets or symbols;
2. every word Polish (Morfeusz2 or a dictionary reads it, or it splits into
   or ends in word-formation forms), unless it was proposed as a capitalised
   abbreviation;
3. not a curated glossary term;
4. new: a single word no dictionary reads, or several words that are not all
   forms of the proposing codes' title words;
5. not a single word under six letters that Morfeusz2 reads (the
   ordinary-word rule above);
6. a compound the word-formation table splits names no stem or final its
   codes' titles lack ("tracheotomia" proposed for an incision of the
   bronchus is dropped);
7. proposed for codes of one two-digit ICD-9 family whose titles do not
   contradict each other ("with"/"without", numbers);
8. it stands for words: up to four of the rarest title words its codes share,
   leaving out words found in more than a tenth of the dictionary's names;
9. those words rank a code of the same family first in the ICD-9 dictionary,
   and a term whose every word the dictionary already reads does not rank
   another family first by itself.

The output has the glossary's format, `proposed_by: "language-model"` and
every entry `proposed`. Names proposed some other way, from a language model
given only each code and its official title, go through the same rules:
`filter --answers FILE` reads a JSON object of ICD-9 PL code to names, and
`--group-answers FILE` one of JGP group code to names, judged against the
group names of the latest catalog (a family is then the section letter).

**Measuring a table.** Rerun both steps for a new ICD-9 PL release, new
attachment 9 lists or another model. Add the kept entries to
`search-glossary-v1.json` without replacing a curated term, move
`GLOSSARY_SHA256`, and run on the production selector bundle and on the bundle
the CI job composes, with and without them: `scripts.evaluate_name_search
--bundle PATH --gate` (both halves), the search gold set (auto and portable), the safety
probes, the JGP gold set and the search budget check. Keep them only when
held-out top 5 rises, no more consultation, imaging or lab names return groups,
and the probes and gold sets are unchanged or better; count how many kept terms
occur in fixture names. Kept entries stay `proposed`.

**Result on 2026-12-11.** The run asked 609 batches (4,868 codes) in 2.2 hours
of generation on one workstation (56,699 streamed chunks; 29 batches took over
30 s, mostly codes asked again alone); its work directory took 2.5 MB. Of
1,046 distinct proposed names `filter` kept 300 and dropped 458 that repeat a
title, 92 the dictionary reads as another family, 85 single words a dictionary
already reads, 39 whose word formation disagrees with the titles, 31 not
Polish, 23 whose title words rank another family first, 10 curated terms, 5
spanning several families, 2 ordinary words and 1 sharing no title word. Four
kept terms occur inside fixture names, two of them as whole words.

| Bundle | Half | Without the table | With it |
| --- | --- | --- | --- |
| Production selector | Development | 67, 86, 94 | 67, 86, 94 |
| | Held out | 62, 83, 89 | 62, 83, 89 |
| CI composed | Development | 60, 77, 90 | 60, 77, 90 |
| | Held out | 53, 81, 86 | 53, 81, 86 |

Group first, top 3 and top 5 of 104 development and 109 held-out names. The
table added one development procedure to procedure top 5 (132 to 133 of 254);
non-hospital names with groups stayed 6, and the search gold set, safety
probes, JGP gold set and budget check were identical apart from timings. Held
out top 5 did not rise, so the table is not kept.

**Second table, 2026-12-11.** A stronger language model, given only code and
official title, proposed 12,297 names for 3,984 billable ICD-9 PL codes and
3,520 names for 748 JGP groups. `filter` kept 2,183 procedure terms, dropping
1,095 that repeat a title, 836 the dictionary reads as another family, 498 not
Polish, 261 single words a dictionary already reads, 186 whose word formation
disagrees with the titles, 148 whose title words rank another family first,
103 sharing no title word, 72 ordinary words, 61 spanning several families,
29 curated terms and 23 with contradicting titles. Families that got one name
set for every site (vascular 38.0 to 38.4, bone 77.0 to 77.4) kept only terms
whose shared title words carry no site ("usunięcie martwaka kości" stands for
"wycięcie martwaka"). It kept 877 group terms, dropping 354 single words a
dictionary already reads, 160 ranking another section first, 135 repeating a
title, 135 spanning several sections, 122 disagreeing word formation, 112 not
Polish, 99 the group names read as another section, 89 with contradicting
titles, 36 ordinary words, 29 curated terms and 25 sharing no title word. 33
procedure terms and 31 group terms occur inside fixture names (28 and 26 as
whole words). The tables were measured with a larger entry bound (2,000 holds
today's glossary):

| Bundle | Half | Without | Procedure terms | Group terms | Both |
| --- | --- | --- | --- | --- | --- |
| Production selector | Development | 67, 86, 94 | 65, 87, 95 | 67, 84, 93 | 65, 85, 94 |
| | Held out | 62, 83, 89 | 65, 85, 91 | 58, 81, 88 | 61, 83, 90 |
| CI composed | Development | 60, 77, 90 | 59, 78, 91 | 60, 76, 89 | 59, 77, 90 |
| | Held out | 53, 81, 86 | 57, 83, 89 | 51, 79, 84 | 55, 81, 87 |
| Non-hospital names with groups | | 6 | 8 | 8 | 10 |

The procedure terms raise held-out top 5 by two names (three on the CI
bundle) but let two more consultation, imaging or lab names return groups and
move a safety probe's right code from third to eighth through a correction;
the group terms lower every half. Neither table is kept. The search gold set,
JGP gold set and budget check were unchanged.

### Spelling Correction

A word is corrected only when nothing else reaches it: no index, dictionary,
Morfeusz analysis, word-formation split or glossary term knows it, and no word of
any dictionary or JGP catalog begins with it
([below](#beginnings-of-known-words)). It is then
searched as the nearest source word, one edit away below eight letters and two
from eight, and only when:

- one word is nearest, or every nearest word is a form of one word (a common
  beginning to within two letters);
- the correction keeps the word's final class (`-ektomia` is never corrected
  to `-stomia` or `-tomia`).

#### Beginnings Of Known Words

Suggestions run while a word is still being typed, and a search looks only at its
own vocabulary, so ICD-10 used to read "kolono" (the start of the ICD-9
"kolonoskopia") as "kolano" and list knee codes. A typed word that is, or begins,
a word of any dictionary or JGP catalog in the bundle is therefore never corrected,
in any of them (#525). A typed Polish letter must match; a word typed without any is
compared with the words stripped of theirs. The words come from the stored indexes,
older releases and ICD-11 included, and are read once per bundle. The rule only
stops corrections: approximate matches of word forms stay, so ICD-10 still lists
"prosta" names for "prostate", labelled as partial matches
([below](#similar-words-after-real-beginnings)).

`scripts/check_word_beginnings.py` searches every beginning, from four letters up
to the whole word, of every ICD-9, ICD-10 and JGP name word in all three, and
exits 1 on a correction to a word that does not start that way:

```sh
uv run python -m scripts.check_word_beginnings BUNDLE --date DAY --workers 5
```

On the live bundle of 2026-12-24 (18,051 words, 77,177 typed forms, about six
minutes with five processes):

| Wrongly corrected | Before | After |
| --- | --- | --- |
| Typed forms, any dictionary | 4,450 (5.8%) | 0 |
| of them complete words | 753 | 0 |
| in ICD-10 / ICD-9 / JGP | 2,131 / 2,173 / 3,951 | 0 / 0 / 0 |

The cost is a finished misspelling that happens to begin a known word. Of 10,000
random one-letter typos in those words, 7,735 were corrected before and 7,689
after; 19 of the 46 lost ones had been corrected to the word meant, for example
"hodkina" (hodgkina) and "bruga" (brugia), the rest to another form or word.

`tests/evaluation/unfinished-words-v1.json` records synthetic names and the
correction each typed word gets, for any engine that shares the rule.

#### Similar Words After Real Beginnings

A source word that only shares a long beginning with the typed one ("koloru" for
"kolono") is a guess at an inflected form. It used to carry `prefix_tokens`, the label
of a name with a word that begins as typed, so the home page could not tell them apart
and listed ICD-10 first. Such a match is now `partial_tokens` (#529), which the page
ranks below exact, prefix, inflected and folded matches. A word that begins as typed once
Polish letters are dropped ("obejmuja", "obejmująca") is `folded_tokens`. The order
within a dictionary answer is unchanged. For a query of one word, the `procedures` of a
JGP answer list the similar words last; the scores behind groups and points do not change.

The same common beginning is the only way to an inflected word that Morfeusz cannot read
("wagotomii", "brachyterapii"). Such a match keeps its place when all of these hold:

- both words are one stem of four letters or more with endings of one Polish declension
  (`minos.domain.inflection`): "wagotomii" and "wagotomia", not "kolono" and "koloru";
- Morfeusz does not know the typed word; one it knows is matched by its lemma;
- the typed word is not unfinished. A word that begins a word of an ICD-9 or ICD-10
  release or a JGP catalog, but is itself no word of the bundle, counts as unfinished,
  with or without Polish letters. ICD-11 completes no word here, although the home page
  suggests ICD-11 names when ICD-11 is ticked (it is not by default): "hemoglobine"
  (hemoglobinę) begins only its "hemoglobinemia", so it still leads with "Hemoglobina".

It is labelled `prefix_tokens`. When the two words share a declension only once the source
word is stripped of its Polish letters ("zatorowosci", "zatorowość"), it is
`folded_tokens`, which the page ranks above partial matches and below `prefix_tokens`.

With ICD-11 ticked, this has a cost. The beginning of a word only ICD-11 holds does not
count as unfinished, so an ICD-10 or ICD-9 look-alike of the same declension keeps
`prefix_tokens` and stands above the ICD-11 name: "antye" lists "Yersinia Przeciwciała
IgG (anty-Yersinia IgG)" above "Antyestrogen". Each dictionary is labelled in its own
request, without knowing which others are ticked, so this rule cannot keep both that
order and the place of words such as "hemoglobine". The owner chose to keep the rule on
2026-12-29. The review of #554 typed 3,186 hard cases with all four sources, service date
2026-12-29: beginnings of ICD-11 words that no dictionary holds whole, that begin no
ICD-9, ICD-10 or JGP word, that Morfeusz cannot read and that have a look-alike of one
declension. A weak match stood above a name that begins as typed for 819 of them, against
1,294 before this change and 0 when ICD-11 words completed typed ones too.

A few cases typed without Polish letters still lose their place, because they also begin
another word: "wrzodow" (wrzodów) begins "wrzodowa", "metionine" (metioninę) begins
"metioninemia". Typed with the Polish letter they keep it.

"prostate" is also "prostatę" typed without its Polish letter, a word the bundle holds, so
"Masaż prostaty" keeps its place among the JGP procedures.

`scripts/check_suggestion_order.py` takes the same word beginnings, asks ICD-10, ICD-9
and JGP for the page's four hits each and ranks them with the page's own `request.js` (it
needs Node). It does not ask ICD-11, so its counts say nothing about a ticked ICD-11.
It exits 1 when a similar word stands above a name that begins as typed. It also types the
genitive of every ICD-9 name of an operation ("wagotomii selektywnej"), as spelled and
without Polish letters, to compare before and after:

```sh
uv run python -m scripts.check_suggestion_order BUNDLE --date DAY --workers 5
```

On the live bundle, service date 2026-12-29 (77,177 typed forms, about four minutes with
12 processes on a 16-core workstation):

| Typed forms | Before | After |
| --- | --- | --- |
| First suggestion does not begin as typed | 5,442 | 882 |
| of them, another suggestion does | 5,131 | 573 |
| A similar word above a name that begins as typed | 6,223 | 0 |
| The same among the procedures of the JGP answer | 1,668 | 0 |

The 573 lead with another form of the typed word, not with a similar word: 334 matched
without Polish letters, 51 through a shared lemma ("adopcja" finds "adopcję") and 188
through a case ending ("tracheostomie" finds "tracheostomii"). "Before" counts every word
reached by a common beginning as similar, inflected or not.

| Genitives of ICD-9 operation names | Before | After |
| --- | --- | --- |
| As spelled (613): first suggestion holds every word | 462 | 468 |
| As spelled: one of the first three does | 489 | 490 |
| Without Polish letters (142 differ): first suggestion holds every word | 70 | 70 |
| Without Polish letters: one of the first three does | 82 | 82 |

No genitive that led to its name before stopped doing so, typed either way. The script builds the forms by
rule, so some read awkwardly ("artroskopii rękej").

#### Reporting

Every correction and expansion is reported. `spelling` holds `query` (the
query as searched, a kept typed word shown as "typed (used)") and
`corrections`, each with `typed`, `used`, `source` (`spelling`,
`word_formation`, `glossary`), `review_status` (null for spelling) and
`typed_kept`; an expansion lists every word it searched. The ICD-9, ICD-10
and catalog rankings behind a JGP answer all contribute, one item per typed
and used pair: when two dictionaries correct a typo to different words, both
are listed and the query shows them as "used / other". MCP `search_codes`
carries the same `spelling`, plus `groups_withheld` and `procedures` for JGP,
each procedure with `billable` and its `billable_children` (#406).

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

Match types are labelled: `partial_tokens` (some words, or a word only by a long
common beginning), `corrected_tokens`
(a reported correction), `expanded_tokens` (a reported expansion),
`substring`, `folded_tokens`, `morphology_tokens`, `prefix_tokens`, and for
JGP groups `procedure_list` (reached through a ranked procedure's list).

## From Names To Groups

For `system: "jgp"` the answer adds `procedures`: up to `limit` ICD-9 codes from
the release the governing attachment 9 lists bind, each with `billable` (a
code listed on any list), its groups and their points. A code on no list
carries `billable_child_count` and up to ten `billable_children` (code and
label): the codes below it in the code hierarchy that a group in force lists
that day, so 45.23 "Kolonoskopia" leads to 45.231 "Fiberokolonoskopia" and
45.239 "Kolonoskopia - inne". A listed code has none. A typed code (a
`code_like` query such as "45.23") ranks no names, so `procedures` holds that
code's own row, `match_type` `exact_code`, when the code is in the lists' ICD-9
release, and nothing otherwise ("K40" is no ICD-9 code). Under that row each
listed child also carries `group_count` and up to twenty `groups` with their
points, so a typed code on no list still reaches points; under a ranked name
the children carry code and label only. This costs one label lookup and an
in-memory group lookup per child (at most ten), only on the code path. Groups come from:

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
without modifiers), `under_18`, `href`, the act number and `wards`, positions
in the answer's own `wards` list ([My Ward](#my-ward)), and `secondary`.

**Groups the best procedures reach lead.** A group is `secondary` when no
procedure scoring near the best candidate reaches it: a procedure on a list
counts from 0.6 of the best candidate's score, and a code on no list lends its
descendants' groups only from 0.9, since a broad code such as "53" inherits a
dozen groups. Groups that only partly matching group names reach are
secondary; a group whose name matches every word never is, and on a day
without procedure lists no group is. Secondary groups
follow every other group, and the adult and settlement order holds within each
part. "przepuklina pachwinowa" leads with F72, F73, PZF10, PZN03 and PZF09; T06,
T05, D03 and F02, which the category 53 and lymph node names reach, follow. On
the gate's bundle this moved top 5 from 183 to 184 of 213, the first group
from 129 to 134 and held-out top 5 from 89 to 92 of 109; on the CI-composed
bundle top 5 from 176 to 178, the first group from 113 to 117 and held-out
top 5 from 86 to 88. Two numbers fell: development top 5 from 94 to 92 of
104, and high-confidence top 5 from 79 to 77 of 89 (CI-composed 77 to 75),
while the high-confidence first group rose from 60 to 63. Counting only the ten
listed procedures, with no score floor, lowered top 5 to 180, and with a 0.8
floor to 177 (held-out 86), because a right group often comes through a
procedure ranked past ten. Since these floors were tried against the held-out
half, it no longer measures this ranking independently; only names added later
would.

**Non-hospital names.** A consultation, imaging or laboratory name likely opens
no hospital group. Groups are withheld (`groups_withheld:
"likely_non_hospital"`) when the best procedure explains more than a third of
the words, is non-operative in the ICD-9 PL chapters (87 and above, and the
lettered laboratory and service codes) and is on no list that alone satisfies an
in-force procedural group, and no other well-scoring full match is operative or
such a list's code. The signal is the classification's own operative chapter
boundary and the lists' own structure, so it holds for any name.

## On The Home Page

The JGP section of the home search renders the JGP answer as it comes, in its
order; the page ranks nothing itself. For a name (a query that is not a single
code-like word, the server's `code_like` rule) the JGP section comes first when
JGP is selected, so groups and points lead the page. A digit-led code (such as
"45.23"), which no ICD-10 code is, puts JGP first, then ICD-9, and ICD-10
last. ICD-11 codes can start with a digit ("1A00"), so a selected ICD-11 keeps
its selected place between ICD-9 and ICD-10, and an empty one settles with the
other empty sections. Any other typed code ("E11") keeps the selected order. These orders are
chosen when the search starts. For a typed code, once the last section has
answered, the page moves the sections with no results (no hits and no
procedure rows, whether answered or not covered on the day) below the others
in one stable step, moving only the sections whose place changes, each part keeping its
order, so the result never depends on which answer arrived first; when every
section is empty, and for a name, nothing moves. With JGP first, the first points for a name
("kolonoskopia") sit about half a screen down at 1280 px and within the first
screen at 360 px (0.87 screens), where they were two to five screens down
below the ICD-10 and ICD-9 sections. For a digit-led code ("45.23") the
typed code's own row comes first, so its first group points sit at 0.64
screens at 1280 px and just below the first screen at 360 px (1.07 screens).

- Each group row shows its catalog base points (`hospitalization_hundredths`,
  written as "1 805 pkt", or "1 805,50 pkt" with a fraction) larger than the
  group's name, and a
  "poniżej 18 r.ż." badge for a group that needs an age below 18 in every way in,
  or in one when NFZ lists it in a section for children (P, PZ) or names a newborn
  in its title, and a
  "katalog 1a" or "katalog 1ae" badge whose title names the annex of the NFZ
  order (the bare "1a" read as a code). The section foot repeats
  `points_label`.
- On a phone (40rem and narrower) with results, the source chips fold behind
  one "Źródła (3)" button that names how many sources are selected, and the
  note about patient data moves below the results; the ward picker keeps its
  row and its full width, so every children's ward still shows its "dla". At
  360x740 the first points for "kolonoskopia" end at 577 px, for a linked search
  and, since #519, a typed one; the chips, the ward row and the notes had pushed
  them to 757 px, below the first screen. These measurements supersede the
  earlier first-screen figures in this document.
- A page with results has no visible heading (#519): it stays available to
  assistive technology and gives its space to the results, whether the search was
  typed here or came with the address. This replaces the earlier choice to keep the
  heading for a typed search so that the box stayed still. The box now moves up once,
  on submit, and the first result starts at about 430 px on a phone and 410 px at 1280
  instead of 571 and 586 px. Back to the empty page brings the heading back.
- With a mouse and keyboard the home page starts in the search field, once it is
  enabled and unless the visitor already moved focus; a touch screen does not, since
  its keyboard would cover the page. "/" focuses the search on every page: the one in
  the page (home, not found), otherwise the one in the header, and never while typing
  in a field, in an open calendar or panel, or with Ctrl, Alt or Meta. A key cap in
  the empty field hints it where there is a mouse.
- Every inner page has a search field in the header (#519). It hands the query to
  the home page as `/#q=`, the address a shared link already uses, so the query
  reaches no request URL. The field is disabled until `/site.js` runs, so no browser
  submits it in a URL. On a phone it opens under the header from a "Szukaj" button.
  The maintenance pages and the page shown while the API is away have no field.
- A suggestion shows up to two lines of its name on wide screens. At 40rem
  and below its source tag moves to the code line and the name takes the whole
  width, uncut, so near-identical names (K40.3, K40.4 and K40.9 all start
  "Jednostronna lub nieokreślona przepuklina pachwinowa") differ on screen at
  360 px instead of ending in the same ellipsis; the grouper's lists show
  whole names too.
- Suggestions while typing take up to four hits from each selected source and
  rank them together by how the words matched (`MinosRankSuggestions` in
  `request.js`): an exact code or title first, then a title starting with the
  words, then another word form, then other matches, with hits reached only
  through related words (`expanded_tokens`, `related_tokens`) last; a match
  in an inclusion term ranks after the same kind of match in the title, and
  equal matches keep their source together in the selected order. So
  "kolonoskopia" leads with 45.23, "USG" with "95.13 USG gałki ocznej" rather
  than R90.8, and "I1" lists I10 to I13 before any ICD-9 laboratory code. The
  page shows the first eight; taking one slot per source in turn had let a
  related-word hit lead. The grouper's fields each search one source in its
  answer's order.
- The card shows the leading groups and folds the `secondary` ones under
  "Słabiej dopasowane: 5 grup", closed, in the same native disclosure as the
  procedure rows; a card whose groups are all secondary shows them unfolded.
  With a ward, the card also takes the ward's groups from the procedure rows
  the answer holds, after its own leading ones, so "przepuklina pachwinowa"
  with "chirurgia dziecięca" leads with PZF10, PZN03 and PZF09 rather than the
  trauma and thoracic groups T06, T05 and F02 that also fall in that ward.
- Below the groups, "Procedury (ICD-9) i ich grupy JGP" lists `procedures`:
  rows with groups first, then codes on no list, each kind in the answer's
  order. A typed procedure code shows its own row: "45.23" says "Kod 45.23 nie
  ma własnych grup. Grupy kodów szczegółowych:" and shows 45.231 and 45.239,
  each with its first groups and points (the rest fold as for any row). When
  procedure rows answer and no group matches, the JGP card drops its "0
  wyników" count and its empty-list line rather than contradict them. For
  "45.23" the JGP card leads, then the ICD-9 entry, and the empty ICD-10
  section comes last. Each row links to the procedure's dated code page and shows its
  groups with points, adult groups first as the API orders them. A row shows three groups,
  or all four when there are four; the rest unfold in place under a native
  `details` disclosure ("Pozostałe 4 grupy") without leaving the page. A code
  with more groups than the answer carries (20) links to its code page for
  the rest.
- A code on no list is greyed (muted chip and name) and says it is on no
  list that day; when codes below it are listed, it lists them, each a link to
  its dated code page, so the billable code is one step away. Like groups,
  three show (four when that is all) and the rest unfold in place; past the
  ten the answer carries, the fold links to the code page for the rest.
- When no section found anything, one line replaces the empty cards (#519):
  "Brak wyników dla „...”. Sprawdź pisownię albo zajrzyj do: JGP, ICD-10,
  ICD-9." with a link to each searched dictionary. A
  card stays when it holds a "Czy chodziło o" suggestion or a notice; a failed
  section or a day not covered keeps all cards and its own status.
- The sections' `spelling` answers become one correction in the status line
  above the sections. A spelling correction that replaced a typed word
  (`source` `spelling`, `typed_kept` false) is said there: "Pokazuję wyniki
  dla: przepuklina pachwinowa.", the typed query with that word replaced. The
  correction replaces the routine status ("Kliknij pozycję...") and keeps a
  failure, a day not covered and "Brak wyników dla „...”" after it. At 360 px the
  status line keeps two lines' height from the first "Szukam w:", so neither
  the final status nor a correction from a slower section moves painted
  cards. A failure or not-covered note after a correction can add one line
  and move the cards by that line; this happens only when a search ends
  badly, and a reserved third line would leave blank space on every phone
  search. When sections corrected a word
  differently, the form closest to the typed word by edit distance is shown
  (the JGP answer for "przepuklna" uses "przepukliny", "przepuklina" and
  "przepuklin"). Word-formation and glossary expansions, and a typed word kept
  beside its expansion, follow on a quieter line under the title of the
  section whose answer used them, naming only that answer's words ("Szukam
  też pod pokrewnymi hasłami: ultrasonografia.", with "Te hasła nie są jeszcze
  sprawdzone przez lekarza." when an entry is not reviewed). Terms are
  separated by commas: a glossary entry is shown as written ("tomografia
  komputerowa"), although the search uses each of its words, and each word a
  word-formation entry searches is a term ("okrężnica, jelito, grube"). The line arrives with its own section's
  answer, so a late answer never moves another card. The page never shows
  `spelling.query` itself, whose slashes and parentheses read as notation.
  This is presentation only: the answers are unchanged. `groups_withheld`
  and `name_ranking: "limit_reached"` each add a line to the JGP section.
  Server text is set with `textContent` and never parsed as markup.
- Each disclosure's content grows to its height in 200 ms with the site's
  ease-out curve when opened with a pointer; a keyboard toggle (the summary
  has `:focus-visible`) and `prefers-reduced-motion: reduce` open it at once.
  Browsers without `interpolate-size` open it at once too. Nothing above the
  summary moves.

### My Ward

"Mój oddział (tylko JGP)" under the source chips narrows JGP groups to one
ward and leaves the ICD results alone, which its label says. The JGP catalog reads
the same remembered ward: "Zakres świadczeń" lists that ward's scopes first, marked
"Twój oddział", and has a field that filters the 68 scopes by name. It never opens a
scope on its own.

A ward is an everyday name over the catalog's "Zakresy świadczeń" columns
(attachment 1a and 1ae): `minos.domain.wards` names, for each of the 68 reviewed column
labels, the wards it belongs to and the column markers that place a group
there. A two-name column such as "gastroenterologia / gastroenterologia dla
dzieci" splits by the catalog legend: marker 1 is the adult ward, 2 the
children's ward and 3 both. A specialist column ("gastroenterologia
specjalistyczna") and a referral-level column ("neonatologia-drugi p.ref.")
join the everyday ward. Three wards carry the name staff use first, with the
catalog's in brackets: "interna (choroby wewnętrzne)", "pulmonologia
(choroby płuc)" and "laryngologia (otorynolaryngologia)"; "ginekologia i
położnictwo" leads with the word staff type, so typing "gin" in the picker
finds it. The 64 wards are a
native `select` in name order, built into the page at site build. The page then
offers only the wards at least one group of the bundle's catalog falls in,
which `GET /api/v1/releases` lists as `jgp_wards` (read once when the API
starts): a ward no group falls in would only hide every group. No group of any
reviewed catalog is marked for "anestezjologia i intensywna terapia", so that
ward is not offered. A remembered ward the list leaves out is not applied and
stays stored for a later catalog. A test fails
when a column label has no ward or a marker of a column places a group in no
ward, and index building fails on a label no ward names, so a source change
cannot silently drop groups.

The JGP answer carries `wards`, the slugs of the wards its groups fall in, each
once and in picker order, and every group entry carries `wards`, the positions
in that list of the wards its catalog row places it in, read once per release
into the in-memory name index. Positions keep a long answer small: a group has
at most 39 wards and an answer names at most 64 (measured cost in
[decisions](decisions.md)).
The page narrows the answer it already holds: the ward never travels to the
server, choosing or clearing it costs no request, and the JGP card says how
many it hid on its count line ("3 wyniki · 6 ukrytych"). After the group list a
notice names the ward ("Oddział: gastroenterologia. Ukryto 6 grup spoza jego
zakresu.") with a "Pokaż wszystkie" button that shows every group again, each
one outside the ward badged "poza oddziałem", and "Tylko mój oddział" to
narrow again. Choosing, clearing or showing all over shown results is said in
a polite status for screen readers ("Oddział gastroenterologia: ukryto 6
grup."). Over an answer with no groups there is neither a notice nor an
announcement.
The count is the distinct group codes hidden across the group list, the
procedures' groups and a typed code's children. A procedure whose groups in
hand are all outside the ward drops out unless it has more groups than the
answer's twenty per code: those are not in hand, so they stay in its fold and
its code page link whatever their ward. A listed child under a typed code whose
groups are all outside the ward stays, saying "Żadna z grup tego kodu nie jest
w zakresie oddziału." rather than showing a bare code. A
group without `wards`, or with a position the answer's list does not name, is
never hidden. The ICD sections are not
narrowed. The section order, the result counts that decide it and the API
answer are the same with or without a ward.

The choice is remembered in localStorage under `minos.search.ward.v1`
(`version`, `ward`, `expires_at_ms`, 90 days from the choice, never extended
by reading) and only on an explicit choice; the round button beside the picker
or "Wszystkie oddziały" removes that key alone. A record with another shape,
an unknown ward or an expiry past 90 days is removed, not applied. The page
script reads it before the first search, so painted points never move for
it. The picker shares one row with its clear button, which appears beside it
and moves nothing below. At 480 px (30rem) and below the visible label gives its
width to the picker (it stays the picker's label for assistive technology) and
the first option reads "Mój oddział (JGP): wszystkie"; at 430 and 360 px every children's ward
then shows at least its "dla", so it never reads as the adult ward. At 360x780 the first points for
"kolonoskopia" sit at 0.94 screens (0.87 before the picker) with or without a
ward: the ward adds no row above the first group, which the browser check
proves by the first group's place with and without it. A first group whose
name takes three lines can end a few pixels below the first screen.

The procedure rows come from the JGP answer, not from the ICD-9 section: the
answer names the ICD-9 release the attachment 9 lists bind, while the ICD-9
section searches the release in force, which can be a newer one (on
2026-12-12, 5.91 against the lists' 5.90), and search counts list membership
only within the bound release.

`tests/browser/name-points-browser.mjs` checks this on a licensed bundle served
locally (`scripts/run_local_site.py`), at 1280 and 360 px: the rendered groups,
procedures, group order and points equal the API's answer (fractional points
keep two digits), the JGP section comes first and listed procedures before
codes on no list, points are larger than group names, a greyed code shows at
most three children before its fold, a typed procedure code (the answer's
first code on no list with listed children) shows its own row with the
dictionaries first, adult groups come before under-18 ones, only codes on no
list are greyed and they link the listed children the API names, a row with
more than four groups folds the rest, the fold opens in place from the
keyboard without motion and from a pointer in at most 250 ms easing out,
reduced motion opens it at once, the focus ring of a group inside the fold is
drawn whole, every procedure link is at least 44 px tall at 360 px, the
closest spelling correction is said once in the status line and each card
names only the related words its own answer used, a typed procedure code leads with JGP, a typed group code (two leading
letters, so no dictionary has it) ends with JGP first and the empty
dictionaries after it for all six arrival orders forced through response
interception, also when a section is not covered on the day, every section
left empty keeps the planned order ("zz99" stays ICD-10, ICD-9, JGP), the first
points never move after they paint at 360 px with one section answering 500
ms late (with and without a correction in that late answer), markup injected into `spelling` renders as text, search stays in POST bodies, and
nothing overflows. It needs a name that reaches a listed
procedure (NAME, default "kolonoskopia") and a name that reaches a code on no
list with more than four listed children (FOLD_NAME, default "resekcja",
which reaches 07.6), and a name whose answer has both leading and secondary
groups (TAIL_NAME, default "przepuklina pachwinowa"), whose card must lead with
the leading groups and fold the secondary ones, closed, in the API's order. It
fails when FOLD_NAME reaches no such code, so the
children's fold is always opened from the keyboard and its focus ring
checked:

```sh
node tests/browser/name-points-browser.mjs /usr/bin/chromium \
  http://minoshealth.pl:8080/ OUTPUT_DIR [NAME [FOLD_NAME [TAIL_NAME]]]
```

The manual "Evaluate pinned offline search" job runs it with the defaults
([How CI Runs It](#how-ci-runs-it)).

### Search In The Link

The home search writes its state to the URL fragment, which browsers never
send to a server: `#q=kolonoskopia&zrodla=icd10,icd9,jgp`, plus
`&oddzial=gastroenterologia` when a ward is chosen. `zrodla` names the
selected sources by short words (`icd10`, `icd9`, `jgp`, `icd11`). Opening
such a link fills the query, applies its sources and ward to this view and
searches once the releases are known; it changes nothing the browser
remembers, and a link without `oddzial` shows every group. An unknown source
word or ward falls back to the remembered or default choice, and a fragment
over 1,024 characters, or one whose query is empty or blank (`#q=`), opens
the quiet home page rather than a validation error. Back or Forward to an
entry without `oddzial` shows every group even while a ward is remembered.

A search of new words adds one history entry. Searching the same words again,
changing a source or changing the ward replaces the entry, and typing or
suggestions change nothing, so Back and Forward step through searches and
search again from the entry's fragment. Back past the first search returns to
the empty page with the remembered ward. The entry also keeps the place: the
scroll, the ids of open folds, a ward's "Pokaż wszystkie" and the sources
whose "Pokaż więcej" was used go into `history.state` when scrolling rests
(300 ms), a fold, "Pokaż wszystkie" or "Pokaż więcej" changes, a new
search starts or the page hides, since a
reload ignores a write made while the page hides. Back from a procedure page,
a reload or Back from a newer search renders the search again with those
settings, opens the folds (at most 100 ids and four raised sources are read back) without their animation and scrolls back once the
search has settled and fonts have loaded. A wheel, touch or key press before
then cancels the jump. The entry also keeps the result link that had focus, so
Back from a procedure page returns focus to the link that opened it. Browser
scroll restoration is manual on this page, as
the browser would restore the scroll before the results exist. The query still reaches the server
only in POST bodies: no request URL or referrer carries the fragment, and the
analytics transform (`plausible-init.js`) sends only the page path and
the origin of an outside referrer. The query
does show in the address bar, the browser history and a copied link.

`tests/browser/search-state-browser.mjs` checks the ward on the same locally
served bundle at 1280, 430 and 360 px: it checks that the picker offers
exactly the API's `jgp_wards`, picks a ward that NAME reaches groups both
inside and outside of, in its group list and in its procedures' groups
(chirurgia dziecięca for "kolonoskopia", the first such ward in the list), and checks
that the stored record has exactly its three fields and a 90-day expiry, that
a reload has the ward chosen with its clear button when the page script has
run, that painted points never move with the ward restored and one section
500 ms late, that only the ward's groups show in the answer's order, followed
by the ward's groups that only a procedure row holds (at least one), with the
hidden count on the card's count line and in the notice after the group list,
that "Pokaż wszystkie" from the keyboard brings back every group with the
outside ones badged, keeps focus and starts no animation, that the toggle
narrows again, that showing all, clearing and choosing are announced politely,
that clearing removes the record, returns focus to the picker and leaves the
first group where it was, that at 480 px and below the label gives the picker
its width and every children's ward shows its "dla", that bad records are
dropped and a remembered ward no group falls in stays stored but unapplied,
that a code with more groups than the answer's twenty
(CODE_WITH_OVER_20_GROUPS, default "87.031") counts the rest behind its code
page link, that a listed child of CODE_WITH_CHILDREN (default "45.23") with no
groups in the ward says so, that a ward over an answer with no groups shows no
notice and announces nothing, 44 px targets, no overflow, and that the ward
never appears in a request. For the link it
checks that typing adds no entry and no fragment, that a search writes its
query and sources and adds one entry, that the same words, a source change and
a ward change replace it, that a second search (SECOND_NAME, default
"przepuklina pachwinowa") adds one, that Back and Forward restore each search
with its sources and ward and Back past the first returns to the empty page,
that a shared link reproduces the search and stores nothing, that a link
without a ward shows every group and keeps the remembered ward, that an empty
or blank query in the fragment opens the quiet home, that inherited
names and an oversized fragment fall back to the defaults, that the analytics
transform drops the fragment, and that no request URL or referrer carries the
query and only search POST bodies do:

```sh
node tests/browser/search-state-browser.mjs /usr/bin/chromium \
  http://minoshealth.pl:8080/ OUTPUT_DIR \
  [NAME [SECOND_NAME [CODE_WITH_CHILDREN [CODE_WITH_OVER_20_GROUPS]]]]
```

The check starts Chrome with its back/forward cache off. The edge allows that
cache for `/`, and a Chrome that uses it restores the page by itself, so a
broken restore in `search.js` would pass unnoticed. The manual "Evaluate pinned
offline search" job runs it with the defaults
([How CI Runs It](#how-ci-runs-it)).

## Index, Budget And Bounds

The word indexes, catalog name indexes, list memberships and settlement counts
are ready before the API is and are kept per pool (`prepare`). A request never
builds one.

The bundle build makes the word index of every
searchable dictionary and every JGP catalog once and stores it in the
`name_index` table (#476). A row holds plain
values: words and lemmas as newline-separated UTF-8, and posting runs, document
norms, document ids and owners as little-endian 32-bit integers and 64-bit
floats. The inverse document frequencies, folded words, numbers and
"with"/"without" marks follow from those in milliseconds, so they are not
stored. Loading checks the version, the sizes (the bounds below), the run
lengths, that every position is in range, that words are sorted and unique, that
norms are positive, and that document ids and owners belong to the release. An
index that fails, or that is missing, stops startup: nothing is rebuilt in its
place. The build reads every row back through the same checks, so a bad index
fails the build first. List memberships and settlement counts are still built
from their rows at startup.

**Changing an index.** `NAME_INDEX_VERSION` in `name_index.py` goes up with any
change to the stored bytes (tokenising, titles, weights, norms or layout). An
image reads only its own version, so such a change ships with a rebuilt bundle.
`test_changed_index_bytes_need_a_new_index_version` guards what its fixed
fixture exercises: it fails when that fixture's bytes change under the same
version. A rule the fixture does not exercise can change unnoticed, so whoever
changes one raises the version and adds the case to the fixture.

The CLI and the evaluators load the indexes of the searched system on each run.

Every step of a request runs under the request's one query budget (2.4 s,
2,000,000 SQLite operations), and the Python ranking checks it every 256
counted steps (a set operation counts its size):

- the every-word morphology stage may use at most 1,300,000 operations, and
  each scanning stage (morphology, substring, folded) only what leaves 200,000
  for loading the hits; a stage that runs out yields no rows, and name ranking
  answers instead of the request failing;
- the dictionary fill has 1.0 s of the deadline; past it the strict results
  stand alone;
- the JGP name evidence (procedure, diagnosis and catalog ranking) has 1.5 s;
  past it the answer keeps the group-name results and says
  `name_ranking: "limit_reached"` (otherwise `"complete"`).

The every-word morphology and folded stages start from the query word with the
fewest postings (each counted up to 5,000), keep only its names that also have
the second rarest word and check the remaining words rarest first. The
substring stage starts from the postings of a word between two others, which is
a whole source word wherever the text occurs, and scans every name only for
one- and two-word queries. Name ranking merges each word's postings with set
operations rather than a Python step per posting. Results are the same,
except where the old stage ran out of its share of the budget and returned
nothing, mostly on ICD-11: that stage now answers, so a few broad ICD-11 queries
gain strict or substring hits, and two that failed with `limit_exceeded`
now answer with no hits. The operations and time of broad queries fell (below).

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
| Fixture names, per query | | median 7.0 ms, p95 11.1 ms, max 19 ms |
| Cold CLI search, ICD-11 | 3.4 s | 4.9 s (dictionaries built per call) |

Stored word indexes (#476), the live dataset (`1f5c095b...`, schema 12) and the
same dataset built as schema 13 (`1ee68c42...`), one quiet workstation, warm
cache, four starts each; host figures follow with the release (#478):

| | Schema 12 | Schema 13 |
| --- | --- | --- |
| Pool start | 5.65 to 5.67 s | 4.00 to 4.02 s |
| Of which name indexes and lists (`name_index_preload`) | 2.51 to 2.54 s | 0.84 to 0.85 s |
| Anonymous memory after start | 218.6 MiB | 209.3 MiB |
| Peak resident memory | 259.3 to 260.2 MiB | 244.1 to 244.2 MiB |
| Database | 860.0 MiB | 870.6 MiB (+10.7) |

About 0.6 s of what is left of the preload builds the list memberships.

Broad queries before this round's stage and ranking changes (the 16 most
common words in ICD titles), four threads, five requests each:

| | `main`, 8 words | Before, 8 words | Before, 16 words |
| --- | --- | --- | --- |
| ICD-11 median, max | 40, 95 ms | 560, 1,558 ms | 832, 1,953 ms |
| JGP median, max | 11, 16 ms | 186, 259 ms | 238, 250 ms |
| JGP alone | 5 ms | 84 ms | 117 ms |
| Python peak per JGP request | 0.1 MiB | 3.4 MiB | 3.9 MiB |
| Anonymous memory after the run | 187 MiB | 311 MiB | 342 MiB |

All broad requests answer. Before the stage shares, 16 broad ICD-11 words
failed with `limit_exceeded` (as `main` already did for four or more
undiacritised broad words).

Broad queries now, measured with the check below: four threads, ten rounds of
the 16 most common words of at least four letters in each dictionary's latest
release, typed as they are and undiacritised (JGP takes the ICD-9 words), two
runs. "Alone" is the CPU time of one such request in one thread.

| Dictionary | p50 | p95 | Max | Alone |
| --- | --- | --- | --- | --- |
| ICD-10 | 87 to 89 ms | 108 to 121 ms | 115 to 124 ms | 15 to 23 ms |
| ICD-9 | 58 ms | 65 ms | 68 to 79 ms | 8 to 15 ms |
| ICD-11 | 232 to 237 ms | 245 to 251 ms | 249 to 279 ms | 31 to 61 ms |
| JGP | 81 to 82 ms | 102 to 117 ms | 119 to 126 ms | 12 to 19 ms |

No request failed, and anonymous memory after the run was 240 to 243 MiB. The
cost is the Python ranking, which holds the interpreter lock, so four broad
requests queue behind each other: an ICD-11 request of about 60 ms alone takes
about 250 ms beside three others. A profile of the broadest ICD-11 requests
puts 69% of the time in the dictionary fill (name ranking; 15% is expanding
each word, mostly finding it inside longer words), 22% in the SQL stages (12%
counting postings to order the words) and 6% in loading hits.

| Option | Effect | Kept |
| --- | --- | --- |
| Every-word stages from the rarest word, second word joined in SQL | morphology 894 to 140 ms and folded 583 to 96 ms over the broad set; same results (816 cases) except where the old stage ran out of budget, where it now answers | yes |
| Substring stage from a middle word | ICD-11 stage 275 to 361 ms to under 1 ms; same results (840 cases) except where the old stage ran out of budget, where it now answers | yes |
| Set operations in name ranking | ICD-11 ranking 64 to 42 ms and 104 to 61 ms, ICD-10 14 to 19 to 10 to 12 ms, JGP 18 to 14 ms; same results (1,232 calls) | yes |
| SQLite progress check every 20,000 instructions, not 1,000 | no measurable change | no |
| Thread switch interval of 1 ms | noise only | no |
| `MALLOC_ARENA_MAX=2` | 235 instead of 242 MiB | no, not needed |
| Dictionary fill deadline of 0.1 s | ICD-11 p95 373 to 290 ms; four requests lost their fill results | no, changes results |
| Words over 60,000 postings left to name ranking | ICD-11 broad CPU 0.66 to 0.49 s; changes the broadest ICD-11 results | no, changes results |
| Each word's expansions cached per index | ICD-11 p95 about 250 to 211 to 234 ms, JGP 107 to 64 to 79 ms, only when every word repeats | no, still over the target |

The target, 150 ms at p95 with four concurrent requests and never far above it,
holds for ICD-9, ICD-10 and JGP. The owner accepted about 250 ms for the
broadest ICD-11 queries (2026-12-11), so ICD-11's target is 300 ms; a compiled
extension for name ranking that releases the interpreter lock was not taken.

Memory after a broad run is partly retained per-thread allocator arenas. The
production API runs at 512 MiB and the load acceptance ceiling is 400 MiB of
anonymous memory after load ([API load](../validation/api-load.md)); the API
load check must pass with this change, including broad queries, before a
release.

```sh
uv run python -m scripts.check_search_latency BUNDLE \
  [--target SYSTEM=MS ...] [--memory-mib 400] [--rounds 5]
```

The check runs the broad queries above through the API's lookup with a
four-lease pool and prints query-free JSON: per dictionary the expected and
completed requests, failures, p50, p95 and max, the targets, and anonymous
memory after the run. Each dictionary has its own p95 target: 150 ms, and
300 ms for ICD-11; `--target icd11-pl=250` replaces one, and a target that is
not a positive, finite time is refused. It exits 1 when a
dictionary's p95 is over its target, its max over twice the target, a request
fails or never completes, or memory is over the ceiling. It needs a licensed
bundle, so it runs by hand before a release that touches search, not in PR CI.

## The Gate

`tests/evaluation/name-to-points-v1.json` holds 295 procedure names from public
private-hospital price lists with the ICD-9 codes and JGP groups a billing
clerk would expect, a confidence and a note. Even positions are the
development half, odd positions held out; the held-out half is reported only
at the end of each change.

```sh
uv run python -m scripts.evaluate_name_search --bundle PATH \
  [--output REPORT] [--gate]
```

The report names cases by position, never by text: group first/top 3/top 5 for
high and medium confidence names and for high only, per half and overall,
procedure top 5, how many consultation, imaging and lab names return groups,
misses by category and per-query time. `--gate` exits 1 below the floors in
the script: overall top 5 0.83, first 0.54, held-out top 5 0.80, at most 6
non-hospital names with groups. The floors are the result on the bundle the CI
job composes, rounded down.

Results on 2026-12-12, after the walkthrough fixes, high and medium
confidence (n=213: 104 development, 109 held out):

| Bundle | Half | First | Top 3 | Top 5 |
| --- | --- | --- | --- | --- |
| Production selector | Overall | 134 (62.9%) | 173 (81.2%) | 184 (86.4%) |
| | Development | 67 (64.4%) | 89 (85.6%) | 92 (88.5%) |
| | Held out | 67 (61.5%) | 84 (77.1%) | 92 (84.4%) |
| | High only (n=89) | 63 (70.8%) | 74 (83.1%) | 77 (86.5%) |
| CI composed | Overall | 117 (54.9%) | 161 (75.6%) | 178 (83.6%) |
| | Development | 61 | 80 | 90 |
| | Held out | 56 | 81 | 88 |

On 2026-12-11, before them, production read 129, 169, 183 overall (high only
60, 73, 79) and CI composed 113, 158, 176.

Procedure top 5 (production): 132 of 254 expected codes. Consultation, imaging
and lab names that still return groups: 6 of 24 (held-out half alone: 4 of
12). Misses (production, top 5): the right procedure is not among the
candidates (25), groups withheld as non-hospital (3), the right group ranked
below five (1). The CI bundle has
no settlement statistics, no ICD-11 and older ICD-10 releases, so it ranks
lower.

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
| Generated vocabulary (not kept) | 67, 94 | 62, 89 | 6 |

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
tables no longer hold (1), and one whose groups rank 6th to 10th. Reaching
them needs knowledge of what a clinician means, not word matching; the
deterministic route's ceiling on these names is about 88 to 90% top 5, below
the issue's 95% bar.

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
runs the evaluators including this gate, then serves the bundle with
`scripts/run_local_site.py` and runs `tests/browser/search-state-browser.mjs`
and `tests/browser/name-points-browser.mjs` against it in the runner's Google
Chrome. It uploads only query-free reports, never the browser checks'
screenshots, which show licensed names, and deletes the inputs and the
screenshots. `tests/evaluation/name-to-points-v1.json` is part of its
fixture identity record. The composed manifest has the conditions and
attachment 9 lists but not the settlement statistics or ICD-11, so the floors
were measured on that composition (built locally from the same pinned archive).

## Everyday Diagnosis Names (ICD-10)

`tests/evaluation/icd10-lay-names-v1.json` holds 297 everyday diagnosis names
as patients and clinicians say them, each with the ICD-10 codes it means in the
Polish 2008 edition (most specific first), a specialty, a confidence and a
note; 25 are low-confidence guesses. The halves split as in the price-list
set: even positions development, odd held out.

```sh
uv run python -m scripts.evaluate_icd10_names --bundle PATH \
  [--output REPORT] [--gate]
```

It searches ICD-10 in the release in force last, ten results per name, and
reports by position: right code first, in the top 5 and in the top 10, for
high and medium confidence names and for high only, per half and overall. A
returned code is right when the name lists it, or lists the category it belongs
to. `--gate` exits 1 below overall top 5 0.73, first 0.49 or held-out top 5
0.74, the CI-composed bundle's result rounded down; the manual search
acceptance job runs it. Rounding down leaves about one case of headroom (first
is 134 of 272 against a floor of 133.3), so one case lost fails the gate.

Results on 2026-12-11, high and medium confidence (n=272: 137 development, 135
held out), first, top 5 and top 10:

| Bundle | Half | Baseline |
| --- | --- | --- |
| Production selector | Development | 64, 98, 106 |
| | Held out | 70, 102, 110 |
| CI composed | Development | 64, 99, 105 |
| | Held out | 70, 101, 111 |

Inclusion terms are carried and ranked already: the ICD-10 source's inclusion
terms ("Choroba Peyroniego" under N48.6, "Chrapanie" under R06.5) are stored as
context documents of their code, the strict stages match them as typed, and
name ranking weighs them below titles. Searching either name returns its code
first, so no change was needed. The development misses are names whose words
the source does not use: "rak" for a malignant neoplasm ("nowotwór
złośliwy"), lay or Latin-derived single words no dictionary knows, and
synonyms of the title's words.

**Generated ICD-10 vocabulary, 2026-12-11.** A language model given only each
code and its official title proposed 17,399 names for 5,680 of the 12,373
ICD-10 codes. `filter --icd10-answers FILE` judges them against the ICD-10
release in force last, with the three-character category as the family. With
the procedure rules unchanged it kept 4,546 terms; most of the rest repeat a
title (1,802), are words the dictionary reads as another category (3,132) or
single words a dictionary reads (1,544). Those two rules drop exactly the lay
names this set needs ("rak piersi" ranks the in-situ category first), so
diagnosis terms skip them; that kept 8,413 terms, dropping 2,192 that repeat a
title, 1,434 not Polish, 869 whose title words rank another category first,
450 ordinary words, 291 spanning several categories, 47 disagreeing word
formation, 44 sharing no title word, 13 curated terms and one spelt twice. 75
kept terms occur inside names of this set (68 as whole words) and 19 inside
price-list names. The second table was chosen on the development half; the
held-out half was read once at the end.

| Bundle | Half | Baseline | Procedure rules | Diagnosis rules |
| --- | --- | --- | --- | --- |
| Production selector | Development | 64, 98, 106 | 66, 101, 109 | 70, 101, 110 |
| | Held out | 70, 102, 110 | 68, 99, 108 | 73, 102, 112 |
| CI composed | Development | 64, 99, 105 | 66, 102, 108 | 70, 102, 109 |
| | Held out | 70, 101, 111 | 68, 98, 109 | 73, 101, 112 |

Neither table raises held-out top 5, so neither is kept. The diagnosis-rule
table also moved a price-list name out of first place on the CI bundle (group
first 113 to 112 of 213, below the 0.53 floor) and reordered a safety probe's
lower results; the search gold sets, JGP gold set and budget check were
unchanged. Strict matches still come first: "rak piersi" finds "Rak in situ
piersi" by its words before the expansion reaches C50.

## Known Limits

- Words under four letters never match alone; negation reaches only the next
  word; the preposition "z" is read as "with" even where it means "from".
- The per-pool cache holds 64 entries, about two per release, so a bundle of
  more than about 30 releases would load indexes inside requests.
- A broad query costs far more than on `main`: four concurrent broad ICD-11
  queries take about 250 ms at p95, accepted against a 300 ms target (above).
  The API load check must still pass before a release.
