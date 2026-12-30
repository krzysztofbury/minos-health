# Attachment 9 Reference Ingestion (#30)

Status: implemented on the review branch, not merged or deployed. This is
source-backed reference data, not an executable ruleset or settlement result.
The [reviewed taxonomy](jgp-conditions.md) and
[correspondence policy](jgp-code-correspondence.md) remain authoritative.

## Implemented Boundary

- The original single-sheet 46/2026 layout and the separate 1a/1ae layout used
  after 74 and 102 are explicit, bounded parser profiles. The latter retains
  the `nfz-9-102-2026` identifier; accepting after-74 bytes is a separately
  pinned, count-checked selection, not a latest-file fallback.
- Frozen domain data represents only the 16 reviewed atomic kinds and
  `all`, `any`, `not`, `when`. Ordered group roots are reference fragments,
  never an implicit conjunction. Every node and selector cites physical cells.
  Parent expressions inherit unsupported children. Included mandatory subsets
  belong to one count; they do not add another total count.
- Source evidence retains exact A/B/C values, worksheet and row identities,
  member descriptions, duplicate occurrences, marks and naming declarations.
  Header identity and the source workbook digest are separately verified.
  List/code set membership never turns duplicate source rows into occurrences.
- Missing or ambiguous list references produce unsupported fragments without a
  dangling selector. Family expansion stays unbound. Annotation guards bind
  exact marked physical members, not every use of the same code. Missing
  diagnosis roles and clinical units are unsupported, not defaults.
- Status is uniform down every subtree: a typed node beneath an unsupported
  node keeps its payload as evidence but is itself unsupported, with reason
  `ancestor_interpretation_unsupported`. Selecting `proposed` rows therefore
  never yields part of a requirement whose whole is not interpreted. Validation
  enforces this in both directions in the full check below. A group is a
  candidate for later executable review only when every reference root is
  `proposed`: currently 455 of 629 groups in 1a (72%) and 98 of 121 in 1ae
  (81%); the original 46/2026 sheet has 518 of 702 (74%).
- `minos data build` imports the characteristics that the manifest selects. Ingestion
  remains offline, transactional and deterministic; failure publishes no bundle.
- The full check covers manifest bindings, dictionaries, counts, provenance,
  payload types, graph order/arity/depth, source occurrences and exact catalog
  correspondence. It also reconstructs extraction and interpretation from stored
  source cells, rejecting a payload/source disagreement even after an attacker
  recomputes the database checksum. The build, `deploy_validation plan` and the
  processor always run it; other opens skip it on a matching receipt (#477,
  below). This is structural validation, not a
  replacement for trusted artifact provenance or commercial legal review.
- The store resolves service and knowledge dates without a latest fallback.
  Knowledge uses reviewed publication dates; verified recapture time remains
  separate. Characteristics have their own unchanged 2026-10-02 horizon.
  Original and amended open windows are disambiguated by explicit supersession.
  Uncovered contexts/windows fail explicitly. Ambiguous release chronology is
  rejected before building; publication order or closed endpoints never invent
  a missing supersession edge.
- Catalog correspondence is pinned separately to the same reviewed BAW document.
  It retains every exact-code row window. A dated lookup selects the matching
  row, while attachment 9 retains its own window. N09/N11 are `not_in_catalog`
  after 102 and matched in the original catalog. An omitted catalog pin is
  `catalog_unbound`, not a zero-point product. Future/deferred rows never shift
  the whole condition release to 2027.

The production manifest, application URLs, shared ICD/JGP interface, query
privacy, canonical dictionary search, watcher behavior and source terms are
unchanged. #32 owns public condition/cross-link consumers. #21 owns reviewed
manifest PR automation. #35 still requires reviewed executable policies and
algorithm/dictionary/oncology bindings; #46 owns modifiers. RSK correspondence
does not clear content for commercial calculations.

## Conservative Source Gaps

