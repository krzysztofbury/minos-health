# Minos Specification

Status: accepted implementation baseline, 2026-08-06; Python architecture and
phased PWA/commercial direction accepted 2026-08-21; security, performance,
testing, and web-hosting direction accepted 2026-09-17; dedicated Mikr.us
hosting and SQLite watcher control plane accepted 2026-09-17; same-host
self-hosted Uptime Kuma monitoring accepted 2026-09-23

## Goal

Minos provides fast, reproducible, explainable access to the data that
determines Polish hospital settlement: medical classifications (`icd10-pl`,
`icd9-pl`) and the NFZ JGP grouping system (group definitions, grouping
conditions, point catalogs, and the grouper algorithm).

The product serves the people who code and settle hospitalizations: coders,
physicians, settlement departments, and consultants. Existing tools are either
HIS-embedded, rate-limited freemium groupers without APIs, or rules
encyclopedias whose optimization answers are sold as manual consulting. Minos
competes on freshness, explainability, API access, and interface quality.

The product reports source data faithfully and computes deterministic results
with visible reasoning. It does not provide medical advice, patient-specific
clinical interpretation, diagnosis, treatment, or clinical ranking. It
supports complete and correct coding of documented care; it must not suggest
coding beyond documentation.

Two interfaces share the same domain behaviour:

1. An offline-capable Python CLI packaged for supported desktop platforms.
2. An anonymous web application and read-only HTTP API.

## Scope

### Phase 0 (before product code)

- Daily watchers over all upstream sources (see
  [data sources](docs/v0.0.1/data-sources.md)).
