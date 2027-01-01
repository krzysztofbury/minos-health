# Decisions

Status: accepted planning record, 2026-08-06; amended 2026-08-21, 2026-09-17,
2026-09-23, 2026-10-01, 2026-10-02, 2026-10-03, 2026-10-05, 2026-10-16,
2026-10-22 and 2026-12-25

## Product

### API Activation Without Downtime (2026-10-16)

For #192, the owner chose blue/green for the API only. Each release starts the
new API colour beside the live one, moves the edge after real API health, and
retires the old colour after real edge health. The API startup no longer
interrupts public traffic. The edge is still recreated per release: 0.5 seconds
unready in the local smoke, but about 24 seconds of 502 on the first production
activation (2026-10-19), which the owner accepted as a known limit and the
public-edge Kuma monitor's retries absorb. The #181 deadline,
fail-closed checks and exact prior Compose rollback stay. Activation requires
`MemAvailable` for two APIs. Rollback without that room retires the current API
first, because recovery outranks availability. See
[colour activation](../validation/validation-deploy.md#colour-activation-without-downtime-192).

### Bounded Validation Startup And Rollback (2026-10-13)

For #181, the owner approved one shared five-minute real-health deadline for
each API/edge activation or rollback attempt. Start API first and edge only
after API readiness. Initial unhealthy status may recover within that bound;
exits, OOMs, new restarts, ambiguous state or lost API health fail closed.
Preserve the exact prior Compose bytes, validation and request/resource limits.
A failed activation retains one separately bounded rollback attempt. Production
activation still requires an exact-image plan and owner review. See the
[deployment procedure](../validation/validation-deploy.md).

### Source Freshness Presentation (2026-10-12)

The owner removed the blanket "Stan wiedzy Minos" horizon warning and repeated
cutoff copy from JGP catalogs, groups, comparisons and attachment-9 source
summaries, including ICD-9 context. Keep concrete source releases, governing
acts, publication/applicability dates, official links and checksums. A permanent
generic warning adds no actionable information to those source details.

This is a presentation decision. Bundle knowledge fences, explicit date/release
selection, API provenance and failures for unsupported dates remain enforced.
It neither advances a bundle's recorded cutoff nor enables deferred automatic
processing/activation under #141. Data freshness remains an operational duty.

### Durable Source Citations (2026-10-12)

For #80, the owner selected durable metadata-only observation citations rather
than links tied to rotating public generations. Routine cleanup must preserve
issued citations. Storage has an explicit bound; exhaustion refuses new
publication rather than evicting evidence. Exact observation recovery is part
of acceptance. Source, dataset, file, observation and legal applicability remain
distinct, and raw archive bytes remain private.

The owner approved 1,024 observations / 256 MiB per provider, explicit refusal
at exhaustion, and refusal to rewrite an already-cited revision. Rollback to
the original bytes remains supported. The serving layer reads only the same
read-only public metadata tree as the edge, with independent source failures
and bounded initial HTML. The RSK/BAW routes and local acceptance are recorded
in [source citations](../validation/source-citations.md). Deployment remains a
separate guarded acceptance boundary.

### Release-Pinned Concept JSON (2026-10-12)

The owner approved #23's explicit dictionary release and code path, with an
optional dated JGP-context path. The service date selects reviewed attachment 9
evidence, never a different ICD release or inferred dictionary validity. Reject
cross-release context rather than joining equal codes across releases. Rank
evidence keeps its existing release pairing and unbound applicability, with no
rank-to-service-date claim. Keep global query-string rejection and bounded
shared store/domain behavior. No implicit latest-release or today fallback.

### Watcher-Only Feature Activation (2026-10-12)

For #92, the owner approved a guarded watcher-only release path rather than
stopping the whole active validation stack through the maintenance playbook.
Require published immutable image evidence, successful main CI, isolated paused
preflight against copied control state, exact Compose fencing, and retained
rollback evidence. API, edge, tunnel and monitoring identities/restart counts
must remain unchanged. This authorizes no schema migration, upstream recollection
or automatic reference-bundle update. The ordinary API/edge deployment follows
after the watcher has restored the NFZ public projection.

### Implementation Order After Comparison Delivery (2026-10-11)

The owner deferred #42's capacity/SLO work until actual product traction and
paused practitioner-dependent acceptance until a practitioner is available.
Next: implement, verify and deploy #162's rollback diagnostics/recovery, then
#92's NFZ publication metadata and #23's JSON concept detail. These priorities
do not turn existing measurements into capacity or practitioner acceptance.

### Preloaded Catalog Comparisons (2026-10-11)

After #160 and #161 public comparison timeouts and guarded rollbacks, the owner
approved a per-verified-bundle cache of immutable decoded catalog schedules and
canonical comparison facts. Build it completely before API readiness; startup
fails closed on invalid data, deadline or memory/population limits. Do not fall
back to expensive request-time projection or share release-key entries across
bundles. Existing date/release selection, artifact identity checks and request
budgets continue to apply. The accepted cost is additional bounded startup work
and retained memory; verify both under the 512 MiB runtime limit and verify the
first public comparison after activation. This does not establish host capacity
or waive #42. See [comparison evidence](../validation/jgp-comparison.md).

### From Reference Tool To Settlement Platform

The project began as a Polish drug-substitution CLI, was reframed once into an
ICD-10 terminology reference (Apollo Codebook), and on 2026-08-06 was reframed
again after practitioner feedback: the problem worth solving is JGP settlement
intelligence. An ICD-10 browser alone is a commodity; the grouper, its rules,
its versions, and their explanation are the product.

The layered scope is:

1. terminology (`icd10-pl`, `icd9-pl`);
2. JGP knowledge base (`jgp-szp`): groups, conditions, points, versions,
   diffs;
3. grouper engine with full rule trace (`v0.0.2`);
4. what-if optimizer framed as completeness (`v0.0.3`).

The drug-substitution design remains outside scope and must not influence the
data model.

### Compliance Framing

Minos supports complete and correct coding of documented care and prevention
of avoidable claim rejections. It must never recommend coding beyond
documentation. This is both an ethical boundary and the commercially
defensible position: NFZ audits punish upcoding, and the durable customer
value is captured legitimate revenue plus fewer rejections.

Grouping output is points and product codes. Contractual PLN amounts vary by
payer contract and the PSZ ryczałt stream and are out of scope.

### Interfaces

An offline CLI and an anonymous webpage backed by a read-only HTTP API share
the same domain and store behaviour. Grouping (`v0.0.2`) adds one stateless
POST endpoint. Accounts, mutable user data, and personalization are deferred,
except for the narrow browser-local search filter setting accepted below.

### Browser-Local Search Filters And Social Metadata

On 2026-10-05 the owner requested all available search sources selected by
default, automatic filter persistence in localStorage without an opt-in,
updated product metadata, a branded raster social preview and a privacy-policy
update. ICD-11 was unavailable then; since 2026-10-22 it is a source that
starts unselected (see below). Only explicit filter changes write the
versioned allowlisted selection and a 90-day expiry; searches, identifiers and
medical codes are excluded. Read/search does not extend expiry. Reset removes
only this key, restores the default sources, and does not write a new record.
Unavailable sources remain part of user intent; an intentional empty selection
is preserved and validated rather than silently replaced.

The policy describes the actual automatic behavior. After the initial release
on 2026-10-05, the owner requested removal of the inline storage notice from
the search form. The reset control and policy disclosure remain unchanged.
localStorage is subject to browser-storage law just like cookies. The owner's
implementation choice is not legal clearance: the adequacy of automatic
persistent storage without consent has not been established. No blanket
consent-exemption or no-banner-required claim is made. This setting must not
expand into analytics, identifiers, query history or broader personalization
without a new review. Expired data is rejected and deletion is attempted on
next access, not promised while the browser is closed or storage is blocked.

The 1200 x 630 static JPEG uses original branding and existing OFL fonts.
Shared Open Graph/Twitter metadata keeps page-specific titles and provenance;
homepage copy covers reference ICD and JGP search, conditions and base points,
not an implemented encounter grouper or final settlement calculation.

### Phased Offline And Commercial Model

The first web release remains anonymous and online; the CLI remains the initial
offline interface. The accepted client direction after that foundation is one
responsive installable PWA, not a separate desktop application. A later
offline phase publishes a complete, immutable client SQLite artifact; the PWA
downloads and verifies a new release when it regains connectivity and
atomically replaces its prior local snapshot. It does not replicate the central
operational database or migrate the active reference database in place.

Commercial calculations are introduced only with central authentication,
entitlements, and usage accounting. A small free allowance and individual paid
plans remain online so the server is the enforcement boundary. The PWA may
disable those actions while offline, but the server remains authoritative.
Premium offline calculation is licensed separately to a hospital or other
organization through an expiring signed entitlement and contract, not an
untrusted browser-side per-run counter. Exact allowances, prices, identity
provider, payment provider, check-in period, and organization licensing terms
remain future product decisions.

Offline calculation also requires the deterministic grouper to execute in the
browser. The implementation choice is intentionally open: a Python/WASM route
or a separately implemented client engine must satisfy the same golden cases
and traces before release. Offline PWA support is a measured requirement that
may reopen the application-language decision at its documented checkpoint; it
does not justify duplicating grouping rules prematurely.

Reference data, mutable application data, and local browser state remain
separate. A future application database may hold accounts, payment-provider
identifiers, subscriptions, entitlements, and an idempotent usage ledger; it
must never hold card details or encounter payloads. Offline distribution in a
paid product is limited to datasets cleared for commercial redistribution.

### Competitive Position (researched 2026-08-06)

- CGM/UHC gruper (jgp.uhc.com.pl): maintained, freemium capped at 5 groupings
  per day, 2009-era JSF stack, no API, licensing by phone.
- SGA WikiJGP: modern rules encyclopedia; optimization answers are sold as
  1-day human consulting reports.
- Asseco, KAMSOFT: HIS-embedded groupers; distribution moat, no standalone
  API.

Market gaps Minos targets: API access, explainability (rule trace, near-miss),
unified rules-plus-grouping-plus-diffs, interface quality. Content currency is
not a gap; incumbents track NFZ files within days. Minos must match that via
phase 0 watchers.

## Brand And Domains

### Provisional Brand: Minos

The public product name is **Minos** (Dante's judge who hears each case and
assigns it to its circle; the mythological line continues the operator's
Pythia and Virgil projects). The repository is `minos-health`; Python package
and CLI remain `minos`.

Registry pre-screen (2026-08-06, TMview API, registration numbers verbatim):

- EUTM `009772146` (MINOS, word, MINOS-EMI SA, GR): class 9 includes
  "interactive computer software" without field limitation; registered,
  renewed, expires 2031. Primary risk; attorney must assess narrowed-spec
  filing and non-use revocation exposure (registered 2011).
- EUTM `010138105` (MINOS, CEA, FR): class 42 limited to nuclear research; low
  overlap.
- PL national: Grupa INCO holds MINOS in class 3 (cleaning products; this is
  why `minos.pl` is occupied); a funeral-services mark exists in class 45.
  Dissimilar goods and services; not expected blockers.
- EUTM-opposition layer: CZ `593741` (investment-project software, 2024), FR
  MINOS 400 (Inetum ERP), IT MINOSSE (software house), GR `D43553`.

Verdict: usable only with counsel; moderate-high opposition exposure at EUIPO,
lower for a narrowed PL national filing. UPRP does not examine relative
grounds ex officio.

The registered `.com` and `.pl` domains are delegated to Cloudflare. The
accepted setup makes `minoshealth.pl` canonical behind Cloudflare Tunnel and
uses a proxied permanent redirect from `minoshealth.com` to `.pl` while
preserving safe paths. `minos.health` remains an optional alias only after
trademark review and renewal-price verification; `minos.pl` and `minos.com`
were already taken at the 2026-08-06 check.

### Fallback And Rejected Names

- **Telesphoros / Telesfor**: accepted fallback. God of convalescence and
  bringing-to-completion (coding completeness); registry-clean in EM/PL/WO on
  2026-08-06; `telesphoros.health`, `telesphoros.pl`, `telesforhealth.pl`
  free; `telesfor.pl` taken 09.2025.
- **Obol** (Charon's passage coin): rejected. EUTM `018756046` (THE OBOL
  ASSOCIATION, the Ethereum Obol Network entity) covers classes 9/36/42;
  class 36 financial services is directly adjacent to billing software.
- **Ariadne** (thread through the labyrinth): rejected. `ariadne.health`
  registered 2018, `ariadne.pl` taken, Ariadne Labs operates in healthcare.
- **Charon**: rejected for death connotations in a hospital product.
- **Apollo Codebook**: superseded by the pivot; the Apollo base name was
  crowded in healthcare (Apollo Hospitals and others).
- Earlier rejections retained from the Apollo Codebook process: Athelas
  (active healthcare AI company plus Tolkien estate risk), Apollo
  Ref/Index/Codes/Health/Med, Paeon, Iaso, Aceso, Epione, Meditrina, Machaon,
  and direct Tolkien names.

Domain registration remains a manual external action. The registrar account
must use 2FA, auto-renewal, registrar lock, recovery codes stored off-host,
and DNSSEC when the complete DNS chain supports it.

## Scope And Namespaces

Bundled systems: `icd10-pl`, `icd9-pl`; grouping scheme `jgp-szp`. Future
systems and schemes must remain distinct even when codes overlap:

- `icd10-who`, `icd10-pl`, `icd9-who`, `icd9-cm-us`, `icd9-pl`
- `jgp-szp`, `jgp-aos`, `jgp-reh`

No source may be presented under a generic `icd10`, `icd9`, or `jgp` identity
when its country, modification, or release affects meaning. The abstraction
layers (terminology systems, grouping schemes, tariff schedules) are the
mechanism by which other markets arrive without schema changes.

## Licensing

Repository software, infrastructure, tests, and documentation are reusable
under `Apache-2.0 OR MIT`. Generated datasets and images containing them
remain under source-specific terms.

The commercial core (JGP catalogs, charakterystyka, algorithm, ICD-9 PL, and
the billing-relevant ICD-10 codes with Polish titles embedded in załącznik 9;
verified by sampling the 1/2022 edition on 2026-08-06, 8,759 code-plus-title
strings in that file including JGP group names) is published inside
zarządzenia Prezesa NFZ and NFZ komunikaty. The strong reading is that these
are copyright-exempt official materials under Art. 4 pr. aut., with 15-plus
years of commercial grouper precedent (KAMSOFT, CGM, Asseco, SGA). A formal
legal opinion is a release gate for the paid product, not for development.

The RSK ICD-10 resource metadata identifies `CC BY-NC-SA 3.0 IGO`, with the
license sentence grammatically attached to the WHO 2019 English edition. The
full RSK dictionary is therefore treated as free-tier enrichment whose
noncommercial constraint must never sit under the paid path until the scope
question is legally resolved.

On 2026-10-01 the owner confirmed that the current project is noncommercial,
reference search will remain noncommercial, and the pinned RSK ICD-10 PL release
must be included in public search. The free search preserves attribution, source
terms, translation and non-endorsement notices. This does not clear RSK content
for paid features or commercial offline distribution.

The same decision selects NFZ CZS as the sole canonical ICD-9 PL catalog.
For the pinned 5.90 captures, CZS has 10,179 codes versus 10,059 in the workbook:
121 CZS-only codes and one workbook-only code mean neither is a strict superset.
Canonical codes, titles, statuses and dates come only from CZS. Same-version
workbook ancestry is supporting evidence linked by exact code, with its own
release identity and checksum. It never supplies canonical titles/statuses,
adds workbook-only search results, or invents parents from code prefixes.

WHO-specific ICD-10 and international ICD-9 redistribution rights are
unresolved and those datasets are excluded.

## Architecture

### Reviewed Dictionary Expansion And Search Recovery

On 2026-10-05 the owner requested dictionary implementation with before/after
review and preferred useful results beyond 250/400 ms to blank failures.
After reviewing the full external dictionary's wrong-sense regression, the
owner selected a source-reviewed subset with explicit JGP related-procedure
labels. The external dictionary produces review candidates, not automatically
active mappings. Exact matches, source labels, qualifiers and dated scope stay
authoritative.

The implementation uses bounded waiting, cooperative search/stage deadlines,
and distinct capacity, timeout and result-bound errors. Latency targets do not
justify presenting failed work as no matches. Evidence and remaining VPS release
checks are in [dictionary search recovery](../validation/dictionary-search-recovery.md).

### Python Application

On 2026-08-21 Python 3.14 replaced the planned Rust workspace as the sole
application language through the 2027-08-21 checkpoint. This aligns the product
with the owner's applied-AI, backend, and data work while making Minos the place
to rebuild independent code review, testing, and debugging. Rust is frozen;
reconsideration requires the checkpoint or a measured requirement Python cannot
meet.

The accepted internal packages are:

- `minos.domain`
- `minos.store`
- `minos.ingest`
- `minos.cli`
- `minos.http`
- `minos.grouper` (planned, `v0.0.2`)

The domain remains synchronous and independent of CLI, HTTP, database, and
frontend frameworks. FastAPI is a thin adapter, not the owner of search or
grouping rules. The grouper is deterministic: rules are versioned data, the
engine is versioned code, and every result carries its trace. AI may assist
implementation, but code is accepted only when the owner can explain, review,
test, and debug it.

### Engineering Priorities And Dependencies

Security, correctness, and measured performance are co-equal release
requirements. A release must satisfy all three; tradeoffs require
representative evidence, documented limits, and explicit review. Developer
convenience follows these requirements. Minos is intended to outperform
incumbent workflows, but a performance claim requires representative browser,
API, container, and data benchmarks. Validation, privacy, provenance, and
determinism are not traded for an unmeasured speed improvement.

Use the Python standard library when it is the clearest adequate choice. Use a
maintained library when it materially improves correctness, security,
interoperability, performance, or maintainability. Approved foundation tools
are uv for environments and locking, Pydantic at configuration and untrusted
input boundaries, HTTPX for bounded HTTP communication, pytest for testing, and
Loguru for allowlisted structured process logs. Domain behavior remains
independent of transport, persistence, and serialization libraries.
Dependencies enter the lockfile only with working code, a defined boundary,
and a licence review.

Testing uses unit, targeted mutation, and integration layers where the changed
boundary warrants them. Mutation testing focuses on safety-critical decisions
and starts only after the selected tool is proven compatible with Python 3.14;
documented manual mutation or fault-injection cases cover changed critical
invariants until then. Each coherent implementation chunk has a user-visible
diff and relevant evidence. Substantial or safety-sensitive changes receive a
pair-programmer TigerStyle review; full repository checks run before submitting
code. Test-count and coverage-percentage targets do not replace boundary
evidence.

### Bitemporal Versioning

Every rule-bearing fact carries valid time (the reporting period it governs)
and knowledge time (when it was ingested). This is mandatory, not optional:
NFZ amendments apply retroactively (74/2026/DSOZ published 2026-07-23,
entered into force 2026-07-24, and applies to services from 2026-07-01 under
section 4 of the act in BAW). Queries select rules by service date; "what did
we believe on date Y about service date X" must be answerable for audit
support.

Refinement accepted by the owner in #18 (2026-10-02): for reviewed
releases ingested after publication, the knowledge-time filter uses the
reviewed publication date, while the Minos fetch time stays recorded as the
ingestion identity. Back-filled releases would otherwise share one ingestion
date and could not answer what was known before a retroactive amendment.

The #24 JGP routes carry the service date as a path segment instead of
SPEC's `?date=`, keeping the reject-every-query-string privacy rule global
and making group pages shareable. Their list is per catalog chapter at a stable
source position instead of a paginated `?section=` query.

A `ruleset_release` is a composite: zarządzenie plus załącznik versions,
algorithm version, ICD-9 version, and ICD-10 version paired per reporting
period (per § 10 of the base act).

### Staged JGP Reference Delivery (2026-10-02)

The first JGP group browser (#17, minimal #18, #24 and #26) reports catalog
base points without modifiers, not final settlement points. API and UI label
that limitation and show the act/catalog release governing the selected service
date. Date resolution never falls back to the latest release.

Minimal #18 retains valid and knowledge time and row-level base-point
applicability, including 102/2026 section 4(5)'s catalog rows deferred to
2027-01-01. It represents modifier binding as explicitly unbound. #46 owns
MODTAR compatibility and binding plus the section 17 coefficient transition
under sections 4(3) and 4(4). #35 must fail on unbound modifiers before final
tariff calculation; an unbound source is not an empty set of applicable rules.

The first #26 acceptance is a shareable, date-specific group page with base
points by settlement mode, time-limited catalog parameters and provenance.
Version diffs are a separate follow-up depending on #20. Condition-based ICD
cross-links and reverse lookup belong to #32 after #30. This changes delivery
order, not the full product scope. Implementation PRs require owner review
before merge and preserve the #102 shared layout and search-first interface.

See [JGP delivery scope](jgp-delivery-scope.md) for issue ownership and review
gates.

### JGP Source-Local Code Correspondence (2026-10-03)

Owner-approved during #30: NFZ attachment 9 list members retain release-local
NFZ code/title identities even when the selected RSK ICD-10 release lacks an
exact counterpart. Source-local references must resolve; dictionary
correspondence is separately attributed and explicitly matched or absent.
Absence from RSK does not prove invalidity and never authorizes substitution,
deletion or extending canonical dictionary search. This refines #29's
reference-build gate, not the future service-date/executable ruleset gate.

See [the evidence and population contract](jgp-code-correspondence.md) for
the 19 observed source differences, independent government evidence and the
watcher/archive -> reviewed manifest PR -> deterministic rebuild -> immutable
application artifact -> #32 consumer path. Watchers never patch live conditions
or silently resolve a source disagreement.

### JGP Group Browser Pages (2026-10-03)

Owner-approved in #26: JGP groups get their own top-level section, "Grupy
JGP" at `/jgp`, next to the dictionaries instead of under them. A JGP group is
a settlement category, not a terminology code, so the never-built "Procedury
medyczne" dictionary placeholder (home chip and dictionaries card) is removed
rather than repurposed; no issue tracked it.

- URLs carry the service date as a path segment like the #24 API:
  `/jgp/{date}` (catalog), `/jgp/{date}/{CODE}` (group) and
  `/jgp/{date}/zakres/{n}` (catalog limited to one "Zakres świadczeń" column).
  No query string is accepted, and the date picker navigates by path because
  the CSP forbids form submission.
- `/jgp` and `/jgp/{CODE}` show today in Europe/Warsaw under their own URL,
  cached until the next Polish midnight and for an hour at most (owner,
  2026-11-09, #342; they redirected to the dated page before). Missing time-zone
  data is an explicit 503, never a UTC guess.
   The original horizon notice was removed by the 2026-10-12 source-freshness
   presentation decision above. Lowercase codes redirect permanently to the
   uppercase URL.
- Pages are server-rendered from one bundle lease per request and complete
  without JavaScript. `jgp.js` adds the date picker (a DD.MM.RRRR field with
  the Polish calendar shared with the grouper in `datepicker.js`, since a
  native date input follows the browser locale, #255) and a local code/name
  filter (case and Polish diacritics folded) that sends no request, writes no
  URL and stores nothing. The zakres filter is a server-side page because it
  must use the scope markers of the row valid on the date: a section 4(5)
  twin and its deferred 2027-01-01 row can carry different markers.
- `/jgp` and `/jgp/{CODE}` are `index, follow` with self canonicals, and the
  sitemap index lists them through `/sitemap-jgp.xml`, built on the first
  request of each day (owner, 2026-11-09, #342). Pages for today link these
  URLs: code pages, the undated catalog and the undated group page. Dated pages
  stay `noindex, follow`, and `robots.txt` disallows them with comparisons, so
  crawlers spend no API capacity on them (#296). Dated pages use the page cache
  policy; errors are `no-store`.
  The edge cache map passes the application's `Cache-Control` through for
  `/jgp` and `/api/v1/jgp/`, which also removes the duplicate header the JGP
  API carried after #24.
- Measure labels quote the reviewed source column headers, empty catalog cells
  read "brak wartości w katalogu" (never 0). Every answer sentence says the
  points are base points; "punkty bazowe wg katalogu, bez modyfikatorów" with
  the governing act, BAW document, service-start evidence and workbook checksum
  sits one click away on code and group pages (owner, 2026-10-31: practitioners
  read the answer first), and stays in view on the catalog. The knowledge
  horizon remains part of the bundle and API provenance rather than repeated
  page copy.
- A group page links to the next row window when its row ends, and to the
  previous day only when the row starts inside its release; before a release
  start the group may not exist, so only the date picker reaches that day.

The layout follows WikiJGP and the UHC grouper reference tools (version first,
code-or-name lookup, base points, zakres filter) inside the #102 shared site
shell.

### JGP Coverage From January 2026 And MODTAR References (2026-10-03)

Owner decisions:

- The reviewed catalog lineage now starts at 2026-01-01 with 101/2025/DSOZ
  (original and after 14/2026, the only amendment that replaced attachment
  1a). 46/2026 supersedes it by repeal from 2026-05-01. Cross-act
  supersession is allowed only forward in service time; amendments within one
  act may still apply retroactively.
- MODTAR binding resolves each mapping against the catalog governing that
  mapping's own months. One trailing `.` or `_` is removed when the resulting
  group exists there (`C14.`, `P42.`, `P52_`). `Z01_S` has no public
  definition and is read as Z01 by explicit owner assumption for exactly that
  literal. Every 2026 MODTAR group reference now resolves; binding still
  requires a reviewed legal overlay.

See [JGP catalog ingestion](jgp-catalog-ingestion.md) and
[MODTAR ingestion](jgp-modifiers-ingest.md).

### Grouper Selection, Diagnosis Level And Age (2026-10-07)

Owner decisions while reviewing #144 against the pinned algorithm `1.1.2026`:

- Selection. Paragraph 113 leaves the choice among several valid JGPs for one
  hospitalization to the reporting provider. Minos returns every qualifying
  group with its base points, ordered by value, highlights the highest value
  and labels the choice as the provider's. It never reports one group as the
  correct result. This supersedes the single best-group step in #35 and suits
  the discharge audit: a reported group can be compared with valid alternatives.
- Diagnosis level. Paragraph 143 groups on the hospitalization-level SWIAD
  causes (`przyczyna-glowna`, `przyczyna-wsp`). A diagnosis reported at that
  level is never dropped by a paragraph 119 stay exclusion; a stay-attributed
  diagnosis follows its stay; a diagnosis with neither marker remains
  unresolved whenever an exclusion could apply.
- Age. Completed years follow Civil Code art. 112: a missing anniversary day
  means the month's last day, and age is reached at its start. Someone born on
  February 29 completes a year on February 28 of a non-leap year.

### Executable Attachment 9 Subset (2026-10-07)

This initial decision is retained chronologically. The tariff-assumptions
decision below extends supported predicates and root shapes; the 2026-10-09
settlement-product decision supersedes its temporary product-free restriction.

All attachment 9 conditions are machine-extracted and stored as `proposed`.
For #35 the owner approved a minimal executable subset: diagnosis list
presence by role, procedure list presence, `all`/`any`, age in completed years
and stay-length bounds (only with a complete, product-free report while #145
is open). Only groups with a single reference root are evaluated. Every other
kind, policy or root shape evaluates to `undetermined` with a reason and is
never guessed into a valid or invalid group.

### Tariff Assumptions Without NFZ Answers (2026-10-07)

The owner stated that NFZ will not answer the open MODTAR questions (#129).
These owner assumptions replace the answers and unblock #35:

- MODTAR as published wins. NFZ's settlement systems apply MODTAR, so it
  reflects what is paid. The six differences in #129 (DU58, Q16E, S21-S23,
  robotic groups under 17.18, PZA04/PZF13, PZD04A) follow the dictionary and are
  shown as known risks next to the affected answers. Since #571 the note appears only
  where the difference can still be seen ([Notes Next To Final
  Points](#notes-next-to-final-points-2026-12-31)).
- Generation 102 (published 2026-09-24) binds every 2026 catalog from that
  knowledge date; earlier knowledge dates stay unbound. On 2026-10-13 (#184)
  generation 103 (published 2026-10-09) replaced it under the same rule, from
  knowledge date 2026-10-09: it equals 102 plus four records adding PZA04 and
  PZF13 to 17.10 and 17.11 for months 7-12, which settles that #129 difference
  for July-December. January-June stays as published (without them). On
  2026-12-28 (#537) generation 104 (published 2026-11-02) replaced it under the
  same rule, from knowledge date 2026-11-02: it equals 103 plus `M17` for F72 and
  F73, months 10-12. On 2026-12-30 (#559) generation 105 (published 2026-12-29)
  replaced it under the same rule, from knowledge date 2026-12-29: it equals 104
  plus PZA04 and PZF13 in 17.10 and 17.11 for months 1-6, which settles that #129
  difference for January-June too. On 2027-01-01 (#527) generation 106 (published
  2026-12-31) was bound beside it, under the same rule, for service dates in 2027; see
  [A Modifier Set For Each Year](#a-modifier-set-for-each-year-527-2027-01-01).
- Section 17(6a) (simultaneous bilateral inguinal hernia, F72/F73, 1.4, from
  2026-10-01) is missing from MODTAR but undisputed. It is a separately
  attributed legal supplement that the caller must declare. Generation 104
  publishes it as `M17`, so the supplement ended with that binding (#537). The
  caller still declares it, and the former symbol `manual-17-6a` counts as `M17`.
- Modifier eligibility facts that the encounter does not carry (contract
  scope, provider tiers, DiLO, KOC, bilateral operations) are declared by the
  caller. A mapped but undeclared modifier is reported as possible, with the
  value it would add; it is never applied silently.
- Several applicable coefficients add up: [sum(Wi) - (n - 1)] x (Wg + Wopl), with
  n the number of coefficients, Wi their values, Wg the group value and Wopl the
  value of the days above the limit. Until 2026-12-30 this record said that the act
  states no combination rule, and Minos multiplied. The order does state it; see
  [Several Coefficients On One Stay](#several-coefficients-on-one-stay-2026-12-30).
- Final points are computed exactly and rounded half-up once to 0.01 point.
- The January-August 2026 food-standard ratio (14/2026 section 2) is out of
  scope; answers for those service dates carry a visible note.
- The executable attachment 9 subset widens to discharge mode, procedure
  counts (distinct codes on distinct dates; a missing date counts as the same
  day, paragraph 136) and multi-root groups read as alternatives (any root
  met). Negative lists stay undetermined.
- Label grammar: semicolons separate required parts; within a part "oraz",
  "i" and commas are AND, while "lub"/"albo" join only the adjacent
  alternatives (OR binds tighter than AND). D45 therefore reads: principal
  from D45 AND secondary from D3 AND procedure from D45 AND age over 17 AND
  (stay over 7 days OR discharge mode 9). Labels that still do not parse under
  this rule stay undetermined. A choice between named lists for one code ("z listy
  dodatkowej H1 lub H2") is one requirement over both lists (#564, below).

### Modifier Conditions Checked From The Stay (2026-12-30)

Source check for #571. A clause may limit a coefficient to some patients or stays. When
the encounter carries that fact, the engine checks it, so a stay outside the clause is not
offered the modifier and a declaration adds nothing. Facts about the hospital are still
declared by the caller.

| Modifiers | Condition on the stay | Clause | Text |
| --- | --- | --- | --- |
| `17.16*` | under 18 | section 17(15), annex 3d | 101/2025 (`akt.xml` 27122), 46/2026 (29617, after 102/2026: 32991) |
| `17.12` | 18 or over; discharged after the day of admission | section 17(12) | same; 74/2026 (30966) renames the groups |
| `M_po_*` | principal diagnosis listed for the group | section 19(7), annex 3c | 14/2026 (27978), 46/2026 (29617), 74/2026 (file 30974), 102/2026 (32982) |
| `M_po_11` | also one of 13 ICD-9 codes | annex 3c, rows F30 and PZF13 | same |
| `KON-P2`, `KON-JG` | the same annex 3c diagnosis | 3/2022 section 15(1) | 27188, 28150, 29685, 31384, 32918 |
| `M11-H01` | procedure 81.541 | section 17(3)(2) | 27122, 29617; kept by 102/2026 section 4(3) |

- The other age conditions of section 17 (`17.1`, `17.10`, `17.11`) were checked already.
  The remaining clauses that MODTAR 105 cites were read for a limit by age or diagnosis:
  section 17, 130/2024 section 7, 3/2022 sections 15 and 18, and 2/2022 sections 13(14)
  and 14. None was found.
- Annex 3c gives the same diagnoses in each text above. The annex first issued with
  101/2025 lacks its last rows (`M_po_16`, `M_po_18` to `M_po_20`); 14/2026 restores them
  as an obvious error. The one in 74/2026 lacks the C18-C20 row, which 102/2026 gives again
  for services from 1 July 2026. MODTAR keeps these symbols all year, so one list holds.
- Annex 3c writes F30 and PZF13 with 13 ICD-9 codes. Annex 18 names the other 29 codes of
  F30's list for the hospitals' minimum of large colon operations. The two lists share no
  code and together are the whole list, so the 13 say which stays the coefficient covers.
  3/2022 section 15(1) refers to annex 3c only for diagnoses and the count, so `KON-JG`
  is not limited to the 13.
- A listed code counts when grouping retains it. An excluded one does not, and an
  unresolved one leaves the modifier `undetermined`.
- Section 17(8) speaks of the contract mode for `M14`. That is a fact about the contract,
  so it stays with the caller.

### Notes Next To Final Points (2026-12-31)

Found while building #571. `final_points.notes` reaches the Gruper card, the copied result,
the API, MCP and the command line, and held English working notes with issue numbers.

- The notes are Polish at their source, so every channel says the same. The field stays a
  list of strings.
- A declared modifier that MODTAR does not give the group is named as not counted. Two
  declared modifiers that give no total are explained. Services until August name the
  food-standard correction of 14/2026 section 2, which Minos does not count.
- A pair that MODTAR gives and the order does not plainly give (`M5` with Q16E, `17.1`
  with S21 to S23) is named while the modifier is possible or applied. The other
  differences of #129 get no note. Generation 105 gives `17.10` and `17.11` to PZA04 and
  PZF13 all year and to PZD04A from July, inside the order's range PZA01-PZL13. Where
  MODTAR gives no modifier (DU58 with `M5`, the robotic groups with `17.18`, PZD04A until
  June) there is nothing to tick.
- Undetermined base points carry no note: the points already read as undetermined, with
  their reason.

### Several Coefficients On One Stay (2026-12-30)

Source check for #563. The rule for a stay with more than one coefficient ("zbieg
współczynników korygujących") is a picture in the act, so a text extract loses it:

`[sum(Wi) - (n - 1)] x (Wg + Wopl)`

| Text | BAW document | Point | Picture seen in |
| --- | --- | --- | --- |
| 101/2025 original | 43718 | section 25(22) | `akt.xml` 27122, `akt.pdf` 27123 page 23 |
| 101/2025 after 14/2026 | 43769 | same point | `akt.xml` 27990 |
| 46/2026 original | 43868 | section 26(22) | `akt.xml` 29617, `akt.pdf` 29618 page 23 |
| 46/2026 after 74/2026 | 43943 | same point | `akt.xml` 30980 |
| 46/2026 after 102/2026 | 44042 | section 26(22) | `akt.xml` 32991, `akt.pdf` 32992 page 23, file 32993 |

All five XML texts name the same picture by SHA-512 (it starts `45f68af4a271`), and
file 32993 has that hash. The picture was opened in the 101/2025 and the after-102
texts. So one formula holds for every service date of 2026.

Coefficients of other orders:

- Hospital network, 130/2024/DSOZ (after 105/2026: BAW 44054, `akt.xml` 33265).
  Section 7(1) settles these stays by the rules of the hospital order, so its
  coefficients (`PSZ*`) join the same sum. For its own quality certificates section
  15(6) gives the same sum, `[sum(Qi) - (n - 1)]`. One exception: the footnote to
  annex 3a says that items 9 and 10 (D02 at 1.10, PZD01 at 1.15) are not summed with
  items 7 and 18 of annex 3 (the same groups at 1.06). In MODTAR these are
  `PSZ_ONK_9` with `PSZ_2D02` and `PSZ_ONK_10` with `PSZ_2PZD01`, from July 2026.
  The order does not say which of the two applies, so declaring both gives no total.
- Comprehensive oncology, 3/2022/DSOZ (BAW 44036), and comprehensive care, 2/2022/DSOZ
  (BAW 44050): no combination rule was found in either text. Their coefficients
  (`KON*`, `KOS_3`, `M12_K`) use the hospital order's formula, as an assumption.

A possible modifier shows what declaring it would add to the total with the modifiers
already declared, not what it adds alone. It shows no value when no total would follow.

### Hospital Conditions And Own Coefficient (2026-12-30)

Source check for #565. A modifier gets a line on the page when its condition is a number of
the hospital itself: a count, a share or a waiting time. Contract scope, reference level,
patient age and the kind of operation give no line of their own. A line that exists does
name the patient's side of its clause where the page would otherwise invite a tick for a
stay the clause does not raise: under 18 for `17.16*`, 18 or over for `17.12`, and the
listed principal diagnosis for `M_po_*`, `KON-P2` and `KON-JG`. Since #571 the engine also
checks these from the encounter
([Modifier Conditions Checked From The Stay](#modifier-conditions-checked-from-the-stay-2026-12-30)),
so the box appears only for a stay that meets them.

| Modifiers | Condition read in | Text |
| --- | --- | --- |
| `M6`, `M7`, `M11-H01`, `M8` | section 17(3) | 101/2025 (`akt.xml` 27122), 46/2026 (29617) |
| `M9` | section 17(4) | same |
| `M14` | section 17(8) | same; 74/2026 (30966) renames B11 to BU11 |
| `17.12` | section 17(12)-(14) | same; 74/2026 renames the groups |
| `17.16*` | section 17(15) | same |
| `M16` | section 17(16) | same; 74/2026 renames three groups |
| `N01-N03_*` | section 17(19)-(21) | 101/2025, 46/2026, until June |
| `N01-N02_*` | section 17(19)-(20) | 74/2026, from July |
| `M_po_*` | section 19(7), annex 3c | 14/2026 (27978), 46/2026, 74/2026 (file 30974), 102/2026 (32982) |
| `KON-P2`, `KON-JG` | section 15(1), the same annex 3c | 3/2022 (27188, 28150, 29685, 31384, 32918) |
| `KOS_3` | section 14(1)-(3) | 2/2022 (25868, 28341, 33232) |
| `PSZ_ONK_*` | section 7(8a) and annex 3a | 130/2024 (25899, 28807, 29352, 31445, 33265) |

101/2025 was also read after 1/2026 and 32/2026, which change none of these clauses.
102/2026 section 4(3) keeps section 17(3), (4), (8), (19) and (20) until the first quality
indicators are published in 2027. The counts and shares are the same in every text for 2026
except as below, so one line per modifier holds for the whole year. From 2027 annex 3f sets
other limits, so the page shows no line for a service date outside 2026: a later table may
reuse a symbol.

- Section 17(21) asked for 2% growth of the anaesthesia share, unless it had reached
  40% in the quarter before the one counted. 74/2026 repeals it from July and 102/2026 does not
  keep it, so the `N01-N02_*` lines have no growth condition.
- The annex 3c that 74/2026 publishes has no C18-C20 row: F30, PZF13 and F45R follow the
  ovary row. 102/2026 replaces the annex for services from 1 July 2026 and gives C18-C20
  with 75 again, so 75 holds all year.
- Until June annex 3a of the network order gives only the case limit, and section 7(8a)
  names the oncology and nationwide hospitals. From July the annex says both.
- Section 17(19) speaks of births "drogami natury z zastosowaniem znieczulenia". The
  sentence can be read as naming the providers or the births it raises, so the lines state
  only the hospital's share.
- Section 17(16) lists its two points without a conjunction. The line joins them with "a",
  as MODTAR cites points 1 and 2 together.
- The hospital's own coefficient joins the ticked modifiers by the formula above. The order
  does not say which MODTAR modifier a quality coefficient replaces, so the page cannot
  exclude one: it warns that a ticked coefficient typed again counts twice.
- The page counts the points, not the API. The value then needs no field in the public
  contract and never leaves the browser.

Changed by the owner in #580 (2026-12-31). #565 kept the leading points at the catalog result
and showed the points with the coefficient in rows under the field. The owner typed 0,87 and
read the unchanged number beside "Kopiuj wynik" as the result, and could not compare H13.

- **The result number includes all the user declared**, the own coefficient too, and never
  stands without the line that names its parts. The rows under the field are gone.
- **The order still never follows a typed value.** The groups keep the server's order, and
  "Najwyższa wartość" and the tint of the first card are gone: a typed value can make them
  untrue, and they nudge.
- **The value is passed to other groups by a press, and copied.** Linked fields would change
  the result of a group the user is not looking at.
- **A group's own warning stands in its card only** when several groups qualify, so the
  summary stays one short row per group.

### Codes That Fit The Other Half Of The Stay (#580, 2026-12-31)

The Gruper offers codes for the empty half of a stay. The owner ruled out a hard filter, an
automatic choice, an order by points and any claim about what is used most often. The last of
these was replaced on 2027-01-01 by the decision below (#597); the other three stand.

- **A diagnosis and a procedure fit when one condition of a group asks for both**, by the
  characteristics in force on the service date. Lists of secondary diagnoses, and lists under
  "not" or "when", do not count.
- **Order**: codes that fit more of the entered procedures; then the narrower group, measured
  by the longer of its two lists; then at most two codes of one category at a time; then the
  order of the source.
- **Why the longer list.** Checked on the characteristics in force on 2026-12-30. By the list
  that holds the entered code alone, 81.512 offers Felty syndrome first. By the offered list
  alone, or by the product of both, C18.7 offers a microscopic examination (91.87) before any
  resection. The longer of the two gives M16.0 and M16.1 for 81.512, colon cancer for 45.74,
  81.512 for M16.1 and 45.733 for C18.7.
- **Only lists of up to 100 codes are offered before typing.** A list of hundreds says little
  about one of them, so those codes are only marked in a search. For K40.9 the conditions alone
  open nothing.
- **Known limit.** The order knows the lists, not medicine: for the knee replacement 81.543 the
  conditions alone offer rheumatoid arthritis (M05, M06) before M17.
- **The answer names every fitting code, with no limit of its own** (but for the parent codes
  of #597 below). 14% of the linked
  procedures fit more than 1,000 diagnoses. A code cut from the answer would stand in a search
  without its mark and read as one that does not fit. The size is bounded by the dictionary:
  the largest answer measured was 494 KB, 75 KB compressed.
- **A route of its own**, not a field of the search answer: the ordinary search stays as it
  was, and never waits for the fits.
- **A limit of its own: eight questions at once, then four a second, one worked on at a time.**
  A security review stopped search for everyone with two broad questions a second at 0.35 of a
  core. A shared limit with `POST /api/v1/group` would let a flood of suggestions stop the
  grouping. The ranking also reads each list once for all entered codes, so the 50 broadest
  procedures cost about 24 ms of CPU instead of 107. Under the same attacks search and code pages now
  keep answering at 0.35, 0.5 and 1.0 of a core.

### Codes Reported For The Same Patients Lead The Suggestions (#597, 2027-01-01)

The owner replaced "no claim about what is used most often" of #580: practitioners asked how
others code a similar stay, and the conditions alone open nothing for 62% of the linked
diagnoses. Nothing is chosen for the user and nothing is ordered by points, as before.

- **Source**: NFZ open data, `dane.gov.pl` dataset 4896 (CC0 1.0), patients by provider, main
  diagnosis and procedure. The NFZ statistics API was dropped: its terms forbid changing the
  data, and it counts per group only.
- **Order**: codes among the 12 kept for more of the entered procedures, then those with more
  patients; after them the codes that only the group conditions give, in the order of #580. With
  several procedures a code shows the largest of those counts, since a sum would count a patient
  twice.
- **Numbers under five are hidden by NFZ and count as nothing**, so a sum is "at least".
- **Procedures of ICD-9 chapters 00 to 86 only.** Tests, images, consultations and anaesthesia
  lead every diagnosis otherwise.
- **A procedure is offered for a diagnosis only when its share there is at least 20 times its
  share among all patients.** Checked on the whole file, against the pairs that narrow group
  conditions also name. Without a limit cannulas, monitoring, catheters and consultations hold
  27.5% of the first places, weighted by patients; at 10 times 3.0%, at 20 times 1.2%. The
  pairs from the conditions stay at 97.5% at 20 times, as at 5 or 10, and fall to 95.7% at 30.
  At 10 times 00.94 still leads N20.1. The other direction has no such limit: the diagnoses of
  a procedure are the answer itself.
- **The first 12 codes of each direction are kept.** The page shows eight, and some of them may
  already be entered. The table has 447 KB; a file in this repository may have 500.
- **The table ships with the application** and is checked against its digest at the start. It
  belongs to no act and no bundle, so it needs no schema and no file in R2. A code that the
  dictionary does not have is left out. The dictionary here and below is the one that the group
  characteristics in force on the service date name, which can be an older edition than the one
  search uses.
- **A code with a longer code in that dictionary is not offered**, from
  the counts or from the conditions, since a report carries the longer one (Q38 gave no group
  where Q38.1 gave eleven). A procedure in the hospital (SZP) rank list stays. That list keeps
  no diagnosis: it spells procedures such as F01 and K01 like ICD-10 categories. A block such
  as C64-C68 makes no code a parent.
- **The mark of the conditions stays** beside the number ("pasuje do 81.512"): how often and
  whether a group asks for both are two different facts.
- **No watcher.** A newer file arrives by running `scripts/build_coded_together.py` again.
- **Known limits, stated on the page**: the numbers show what is coded often, not what is right;
  hospitals and outpatient clinics are counted together; a patient of two providers counts twice.

### Grouping Near Misses, Payload And Abuse Limits (2026-10-08)

Owner decisions while reviewing the #39/#36 grouping interface:

- Age and duration near misses are documentation checks for off-by-one errors
  only: a group is reported when a value one year or one day from the reported
  one makes it valid. A 51-year-old is not asked to check age against "< 18".
- A discharge-mode near miss is never emitted for mode 9 (death); other
  satisfying modes, such as J29's mode 3, remain checks.
- `not_evaluated` lists groups once per reason, keyed by catalog, instead of
  repeating an explanation for every catalog group on each recalculation.
- Per-client abuse limits belong to a Cloudflare per-IP rate-limit rule for
  `POST /api/v1/group`; the API keeps its process-wide bucket and no IP state.
  The rule is a separate edge change and a release gate for #39.

### Serving-Layer Service Boundaries (2026-10-08)

Reviewed after the #39 grouping interface, against repository, service-layer
and unit-of-work patterns:

- No repository classes. `minos.store` modules are read-only query functions
  over one immutable, checksum-verified SQLite artifact, returning domain
  types. A repository interface would add a persistence-swap seam with no
  second implementation; tests use real SQLite fixture bundles, which prove
  the SQL itself. Raw SQL belongs in `minos.store`, never in an adapter.
- No unit of work on the serving path. Reads mutate nothing; a `ReferencePool`
  lease over a `mode=ro&immutable=1` connection already delimits one
  consistent read. Atomic writes exist only in the artifact builder and the
  watcher control store, which owns its explicit `BEGIN IMMEDIATE` transaction.
- One application-service function per use case, in its domain package. For
  grouping, `minos.grouper.pipeline.group_request` owns the product-report
  gate, the whole-evaluation budgets and the store reads, and returns domain
  values (`GroupingOutcome` or `UnsupportedProductReport`).
- A versioned wire schema shared by the CLI and HTTP lives in a
  `minos.cli.*_output` module, as `search_envelope` already did. `minos.http`
  may import only those serializers from `minos.cli`, never commands or use
  cases. A separate schema package is deferred until a third adapter needs it.

### Grouping Builder Dictionaries (2026-10-08)

Owner decisions for #151: ward specialties and discharge modes are offered by
official name from pinned legal acts, through the reviewed manifest path.

- Discharge modes (annex 4, Dz. U. z 2025 r. poz. 1588) and specialty codes
  (annex 2, Dz. U. z 2019 r. poz. 173) are reviewed transcriptions of the
  authentic PDF, checked row by row against committed text extracts. No PDF
  parsing dependency is added; the ELI HTML is not used because it merges rows.
- Children's codes derived by paragraph 9 section 4 are offered and marked as
  derived; exact codes outside the annex remain accepted.
- The bundle stores the dictionaries; `GET /api/v1/grouping/dictionaries` serves
  them read-only.

### Settlement Product Exclusions (2026-10-09)

Owner decisions for #145, after reading the pinned algorithm (paragraphs on
products excluded from grouping, types W and V, and the duration formula with
an excluded product) and the BAW packages of every pinned act:

- The service date selects the governing act; that act's own product catalogs
  classify reported products, older acts included. All five pinned acts
  publish 1b, 1c, 1d, 1ts, 1ows and 1w and no 1v, so type V cannot occur; an
  act whose attachment set differs from the reviewed one fails the build.
- A product listed in the governing 1w catalog is type W. Every ICD-9
  procedure whose date falls within its start and end dates, inclusive, is
  excluded. Products in 1b, 1c, 1d, 1ts or 1ows but not 1w, and JGP product
  codes of the governing catalog (1a and 1ae), do not exclude anything. A code
  found in none of the act's parsed catalogs is unknown; codes of a pinned but
  unparsed legacy `.xls` catalog (1ts of act 101/2025) are therefore unknown.
- Owner interpretation: the formula th = (dw - dp) - (dzsw - dpsw), stated for
  a "katalog wyłączony z sumowania" (a phrase the NFZ order never uses), is
  the W duration rule; each W product subtracts end - start. Golden cases built
  on it are labelled as derived from this interpretation.
- A W product overlapping or adjacent to an excluded ward stay leaves the
  duration undetermined; disjoint intervals are subtracted separately.

Conservative rules adopted from the design review, each keeping an unknown
undetermined instead of guessing:

- Any unknown product, or a W product without both dates, leaves the duration
  undetermined and the procedures it could cover unresolved; a missing date
  extends that range to the episode boundary on its side.
- Products reported without a binding leave every procedure unresolved in the
  engine itself, not only behind the application refusal.
- W products that overlap or are adjacent (sharing a day or on consecutive days)
  exclude procedures over their union but leave the duration undetermined.
- A W product in a same-day hospitalization leaves the duration undetermined:
  the same-day formula and the subtraction disagree.
- An adjusted duration of 0 or less for a multi-day hospitalization is
  undetermined, also for ward exclusions alone.
- A ward exclusion outranks a W "unresolved" and a W exclusion outranks a ward
  "unresolved". An undated procedure is bounded by its attributed stay, else
  by the episode.
- Classification uses exactly the catalog release the answer cites; the
  release and catalog checksums are part of the answer's sources. A bundle
  without product catalogs answers `product_catalog_unavailable`.

### Search Storage

The #11-#13 pipeline replaces #10's disposable engine spike. Plain SQLite with
FTS5 through the pinned Python runtime and standard driver remains the default
candidate. Verify runtime identity, FTS5, read-only operation, determinism and
representative build/query measurements against the actual artifact. #14 owns
Polish search precedence and standalone CLI packaging; deterministic
`linux/amd64` container search remains a runtime acceptance gate.
Normalized B-tree search remains the portable fallback. Semantic
neighbours are deferred entirely and would require their own safety gates to
return.

The source contract review accepts one generic release-scoped node/relation
graph for classifications, including uncoded text and structural containers.
Concepts and multilingual descriptions link to source nodes, not duplicated
ICD-specific trees. Relations distinguish source containment from classification
semantics. Repeated dotted suffixes retain raw values and an explicit contextual
lookup conversion; single-digit modifiers remain non-concept nodes until their
semantics are separately reviewed. No conversion infers billability.

### Maintained Linguistic And Catalog Search (2026-09-30)

The owner approved replacing the narrow hand-maintained Polish form example with
Morfeusz2 1.99.15 and its pinned embedded SGJP dictionary, shared by language
rather than classification. Literal source vocabulary and exact-match precedence
remain separate from ambiguous linguistic alternatives. Numbers, code tokens,
short grammatical operators and negation are not rewritten or dropped. Explicit
query alternatives and source evidence accompany morphological matches. No model,
embedding or remote search provider is required; assisted search remains #95.

Morfeusz/SGJP use BSD-2-Clause; notices ship with the wheel and standalone CLI.
The glibc-only analyzer belongs to the `reference` extra and developer environment,
not the Alpine watcher. Standalone builds run in pinned Bookworm instead of
bundling a workstation's potentially incompatible C++ runtime. PyInstaller remains
an isolated build dependency under its approved application-bundling exception.

The owner also approved metadata-only `/zrodla` ranking, prefixes, explicit spelling
suggestions and filename/version evidence using locally vendored MiniSearch 7.2.0
(MIT). There is no file-content extraction or query transmission. Existing RSK
families and BAW parent/history grouping remain authoritative. The browser engine
is not a replacement for, or a claim of parity with, Polish morphological analysis.
Its pinned code/license concatenate with the UI into the existing exact-route
asset, without a CDN or frontend framework. See [catalog-search.md](catalog-search.md).

### Name Search: Partial Words, Reported Corrections And Settled Groups (#403, 2026-12-11)

The owner approved three changes to search on 2026-12-11, for the ICD-10,
ICD-9, ICD-11 and JGP search alike. Exact code and exact description precedence
and every earlier stage stay as they were; the changes only add results after
them. See [name-search.md](name-search.md).

- **Partial match.** A name that matches only some of the query words is
  returned after the names that match every word, fuller matches first,
  labelled `partial_tokens`. A word inside a longer source word is found too
  (`substring`). Qualifiers stay literal: a word typed after `bez`/`nie` counts
  only in a name with that negation, "bez" and "z" never answer each other,
  differing numbers exclude a name, and literal words alone never match.
- **Automatic spelling correction, always reported.** This replaces "explicit
  spelling suggestions require acceptance". A word that reaches no source word
  by form, folding or a word beginning, and is one edit (two from eight letters)
  from one, is searched as that word; `spelling` names the corrected query and
  each typed/used pair, the "showing results for" notice. Suggestions remain for
  queries nothing answers. Amended 2026-12-25 (#525): a word that begins a word of
  any dictionary or JGP catalog in the bundle is never corrected, in any of them.
  "kolono" begins "kolonoskopia", so ICD-10, which has no such word, no longer
  searches it as "kolano". The rule always applies, not only while typing, so the
  website, API, CLI, MCP and the mobile apps can share it. The owner accepted the
  cost: a finished misspelling that happens to begin a known word is not corrected
  either ([counts](name-search.md#beginnings-of-known-words)). Amended 2026-12-29 (#529):
  a word that only shares a long beginning with the typed one is labelled
  `partial_tokens` instead of `prefix_tokens`, so suggestions list it after every name
  that begins as typed. Another case of a finished word the Polish dictionary cannot
  read ("wagotomii", "wagotomia") keeps `prefix_tokens`, or is `folded_tokens` when typed
  without its Polish letters ([rule](name-search.md#similar-words-after-real-beginnings)).
  The owner accepted the limit of this on 2026-12-29: ICD-11 words complete no typed word
  here, although the page suggests ICD-11 names when ICD-11 is ticked. With it ticked, an
  ICD-10 or ICD-9 look-alike of the same declension can stand above an ICD-11 name that
  begins as typed ("antye", "Antyestrogen"). Letting ICD-11 words complete typed ones
  prevents that, but then "hemoglobine" no longer leads with "Hemoglobina" with the
  default sources.
- **NFZ settlement statistics may order groups.** Groups reached through lists or
  names rank commonly settled groups first. Statistics never decide which
  groups a name reaches.

Further choices in the same change: adult groups rank before groups with an
under-18 age condition; a consultation, imaging or laboratory name opens no
hospital group by a generic rule (the best procedure explains the name but is
on no list that alone satisfies an in-force procedural group); a subcategory
title that refines its coded parent is ranked with the parent's title; queries
accept 16 words instead of 8, since price-list names run to fifteen. The
indexes are built in memory from the verified bundle before readiness rather
than in a new schema: no migration or rebuild of released bundles, at about
52 MiB and 3 s more start time per API process, which the API load check must
confirm before a release.

The owner's rule for the second round (2026-12-11): generic and deterministic,
no per-procedure fixes, no embeddings or models. Within it:

- **A pinned word-formation table and glossary, marked proposed.** A word no
  index knows is split into medical prefixes, stems and a final, and
  abbreviations, eponyms, Latin terms and procedure-word equivalents are
  widened to Polish words. Entries map terms to words, never to codes or
  groups. A coding agent proposed every entry and none is clinically
  reviewed; each entry and each file carries its status, and every answer that
  uses one reports it in `spelling` with `source` and `review_status`, so a
  reviewer the owner names can promote entries without changing the engine.
  Forms under four letters, and abbreviations that are also ordinary words
  or other medical abbreviations, are left out. The tables were written with
  the whole name fixture visible, so its held-out half does not measure them
  independently.
- **Corrections only for unknown words.** A word known to any index, Morfeusz
  or the tables is never corrected, nor is the beginning of a word any
  dictionary or catalog of the bundle holds (#525); a tie between unrelated words and a change
  of final (`-ektomia` to `-stomia`) are not corrected either. This keeps a
  valid word from turning into the opposite procedure.
- **Non-hospital names by operative chapter.** Groups are withheld
  (`likely_non_hospital`) when the best procedure is non-operative by the
  ICD-9 PL chapter boundary (87 and above, lettered codes) and on no
  defining list. The earlier "defining list" signal alone also withheld
  groups from operative names (7 such misses in round 1, 3 now).
- **Contradicting results last.** A result with the opposite "with"/"without"
  qualifier, other numbers, or the sibling wording of a numbered synonym the
  query used ranks below every other result.
- **Strict stages share the request budget.** The every-word stages take a
  bounded share of the 2,000,000 operations and yield no rows when it runs
  out, so 16 common words answer through name ranking instead of failing.
- **A gate in the manual search acceptance job**, with floors measured on the
  bundle that job composes, rounded down.
- **Diagnosis names through ICD-10 lists were tried and reverted**: no gain on
  the development half.

The owner's decisions for the third round (2026-12-11):

- **A local language model may propose vocabulary offline, never at query
  time.** Search itself stays deterministic, private and model-free. A local
  language model behind a chat-completions endpoint proposed other names for
  every billable ICD-9 PL procedure from the dictionary titles only (never the
  name fixture), and a generic filter kept the ones that map to the
  procedure's own title words without crossing a procedure family. The
  repository names no model; it records the procedure (prompt, prefill,
  temperature 0, fixed seed) so a run can be repeated and measured.
- **Proposed vocabulary would ship as proposed.** There is no clinical
  sign-off gate; an entry keeps `status: proposed` and every use is reported
  in `spelling`.
- **The generated table is not kept.** Its 300 terms left held-out top 5
  unchanged on both bundles (89 and 86 of 109) and gained one development
  procedure, so it fails the rule that a table ships only when held-out top 5
  rises ([name-search.md](name-search.md#generated-vocabulary)). The script
  stays to repeat the measurement for a new dictionary release or another
  model. A second table from a stronger language model, given only code and
  title, raised held-out top 5 by two names but let two more consultation,
  imaging or lab names return groups and weakened a safety probe, and its JGP
  group terms lowered every half, so it is not kept either.
- **Everyday ICD-10 names are measured; generated vocabulary for them is not
  kept.** A gated set of 297 everyday diagnosis names measures ICD-10 search.
  Inclusion terms were already ranked. A generated ICD-10 table raised the
  development half and the first hit but left held-out top 5 unchanged, so it
  fails the keep rule
  ([name-search.md](name-search.md#everyday-diagnosis-names-icd-10)).
- **Faster, with results changed only where a stage ran out.** The
  every-word stages start from the rarest query word, the substring stage from
  a middle word, and name ranking merges postings with set operations. Results
  are the same except where the old stage ran out of its budget share and
  returned nothing, mostly on ICD-11; that stage now answers. Options that
  change results otherwise, or gain only when words repeat, were measured and
  not kept ([name-search.md](name-search.md#measured-cost)).
- **About 250 ms for the broadest ICD-11 queries is accepted for now.** Under
  four concurrent requests they take about 250 ms at p95, because the Python
  ranking holds the interpreter lock. The owner accepted this with a 300 ms
  target for ICD-11 (150 ms for the rest) and no compiled ranking extension.

The home page (2026-12-12):

- **Procedure rows come from the JGP answer.** The JGP section lists the
  answer's `procedures` with their groups and base points, in the API's
  order, so adult groups stay before under-18 ones and the page ranks
  nothing. The ICD-9 section is left as dictionary search: it searches the
  ICD-9 release in force, which can be newer than the release the attachment 9
  lists bind (5.91 against 5.90 on 2026-12-12), and search counts membership
  only within the bound release; attaching groups to its rows by code would
  cross releases. The cost is that groups appear only when the JGP source is
  selected, as it is by default.
- **The rest of a procedure's groups unfold in place** under a native
  `details` disclosure: three groups show, or four when that is all, and the
  disclosure stays findable and keyboard-operable without script. It grows in
  200 ms easing out from a pointer and opens at once from the keyboard or
  under reduced motion.
- **Server text is text.** `spelling` and the other notices are set with
  `textContent`.
- **For a name, groups and points lead.** When JGP is selected and the query
  is not a code, the JGP section comes first, decided when the search starts
  rather than when its answer arrives, so nothing moves under the reader. A
  digit-led code also leads with JGP, then ICD-9, with ICD-10 last, since no
  ICD-10 code starts with a digit and the job is points; ICD-11 codes can
  start with a digit, so a selected ICD-11 keeps its place between ICD-9 and
  ICD-10. Another typed code keeps the selected order. The first points sit
  within the first screen at 360 px for a name, and just below it for a
  digit-led code, whose own row comes first. Rows with groups come before codes
  on no list, each kind in the answer's order, and a greyed code shows three
  of its children before a fold. Points read larger than the group name.
- **Spelling is said once, in words.** The page gathers every section's
  `spelling` into one correction in the status line above the sections: a
  typed word a spelling correction replaced is said there ("Pokazuję wyniki
  dla:", the closest form by edit distance when sections differ), in place of
  the routine status. The status line keeps two lines' height at 360 px from
  the start, so the final status or a correction from a slower section never
  moves painted points; a separate notice block above the sections did. A
  failure or not-covered note after a correction can add one line; it comes
  only when a search ends badly, so a third line is not reserved on every
  phone search. Expansions go on a quieter line, "Szukam
  też pod pokrewnymi hasłami:", with a plain caveat, in the card of the
  section whose answer used them and naming only its words. One line for
  all sections in the JGP card named words JGP had not searched and moved
  its painted points when a later answer added to it. `spelling.query` stays in the API
  for agents and is not shown, since its slashes and parentheses are
  notation, not Polish.
- **A code on no list points to the listed codes below it.** The answer names
  them (`billable_children`, at most ten, with `billable_child_count`): codes
  under it in the code hierarchy that a group in force lists on the service
  date, the same descendants that already lend it their groups for ranking.
  The row is greyed and links each child's dated code page, one step to the
  billable code. A child on a list whose groups are all out of force is left
  out.
- **A typed procedure code gets its own row.** A code query ranks no names,
  so the answer's `procedures` would be empty and "45.23" would end at no
  groups. The JGP answer instead carries the typed code's row (`exact_code`)
  when the code is in the lists' ICD-9 release, and its listed children carry
  their groups and points, so the typed code reaches points on the page: one
  label lookup and at most ten in-memory group lookups, only for code
  queries, within the answer's existing bounds. The card then drops its
  empty group line, which would contradict the row. For a typed code, when
  the last section has answered, sections with no hits and no procedure rows
  (answered or not covered on the day) move below the others in one stable
  partition, each part in its planned order; only the sections whose place
  changes are moved, and when every section is empty nothing moves. Moving each empty section as it answered made the order depend on
  arrival and broke the filter browser check; the single step is
  deterministic and shifts the page at most once. For a name nothing moves.
- **"My ward" narrows in the browser.** The owner's done list asks for a ward
  choice that narrows results by the catalog's scope of services and is
  remembered in the browser. Wards are everyday names over the 68 reviewed
  "Zakresy świadczeń" column labels, split by the catalog's column markers
  into adult and children's wards, in a reviewed table in `minos.domain`
  (64 wards; "interna", "pulmonologia", "laryngologia" and "ginekologia i
  położnictwo" lead with the name staff use). Each group entry carries its wards and the page filters
  the answer it holds. A server filter (the ward in the POST body, validated
  at the edge) would fill the result limit with the ward's groups, but it
  sends the ward on every search, costs a request for "show all" and needs
  the counts from the server; the browser filter costs no request and no
  server work and keeps the ward on the device. Each group names its wards by
  position in a list the answer carries once, which bounds the cost: a group
  has at most 39 wards and an answer names at most 64. Measured on the
  2026-12-12 bundle over twelve names and codes at ten and twenty results, it
  adds 0.2 to 5.0 KB raw (at most 23%; "biodro" at twenty results grows from
  34.8 to 39.8 KB) and 0.1 to 0.6 KB gzipped; slugs on every group had cost up
  to 28.6 KB raw (82%). The cost is that groups past a
  procedure's twenty in the answer are not narrowed: they stay behind its
  fold and code page link. The card always says how many groups it hid and
  offers "Pokaż wszystkie"; nothing is hidden silently, and the ward never
  changes the section order. The choice is stored only on an explicit change
  in its own key, `minos.search.ward.v1`, with the filters' 90-day expiry
  and validation; "Przywróć domyślne filtry" leaves it, and its own clear
  button removes it. This is the owner-requested extension of browser-local
  storage that the filter decision above reserves for review: a ward slug
  from a fixed list, no query, code or identifier. The picker offers only
  the wards some group of the bundle's catalog falls in (`jgp_wards` in the
  releases answer), rather than a static list whose empty wards would hide
  everything. The picker's row puts the
  first points for a name at 0.94 screens at 360 px (0.87 before), with or
  without a ward: the hidden count rides on the card's count line and the
  notice with "Pokaż wszystkie" follows the group list.
- **The search lives in the URL fragment.** The owner chose the fragment for
  shareable search state: "#q=kolonoskopia&zrodla=icd10,icd9,jgp" with
  "&oddzial=gastroenterologia" when a ward is chosen. A fragment is never
  sent to a server, in a request or a referrer, and the analytics transform
  sends only the page path; the browser check proves all three. Each search
  of new words adds one history entry; searching the same words again, a
  changed source or a changed ward replaces it, and typing changes nothing,
  so Back steps through searches. Back and forward search again from the
  entry's fragment. A link applies its sources and ward to that view only and
  writes nothing to storage, since only an explicit change is remembered; a
  link without a ward shows every group, even when a ward is remembered, so it
  shows what its sender saw. Unknown source words or wards fall back to the
  defaults; a fragment over 1,024 characters or with an empty query is
  ignored and opens the quiet home page. "Pokaż wszystkie"
  stays out of the fragment: it is a look at the hidden groups, not a state.

### One-Screen Grouper (#403, 2026-12-12)

The grouper page asks for a whole stay on one screen and ends on a result by
default. This replaces the stepped builder.

- **One screen, defaults preselected.** Diagnoses and procedures, then the
  stay, then "Pozostałe fakty" folded with a summary of their values. The
  defaults are the values a stay most often has, each listed with its reason
  in the [grouping interface](grouping-interface.md): hospitalization,
  service date and reporting month from the discharge date, no discharge mode,
  a complete report without products, and with one ward its stay taking the
  hospitalization dates and every diagnosis and procedure. This supersedes
  the earlier rule that neither the service date nor the reporting month is
  preselected: the discharge date is the usual answer, it is shown with its
  value, and another date is one choice away. The diagnosis, dates and age
  stay without defaults, since a guess would give a confident wrong result. A
  report with unknown products is never the default, because it withholds
  eligibility and points.
- **Wards by everyday name.** Each ward of `minos.domain.wards` names one
  annex 2 specialty code (part VIII of the department code); a children's ward
  takes the odd code one above its adult ward (paragraph 9 section 4). Unit
  tests check every code against the pinned annex and the derived codes. The
  dictionaries answer carries `wards` for the codes its bundle lists, and the
  MCP `get_case_dictionaries` tool carries them as `everyday_wards` (#406).
- **The remembered ward is read, never written.** The ward kept by the home
  search in `minos.search.ward.v1` is the grouper's default ward. The key holds
  a ward slug from a fixed list, the owner's earlier storage decision; the
  grouper reads it and writes no storage, so case data still never reaches
  storage, the URL, the fragment, analytics or logs.
- **The result follows the facts.** A complete case is evaluated without a
  click after typing settles for 500 ms; requests start at most once per
  1.1 s (2.2 s since #553 below), one in flight, so a person stays under the edge's
  per-client rule of 10 requests in 10 s (30 since 2026-12-30, #553 below). An edit marks
  the painted answer stale instead of clearing it, and an answer for facts no longer on
  screen is discarded. The result head keeps a reserved height, and the browser check
  measures no layout shift while it updates. The cost is more requests against the
  process-wide grouping bucket (8 tokens, refilled at 2 per second): one
  person at the spacing limit spends about 0.9 tokens a second, so a few
  people typing at once can meet `busy`, which the page shows with a retry.
  The group call opts out of the shared request helper's automatic retry:
  a retry that skipped the spacing let one busy answer cost two requests in
  one slot, about 16 in 10 s, enough for the edge to block a whole ward
  behind one address.
  The bucket stayed unchanged here for want of capacity evidence; #512 below
  measured it and raised the refill to 6 per second.
- **Name search in the builder.** Diagnoses and procedures use the #403 name
  search through the existing POST search API, show eight suggestions, hide
  ranges and a category whose subcodes are offered, and name any corrected
  word.

### Suggestion Threshold (#403, owner, 2026-12-12)

Typed suggestions start at three characters for words and at two for
code-shaped input: a letter and a digit ("I1", "K40") or digits ("45",
"45.2"). Two letters match too many names to help and cost a request per
keystroke; a code is already specific from its second character. The rule
is one helper, `window.MinosSuggestable` in `request.js`, used by the home
search suggestions (two characters for everything before) and by the
grouper's diagnosis, procedure and ward fields. The existing debounce and the
dropping of answers for text no longer in the field are unchanged.

### Name Search Target (#403, owner, 2026-12-12)

The owner accepts the name search at 88 to 90 % of the price-list names in
`tests/evaluation/name-to-points-v1.json` reaching the right group in the
first five results, with rules only: no language or embedding model runs at
query time.

On 2026-12-12 the owner accepted this result for the release, short of that
target, as an improvement on the previous search: top 5 184 of 213 (86.4 %)
and held-out top 5 92 of 109 (84.4 %). The owner accepted these two numbers;
the fall in development top 5 (94 to 92 of 104) and high-confidence top 5 (79
to 77 of 89) is a trade the developer made for them and disclosed in
[Name Search](name-search.md). The 88 to 90 % target stays as the goal for
later releases.

### Walkthrough Fixes (#403, 2026-12-12)

A real-browser walkthrough of the finished flows asked for these changes.

- **Groups the best procedures reach lead; the rest fold.** A group reached
  only through procedures scoring well below the best candidate (under 0.6 of
  its score for a code on a list, under 0.9 for a code on no list, which
  inherits its descendants' groups) or only through partly matching group
  names is `secondary`: it follows every other group, and the home page folds
  it under "Słabiej dopasowane". The walkthrough read the noise in
  "przepuklina pachwinowa" (T06, T05, F02, K01, Q19) as group-name matches;
  they came from the category "53" and lymph node procedures. Settlement order
  still holds within each part, as the owner decided. The adult before
  under-18 rule now applies within each part, so a children's group the best
  procedures reach (PZF10) comes before an adult group only a stray word
  reaches (T06). Ranking by the ten listed procedures alone, as the
  walkthrough proposed, lowered top 5 on the price-list set from 183 to 180;
  the score floors raised it to 184, the first group from 129 to 134 and
  held-out top 5 from 89 to 92 of 109
  ([name-search.md](name-search.md#from-names-to-groups)). Development top 5
  fell from 94 to 92 and high-confidence top 5 from 79 to 77, a trade the
  developer made for the overall and held-out gains and disclosed in
  name-search.md; the owner accepted only the overall and held-out top 5
  (see Name Search Target). The gate floors rose to the new CI-composed
  result rounded down (top 5 0.83, first 0.54, held-out top 5 0.80), as the
  floors rule says. With a ward, the
  card takes the ward's groups from the procedure rows the answer holds, so a
  children's ward sees its hernia groups in the card.
- **A ward that does not fit the age gets a note, not a blank field.** Of the
  two remedies named, prefilling the remembered ward only while the age is
  empty would change nothing, since the age is empty whenever the page opens;
  the note under the ward names the mismatch and the matching code instead,
  and grouping still runs on what was entered.
- **One points format on the pages that read points.** The home search and
  the grouper share `window.MinosPoints` (spaced thousands, a fraction only
  when there is one), as the JGP page headlines already did on the server.
  Value tables on the JGP and comparison pages keep two decimals on every row,
  so a column of values lines up. The grouping API adds
  `base_points.standard_hundredths` instead of the page reading the full value
  from the catalog, so the CLI, the API and MCP answer the same.
- **A grouper list moves its field once, then flips.** Of the two remedies
  named (bring the field near the top, or cap the list to the room below it)
  the field rises on the first list that would not fit, and later lists in
  that field never move the page again: they open above the field when the
  room below is under three rows and the room above is larger, and scroll
  within the room otherwise.
- **The search entry keeps its place.** The scroll, open folds and the ward's
  "Pokaż wszystkie" live in `history.state`, not in the fragment: a shared
  link reproduces the search, not where one reader stood in it. Each fold has
  a stable id from its section and code, so the list re-rendered from a new
  answer opens the same folds. The place is saved when scrolling rests rather
  than only on `pagehide`, because Chrome drops a history write made while a
  reloading page hides.
- **Sources fold on a phone once results show.** Of the two remedies named
  (fold the chips, or move the notes under the results) both are applied: the
  chips fold behind a "Źródła (N)" button on its own row, since sharing the
  ward's row would cut the children's wards' "dla", and the patient-data note
  repeats below the results while the one above is hidden.
- **The heading stays for a typed search.** Hiding it on the first search
  moved the box the reader had just typed in about 130 px up. Of the two
  remedies the walkthrough named, keeping the heading was chosen over
  reserving its empty space: the heading still names the page, and only a
  page that opens with a search, where nothing has been typed yet, starts
  without it.
- **Suggestions rank by match strength across sources.** The home search
  ranked its four-per-source suggestions one slot per source in turn, so the
  first ICD-10 hit led even when only a related word reached it. They now rank
  by match kind (exact, title start, word form, other, related words last),
  an inclusion-term match after a title match of the same kind, and equal
  kinds keep each source together in the selected order, which stops an ICD-9
  laboratory code from splitting I10 and I11. When every hit is a related-word
  hit, one still leads: there is nothing better to show.

### The 2026 Rank List Also Covers ICD-9 5.91 (#408, 2026-12-12)

Algorithm notice 1.1.2026 and its rank list (NFZ komunikat 54) were reviewed
against CZS 5.90 (generation 93), the only ICD-9 PL release then (#106). CZS
generation 94 (5.91, published 2026-11-13) applies from 2026-01-01, and code
pages show the release in force today, so from the 2026-11-14 activation every
procedure page said no rank list was selected.

- **The rank list is reviewed against 5.91 as well.** The algorithm
  description defines ICD-9 CM PL as the Polish version "uznanej przez płatnika
  za obowiązującą w związku z rozliczaniem świadczeń", and version 1.1.2026
  governs from the January 2026 reporting period. For 2026 that version is
  5.91; the owner confirmed on 2026-12-12 that 5.91 is the version NFZ
  recognises for settlement in 2026, so the 2026 rank list applies to it.
  Neither the description nor the rank workbook names a dictionary version. Against 5.90, 5.91 adds 23.2715 and 23.2718, removes no code and
  changes three titles only by dropping extra spaces and the stray control
  characters U+0084 and U+0094 (50.949, 56.901 and 75.3618; the last two are
  ranked). All 4889 SZP rank codes are 5.91 codes; the two new codes
  are not in the list and show "Brak w wykazie rang SZP", never rank 0. This
  extends the pairing kept by the Release-Pinned Concept JSON decision above;
  ranks still make no service-date claim.
- **The notice stays paired with 5.90 for grouping.** A komunikat keeps one
  `icd9_release_id`, which the grouper requires attachment 9 to share, and
  46/2026 still binds 5.90. Further reviewed CZS releases go in
  `additional_icd9_release_ids`; code pages and the rank API select a rank list
  by either, and an ICD-9 release can be named by one komunikat only. The
  build refuses an added release that lacks an SZP code ranked in the paired
  release, so a binding cannot outrun the dictionary it names. Moving
  the notice to 5.91 would stop grouping; a second komunikat entry would break
  the grouper's single-notice rule and copy the rank tables.
- **A later generation needs its own review.** Automatic activation adds no
  binding, so its pages show no rank until a reviewed manifest names it. A test
  fails when the reviewed manifest's ICD-9 release in force today has no rank
  list, and `deploy_validation plan` samples the rank from the release in force
  that day and refuses a bundle without one (#367). The processor holds the
  `data-update` monitor down with `manual ranks <release id>` while a live
  release in force or starting later has no rank list (#410), so the owner
  hears of it within a run of the activation, not at the next release. It
  alerts rather than refusing the candidate, because the dictionary update is
  correct and wanted, and only the owner can confirm which rank list applies.

### The Conditions Check Runs Once Per Bundle (#477, 2026-12-22)

The owner approved the plan of #472 (2026-12-22). Every API process rebuilt all
JGP conditions from their stored evidence to prove that the two agree, about two
of the six seconds of a workstation start. The proof is about immutable bytes, so
it now runs once per bundle, and an API start relies on it under strict
conditions. How conditions are interpreted does not change.

- **What the check proves.** Consistency, not origin: it reads evidence and
  conditions from the same database. Origin rests on the database SHA-256, which
  the host compares at install and the API compares with the deployment's
  expected value. What only the startup check caught was version skew: a newer
  image opening conditions an older interpreter wrote.
- **A receipt that names the checking code.** After its last row the build runs
  the full check and writes one `build_metadata` row with the dataset digest and
  a digest of the Minos modules that decide the check's result. A start skips the
  check only when the database SHA-256 matches and the receipt names the same
  dataset and the running code's digest. In every other case it runs the full
  check, as before, and refuses the bundle if that fails.
- **A pinned digest, not a version to remember.** The digest is a constant,
  because the standalone CLI ships no source files. Tests recompute it, fail
  while it is stale, and fail when the check reaches a module nobody classified.
- **One forced check before going live.** `deploy_validation plan` and the
  processor check the finished file in full and ignore the receipt. The processor
  used to rely on the API start inside acceptance, whose failure meant "try
  again"; a failed check now rejects the candidate under `build`.
- **Rejected:** keeping the check in every process (the largest single startup
  cost, repeating one proof), trusting the build without a receipt (loses the
  version-skew check and the only full check of an unattended candidate), and a
  hand-kept rules version (a forgotten bump would serve old conditions silently).
- **No schema change.** A release that changes the
  deciding code starts at the old speed until the next bundle is built, and
  `conditions_check` in the `api_startup` log shows it.
- **Accepted limits.** The digest covers Minos code, not Python or library
  versions, which the lockfile pins. Someone who opens a bundle from an untrusted
  source relies on its receipt; signed bundles remain #41.

### Word Indexes Stored In The Bundle (#476, 2026-12-22)

The owner approved the plan of #472 (2026-12-22). The bundle build makes the
word index of each searchable dictionary and JGP catalog once and stores it in
`minos.db`; the API loads it instead of tokenising every
name at each start. Ranking, matching and answers do not change.

- **Inside the database, not beside it.** The table is covered by the database
  SHA-256 that startup already verifies, and the deploy tools keep their three
  bundle files. An extra file would need its own digest and tool changes, a
  cache on the host would add mutable state, and building in the background
  would let a request pay for the build.
- **Plain values.** Flat integers, floats and UTF-8 text in a fixed byte order,
  bounded and checked on load; never pickle or another executable format. Only
  what tokenising yields is stored. What follows from it in milliseconds is
  computed on load, so stored values cannot disagree with it.
- **Refused, never rebuilt.** An index that is missing, malformed,
  out of bounds or of another version stops startup. A silent rebuild would hide
  a broken build and bring the cost back unnoticed.
- **Its own version.** `NAME_INDEX_VERSION` goes up with any change to the
  stored bytes. Such a change needs a rebuilt bundle released with the image; a
  code release alone no longer changes how names are indexed. A test with a fixed
  fixture fails when that fixture's bytes change under the same version. It
  guards only what the fixture exercises, so it does not replace raising the
  version by hand.

Startup work that is not a word index, such as the list memberships, stays at
startup. The conditions check is decided separately (#477).

### Ingestion Model

Watchers-first. A dedicated watcher container on Mikr.us uses APScheduler and a
mutable control SQLite database to poll upstream sources, archive scoped raw
files immediately, and emit change records or incidents. Exact bytes live in
a private R2 bucket under SHA-256 keys; source configuration, schedules, runs,
observations, artifact references, source cursors, state revisions, and audit
records live in SQLite. The object store is not a database and contains no
mutable watcher-state object or provenance sidecars. Immutable control-database recovery images are distinct
from source cursors.

Issue #21 turns verified change records into pinned manifest changes, logical
diffs and immutable artifacts. Automatic selection runs downstream of the
watcher with a read-only archive credential that the watcher does not hold; the
watcher receives no GitHub credential. The "CI never follows latest" rule is unchanged.
Details in [data-sources.md](data-sources.md).

### Automatic Routine Data Activation And Failure Alerts (2026-10-05)

The owner explicitly confirmed automatic activation for validated routine
data-only updates, superseding the earlier human-approved-per-update policy
and the conflicting #21 comment. A reviewed policy governs supported source,
layout, applicability, integrity, provenance, compatibility and runtime gates.
New base acts, unexplained logical changes, licence changes, unsupported layouts,
ambiguous applicability and legal/source disagreement stop for investigation.
Parser, schema, application, infrastructure and promotion-policy changes remain
reviewed code changes. No individual approval is needed for a passing routine
candidate; an auditable data PR or change record remains mandatory.

Failed parsing or any other processing/publication/activation gate retains the
last known-good compatible release. Failed post-activation checks restore the
complete previous set. Application-activation checkpoints advance only after
durable verified success, independently of successful watcher capture.

Each failed candidate produces an actionable Telegram notification using the
existing Kuma notification destination, with a separately identified data-update
event. Include bounded source/change/candidate identity, failing stage, stable
error code, allowlisted expected/observed checks, retained or rolled-back release,
and a private diagnostic receipt/workflow link. Do not send arbitrary exception
text, stack traces, source payloads, medical queries, encounter data, credentials,
signed URLs or local paths. Secrets stay in the trusted notification boundary;
ordinary build and pull-request jobs do not receive Telegram or production keys.

The incident and delivery intent must be durable before sending. Retry delivery
with bounded backoff, deduplicate by candidate and failure identity, and report
delivery failure separately; notification failure never changes activation
success/failure or loses the incident. Distinct failed candidates need alerts
even when a Kuma monitor is already down. Watcher pushes carry only `completed`
or a fixed `failed: <category>` message (2026-10-20), since 2026-12-15 (#425)
a bounded `<phase> failed: <step> <error class>, attempt <n>/<max>` reason built
from fixed labels, which names the failed capture step and class but does not
satisfy this detailed per-candidate alert contract. #21 owns implementation and actual Telegram delivery evidence.
No unattended processing or notification integration is enabled by this record.

### Validation-Stage Scope And Deferred Automation (2026-10-06)

The owner reprioritized practitioner value over unattended-release infrastructure.
Merge the useful completed subset of #140: pinned S3 materialization for the
existing builder, scoped acceptance repairs and Chromium test-startup reliability.
Preserve the rest on its branch and defer it in #141, rather than merge unused
release-authority, OCI overlay, processing-journal and signing prototypes.

The 2026-10-05 automatic-activation contract above remains the safety contract
if automation resumes, not a validation-stage delivery prerequisite. Validation
continues through the reviewed update process with exact artifacts, source and
privacy checks, compatible last-good rollback and explicit operator actions.
Next work is #126 and #25/#42 practitioner relevance and complete workflow-speed
validation; #34-#36 grouper work follows its encounter and legal-binding gates.
Keep dictionary and embedding experiments separate with unchanged gold sets.
#19 and #21 are not closed as delivered by this split; #41 remains independent.

### Unattended Data Activation Resumed (2026-10-20)

The owner prioritized unattended operation, meeting the #141 re-entry gate. A
new source file that parses and passes every activation criterion reaches users
without manual work; the owner intervenes only when a file fails under the
current setup, while the last good release keeps serving. The 2026-10-05
contract above is the safety contract. Owner choices:

- Processing and activation run on the Mikr.us host, in a processor container
  separate from the watcher, with its own read-only R2 key. The watcher never
  gains activation authority and no host deploy key enters GitHub.
- ICD-10 (RSK `00CD10`) and ICD-9 (CZS) activate first. JGP and grouper data
  from BAW zarządzenia follow after shadow evidence, under the same criteria.
  Retroactive amendments always go to the owner.
- Data-only activation does not wait for #41. Data bundles activate with R2
  `deployment-receipts/` and the existing checksums; code images stay
  owner-deployed and #41 still governs them.

Delivery is phased: failure categories in watcher pushes, then a shadow
candidate builder that evaluates and reports without activating, then
activation. A new terminology release is added beside the previous one, which
closes at the new validity start, so earlier service dates keep their release.
Licence approval is per source class: the reviewed policy file pins the
publisher's licence statement, and a reworded statement goes to the owner.
Users get the latest release unless a question carries a date; a dated
question uses the release in force on that day (owner, 2026-10-21). Releases
of one system starting on the same Polish day resolve to the latest, by
validity instant, source creation, fetch time and release identity, and every
surface uses that one rule (owner, 2026-10-25, #235; it supersedes treating
them as ambiguous). A CZS
ICD-9 generation governs from its earliest changed procedure date, never later
than its publication day, with backdating bounded by the policy (92
days, owner-confirmed 2026-10-21; raised to 366 days on 2026-11-14, #359,
after generation 94 added codes 316 days back). For phase C (owner, 2026-10-21) the
processor's R2 key is read-write and also writes the receipts, activation
outcomes use a second `data-activation` Kuma monitor, the live bundle's
manifest is authoritative (a reviewed release may not drop a live release),
and activation is enabled per source class through a host allowlist that
starts empty. A failed start is retried once. Criteria and phases are recorded in
[#141](https://github.com/krzysztofbury/minos-health/issues/141#issuecomment-6298146114).

The owner already applied the custom GitHub OIDC subject template. Hosted
non-AWS [attempt 2](https://github.com/krzysztofbury/minos-health/actions/runs/37372958134/attempts/2)
passed, proving observed claim shape only. It neither repairs the old archive-reader
IAM trust nor establishes cryptographically verified provenance or activation.
Do not silently roll back this change or provision IAM/KMS/signer/host services.
Future live changes still require exact reviewed plans.

### Ceiling On Changed Preferred Titles (#361, 2026-12-15)

Titles are what search returns, so a terminology release that keeps every code
but rewrites its preferred titles changes every answer. Candidate evaluation
therefore bounds, next to removed codes and the concept count change, the
kept codes whose preferred title changed: more than
`max_changed_preferred_description_ratio` times the previous release's code
count refuses the release as `regression/changed_preferred_descriptions_exceed_bound`,
and the `data-update` monitor goes down with it. The ratio lives in each
automatic activation policy; its value is derived from historical generations
(owner decision 2026-11-15).

Every release pair Minos has archived, counted with the evaluator's own query
(lookup code to its smallest preferred description):

| Pair | Previous codes | Added | Removed | Changed titles | Ratio |
| --- | ---: | ---: | ---: | ---: | ---: |
| RSK ICD-10 `013` to `015` | 12,371 | 2 | 0 | 2 | 0.016% |
| CZS ICD-9 generation 93 to 94 | 10,179 | 2 | 0 | 3 | 0.029% |

RSK's 2026-09-22 re-export of `013` parses identically to the pin (#184), so
it changes no title. The largest observed ratio is 0.03%. Both policies set the ceiling to 0.01
(1%), the same as the removed-code bound: about 124 ICD-10 or 102 ICD-9 titles,
over 30 times the largest observed change, while a rewrite of more than one
title in a hundred goes to the owner. A refusal keeps the live release serving,
so a ceiling that turns out too tight costs an owner review, not an outage.
Raise it only from a new observed pair. The gold-set check stays separate and
is not the guard for titles.

### Public MCP Server For Agents (#216, 2026-10-22)

The owner asked for an MCP server so agents and LLMs can do what the site
does: anonymous with a rate limit, everything in v1, MCP Python SDK 2.x, and a
documentation page. Owner choices: the Gruper is in v1; patient data needs no
detection beyond the structured input (the stay has no name, PESEL or address
field, nothing is stored, logs carry no arguments, and what a user sends
through their own LLM provider is between them); load is accepted until
traffic shows otherwise.

- `POST /mcp`: stateless Streamable HTTP with JSON answers, served by the
  reference API process. Twelve read-only tools call the site's own HTTP API in
  process, so validation, `busy`, bounds and data match the pages: search,
  code detail, classification browsing, WHO ICD-10/ICD-11 rows, JGP groups,
  lists, catalog sections and two-date comparison, case dictionaries, the
  Gruper (summary by default, `detail="trace"` for routing traces) and source
  status. Two resources and two prompts guide a coding workflow.
- Contract from librus-mcp: typed outputs, closed error codes without input
  echo, `LIMIT` above 256 KiB instead of a cut, titles stripped from schemas
  (catalog 17.5 KiB), same JSON in text and structured content.
- Free like the site: RSK ICD-10 is non-commercial and must not back a paid
  feature. Every result carries the notice and its release.
- The edge allows 60 requests per minute per client (`CF-Connecting-IP`,
  burst 30); deployment verification lists the tools and runs one search.
- `/dla-agentow` is generated from `tools/list`, in Polish with the English
  tool reference agents see; a test validates its examples against the schemas.
- Measured on the live bundle: API anonymous memory 271 MiB with MCP (245
  without), under the 512 MiB limit.

### Daily MCP Usage Counts (#463, 2026-12-22)

The owner wants to know whether the public MCP server is used, without tracking
who uses it.

- Stored: day (Europe/Warsaw), registered tool name, calls and errors, plus one
  row for opening handshakes. Never arguments, answers, addresses, user agents
  or client names. A name that is not a Minos tool is caller text, so it counts
  as `(unknown)`.
- One small SQLite file in a host directory mounted into the live API colour.
  The container log was rejected because retiring a colour deletes it, and the
  watcher control database because the API must not reach it.
- Counts wait in memory for up to 30 seconds, so a call never waits for the
  disk. A killed process may lose that much; usage figures tolerate it.
- Read only through `minos mcp-usage` on the host; no public page or route.

### Tunnel-Only cloudflared Releases (#270, 2026-10-27)

Cloudflare asked every tunnel operator to run `cloudflared` 2026.10.2 or later
(eMudhra intermediates with weak keys); production ran 2026.9.1, unnoticed
because Dependabot reads neither the Jinja Compose template, the playbook nor
the CI step that pin it. Validation deployments keep the tunnel unchanged and
the maintenance playbook never runs over them, so the owner chose a bounded
release over a hand-run upgrade or a temporary second replica.

- `deploy_tunnel` mirrors `deploy_watcher`: the digest must be the pin on
  remote `main`, staging verifies the binary offline, activation changes only
  the `cloudflared` image and service and restores it on failure.
- One tunnel instance means a short public outage during the restart,
  accepted for the validation site; a replica stays possible if that changes.
- A test keeps every `cloudflared` pin equal; the origins are plain HTTP, so
  the stricter trust store cannot reject them.
- Follow-up (#273): `packaging/runtime-pins/Dockerfile` gives Dependabot a
  tagged `cloudflared` pin that every other pin must equal, and a Docker
  Compose smoke in CI exercises recovery and rollback with a stand-in image.
  Uptime Kuma joined it in #274, below.

### Uptime Kuma Releases (#274, 2026-10-28)

Production pinned Uptime Kuma 2.5.5 while 2.5.7 (Node.js that rejects the
leaked eMudhra intermediate, as in #270) and 2.5.8 (an admin-only RCE,
GHSA-v2p3-6f5h-6hhf) were out. Nothing could ship them: Dependabot could not
track the pin, and Ansible refuses any image change over preserved Kuma data.

- `deploy_kuma` follows `deploy_tunnel` (pin on remote `main`, offline
  staging checks, one service replaced, every other container unchanged) and
  adds the data step. Activation stops Kuma, copies the whole stopped
  `/app/data` into its stage directory and rewrites the image marker. Automatic
  recovery and rollback put that copy back before the previous image starts,
  because an older Kuma cannot be trusted to read data a newer one migrated.
  Rollback discards what Kuma wrote after activation; the replaced directory
  stays in the stage directory for inspection.
- The pins move from the `linux/amd64` manifest digest to the multi-arch index
  digest that Dependabot tracks, with Compose still selecting `linux/amd64`.
  The marker rewrite is the one place the reference may change, so the switch
  happens with the first release. `packaging/runtime-pins/Dockerfile` names the
  tagged pin and a test requires every other pin to equal it.
- A CI smoke runs the release against real Kuma images on real SQLite data,
  including a candidate that writes to the data and never becomes healthy.

### MCP Registry Listing (#264, 2026-10-27)

The owner asked to list the public MCP server in the official MCP Registry,
like librus-mcp, and chose the domain namespace.

- Remote only: `server.json` names `https://minoshealth.pl/mcp` and no package.
  Minos answers from the licensed reference bundle on its own host, so there is
  no PyPI package, image or bundle to list, unlike librus-mcp.
- Name `pl.minoshealth/mcp`, proven by an Ed25519 key in the apex TXT record.
  The registry recommends a domain namespace for a remote on that domain and
  binds each remote URL to one name, so the choice is permanent. GitHub OIDC
  (`io.github.krzysztofbury/...`) would have needed no key but names an account
  rather than the service.
- The owner publishes by hand when `server.json` changes; the registry holds
  only metadata, so publishes are rare and the signing key stays in the
  password manager instead of CI secrets. CI validates the file with a
  Sigstore-verified `mcp-publisher`.
- Listing version 1.0.0 is also the MCP `serverInfo` version, which was `1`.
- Every tool gains a `title`, shown by registry clients and on `/dla-agentow`.
  Parameter descriptions stay out of input schemas until measured against the
  compact catalog bound above.
- Listing 1.1.0 (#266): every tool parameter has a one-line description, which
  grows `tools/list` from 18.1 to 20.1 KiB, under the 32 KiB test bound. The
  listing and `serverInfo` name a 512x512 PNG icon rendered from the favicon at
  `/icon-512.png`; registry clients must support PNG, SVG only optionally. The
  owner republishes after the deployment that serves the icon.
- Tool descriptions (#268) follow what Glama's tool definition quality score
  rewards, as measured on librus-mcp (3.1 to 4.1/5 over 31 tools): a verb and
  resource first, the sibling to use instead, how one tool's output feeds the
  next call, and behavior beyond the annotations, in 250 to 365 bytes. A test
  requires every description to name an existing sibling. The listing version
  stays 1.1.0, since `server.json` does not change.

### ICD-11 PL Search And WHO Maps (#53, 2026-10-22)

The owner resumed #53, reversing its deferral: ICD-11 is still not an NFZ
settlement input, but the Polish translation and the WHO ICD-10/ICD-11 tables
help coders prepare for it. RSK `99ICD1` (ICD-11 PL, resource version 002)
publishes the MMS 2026-01 export and three map workbooks. Terms come from the
RSK description and the WHO translation agreement with the Ministry of Health
(TR/24/013) and the WHO ICD-11 licence: the translation is CC BY-ND 4.0,
pre-released for consultation, not made by WHO, with the English version
binding; software may incorporate ICD-11 if every item keeps its code, title
and WHO URI with attribution and no adaptation.

- Search covers titles, inclusions and index terms, reproduced word for word.
  Definitions and exclusions are shown, not searched. ICD-11 stays out of the
  project synonym mechanism; Minos adds no ICD-11 text.
- The ICD-11 search filter starts unselected (owner); every ICD-11 page and
  the dictionary carry the pre-released, not-in-force and not-for-NFZ notice,
  the WHO disclaimer, citation and URI.
- The maps are WHO's own ICD-10/ICD-11 tables, published by CeZ in the RSK
  `99ICD1` resource. Minos republishes them verbatim, row for row with their
  source row numbers, no match type and no filled gaps, attributed to WHO and
  RSK. Clause 1.2.4 of the WHO licence requires a separate agreement for
  producing mappings or crosswalks; Minos produces none, so the clause does
  not apply, and Minos never presents the tables as its own. Official
  adoption of ICD-11 in Poland would not change these terms. ICD-10 pages show the
  10-to-11 rows, ICD-11 pages the 11-to-10 rows; the tables' ICD-10 side is WHO
  2019, not the Polish 2008 edition.
- The RSK watcher keeps `99ICD1` metadata-only. The four files were downloaded
  once with the owner's approval and go to R2 with the operator key. The
  processor reports `manual icd11 <version>` on `data-update` while a current
  `99ICD1` XML or map file (RSK file UUID and size) is not pinned live. ICD-11
  is not activated automatically; WHO releases yearly.
- Measured on the live dataset (workstation, 2026-10-22): the database grows
  from 425 to 676 MiB of the 1 GiB bound, a build takes 148 s with 187 MiB
  peak memory, and API anonymous memory stays at 245 MiB (242 without
  ICD-11). Terminology history now has about 350 MiB of headroom.
- Search ranks ICD-11 extension codes (chapter X, every code starting with X,
  17,159 concepts) after all stem codes in each match stage, because WHO does
  not allow them alone; they stay findable and an exact code lookup is
  unchanged. ICD-10's own X00-X59 codes are not affected (owner, 2026-10-22).
- ICD-11 blocks and windows are tree levels: titled containers are listed and
  expanded like codes, while untitled containers (all of ICD-10's) stay
  flattened. No listing then exceeds 299 entries, where flattening put up to
  2,767 codes under chapter X; a code page lists a block's members under its
  title, since a block has no code and no page.

### Frontend

Frontend source lives under `apps/web`. The first webpage may remain static
HTML, CSS, and JavaScript with no frontend build framework. Its immutable output
is embedded in a separate unprivileged edge image. Docker Compose serves that
image locally and on Mikr.us, proxies API paths to the private API container,
and exposes the shared origin only through Cloudflare Tunnel. The later
installable PWA adds a service worker, local SQLite through WASM and browser
storage, and one-way dataset-release synchronization. The `v0.0.2` encounter
builder and trace visualization may justify introducing a frontend toolchain
before the offline phase.

## Artifact And Release

### Owner-Approved Public Validation (2026-10-01)

The owner explicitly approved a bounded public ICD-9 website/API validation
deployment after #16 rather than treating it as a commercial product release.
This exception retains exact image/dataset identities, rollback, query privacy,
source attribution and measured runtime limits. It neither claims legal/brand
clearance nor completes the independently signed product release gate. Medical
queries use POST bodies, not URLs. Raw private-archive routes remain closed;
official NFZ download links remain available. See
[the validation contract](../validation/reference-web-rollout.md) for the narrow
scope and the maintenance-playbook limitation.

One `linux/amd64` API image, one edge image containing the checksummed static
web bundle, and one watcher image are the runtime artifacts. Docker Compose runs
the complete set locally and on the dedicated Mikr.us `3.0` host.

Private GHCR is canonical. Images are built on `main`, tagged by commit, and
addressed by digest. A build attestation binds the digest to its source commit
and workflow identity; the web bundle has equivalent commit-bound checksum
provenance. A mandatory signed `v*` tag promotes the verified artifacts; it does
not rebuild. Deployment pulls an exact compatible digest set from private GHCR,
verifies it through the public Cloudflare hostname, and restores the complete
previous set on failure. Prebuilt standalone CLI and data artifacts follow the
same promotion rule.

Mutable `latest` deployment and Watchtower-style production promotion are
rejected. Helm is rejected because there is no Kubernetes deployment.

## Production Hosting

### Sole Production Runtime: Mikr.us 3.0

Mikr.us `3.0` is the sole production runtime for `v0.0.1`. The dedicated host
runs Cloudflare Tunnel, edge, API, and watcher containers through Compose.
Ansible owns reproducible host configuration, a restricted token pulls exact
private GHCR digests, and no application port is published publicly.

This accepts host patching and recovery responsibility in exchange for one
small fixed annual cost and a much simpler system than separate Lambda,
CloudFront, ECR, S3 frontend, and watcher-control services. The host is not a
backup: mutable control SQLite is backed up consistently to R2, raw bytes are
stored directly in R2, and a complete empty-host recovery drill is required
before release; it has not run yet (#49, see operations.md).

A managed application runtime can be reconsidered only if measured
availability, capacity, or operational burden exceeds recorded limits.

### Object Storage On Cloudflare R2 (#200, 2026-10-19)

The owner moved the archive from AWS S3 to one EU-jurisdiction Cloudflare R2
bucket and retired Minos's AWS account resources. Five Terraform stacks, several
IAM roles and permission boundaries, an unused GitHub OIDC role, SNS, a budget
and a state bucket carried a 1.31 GB archive; Cloudflare already ran DNS, the
tunnel and the edge. This supersedes the AWS parts of this document.

Integrity no longer rests on S3 versions, which R2 does not have:

- keys embed the SHA-256 of their bytes, as they already did on S3;
- writes are create-once (`If-None-Match: *`, atomic on R2) and carry
  `x-amz-checksum-sha256`; a wrong checksum is refused;
- bucket lock rules refuse overwrites and deletes: 365 days for `blobs/` and
  daily, weekly and monthly recovery images, 30 days for run images, which a
  31-day lifecycle rule then expires;
- every read verifies SHA-256 and size; a recovery download is pinned with
  `If-Match` on the ETag that HEAD verified.

R2 `CopyObject` ignores `If-None-Match` and drops the checksum, so the trusted
recovery copy is a pinned, verified download plus a create-once upload. R2
answers `501` to `x-amz-expected-bucket-owner`, so the account is pinned by the
endpoint instead: configuration accepts only an R2 account S3 endpoint. Tokens
are bucket-scoped read/write: the bucket lock, not the token, provides the
no-delete guarantee that the AWS put-only policy gave. CI holds no object-store
credential. The capability evidence is in #200.

### dane.gov.pl Through A Cloudflare Worker (#349, 2026-11-13)

`dane.gov.pl` has answered only Polish source addresses since 2026-11-10
(#344), and the Mikr.us host leaves through a Finnish one. The NFZ watcher
reads the one dataset 2581 listing through `minos-dane-gov`, a Cloudflare
Worker that the host's traffic reached in Warsaw. A Worker with a shared key
and a fixed upstream URL was chosen over a Polish VPS (a host to run for one
monthly listing), a WARP SOCKS container (it exits near the Finnish client)
and dropping the listing (no automatic detection of a new month).

- The Worker answers only the dataset 2581 listing, its bounded pages
  (`page=1..20`, #369) and the exact address pattern of its monthly report files
  (#365); every upstream URL is on `api.dane.gov.pl` and none carries caller input
  beyond that pattern.
- Cloudflare does not guarantee where it runs. Outside its `ALLOWED_COLOS`
  allowlist (`WAW,HEL`, expanded from `WAW` on 2026-12-08 after Cloudflare
  routed the host to `HEL` and `dane.gov.pl` answered from Finland) it answers
  503, which the watcher treats as the #345 outage with its 7-day grace, and
  every answer reports the location in `x-minos-colo`.
- The watcher's direct mode keeps its anonymous checks. The proxied mode sends
  only the canonical listing request, and only to the configured origin with
  the key. Evidence keeps the canonical `dane.gov.pl` source URL and records
  the Worker's location, never its host.
- The key is a host-managed secret file, like the R2 key; `deploy_watcher`
  installs it on the live host because the Ansible playbook does not run over
  the live deployment.

### NFZ Pages Compare By Content, Kept In Observations (#346, 2026-12-24)

The NFZ watcher compares the article of a page, not its bytes. The last known
content of each page lives in the metadata of the observation that recorded it,
and the source cursor keeps the page digests it always had.

- A content digest in the cursor was rejected: an older watcher refuses a cursor
  it does not know, and after a committed run a rollback must work on the current
  database. Now both versions read the same database in either order.
- Content is written only when it differs from the last record, so the newest
  record of a page is what the page last said, however long ago.
- The text stays in the control database, bounded per page and per run, because
  the watcher can write to the R2 archive but not read it back.
- The first run cannot tell a real edit from a template change in a page whose
  bytes differ. It names those pages in one incident instead of passing them as
  unchanged.

### An HTML Page Is A Refusal, Not A Format Change (#510, 2026-12-24)

RSK blocks foreign addresses with an HTML page under status 200. The watcher
gives that page its own failure class, `source_refused`, and retries the run,
because the page says nothing about the format of the data.

- Only HTML counts as a refusal. Any other unexpected type, size or shape is
  still source drift, and no page is ever archived or read as an empty catalog.
- A page in place of a product file is recognised before its length is compared
  with the metadata; otherwise it would read as a changed file.
- The public status file writes the class as `connection_refused`: a deployed API
  refuses the whole file when it names a class it does not know, and the watcher
  is released separately.
- The NFZ run tolerates an unreachable RSK for the same 7 days as
  `dane.gov.pl`, because only the ICD-9 cross-check needs it. The incident does not
  mark the RSK publisher failing on `/zrodla`; the RSK watcher's own run does.

### RSK Through A Worker Placed In Warsaw (#510, 2026-12-24)

The RSK watcher and the ICD-9 cross-check of the NFZ watcher read RSK through
`minos-rsk`, a second Worker beside the one for `dane.gov.pl`.

- It is a separate Worker with its own key, so a change or a leaked key of one
  source does not touch the other. It answers three path shapes on a constant
  host, checks the key first, and accepts no query.
- `dane.gov.pl` answers from Helsinki, RSK does not, so the Worker is placed near
  a cloud region in Warsaw (`gcp:europe-central2`) wherever the caller enters.
- The watcher, not the Worker, checks the place. Inside a placed Worker
  `request.cf.colo` names the entry point, and Cloudflare adds the real place to
  the answer afterwards, as `cf-placement`. The watcher refuses an answer from
  any place but `WAW`, or without the header, before it reads the body. That is a
  retryable failure, which the NFZ run tolerates like any RSK outage.
- The Worker relays a file as a stream and sets no size limit of its own. The
  watcher stops at its own limits, and closing the connection ends the call.
- The placements of a run are recorded on its `rsk_catalog` observation. The
  public projection, in the running image too, refuses a new key on the
  `rsk_basic_info` and `rsk_product` observations, so a rollback would break.

## Infrastructure Ownership

- The Cloudflare dashboard and API own the zones, tunnel routing and the R2
  bucket with its lock and lifecycle rules; changes are owner-approved and
  recorded in issues. Minos keeps no Terraform state.
- Ansible owns the Mikr.us host configuration.
- Docker Compose owns local and Mikr.us process topology.
- GitHub-hosted Actions own tests, builds, scans, attestations, and GHCR
  publication. They do not run production schedules or use the host Docker
  socket.
- APScheduler in the watcher container owns runtime dispatch; SQLite owns its
  durable configuration and status.
- A registrar remains responsible only for domain registration and delegation.

## Privacy And Observability

Raw medical search queries and encounter payloads are prohibited in logs and
analytics. Grouping is stateless: inputs are evaluated in memory and
discarded. Structured events use route templates, request IDs, status classes,
timings, result counts, and dataset versions. Any future query analytics
require a separate privacy design and accepted decision.

The public site sends to Plausible directly, not through a tag manager, from
every public page (#459) for sanitized pageviews and the tracker's related aggregate
engagement duration and scroll-depth measurements. The accepted configuration uses no cookies, local
storage, persistent identifiers, advertising, user IDs, medical values, or
custom event properties. No URL sent to a server may carry a medical query.
The home search keeps its state in the URL fragment (#403, owner decision of
2026-12-11), which browsers never send in requests or referrers and the
analytics transform drops, so a copied link reproduces a search without the
query reaching a server; the query is then in the address bar, the browser
history and every copy of the link. Automatic
form, download, and outbound-link tracking remain disabled; any custom event
requires a documented property allowlist and privacy review. The only custom
events are the seven of the opinion box below; none has a property.

The tracker is a fixed copy served from our own site (#473). Plausible's
published package `@plausible-analytics/tracker` is vendored unchanged, and
`scripts/build_catalog_assets.py` checks its SHA-256 and joins it with our rules
from `apps/web/plausible-init.js` into the served `/plausible-init.js`, an ES
module. `script-src` allows only our own site, so an outside script cannot run
on the pages where encounter facts are typed; `connect-src` still allows the
events. The copy is not updated on a schedule: the
[vendor README](../../apps/web/vendor/README.md) says when and how.

`plausible-init.js` records the canonical path the server wrote into the page,
never the typed address, and only when it matches the public route allowlist:

- A public code or group page keeps its own path (`/slowniki/icd-10/J18.9`,
  `/jgp/A01`). The code names the page that was opened, not a query.
- Dates, observation identities, list positions and page numbers are dropped,
  so `/jgp/2026-07-01/A01` counts as `/jgp/A01` and a dated code page as its
  code page. Scope, list and comparison pages count as `/jgp/zakres`,
  `/jgp/listy` and `/jgp/porownaj`.
- An address without a page counts as `/404` and a failed read as
  `/unavailable`. Error pages carry these as their canonical path and never
  echo the requested one.
- A path outside the allowlist sends nothing, so a new page family needs a
  route there; `tests/js/plausible.test.mjs` and the site audit list them.
- The referrer is cut to its origin, which tells search engines and linking
  sites apart without their paths or queries.

The opinion box (#462, owner decision of 2026-12-24) is a closed `<details>`
in the footer of every page, and a link under search and grouper results opens
the same box. It is not a pop-up and stores nothing: free text goes only into
the visitor's own e-mail, whose prefilled subject and body never include the
query, the case or the page address. `plausible-init.js` lets through exactly
these events and drops every other name:

- `Opinia: otwarcie`
- `Opinia: rola kodowanie`, `Opinia: rola lekarz`, `Opinia: rola rozliczenia`,
  `Opinia: rola programowanie`, `Opinia: rola inna`
- `Opinia: e-mail`, a use of the e-mail button; whether a message was sent is
  not measurable

Privacy review of these events:

- The answer is the event name, so there are no properties. The address is cut
  to the site section (`/slowniki`, never a code) and there is no referrer.
- A page sends each event at most once per load and keeps no record of it.
- Every event is sent as non-interactive (`interactive: false`), so using the
  box does not change the bounce rate Plausible reports.
- With Do Not Track or Global Privacy Control on, no event is sent. The role
  question is then hidden, as it is when `plausible-init.js` did not load, so
  nobody answers a question whose answer goes nowhere. Pageviews do not change.
- The maintenance edge does not serve `opinion.js`. Its box has the e-mail and
  the address, the same as any page without JavaScript, and sends no events.
- A new event needs an entry here, in the allowlist and in the privacy policy.

Loguru emits allowlisted structured events to stdout for collection by the
active platform. It is not the incident model or an external error tracker.
Watcher and recovery-image failures surface through SQLite incidents inspected
with the detailed read-only
`minos watcher status [SOURCE_ID] [--database PATH] [--json]` command.
Operators correlate that durable status with bounded privacy-safe local
lifecycle output retained by Docker's `local` log driver. The production
commands are:

```sh
docker compose --project-name minos --file /opt/minos/compose.yaml \
  exec --no-TTY watcher /app/.venv/bin/minos watcher status --json
docker compose --project-name minos --file /opt/minos/compose.yaml \
  exec --no-TTY watcher /app/.venv/bin/minos watcher status rsk --json
docker compose --project-name minos --file /opt/minos/compose.yaml \
  logs --since 24h --tail 500 --timestamps watcher
```

`heartbeat_pending` remains the persisted compatibility name for the durable
local finalization phase after recovery-image verification. It is not a
monitoring request. The watcher sends only up or down to Uptime Kuma after a
durable terminal result; a failed monitor request is best-effort and never
blocks or changes watcher completion.

The accepted monitor is self-hosted Uptime Kuma 2.5.13 on the same Mikr.us host,
not a paid external monitoring SaaS. It uses the official MIT `slim-rootless`
image on `linux/amd64`, pinned by its multi-arch digest
`sha256:fcd08ebd043fbd3ab05a5d58d908d64fe72d05afab67aa0616aa7e623c4bd227`,
numeric identity `10003:10003`, no Docker socket, no host port, a private
Compose monitoring network, a separate outbound notification and HTTP monitor
network, and persistent `/app/data` at `/var/lib/minos/uptime-kuma`. The
Cloudflare route defaults off until private setup and access controls are
complete.

`status.minoshealth.pl` publishes coarse service state only. The Kuma login and
administration paths on that host sit behind Cloudflare Access for the owner
(2026-10-20), because the tunnel route covers the whole host; see
[deployment](deployment.md#cloudflare-and-domains). Detailed watcher state
remains private except for the allowlisted per-source status that `/zrodla`
shows (see [Public Source Status](#public-source-status-on-zrodla-427-2026-12-15)),
and issue #54 remains the future private detailed admin portal. Since Kuma shares the host, it cannot detect or notify for a total
Mikr.us host, network, or power outage. This limitation is accepted for now.
Docker logs are bounded locally. CloudWatch is not part of the runtime.
Selection of an external error-reporting service remains open and must pass a
privacy review before receiving events.

Local application secrets live only in ignored `.env` files; local cloud
credentials stay in external profiles or keychains. Production secrets are
host-managed files restricted to root and the pinned numeric UID or GID of only
the required service, then mounted read-only into that container. Recovery
copies stay in the password manager. GitHub stores no object-store credential.
The bucket-scoped R2 watcher key is an explicit external-host secret and never
enters Git, `.env`, GitHub, or an image.

### Public Source Status On /zrodla (#427, 2026-12-15)

The owner reversed the rule that `/zrodla` must not expose operational state
(2026-12-15): the public page shows where each source comes from, how often it
is checked and whether its last check worked, failures included. The data path
(#427 plan, built in #430) keeps the watcher's isolation:

- After every terminal run (success, failure, expiry, reconciliation failure)
  and on startup, the watcher replaces one file,
  `/var/lib/minos/public/status/sources.json`, built from the same control
  state `minos watcher status` reads. It is written atomically (temporary file,
  fsync, rename) with the same owner and mode rules as the provenance
  projections, and it is bounded to 64 KiB. The API and edge keep their
  read-only mounts and never read the control database.
- The file is a derived read model. Writing it is best-effort: a failure logs
  `watcher_status_projection_failed` and never changes a run's result, its
  Uptime Kuma push or the control state. The next terminal run or restart
  rewrites it.
- Public fields are allowlisted: fixed publisher and watcher identifiers from
  the checked-in flow definition (`src/minos/domain/source_flow.py`), the
  results `ok`, `changed`, `failing` and `unknown`, UTC timestamps (last check,
  last success, failing since, last change, next due run), the failed-run count
  and a reason made only of `error_class`, `http_status`, `attempt` and
  `max_attempts`. Hosts (the dane.gov.pl Worker origin included), steps, run
  IDs, URLs, configuration, incident details and upstream text never enter it.
- A failure is attributed to a publisher only through the fixed map from the
  failed step to its publisher, and only for a collection-phase network, HTTP
  or parse failure. Archive, state, runtime, deadline and expiry failures, and
  unknown steps, belong to the watcher node. A publisher failure that a run
  tolerates (`jgp_statistics_unreachable` for dane.gov.pl) marks that publisher
  failing until a later successful run observes its report again. Publishers
  not named by a failure keep their last successful check.
- `status.minoshealth.pl` stays coarse; Uptime Kuma remains the alert channel.
  The live state of the data update and activation processor is not part of
  this projection.

### Public Text Drops "Non-commercial" (#485, 2026-12-22)

The owner decided that the site no longer calls itself "niekomercyjna"
(non-commercial). Pages, `/llms.txt`, the MCP description and `SPEC.md` drop
the word. This changes wording only: source licences, their names and links
(including `CC BY-NC-SA 3.0 IGO` on RSK ICD-10 PL) stay, reference search stays
free, and RSK content still must not back a paid feature. Earlier dated entries
and the manifest notices are unchanged, so an active bundle still shows
"noncommercial" in the source terms on ICD-9 and ICD-10 code pages, JGP group
and list pages, in the API and in MCP answers.

### Source Notes Drop "Noncommercial" (#490, 2026-12-22)

Follow-up to #485: the `license` and `notices` strings in `manifests/policy/`
and `manifests/sources/` no longer call Minos, its search or the owner's
authorization noncommercial. The record of the 2026-10-01 authorization now says
"free public reference search", as the owner stated that day that search stays
free. Notes on NFZ materials still say that the publisher states no licence and
that Minos makes no legal clearance determination. The conditions note names
`CC BY-NC-SA 3.0 IGO` instead of calling the RSK terms noncommercial. The rule
that RSK content must not become a dependency of paid features stays in the
notices. Only wording changes; it is public after a bundle built from these
manifests is released. A test refuses the word in any manifest string.

### History Check And Capacity Warnings (#497, 2026-12-22)

First step of the owner-approved storage plan in #497, on the current bundle
format. An unattended update may not change any content the live bundle serves,
in any table; equal row counts are not proof. The data update monitor warns the
owner once, and then keeps showing it, when the live bundle takes 70% of the
1 GiB size limit, or when the next ICD-9 update or JGP act would exceed the
manifest's 16 sources or 8 JGP catalogs. The owner decided to warn about the
count limits and not to raise them, because each loaded release takes API memory.
No release that the live bundle serves is removed without the owner's decision.

### Terminology Records Shared Between Releases (#497, 2026-12-23)

Second step of the owner-approved storage plan in #497. The bundle stores each
fact of the code lists once, however many releases carry it. Before, every
release was a full copy. Served answers do not change.

- **Records with a first and an ending release.** `release_version` numbers the
  releases of one dictionary and origin from the oldest. A record holds
  `from_version` and `to_version`. A changed fact is an ended record and a new
  one; a fact that returns is a second record. An open end is a large number,
  since a `NULL` would cost every query another test.
- **Identity of a line.** A coded line is its code. An uncoded line is the same
  while its text and everything above it stay the same, and equal lines are told
  apart by their order. A changed note is therefore an ended one and a new one,
  never a guessed match. `node_position` keeps each line's place in each release,
  so public tree addresses do not change.
- **No dates and no deleted flag on a record.** Dates come from the source
  document. `terminology_record` shows them for each record, and
  `terminology_change` lists what a release introduced, changed and ended.
- **Views show each release.** SQLite reads such a view whole when it is on
  the right of a `LEFT JOIN`, so the queries concerned read the records
  themselves. Record ids are internal to one bundle and never appear in an answer.
- **Checked while building.** Each release is read back through the views and
  must equal what its source gave. The build also fails on overlapping records,
  on a release without its reviewed counts and on a search or condition row that
  names a missing line, which no foreign key can cover on a view.

Search rows are shared too, and so are the texts, code lists and memberships of
the JGP acts, as described next.

### Search Rows Shared Between Releases (#497, 2026-12-23)

Third step of the same plan. The bundle stores each searchable text, and the
words found in it, once for all releases of a dictionary.

- **A search document lives as long as its record.** It is one title, note or
  English text of `description_record`, `node_record` or `attribute_record`, with
  the same `from_version` and `to_version`. A word is one row for each life its
  texts have (`search_word_record`), so its texts need no release of their own
  (`search_token_record`). `covered_to` marks a row whose word an earlier row
  already shows, so a list of words has no repeats.
- **A search costs what the texts of its release cost.** It tests the release once,
  on the word it starts from, and seeks only lives that exist: those of the word,
  or those of the dictionary (`search_life`) when it reads all texts. An unchanged
  release adds none. Changed lines add a few steps for each life they create,
  because one word's texts are then in several rows. Two earlier versions were
  worse: testing the release on every row cost up to 1.6 times as much, and
  seeking each word once per pair of releases made the middle one of eight equal
  releases about 1.4 times as dear.
- **What added releases cost, measured.** The real ICD-10 `015` and the ICD-11
  release were each placed fifth among nine, once with equal copies and once with
  150 (ICD-10) or 300 (ICD-11) other titles renamed in each. In 16,484 searches
  none was refused, cut short or answered worse than on full copies. For searches of
  100,000 operations or more, the median cost against full copies was 0.99 for ICD-10
  and 0.90 (equal) or 0.91 (renamed) for ICD-11; the 99th percentile was 1.05 and
  1.01 with equal copies, 1.08 and 1.02 with renamed titles.
  `test_a_statement_costs_the_same_beside_seven_other_releases` holds each
  statement to its cost without them.
- **Folded forms have two orders.** A search finds a form by word, and checks a
  further word of the query by the life of the text at hand. One key for both cost
  either every text a walk through all lives of a common word, or every search a
  walk through all lives of the dictionary. The second index takes about 4 MiB.
- **A coded line owns itself.** Only the coded lines above an uncoded one are
  stored (`search_owner_item`). They hold for every release, because an uncoded
  line is the same line only while everything above it stays the same.
- **Equal ranks follow the source order.** A shared document has one number in all
  releases, so a tie is broken by the line's position and the kind of text.
- **Stored name indexes name shared documents.** Their numbers do not ascend in a
  release that moved its lines. At startup the lowest and the highest number must
  belong to the dictionary. The build and the history check compare each number with
  the text it names.
- **The build refuses** a search row whose life, text, owner or word disagrees
  with the record it comes from, a list of lives that differs from those of the
  texts, and a release that lost a searchable text.
- **What a view leaves out is checked by the build.** The history check reads
  records through the views, and some views do not show every record. The lists of words and word forms show only the first of several
  records of a word, so the build refuses a word whose records hold different
  lemma or folded forms. The terminology views show a record only where its line
  has a position, so the build also refuses a record in force in a release that
  does not hold its line, one that starts or ends at a version no release has,
  a line placed in a release of another dictionary, and a relation between lines
  of two dictionaries.

### JGP Memberships And Lists Shared Between Acts (#497, 2026-12-23)

Fourth step of the same plan. The bundle stores a JGP membership, a code list and an
evidence text once for all acts. Every grouping, group page, comparison and JGP
search answer stays the same.

- **A membership is a record with a first and an ending act.** It says that a group
  lists a code (`jgp_member_record`), directly or through a general list.
  `jgp_membership` shows it with the publication and start dates of both acts, read
  from the acts and not repeated on the row. A code that leaves a list and returns
  has two records. A service on 2026-07-10 did not have A37.0 in group DL01 as known
  on 2026-07-15, but has it as known from 2026-07-23, when act 74 was published.
- **A list is its codes.** A list keeps each code by its distance from the list's
  marker row (`list_content`), so a line added above moves no code, and two equal
  lists of any acts are one content. The real bundle has 1,063 contents for 2,993
  lists.
- **Conditions stay one copy per act**, as do selectors, groups, correspondence,
  catalogs and modifiers. Only their key is shorter: the number of the sheet instead
  of two texts. They hold row numbers of their own act, so a shared copy would need
  a second numbering, for tables that take under 10 MiB together.
- **Acts are numbered on their sheet, not in `release_version`.** That table numbers
  releases of the code lists. `characteristics_sheet` numbers the acts of attachment
  1a and of 1ae apart, since the first act had no 1ae.
- **Importers did not change.** An act is imported into temporary tables that have
  the names of the views, checked as before and then moved into the records. The
  build refuses an act that its views do not show exactly as it was read.
- **Memberships are derived for all acts at once**, from the stored conditions, in
  `queries/act_memberships.sql`. The build derives them again before it finishes and
  refuses any other set of records, counts, lives or procedure sets, as well as a
  list or text no act uses, a list without codes and acts numbered out of order.
- **A read costs what its own act costs.** It seeks only the lives that exist
  (`jgp_life`), at most 20 for one of eight acts. Procedures that share
  groups with a diagnosis start from the group instead
  (`queries/jgp_shared_procedures.sql`): each group of an act names its set
  of procedures (`group_procedure_record`), and equal sets are stored once
  (`group_procedure_set`). An index of memberships by group would also step over
  every code that an earlier act ended.
  `test_a_read_costs_the_same_beside_seven_other_acts` holds this for eight acts,
  equal, with a longer list in each, or with most procedures replaced in each.
- **`jgp_change` lists what an act introduced, changed and ended**: groups, by the
  text of their conditions, lists, by their codes and marks, and memberships.

### Statistics, The ICD-11 Map And Names Under Short Keys (#497, 2026-12-23)

Fifth step of the same plan, for what was left. Every answer stays the
same. The database takes 167 MiB instead of 232, and the prototype of the plan took
194. Of those 26 MiB, statistics are 2 and map titles stored once about 5. The rest is
probably in the JGP acts: the plan estimated 8 to 12 MiB for each new act, and the
stand-in adds 3.8. The prototype's sizes by table were not published to confirm it.

- **A monthly figure names its report, hospital level and section by number.** The
  month is stored as its distance from the month of the report, because that is how
  the source gives it. A report is still one full copy: NFZ may revise any figure in
  it, and one more report adds 0.3 MiB.
- **A map row names its two codes by number.** Each code is stored once with its
  title, as the map itself prints them. A lookup starts from the tables of the map in
  use, so it has its own text in `queries/map_from_icd10.sql` and
  `map_from_icd11.sql`.
- **A name is stored where its line does not hold it.** A preferred name is the text
  of its line (`node_record`) and a translation is its `EN` attribute, so
  `description_text` reads them there. Only an alternate name keeps its own text. The
  build refuses a name whose line or attribute changes, ends or is missing during the
  life of the name, and an import whose name is not the text of its line.
- **A search text keeps no list of its words.** `search_token_record` already holds
  them, and the full-text index reads them through `search_document_words`. The folded
  form is stored only where it differs from the normalized text. The build works both
  out again for every text and refuses a difference.
- **Texts of a line are found by line and first release.** With the line alone in the
  index, a line renamed in every release cost each of them a step over the names of
  the others. `test_names_cost_the_same_beside_seven_other_releases` holds this.
- **The finished file is packed.** Rows arrive in an order that leaves pages half
  empty. The build writes a packed copy (`VACUUM INTO`), checks it and puts it
  in place of the first file, so it needs free disk for both for a moment.
- **Left as they are:** the search rows of NFZ workbook names (about 3 MiB), which
  are the only copy of the normalized form; four small tables with text keys (0.7 MiB
  together); and `search_document_record_exact`, which two search stages read. Every
  index that is left is used by the API, the build or the processor.

### The Way Back Through Data Updates (#497, 2026-12-24)

Sixth step of the same plan: what a cleanup on the host keeps.

- **A merge changes nothing that is live.** An unattended update copies the manifest
  of the live bundle. The API image does not carry the source manifests.
- **A cleanup keeps code releases, not steps.** `prune --keep 1` counted every step
  back, and the processor runs it after each data update. The first update after a
  release therefore deleted the bundle and images of the release before, and a
  rollback could only undo the update. Now it keeps the way back through all data
  updates to the release before the last code release. Keeping only that last target
  was not enough: a rollback goes back one step at a time and needs each bundle.
- **What it costs.** Each data update keeps its bundle until the cleanup after the
  next code release, about 170 MiB each. The 4 GiB floor for free disk is
  unchanged, so a long row of updates without a code release would stop updates and
  report it, not remove a rollback target.

### One Bundle Format (#497, 2026-12-24)

Last step of the same plan. The owner confirmed on 2026-12-24 that the bundle with a
full copy of every release is no longer needed for a rollback, so the code that built,
read and compared it is gone. Reference schema 14 became the only format; since #527 it
is [schema 15](#a-modifier-set-for-each-year-527-2027-01-01), under the same rules.

- **The build has one path.** It applies all 14 migrations to every dataset, and a
  table without data stays empty. The migrations are frozen, `014_shared_records.sql`
  included: a bundle stores their digests, and the live bundle must still open. A
  change of format is a new migration.
- **Three manifest fields no longer choose anything.** `record_storage`, `name_index`
  and `search_profile` are part of the identity of the live dataset, and the module
  that defines them is part of the conditions receipt inside the bundle. Removing them
  would change both, so the same inputs would no longer build the same file. They stay
  as labels. The production API still requires `search_profile`.
- **Refused by number, before anything else is read.** A manifest of schema 2 to 13
  still parses, so the reader can say `reference bundle has schema 13, but this version
  reads only schema 14`. The CLI and `deploy_validation plan` print it, the API logs the
  error class `UnsupportedSchemaError`, and the processor reports `failed: live_schema`,
  apart from `live_bundle` for a manifest it cannot read. A few messages stay general on
  purpose: the JSON answers of `minos group` have a fixed set of codes.
- **The cleanup does not read the format.** `prune` follows the deployment records, so
  an old bundle neither stops it nor stays because of its schema.
- **The way back.** One rollback restores the image before this change with the same
  bundle, since both read schema 14. At the time of this change that image is
  `1a51aace18a680d817f86c0a78e7feee127b5118`. The bundle with full copies and its images
  are no longer on the host: the cleanup of that revision's release removed them on
  2026-12-24. A return to that format needs its old revision, a rebuild from the archive
  and a release of both.
- **Rejected:** removing the fields and rebuilding the bundle (a release of data that
  changes no answer), and keeping a reader for old bundles only to report on them.

### A Modifier Set For Each Year (#527, 2027-01-01)

The catalog of 102/2026 stays in force in 2027, and NFZ publishes MODTAR per year. A
bundle could hold one modifier set per catalog, so 2027 had base points only. The owner
decided on 2027-01-01 to change the bundle format and bind generation 106 for 2027.

- **The key is the catalog and the MODTAR release.** `015_modifier_years.sql` adds the
  MODTAR release to the key of `modifier_binding` and `modifier_binding_window`. Nothing
  else in the format changes. Rejected: the year as the key, which is already a column of
  the MODTAR release and would be stored twice.
- **One set per catalog and year.** The manifest check refuses a second one, so a date
  never has two answers. A newer generation still replaces the older one of its year.
- **The service date picks the set.** An answer names in `sources.tariff_bindings` only
  the sets of the service date's year. 2026 dates keep generation 105.
- **Schema 15 is the only format.** The image reads only 15 and the image before it only
  14, so the image and the bundle move together, forward and back. The order is in the
  [deployment procedure](../validation/validation-deploy.md#release-that-reads-only-schema-15-527).

### Fewer Steps In Search, Grouper, Filters And Menus (#519, 2026-12-24)

The owner's design check, built in one pull request. The rule for each choice was
better defaults, order and wording before hiding anything.

- **Versions come from the live data.** The API writes the footer line on the pages
  it renders. The static pages get it from `/site.js`, which reads
  `/api/v1/releases`; the search and the grouper pass on the answer they already
  load, so they ask once. Until then the line links `/zrodla` and names no version,
  because a missing version is better than an old one.
- **The checked date says what it means.** "Według źródeł sprawdzonych do" read as
  stale beside today's date. The text now says "Zarządzenia NFZ sprawdzone do
  {data}. Nowsze mogą to zmienić."
- **Short texts over complete sentences.** The owner asked for plain, brief Polish.
  "/slowniki" no longer repeats each dictionary's source, which the dictionary's own
  page names, and the footer says "Dane: ..., JGP: sprawdzone do {data}", since
  "stan na" already names the service day.
- **One points format.** `points_pl` drops an empty fraction everywhere, the
  comparison page included, and keeps a real one.
- **The age badge comes from one rule.** `groups_under_18` serves the search and the
  code pages, so both mark the same groups. A group is marked when every way into it
  needs an age below 18, so a group an adult can get (F11F, B31, BU18G) is not. Some
  rows of the children's groups leave the age out, so one such condition is enough
  for a group in NFZ's own sections for children (P and PZ) or with a newborn in its
  title ("Noworodek", "noworodka": N22 and N24 need it). Section N is no such sign,
  because it holds the maternity groups too.
- **An empty search is one line.** Cards that hold no result, suggestion or notice
  are dropped only when every section answered with nothing, so a failure or a day
  not covered is never hidden behind "Brak wyników dla „...”".
- **Enter picks only what is highlighted.** The first Enter highlights the first
  suggestion and a second one picks it. Picking on the first Enter would save one key
  and could put a ward or code in the case that nobody looked at; highlighting on its
  own while typing would do the same to a coder who presses Enter to finish a field.
- **Age orders the wards, it does not filter them.** A ward that contradicts the age
  goes last, even the remembered one, and stays reachable by a longer query or its code.
- **Date fields before their buttons.** Admission, discharge and age come first in the
  Tab order (two presses instead of five) and the calendar and help buttons right
  after them. They keep their Tab stops instead of `tabindex="-1"`, so nobody needs
  to know the ArrowDown shortcut.
- **One search handover.** The header field and the not-found page share one handler
  in `/site.js`, which replaces `/not-found.js`, and use the existing `/#q=` address.
  A field that searched in place on every page would have needed the result code and
  its requests everywhere.
- **The header menu starts at 64rem.** With the search field in the header the five
  links no longer fit beside it below that width, so the menu button takes over there
  instead of at 55rem.
- **The catalog before the diagram.** `/zrodla` opens with its catalog; the diagram
  follows it. A failed check, missing data and the notice stand above with a link to the
  diagram, so a problem is seen earlier than before, not later.
- **One disclosure on a source card.** The card keeps the source, date and status in
  view. Files, checksums and history open with one tap instead of three separate ones.
- **The remembered ward orders the scopes, it does not choose one.** `/jgp` marks and
  lists it first and keeps "Wszystkie zakresy", because a scope chosen for the visitor
  would hide groups without a word.
- **"Słowniki" stays a link with its list under it.** ICD-10, ICD-9 and ICD-11 show on
  hover and on keyboard focus, Escape closes them, and the phone menu lists them openly.
  A button that opens a menu would have added a click for everyone who wants the page
  that compares the dictionaries.
- **A copied result carries its own limits.** "Kopiuj wynik" copies the reasons, both
  dates, every other qualifying group and the reference-result sentence with the code,
  so a group code pasted elsewhere cannot look like a decision. An outdated result is
  refused in words rather than through a disabled button, which would not say why.

### Monthly JGP Reports Without Review (#365, 2026-12-25)

The owner approved a class of updates: an NFZ monthly JGP report that stays
within fixed limits may go live without a review, as ICD-10 and ICD-9 releases do.
The class starts unlisted on the host, so nothing goes live before the owner adds it.

- **Limits as planned, one changed.** They sit in `manifests/policy/jgp-statistics-automatic.json`,
  so a changed limit is a reviewed change of one number.
- **A year earlier means the newest figure held.** The same month a year earlier is
  compared with the following month's report, which restates it, or with the month's own
  report when that one is not held. Allowed: 0.97 to 1.10. The planned 0.97 to 1.03
  against the month's own report could have refused normal reports from February 2027 on,
  because late settlements raised most months of 2026 by more than 2% after their first
  report.
- **36 reports.** The 37th drops the oldest from the site; the archive keeps it.
  The manifest format has the same bound, so this number changes only with it.
- **Up to two name searches may lose their group.** New settlement figures alone
  reorder the groups of a search, and at most two of the reviewed searches that
  expect a group may drop it from the top five in one update. The activation
  message names them. This replaces the plan's limit of none, which would have
  refused two of the 13 past updates. A search that the new bundle answers with an
  error does not count towards the two: it refuses the report.
- **A replaced report is held to the replaced file in every month it reports**: the
  newest, the one before and the same month a year earlier.
- **Only the newest month is replaced automatically.** An older month that NFZ
  replaces waits for the owner.
- **The first report is judged in shadow.** It is published only after the owner
  lists the class on the host.
- **A Telegram message follows each activation.**
- **A reviewed release never loses a live month.** `deploy_validation plan` compares
  each month's SHA-256 with the live bundle and refuses a missing or other file. A
  reviewed replacement stays possible, but only when the release names the month, so
  it cannot happen by a stale manifest. The raw report comes from `dane.gov.pl`, not
  R2, so the workstation needs no archive key.
- **At most two attempts for one report, and none may stop ICD.** The attempt is
  recorded before the judgment starts, so a killed one is reported and counted. ICD
  verdicts are stored before a report is judged, and an ICD release that waits is never
  replaced by a report.
- **The watcher captures the report file, the processor parses it.** The Worker
  streams the file and gets no archive access. The watcher checks the size against
  the listing, hashes what it received and archives create-once.
- **A report never costs the run its orders and notices.** The capture is the last
  step and its failure is an incident, repeated every 7 days, not a failed run. The
  owner still hears of the month through `manual statistics <month>`.
- **The capture time is that of the first copy of those bytes**, so a relisted report
  does not look new.
- **Missing rows are caught by stated table counts and disappeared groups (#534).**
  The parser requires one `ss:Table` per wanted sheet (`Tabela 2`, `Tabela 4`) with a
  plain bounded `ss:ExpandedRowCount` matching the rows read (header rows included),
  and refuses nested worksheets or rows outside a worksheet or table. In automatic
  judgment, group and hospital-level combinations that had stays in the newest month of
  the newest live report (the replaced live file for a same-month replacement, else the
  previous month's report) and vanish from the new report altogether are summed with
  `<5` counted as 1; more than `max_disappeared_group_stays` (50, approved by the owner
  on 2026-12-28, #534; observed 0 to 12 across the 13 past updates) refuses the
  report as `regression/disappeared_groups_exceed_bound`. Single missing figures where
  the group row remains present are not refused, because NFZ's August 2026 report
  omitted July figures on 226 retained group rows while total July stays rose.

### The NFZ Order Instead Of The Review Date (#535, 2026-12-27)

The owner's choice on the issue. "Zarządzenia NFZ sprawdzone do {data}" read
as data two months old, although the order in force was the one Minos used. The site
now names that order, as it names the version of ICD-10 and ICD-9: "JGP: zarządzenie
102/2026" in the footer, and "Według zarządzenia NFZ 102/2026. Nowsze mogą to
zmienić." under results. It replaces the two texts of #519 above.

- **The number comes from the bundle, not from the catalog's act number.** A
  consolidated catalog keeps the base act's number, so the amendment is read from the
  characteristics release of the same text. An original act names itself.
- **An unrecorded order is left out, not guessed.** A consolidated catalog with no
  characteristics naming its amendment has no `order_number`, and the footer and
  note say nothing about JGP.
- **The catalog page says how its two numbers relate.** When the order differs from
  the catalog's act number, the line under the points reads "Zarządzenie 46/2026/DSOZ
  po zmianach 102/2026, świadczenia od 01.07.2026.", so the note below it does not read
  as a second, conflicting order. An original act and an unrecorded order keep the line
  without the addition.
- **The Gruper's copied result names the order once.** With the notice about missing
  modifiers, which names the order and warns about newer ones, the note is left out.
- The `knowledge_as_of` fields and the rules that use them are unchanged.

### Grouping Limits For Four People At Once (#512, 2026-12-29)

The owner asked that four people grouping at once get answers instead of `busy`.
Two limits stood in the way: the refill of 2 cases a second, and a third case
being refused at once whenever two were being evaluated.

- **Six cases a second instead of two, still with a burst of 8.** Chosen from load
  runs in [API load](../validation/api-load.md#grouping-limits-512), at CPU shares on
  both sides of the host's. Four people at the page's pace send 3.6 a second. Four a
  second still refused cases when four users kept going for longer than the burst;
  eight answered no more than six at the host's speed. At a quarter of a workstation
  core the API groups about 11 cases a second with no bucket, so six leave almost half
  of the processor to search and pages.
- **A case waits for a worker instead of being refused at once.** Its upload and the
  wait share three seconds. When four people grouped beside four other users at a
  quarter of a core, 8 of 55 cases were refused with no wait, 4 of 373 with a separate
  one-second wait and none of 108 with this one. The worst case is 6.5 seconds either
  way: three to start, half a second for a database lease and three of evaluation,
  before the edge's seven-second read timeout. A test holds that sum.
- **At most 12 cases in progress.** The bucket used to bound uploads only through its
  rate, at about twelve; at the new rate slow uploads could take 20 of the 24
  requests the API admits. The bound is now explicit and covers a case from its upload
  to its answer, so 12 places stay for everything else.
- **Two evaluations at a time stay.** More threads lowered the total in the owner's
  assessment on the issue, and two of the four database leases stay free for search.
- Still no per-visitor or address state. The Cloudflare rule per address is separate:
  people behind one address share it. It was 10 cases in 10 seconds then and is 30
  since 2026-12-30 (#553 below).

### Several People Behind One Address (#553, 2026-12-29)

A hospital often reaches the internet from one address, so everyone there shares one
Cloudflare limit. Once it is reached, Cloudflare refuses every case from the address
until a 10 s block ends.

- **The page starts a case at most every 2.2 s instead of 1.1 s.** One person sends at
  most 5 in 10 s, so two people fit the limit of 10 in force then and four need 20. The first
  change after a pause is as quick as before; only a change made within 2.2 s of the last
  request waits longer, by at most 1.1 s. To fit four people in 10 the page would have to
  wait 4.4 s, too long for a result that follows the form.
- **A refused page waits for the block to end.** It used to send every edit into the
  block. Now it names the reason and the wait, sends nothing before that, and then sends
  one request if the person clicked or changed something. Requests during a block were
  seen not to extend it, so the wait is the one Cloudflare names in `Retry-After`.
- **Cloudflare allows 30 cases in 10 s per address, by the owner's decision, since
  2026-12-30; before, it was 10.** Four people need 20, and Cloudflare counts loosely, so
  20 would leave no room. 30 is half of the 60 the API accepts in 10 s, so one address
  cannot take it all. At 40, a flood would leave a third. Measured on the live site that
  day, four people at the page's pace were all answered and a flood was refused
  ([API load](../validation/api-load.md#one-address-553)).
- No address or visitor state, no address logs, and no change to grouping answers.

### One Code From One Of Several Lists (#564, 2026-12-30)

Attachment 9 often lets one required code come from several named lists: H13 asks for a
procedure from list H13, "procedury z listy dodatkowej H1 lub H2" and a diagnosis. The
reader stopped at the second list name, so H13 stayed undetermined.

- **One requirement over the joined lists, not two alternatives.** The label asks for one
  more code, wherever it is listed. As a nested `any` it would also stay undetermined
  beside another required procedure, because the evaluator does not decide which nested
  requirement used which code. As one requirement, the rule that two requirements never
  share a code (paragraphs 134 and 143) applies as it is.
- **Read:** list names of the same kind joined by "lub" or "albo", with or without a
  repeated "listy", "z listy", "listy procedur" or "listy dodatkowej", for one code
  (no number, or the number one).
- **Not read, so undetermined as before:** two or more codes from "A lub B" (J01CP),
  because the text does not say whether the lists may be mixed; every code of "A lub B";
  names joined by a comma, "i" or "oraz"; and a choice naming a list that the
  attachment does not contain (F47 in F43E, F43F and PZF08).

### Say Which One Code Is Missing (#566, 2026-12-30)

The owner asked for a hint when one procedure or diagnosis list is all that a group lacks,
without pushing a higher-paid code. This goes beyond the near misses of 2026-10-08, which
never name a code; those stay as they were.

- **Every offered code is proven, none is chosen.** A code is offered only when adding it
  makes the whole group valid, with no other code. Codes are in code order, the hint shows
  no points, and nothing is filled in until the user presses a code.
- **A code may still need a ward or a date, and then the answer says so.** Beside an
  excluded ward, such as intensive care, or a type W product on some days, an added
  procedure stays unresolved until its ward or date is reported. The hint stays, because
  such wards are common in operation stays, and `needs` names what to report; the page says
  it after "Dodaj". It is proven for at least one ward or day of the stay, not for each.
  A procedure that no ward and no day would let count is not offered.
- **Only groups of the reported operation, first three in catalog order.** For M16.1 with
  81.512, 18 groups lack one list, but 16 of them match the diagnosis alone and do not list
  the operation; H13 and H14 remain. In 220 generated stays with an operation,
  214 had three hints or fewer. The limit and `missing_codes_total` count groups: a group
  that a procedure or a secondary diagnosis would each complete is one group with two
  hints, and the page shows them together and says that either is enough.
- **Without an operation, the groups of the diagnosis, and none when more than three
  match.** Generic lists put a common diagnosis in 15 to 40 groups that lack one code, such
  as nerve disorders for osteoarthritis, and any three of them would be arbitrary.
- **No hint for a principal diagnosis**, because a stay already has one and the hint would
  ask to replace it.
- **A hint also shows beside a group that already qualifies.** Hiding it there would keep
  silent about a documented procedure that was left out.
- **Over MCP, parts of a grouping are left out rather than the whole answer (#573).** An MCP
  result carries its value twice, and ordinary stays have 50 to 100 candidate groups, which
  takes `group_case` over its 256 KiB limit; a stay with a hundred diagnoses passes it even
  without traces. Parts go in stages, only as many as needed, the largest first within a stage
  of groups that did not qualify:
  1. code lists of hints longer than ten codes, and the node trace, routing trace, base points
     and warnings of invalid groups;
  2. the same parts of undetermined groups;
  3. the preparation lists: the Gruper's reasons about the stay, its wards, and its diagnoses,
     procedures and products with what the Gruper made of them;
  4. invalid groups as a whole;
  5. those four parts of groups that have a hint or are a near miss;
  6. undetermined groups as a whole;
  7. node and routing traces of qualifying groups ranked below the tenth, then those groups
     as a whole, the lowest-ranked first;
  8. node and routing traces of the ten highest-ranked groups, the lowest-ranked first;
  9. short code lists, then the hints.

  The ten highest-ranked groups are never left out, and with `detail="trace"` neither are
  groups with a hint or a near miss. `summary` shows neither hints nor near misses, so there
  they are left out like any other group. A group that stays keeps its final points. Each part
  left out is counted and whole groups are named by code. `omitted_note` names tools for a
  group and its code lists, not for the preparation lists, which `/api/v1/group` answers
  whole. The bound, the API answer and the page are unchanged. Rejected: a higher limit, which
  an agent pays for in context; dropping every trace at once, which takes away what was asked
  for; and cutting a list short, as a part of it would look like a choice made for the user.
- **A hint names its lists only when they hold every code it offers.** An unmet requirement
  is left out when another one alone already offers all of its codes; of two that offer the
  same codes, the first is kept. When a requirement that is kept writes out bare codes (B31:
  08.34 beside list B31) or uses a list the source does not name, the hint names no list at
  all. Naming the others would claim those codes. The owner decided this on 2026-12-30.

## Open Gates

- Trademark counsel review of Minos; fallback decision if negative.
- DNSSEC and the optional `minos.health` decision.
- Formal Art. 4 legal opinion for commercial use of NFZ-published data.
- `CC BY-NC-SA 3.0 IGO` scope resolution for the RSK ICD-10 dictionary.
- Inspection and fixturing of complete RSK XML, NFZ XLSX, and komunikat DOCX
  structures.
- Launch SLOs, cost budget, and benchmark thresholds.
- Pinned embedded database engine from actual reference-artifact evidence,
  followed by standalone CLI and container search acceptance.
- Grouper correctness validation protocol with real ward cases (before
  `v0.0.2` ships).