Not every source code block has an explicit ICD marker. Code-title rows outside
a verified physical list are `unbound_member` evidence, not label predicates.
Current 1a has 438 such cells: 239 in A57A (4), E47 (9), H84O (102), M16 (2),
PZC02 (31), S02 (91), plus 199 in shared-list contexts. The original has 46
across A57A/E47/M16/PZC02. Their exact cells survive, but no classification,
list membership or dictionary link is manufactured. They are not included in
the resolved-member counts below. Group-local blocks also carry unsupported
`list_definition_unbound` roots; shared blocks retain their unsupported evidence
category and their users' unresolved list references.

This is intentionally conservative. Explicit contextual naming in A03 is
supported with its declaration cell; resolving other markerless/contextual
blocks requires reviewed fixtures and source evidence. Likewise, inline
alternatives, rank compatibility, allocation, units and oncology scope remain
explicitly unsupported/unbound. No unsupported fragment acts as true or false.
The 19 RSK gaps are a separate exact-code correspondence observation, not these
structural source gaps. Every persisted selector resolves source-locally;
unresolved syntax never persists a supposedly resolved target.

## Reviewed Complete-Source Expectations

Counts are parser output, not the overlapping lexical census in #29. All
kind/reason counts are pinned in
`manifests/sources/jgp-conditions-reference.json`. `unsupported` in `kind_counts`
counts unknown-kind nodes; `unsupported_reasons` also includes typed nodes and
operators whose interpretation is unsupported.

| Selection | Groups | Evidence cells | Physical lists | Resolved member occurrences | Unique per-list members | Nodes | Unbound member cells | Unmatched distinct codes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Original 1a | 702 | 40,042 | 892 | 35,081 | 35,058 | 3,358 | 46 | 19 |
| After 74 1a | 627 | 37,133 | 872 | 32,130 | 32,109 | 3,260 | 438 | 19 |
| After 74 1ae | 121 | 10,418 | 176 | 9,540 | 9,532 | 443 | 0 | 12 |
| After 102 1a | 629 | 37,461 | 877 | 32,437 | 32,423 | 3,306 | 438 | 19 |
| After 102 1ae | 121 | 10,413 | 176 | 9,535 | 9,534 | 443 | 0 | 12 |

The complete-source check also corrects a #29 shorthand: after 74, 1ae's
`Lista Ogólna` lacks J98.4/J98.8 relative to 1a; after 102 both contain 2,750
distinct codes. They still have separate physical identities, even when their
sets coincide. Synthetic differing same-name lists protect against accidental
cross-sheet resolution independently of that current equality.

All 16 kinds are represented in current 1a; the five title-only qualifiers are
exactly N03, N03A, N06A, N06B and PD01. Current 1a's 19 unmatched identities
are ICD-10; 1ae contains 12 of those. No unresolved canonical dictionary pin
is accepted. An exact dictionary-only pin change recomputes correspondence
without changing NFZ cells or member identities.

The workbooks were refetched and checksum-verified on 2026-10-03; those actual
UTC acquisition times are pinned. Retained before/after BAW metadata receipts
are identical for 43943/44042. For 43868 only `LegalBasisActs` differs; file
inventory, identity, publication, validity and version relations remain equal.
Neither metadata equality nor a reused filename substitutes for byte checks.

## Reproducible Build

The reviewed selection is deliberately separate from the production selector.
Provide a private archive with all verified base-manifest files and the three
attachment 9 blobs under `blobs/sha256/<digest>`. Sources and generated licensed
artifacts must never be committed. `DEST` is an operator-chosen output directory;
the composer refuses to overwrite an existing file.

```sh
uv run python scripts/compose_conditions_manifest.py --output "$DEST/dataset.json"
uv run minos data build --manifest "$DEST/dataset.json" \
  --archive-root "$ARCHIVE" --output "$DEST/bundle" --json
uv run minos search --system icd10-pl --query E11 --data "$DEST/bundle" --json
MINOS_JGP_CONDITIONS_PRIVATE_ARCHIVE="$ARCHIVE" uv run pytest \
  tests/compatibility/test_jgp_conditions_private_capture.py
```

The composer combines the unchanged reviewed terminology/catalog manifest with
the #30 selection, validates the combined manifest and selects transform
`jgp-conditions-reference-v1`. It neither fetches sources nor advances either
knowledge horizon. Every kind, unsupported reason and correspondence count
must match before publication. `review.txt` includes these expectations and
retains canonical source licenses/notices alongside NFZ condition notices.