- Immutable raw snapshot archive in a private Cloudflare R2 bucket: keys embed
  the SHA-256, writes are create-once and bucket locks refuse overwrites and
  deletes (#200). Publishers can change
  file sets or reuse URLs without useful content validators; an uncaptured
  predecessor may be unrecoverable.
- Automatic routine data updates carrying pinned manifest changes, logical
  diffs and validation evidence. Policy-qualified data-only changes activate
  without per-update approval; failed or significant changes retain the last
  good release and notify the owner through Telegram. Parser, schema, policy
  and application changes still require review. Original scope was #21, now
  closed as superseded by deferred #141 rather than delivered.
  Owner scope revision, 2026-10-06: unattended activation is deferred in #141,
  not a prerequisite for current client validation. Continue reviewed updates;
  preserve the automatic-update safety contract for any later resumption.
  Owner revision, 2026-10-20: #141 resumes as host-side, data-only activation,
  ICD-10/ICD-9 first and JGP after shadow evidence; see the decision record.

### Included In v0.0.1

- Terminology systems `icd10-pl` (RSK HCD `00CD10`) and `icd9-pl` (NFZ
  dictionary files).
- JGP knowledge base for hospital care (`jgp-szp`): groups, grouping
  conditions, ICD-10 and ICD-9 directional lists, age and length-of-stay
  conditions, point values, and product codes, ingested from zarządzenia
  Prezesa NFZ and komunikaty JGP.
- Bitemporal versioning: every fact carries the reporting period it governs
  (valid time) and the ingestion identity (knowledge time). Retroactive
  amendments are the observed norm, not an edge case.
- Version-to-version diffs as first-class data: what a new zarządzenie changed
  for a given group, list, or point value.
- Source release metadata and transformation provenance.
- Deterministic code and normalized-text search.
- Reference search remains free. The owner-authorized RSK
  ICD-10 PL capture retains its attribution and NC/SA source terms; paid
  calculations must not depend on this content. NFZ CZS is the sole ICD-9 PL
  catalog, with separately attributed exact-code workbook hierarchy evidence.
- Human-readable and JSON CLI output.
- A versioned read-only HTTP API and responsive anonymous webpage.
- The first JGP group pages show catalog base points without modifiers, by
  settlement mode and service date, with the applicable act/catalog release.
  Uncovered dates fail explicitly. Base-only rulesets record modifiers as
  unbound; final tariff calculation must reject that state, not treat it as
  evidence that no modifiers apply. See the staged acceptance boundaries in
  [JGP delivery scope](docs/v0.0.1/jgp-delivery-scope.md).
- One immutable API container and one immutable static web artifact, deployed
  together through Docker Compose locally and on the dedicated Mikr.us host.

### Planned For v0.0.2 (design baseline now, implementation later)

- `minos.grouper`: deterministic encounter evaluation producing the JGP group,
  point value, complete rule trace, and near-miss report (which conditions
  almost changed the outcome). Grouping requests use POST and are stateless:
  never stored, never logged.
- Correctness validation against existing groupers and reviewed real-world
  cases before any public claim of settlement accuracy.

### Explicitly Excluded

- Coding suggestions beyond documented care (upcoding).
- Contractual PLN amounts, payer contract terms, ryczałt PSZ computation.
- Drug data, prices, reimbursement, stock, dosage, or treatment guidance.
- Semantic or embedding-based search (deferred; requires its own safety and
  relevance gates before reconsideration).
- Accounts, personalization beyond the browser-local search filter preference,
  favourites, or mutable user and product data. The owner-approved filter setting
  stores only source selections and a 90-day expiry, automatically after a filter
  change, with a reset but no opt-in or inline notice. It never stores queries,
  medical codes or user identifiers; see the decisions record for privacy limits. The
  watcher control database is operational state and is explicitly allowed.
- WHO ICD-10, WHO ICD-9, ICD-9-CM-US variants until separate source and
  redistribution reviews are complete.
- A public Python SDK, mobile applications, and write APIs.

These exclusions describe `v0.0.1`, not permanent product constraints.

### Accepted Future Direction

- One responsive installable PWA is the client direction; no separate desktop
  application is planned.
- Offline reference use receives complete versioned SQLite snapshots through
  one-way synchronization when connectivity returns. The active local snapshot
  is replaced only after compatibility and integrity checks.
- Individual calculations remain online when commercial controls arrive: a
  small free allowance and paid plans are authorized and metered centrally.
- Premium offline calculation is an organization or hospital licence using a
  signed expiring entitlement, not browser-side per-run billing.
- Premium offline calculation also requires a browser-executable grouper that
  passes the canonical engine's golden cases and trace assertions; its language
  and packaging are deferred until measured browser requirements exist.
- Accounts, subscriptions, entitlements, usage, and payment-provider identifiers
  use a separate future application database. Card data and encounter payloads
  are not stored there.
- Commercial offline artifacts contain only data cleared for paid
  redistribution.

Exact pricing, quotas, payment and identity providers, and offline licence
terms remain out of scope until that phase is designed.

Future classification and scheme variants must remain explicitly namespaced,
including `icd10-who`, `icd10-pl`, `icd9-pl`, `icd9-cm-us`, `jgp-szp`,
`jgp-aos`, and `jgp-reh`. No source may be presented under a generic identity
when its country, modification, or release affects meaning.

## Architecture

### Domain

`minos.domain` is synchronous and framework-independent. It owns terminology
identifiers, concept and relation types, normalization rules, search result
types, deterministic ordering, grouping-scheme and ruleset identities, and
explicit errors. It does not own HTTP, database connections, command-line
parsing, or serialization policy.

### Store

`minos.store` owns the generated database schema, read-only queries, and
ingestion transactions. Lookup must work against a local database without
network access.

With vector search removed from scope, the default engine candidate is plain
SQLite with FTS5 through Python's pinned runtime and database driver. The
accepted #11-#13 pipeline replaces #10's disposable spike: runtime identity,
FTS5, determinism, read-only operation and measured artifact behavior are
checked against the real schema. #14 retains Polish search precedence and
standalone CLI packaging, with container search acceptance at the runtime
boundary. These remain gates, not completed work. Portable normalized B-tree
search remains the required fallback.

### Grouper (v0.0.2)

`minos.grouper` evaluates encounter facts (principal and secondary diagnoses,
procedures with dates, age, admission and discharge modes and dates, length of
stay, department) against a pinned ruleset release. Rules are data; the engine
is versioned code, because the published algorithm changes structure between
versions. Given the same ruleset release and encounter, the result is
identical, and the trace lists every rule consulted with its outcome.

### CLI

`minos.cli` produces and inspects datasets and performs offline searches. It
owns argument parsing, output formatting, stable exit codes, and JSON schemas.
A representative command shape is:

```text
minos search --system icd10-pl --query "E11" --data artifacts/reference-bundle
minos data build --manifest dataset-manifest.json --archive-root archives --output artifacts/reference-bundle
```

The exact command grammar may change during implementation, but scripts must
be able to select a terminology system, a grouping scheme, and a pinned
dataset explicitly.

The #14 command contract uses the reviewed JSON source manifests and complete
bundle directories. See [offline-search.md](docs/v0.0.1/offline-search.md) for
grammar, exact match precedence, context, bounded suggestions and JSON/exit codes.

### HTTP And Web

`minos.http` is a thin FastAPI adapter over the synchronous domain and store.
Frontend source lives under `apps/web` and builds into a separate immutable
static artifact. In production an unprivileged edge container serves that
artifact and proxies `/api/*`, `/healthz`, and `/readyz` to the API container.
Cloudflare Tunnel is the only public ingress to the edge. Docker Compose serves
the exact same frontend artifact and API image locally.
Static HTML, CSS, and JavaScript avoid requiring a frontend build toolchain in
`v0.0.1`. This topology works on mobile because application code executes in
the browser and makes bounded API requests; no persistent frontend server is
required. The `v0.0.2` encounter builder, trace views, and later offline PWA may
outgrow this; introducing a frontend toolchain then is an accepted future
decision, not scope creep now.

The initial endpoint set is:

- `GET /healthz`: process liveness, with no data access.
- `GET /readyz`: confirms the configured dataset can be opened and queried.
- `POST /api/v1/search`: bounded search with medical text only in JSON bodies.
- `GET /api/v1/concepts/{system}/{release_id}/{code}`: a pinned concept and its
  source-local hierarchy. An optional `/jgp/{service_date}` suffix selects JGP
  context without changing the terminology release (#23, accepted 2026-10-12).
- `GET /api/v1/jgp/groups/{code}`: one group with conditions and point values
  for a given service date.
- `POST /api/v1/group` (`v0.0.2`): stateless encounter grouping. POST because
  encounter payloads must never appear in URLs or logs.

Exact-identifier read endpoints remain GET-based; free-text search uses POST.
Input length, result count, and execution time must be bounded.
Queries answering "as of which service date" use date path segments. Existing
JGP pages default to today where documented; release-pinned concept JSON has no
implicit date and rejects query strings.

## Data Model

The physical schema may evolve, but it must represent these concepts:

- `source_release`: one upstream artifact: source identifier, source version,
  upstream timestamps, fetch date, source checksum, transformation version,
  license, and notices;
- `ruleset_release`: a composite binding for a reporting period: the
  zarządzenie and załącznik versions, algorithm version, ICD-9 version, and
  ICD-10 version that jointly govern grouping for that period (per § 10 of the
  base act these are announced and paired explicitly);
- `terminology_system`: stable namespace such as `icd10-pl`;
- `grouping_scheme`: stable namespace such as `jgp-szp`;
- `concept`: source code, status, source order, and release identity;
- `concept_description`: preferred and alternate source descriptions plus
  normalized search values;
- `reference_node`: release-local source hierarchy identity and source order,
  including coded nodes, uncoded descriptions, modifiers and containers;
- `reference_relation`: generic parent/child edges with explicit relation type
  and release-scoped references, queried using bounded recursive CTEs;
- concepts link to source nodes; code identity is scoped to system and release.
  Source containment does not automatically assert `is_a` or billability;
- `group_definition`: JGP group identity, product code, and point values by
  settlement mode;
- `group_condition`: typed grouping conditions (directional diagnosis and
  procedure lists, procedure counts and ranks, age brackets, length-of-stay
  thresholds, discharge modes) preserving source rule identity;
- `tariff_value`: point values with explicit validity periods;
- bitemporal dates for every rule-bearing row: `valid_from`/`valid_to`
  (reporting periods) and ingestion identity (knowledge time). They belong to
  the source document and are read from it: a row names the release, or the
  first and last release, that carries it, and never repeats the dates.

Source values must be preserved. Normalized values are additional search keys,
not replacements for authoritative text. Facts extracted from legal prose
rather than structured files (for example correction coefficients) are curated
overlay data with `manual` provenance and mandatory review. The database does
not contain its own file checksum; that checksum belongs to the external
artifact manifest.

## Ingestion

The build process must:

1. Resolve explicitly pinned upstream sources from the reviewed manifest
   (RSK file UUIDs; NFZ zarządzenie, komunikat, and dictionary files by URL
   and checksum).
2. Stream source files rather than loading them fully into memory where the
   format allows it.
3. Verify downloaded bytes against recorded SHA-256 checksums. Upstream
   provides no checksums; ours are computed at archive time and pinned in the
   manifest.
4. Harden every parser: reject XML DTDs and external entities; bound depth,
   element and text size, record count, and total bytes; treat XLSX and DOCX
   as zip archives with entry-count, expansion-ratio, and size limits.
5. Reject unsupported structures, missing required fields, duplicate
   identities, broken hierarchy or list references, and encoding errors.
6. Build the database transactionally and deterministically.
7. Record source and transformation provenance inside the database.
8. Produce a manifest and database checksum alongside the artifact.
9. Emit a human-readable diff against the previous release for review.

CI must never silently replace a pinned source with the latest upstream file.
The source collectors in issues #6-#8 detect changes, archive raw files, and
emit change records. The deferred #21/#141 design selects verified change
records, builds pinned manifest proposals and logical diffs, and activates routine
data-only changes only after every reviewed policy gate passes. Failed parsing,
verification, applicability, compatibility or runtime checks stop promotion and
produce a durable incident plus an actionable Telegram notification. This
2026-10-05 owner decision supersedes per-update human approval; it does not
permit following mutable latest sources or automatically changing parsers.

The 2026-10-06 owner decision parks implementation in #141 while retaining the
useful #19 pinned archive build path. Practitioner relevance and complete workflow
speed now take priority. Reviewed validation updates remain explicit operator
actions; this scope change does not waive source, privacy or rollback checks.
The 2026-10-20 owner decision resumes #141 in phases; reviewed updates remain
the path until activation is enabled per source class.

## Search Behaviour

Lexical results are authoritative source matches and use this precedence:

1. Exact code match.
2. Exact normalized preferred or alternate description.
3. Indexed prefix and token match.
4. Explicitly labelled Polish morphological token match using pinned Morfeusz2
   and SGJP, with literal keys retained and ambiguous alternatives disclosed.
5. A bounded normalized substring fallback when the indexed stages are empty.
6. Names matching only some words, a word inside a longer word, a reported
   spelling correction or a reported expansion of a compound, abbreviation or
   eponym into Polish words, fuller matches first and each labelled; typed
   qualifiers, negation and numbers are never reversed, and a result that
   contradicts one ranks below every result that does not (#403).

For JGP, groups also follow from the procedures and diagnoses whose attachment
9 lists name them, ordered adult before under-18 and by NFZ settlement counts,
each with its catalog base points on the service date. See
`docs/v0.0.1/name-search.md`.

Numbers, code tokens and short grammatical operators remain literal in every
stage. No classification-specific inflection or spelling dictionary is maintained.
The one hand-written vocabulary is the pinned word-formation table and glossary
of #403: they map terms to Polish words, never to codes or groups, and every
answer that uses an entry reports it with the entry's review status.
The `/zrodla` catalog searches bounded metadata locally, not medical codes or the
contents of linked files. Its separately pinned browser search engine does not
claim morphological parity with the reference CLI.

After the lexical rules in `docs/v0.0.1/offline-search.md`, ties use stable
source order and then code order. The same database, query,
and configuration must always produce the same ordering.

## Grouping Behaviour (v0.0.2 baseline)

- Input: encounter facts plus an explicit service date; the ruleset release is
  selected by that date, never implicitly by "latest".
- Output: group, product code, point values by settlement mode, the full rule
  trace, and near-miss conditions. Output identifies the exact ruleset release
  and algorithm version used.
- The binding result for settlement is produced by NFZ's own systems during
  claim verification; the published algorithm description is descriptive.
  Minos states this, ships a golden-case regression suite cross-checked
  against existing groupers and reviewed real cases, and treats divergence as
  a defect to investigate, not to hide.

## Errors

Interfaces must distinguish at least:

- invalid or unsupported terminology system or grouping scheme;
- invalid query or code;
- missing or incompatible dataset;
- no ruleset release covering the requested service date;
- incomplete encounter (missing facts required by the scheme);
- unknown concept or group;
- malformed upstream source;
- internal storage failure;
- request limit or timeout exceeded.

Errors must not expose file paths, credentials, stack traces, raw user
queries, or encounter payloads in production logs.

## Quality Requirements

- Security, correctness, and measured performance are co-equal release
  requirements. A release must satisfy all three; tradeoffs require
  representative evidence, documented limits, and explicit review. Developer
  convenience follows these requirements. Minos must not claim to be faster
  than competing workflows without representative browser and API benchmarks.
- Unit tests cover normalization, hierarchy, ranking, condition evaluation,
  and error mapping.
- Targeted mutation tests cover safety-critical validation, state transitions,
  ruleset selection, and grouper decisions. Tool selection is gated on Python
  3.14 compatibility; documented manual mutation or fault-injection cases are
  required until automation is selected.
- Fixture-driven ingestion tests include malformed and adversarial XML, XLSX,
  and DOCX inputs.
- Integration tests exercise CLI and HTTP behaviour against the same fixture.
- Full-dataset CI verifies counts, uniqueness, hierarchy integrity, list
  reference integrity, and checksums.
- Grouper releases require a reviewed golden-case suite with recorded expected
  groups and traces.
- The container runs as a non-root user with a read-only runtime filesystem.
- Container and deployed smoke tests exercise an actual search, not only
  health.
- Representative load tests measure warm latency, process startup, memory,
  image size, overload behavior, and errors on the production host before
  suitability is declared.

## Privacy And Safety

- The service is anonymous and stores no user profiles.
- Raw medical search queries and encounter payloads are prohibited in logs and
  analytics. Changing this boundary requires a separate privacy design and
  explicit accepted decision.
- Plausible Analytics is allowed for sanitized pageviews and its related
  aggregate engagement duration and scroll-depth measurements, without cookies
  or custom event properties. No URL sent to a server may carry a medical query
  or patient data. The home search keeps its state in the URL fragment (#403),
  which browsers never send in requests or referrers and the analytics
  transform drops, so a copied link reproduces a search without the query
  reaching a server; custom events require an explicit allowlist and privacy
  review.
- Grouping is stateless: encounter inputs are evaluated in memory and
  discarded.
- Logs use request IDs, route templates, bounded durations, status classes,
  and dataset versions rather than request content.
- Fixtures and examples contain no patient data, prescriptions, or personal
  data.
- Every interface identifies the dataset and ruleset release and displays a
  concise reference-only disclaimer including the completeness-not-upcoding
  boundary.

## Delivery

The canonical runtime artifacts are private GHCR API, edge, and watcher images
addressed by digest. The API image contains the generated read-only reference
database; the edge image contains the checksummed static web bundle. A mandatory
signed `v*` tag promotes artifacts already built and tested from `main`; release
workflows do not rebuild them. Every digest and checksum must have verified
build provenance binding it to the tagged source commit.

Production runs the complete compatible digest set through Docker Compose on a
dedicated Mikr.us `3.0` host. Cloudflare Tunnel provides outbound-only public
ingress to the edge. Deployment records the prior digest set and verifies
readiness, a known search, static integrity, and mobile and desktop rendering;
failure restores the complete prior set. Mutable tags and Watchtower-style
automatic promotion are not deployment mechanisms.

Standalone CLI application bundles and their separate data bundle are also
built and checksummed on `main`, stored immutably by commit, and promoted
without rebuilding. The CLI verifies the data manifest before opening it.

A future PWA data release reuses the same immutable-artifact discipline: a
versioned client SQLite snapshot and release manifest are published separately
from application code, verified before local activation, and retained briefly
for rollback. A browser never receives or replicates the future central
application database.

GitHub-hosted Actions build, test, scan, attest, and publish artifacts but do not
run production workloads. The watcher and APScheduler run on the same Mikr.us
Compose host as the edge and API, with a separate mutable control SQLite
database protected by revisioned recovery images in R2. The same host runs
self-hosted Uptime Kuma 2.5.13 for coarse public service state and watcher
completion notifications; the watcher additionally publishes an allowlisted
per-source status for `/zrodla` into its public projection directory (#427). This avoids paid external monitoring SaaS, but cannot
detect or notify for a total Mikr.us host, network, or power outage. That
same-host limitation is accepted for now. Object storage is one EU-jurisdiction
R2 bucket with bucket-scoped tokens (#200); Minos no longer uses AWS. See
[deployment.md](docs/v0.0.1/deployment.md).

## Remaining Gates

Delivery status reconciled 2026-10-11 against the #156 activation record and
GitHub issues: reference search, dated JGP data, the reviewed supported grouper,
MODTAR binding, product exclusions, CLI/HTTP/builder and initial golden cases
are delivered under the public-validation exception. This does not complete
the target full-product release or the external evidence below.

- Complete #49's remaining watcher R2 refusal, recovery and weekly-verification
  evidence; RSK, BAW and NFZ collectors are already deployed.
- Validate complete Compose memory, disk, recovery, and representative load
  budgets on the dedicated Mikr.us `3.0` host; the RSK production observation
  alone does not satisfy these gates.
- Seek complete, independently checkable public JGP cases and use explicitly
  synthetic rule fixtures where cases are unavailable. Neither practitioner
  recollections nor generated cases establish real-world workflow validation;
  do not claim that validation without evidence from actual users.
- Complete hosted real-source repeated-build and archive-reader-role acceptance
  (#19); source inspection, parsers and fixtures are already implemented.
- Formal legal opinion: Art. 4 status of zarządzenie appendices for a
  commercial product, and the scope of `CC BY-NC-SA 3.0 IGO` on the RSK
  ICD-10 translation.
- Trademark counsel review of the Minos name (registry pre-screen 2026-08-06:
  EUTM 009772146 covers class 9 software without field limitation; assess
  narrowed-specification filing and non-use exposure).
- Decide on premium `minos.health` after counsel review.
- Define launch service-level objectives and budget thresholds before load
  tests.
- Resolve the observed startup warm-up timeout (#157), retaining bounded
  request behavior and representative runtime evidence.
- Complete practitioner entry-time and explanation acceptance (#158), carried
  from the delivered #39 grouping interface.
- Complete the signed compatible-release contract (#41), active Cloudflare
  privacy-settings audit (#28) and full deployment acceptance (#27).
- Validate grouper correctness strategy with real ward cases before `v0.0.2`
  release.