## Acceptance Evidence And Limits

Synthetic tests exercise the public reader/interpreter, real SQLite artifact
build/open boundaries, source tampering after recomputed checksums, failed-build
cleanup, canonical codec refusal, dictionary-only correspondence transitions,
dated selection and absent catalog products. Fixtures cover every kind/operator,
guard families, D52A's limited exemption, included/union counts, source duplicates,
case-sensitive lists, contextual naming, resumed labels, title-only groups,
markerless code titles, unknown phrases, dates/sites and missing units/roles.
The opt-in compatibility test checks pinned complete sources and literal cells.
Neither suite is a patient fixture or external grouper validation.

Two actual full-source CLI builds on the development workstation took 24.1 s
and 25.5 s after the owner-review corrections (24.89 s / 23.81 s and peak
child-process RSS 176,180 KiB before them). Both builds produced the same
database SHA-256:

```text
15ae400b6c1608a9d10aba2f1626c1b64bcc8cbd2e476cddb9d517bc4acea218
```

Since #477 the build reconstructs the finished rows and records a receipt, and a
process that opens the bundle trusts it when it names the same dataset and the
same checking code ([decision](decisions.md#the-conditions-check-runs-once-per-bundle-477-2026-12-22)).
Otherwise reconstruction runs once per process for each verified database digest
and dataset; the API's four-connection pool reuses it. When a module that decides
the result changes, `tests/integration/test_conditions_receipt.py` fails until
`CONDITIONS_VALIDATOR_SHA256` is updated. Before the receipt, application startup
on the schema-5 bundle plus four page/API requests took 4.7 s (18.6 s when every
connection reconstructed all releases); the production schema-4 bundle is
unaffected at 0.4 s. The real offline search CLI returned the exact E11 result against
that schema-5 bundle.
These are bounded local acquisition/build/read measurements, not API latency,
incumbent comparisons, production throughput or VPS suitability. Revalidation
is intentionally paid at the immutable-bundle boundary; #32 must measure its
consumer path rather than validating the whole artifact on every request.
Disposable copied archives and generated databases were removed after the
checks; only ignored receipts, count reports and pinned research bytes remain.

Pair-programmer review focused on TigerStyle #2 (bounds), #4 (write/read
symmetry), #6 (unsupported states), #9 (function length) and #12 (error handling).
It tightened source/payload reconstruction, guard occurrences, parent status,
scalar bounds and canonical codec refusal, and separated markerless member
evidence from predicates. The extraction/reader functions slightly exceed 70
lines to keep one finite layout scan and its error/cleanup boundary together;
they are not recursive grammars. Owner review (below) corrected the importer
before merge; #122 merged and deployed to the validation host on 2026-10-03 as
a code change only, since the production manifest still selects schema 4. No
UI change needs a browser check in #30.

## Owner Review (2026-10-03)

The review rebuilt the production manifest with this code (identical
schema-4 database SHA-256 to the deployed bundle), rebuilt the full-source
bundle twice, reran the private acceptance test and measured the API. It
corrected the importer, with a failing test per change:

- Typed fragments of unsupported cells were persisted as `proposed` (1,386 of
  2,579 proposed current 1a nodes). They are now unsupported evidence, see the
  uniform-status rule above.
- Commas between enumerated clauses were left as residue, so 123 fully
  recognized current 1a cells became `unconsumed_source_text`. They are now
  separators like `oraz`. Cells with `lub`/`albo` follow the owner grammar of
  2026-10-07 (transform `jgp-conditions-reference-v3`): semicolons separate
  required parts; within a part `oraz`, `i` and commas are AND and `lub`/`albo`
  join only the adjacent alternatives. A cell whose leftover text is not a
  single connector type between phrases, or whose phrases cannot be ordered,
  stays `boolean_scope_unreviewed`. On 46/2026 after 102 this resolves 41 of
  96 such `1a` cells (and 1 of 5 in `1ae`); fully interpreted `1a` groups rise
  from 491 to 499, because some resolved cells still contain an unsupported
  phrase. Since #564 (transform `jgp-conditions-reference-v4`) one code from
  "listy A lub B" is one selector over the named lists
  ([decision](decisions.md#one-code-from-one-of-several-lists-564-2026-12-30)):
  512 of 629 `1a` groups and 111 of 121 `1ae` groups are fully interpreted.
- Guard consequences require the reviewed whole-text shapes instead of a
  keyword plus every code in the annotation; procedure-title gaps are bounded
  and may not contain codes or clause words; title qualifiers compare each
  (comparison, threshold, unit) bound; a connector must lie between the
  alternatives it joins.
- `group_condition` checks kinds against the reviewed 20 and refuses a
  kind-less `proposed` row.

All current source text fits the tightened guard, gap and connector shapes
(no count change from them); the reviewed count expectations changed only by
the two corrections above. Remaining unsupported text is genuine: contextual
`z poniższej listy` references, procedure titles after literal codes, second
age bounds and source wording outside the taxonomy.

## Conservative Consumer Follow-Up (#32 / #46 Branch)

The combined branch recognizes a second explicitly unit-labelled age bound,
binds `z poniższej listy` to the next physical ICD-10 declaration in the same
group, and consumes a procedure title only when an exact code/title pair is
already present in an explicit source list. Ambiguous clause text, exceptions,
connector crossings, missing units and unmatched titles remain unsupported.
Unnamed below-list declarations have their own physical identity; they do not
alias a same-group named list. Blank spacer cells are retained as evidence.

With unchanged pinned workbook bytes and member/evidence counts, fully
structured current coverage increases from 455/629 to 491/629 in 1a and from
98/121 to 109/121 in 1ae. The original 1a is 569/702, and after-74 1a is 486/627.
Reviewed structural/count expectations and the transformation version change
explicitly. These figures are reference interpretation coverage, not grouper
or settlement accuracy.

Dated API/UI consumers apply a whole-group gate: one unsupported node suppresses
all structured rule display. Source clauses and cited evidence remain readable;
list membership remains source evidence, never encounter qualification.
Physical list pages preserve duplicates, marks and exact missing-correspondence
states, and reverse lookup uses the same dated characteristics release. The
additive code-page path leaves existing dictionary URLs and shared layout intact.
See [the API contract](../api.md#dated-condition-reference-combined-32--46-branch).

The combined MODTAR research build uses schema 6 and measured 253018112 database
bytes, compared with the historical schema-5 measurements above. It is not the
production bundle. VPS startup/memory evidence, public activation and reviewed
modifier binding remain pending; see [the modifier gate](jgp-modifiers-ingest.md).

### Owner Review Of The Consumer Branch (2026-10-03)

The review rebuilt the production manifest (byte-identical deployed schema-4
database), compared main and branch responses on it, rebuilt the full-source
schema-6 bundle twice (identical) and inspected the new pages in Chromium. It
changed, with a failing test per item:

- Parser: `(poniższej)` is consumed only for the uniquely named list of the
  same group that physically follows the label; `z poniższej listy` binds only
  the ICD-10 list whose recorded declaration row is this label, never across a
  named list heading, and a cell with two such references stays unsupported; a
  second age bound must be in the opposite direction, in the same unit and
  leave a non-empty range (`age_bounds_unreviewed` otherwise); procedure-title
  keywords are matched case-insensitively. Real-source counts are unchanged.
- MODTAR input must be UTF-8: a UTF-16/32 byte-order mark or NUL byte is
  refused (expat honours a byte-order mark over a requested encoding).
- Pages: no "Warunki grupy" text when the deployed data has no characteristics
  (the API still returns `not_in_bundle`); uncovered dated ICD pages render the
  branded HTML error; a missing time-zone database omits only the JGP section
  of an undated ICD page; undated ICD pages with JGP data are cached until
  midnight in Poland (at most an hour) instead of `no-store`.
- Display: structured rules render as a nested tree from each source root
  without internal node numbers; Polish count agreement; list pages show each
  code once; release identity and checksum moved into the collapsed provenance
  details; condition act text in Polish; ICD-10 pages note that procedure-led
  groups (for example adult hernia repair, F73) do not list the diagnosis.
