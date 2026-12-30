# Archive Processing And Application Freshness

Status: useful #19 build work retained on `feat/validation-archive-build`,
2026-10-06. The remaining #140 automation work is preserved on
`feat/archive-application-freshness`. The owner resumed #141 on 2026-10-20
(see [the decision](decisions.md#unattended-data-activation-resumed-2026-10-20)):
host-side, data-only activation in phases. Automatic selection, promotion,
activation and detailed Telegram delivery are not enabled yet; reviewed updates
continue until activation is enabled per source class.

## Archive Build Boundary (#19)

The installed operational CLI supports:

```sh
minos data build --manifest dataset.json \
  --archive-s3-selection archive-selection.json \
  --output new-reference-bundle --json
```

`--archive-root` remains the local alternative. Exactly one archive input is
required. The standalone reference distribution continues to accept local
archives only and does not import the R2 adapter or watcher runtime.

The selection is transport provenance, not another dataset/artifact manifest:

```json
{
  "schema_version": 2,
  "dataset_id": "<canonical DatasetManifest SHA-256>",
  "bucket": "minos-archive",
  "endpoint": "https://<account-id>.eu.r2.cloudflarestorage.com",
  "objects": [
    {
      "sha256": "<pinned source SHA-256>",
      "size_bytes": 1234
    }
  ]
}
```

The selection must exactly cover the deduplicated bytes required by all selected
terminology, Komunikat, catalog, conditions, MODTAR XML/display, reviewed
legal-overlay, ICD-11 map, statistics extract, product catalog and grouping
dictionary inputs (the last two since #351). Missing, additional, duplicate or conflicting objects fail.
Dataset identity and coverage are checked before creating a cloud client. The
source manifest is read once and the verified model is passed to the builder;
rotating its path during transfer cannot change the build's meaning.

Object keys are derived as `blobs/sha256/<digest>`. The caller cannot submit a
key, URL, source payload, command or Git ref; the endpoint must be an R2
account S3 endpoint. Schema 1 pinned S3 version IDs; R2 has no versions, and
the bucket lock refuses overwrites under `blobs/`, so the SHA-256 and size are
the complete pin (#200). Every GET uses `ChecksumMode=ENABLED`. The native
SHA-256 (never a composite checksum) and byte count must match the pins, and streamed
bytes are independently hashed and counted before the local archive is offered
to any parser. There is no mutable-current fallback or upstream fetch.

Bounds: 128 distinct objects, 64 MiB per object, 512 MiB total, 64 KiB stream
chunks, 600-second transfer deadline, 10-second connection timeout, 30-second
read timeout and one SDK attempt. Cooperative deadline checks bracket network
operations and reads; an in-flight request can finish after the deadline, but
its result is rejected. These are refusal limits, not measured throughput or
capacity claims. Client creation uses the SDK credential chain, disables
configured endpoint overrides and does not accept credentials in the selection.
Since #200 the bucket is on R2: tokens are bucket-scoped, bucket lock rules, not
the adapter, refuse overwrites and deletes, and CI holds no object-store
credential.

Materialization owns one private temporary archive and removes it after success
or failure. The existing builder copies/verifies each local source again, uses
one database transaction and publishes only a complete new bundle. Existing
bundles are never overwritten. The existing `manifest.json`, `minos.db` and
`review.txt` contract is unchanged. JSON CLI success includes
`archive_selection_sha256`, the digest of the canonical transport selection;
processing must retain that selection alongside its candidate audit record.
It is not embedded in the reference database or a new artifact manifest.

SDK assertions and synthetic multi-source build/open/double-build tests cover
local behavior. The disposable real-S3 tests that verified the schema 1 version
pins were retired with AWS (#200); R2 behavior evidence is in #200. Hosted full
real-selection repeated builds remain #19 gates. Do not
upload private raw bytes or source-bearing diffs merely to obtain CI evidence.

## Shadow ICD-10 Candidate (#141 Phase B1)

The operational CLI judges one archived RSK ICD-10 release against the live
bundle without activating anything:

```sh
minos data candidate-icd10 --live-bundle <live bundle> \
  --archive-root <archive> --product-sha256 <digest> \
  --basic-info-sha256 <digest> --fetched-at <observation time> \
  --policy manifests/policy/rsk-icd10-automatic.json --work <new directory>
```

The digests come from the watcher's `rsk_source_change` record and the archived
`00CD10` basic-info. The candidate is the live dataset plus the new release:

- the previous open RSK release is closed at the new `validDateFrom`, so earlier
  service dates keep answering from it, and each JGP catalog keeps the
  terminology release it was built with;
- the new entry takes its version, validity, file identity and creation time
  from RSK basic-info, and its licence and notices from the owner policy;
- ICD-10 synonyms pinned to the previous release become unscoped. The build
  accepts an unscoped terminology synonym only if its reviewed wording exists
  in every release of its system.

A file with the live release's version whose nodes and relations parse
identically is `release_content_unchanged` (history), whatever its
`validDateFrom`, since a correction's live start is its file creation: RSK's 2026-09-22 re-export of `013` differs from the pin only in
its namespace, root `version` attribute and export link (#184).

A newer numbered version whose `validDateFrom` is not after the live release
is a correction (#351: `015` replaced `013` with the same 2025-10-17 start).
The live release cannot be replaced: JGP conditions pin it and its rows must
stay byte-identical. With the policy's `"corrections": "from_file_creation"`
(owner decision 2026-11-12) the correction therefore applies to service dates
from its RSK file's `creationDate`, which must be after the live release's
start, and a notice records the RSK start. Earlier service dates keep the live
release, so a code the correction adds is not found for them. The same
version with other content, an older or non-numeric version, a file created
before the live start, and any correction under `"owner"` are
`not_newer_than_live_release` and go to the owner.

`manifests/policy/rsk-icd10-automatic.json` is the owner's class-level approval
(2026-10-20, corrections 2026-11-12). It pins the SHA-256 of the RSK
description, which carries the licence statement, and the publisher; any
change refuses the release. It also bounds removed codes (1%), the concept
count change (5%) and kept codes whose preferred title changed (1%,
`changed_preferred_descriptions_exceed_bound`, #361; the CZS ICD-9 policy has
the same three bounds).

The parser reads the RSK3 export of `015` (#351): the namespace without its
trailing slash, modifiers written as their owner's code and digit (`M00:1`,
and `M00.0:1` under each subcategory), a second `nodes` block that holds only
the node's own modifiers, and the note groups `T10:`, `T12:` and `T14.2:`,
which are the owner's code and a colon alone. Only notes may appear below a
modifier or a note group, as in `013` and `015`. A modifier never becomes a
diagnosis code, so `015` adds two concepts (M72.3, M72.5) to `013`'s 12,075
classification codes while its expanded modifiers add 3,971 modifier nodes.

Real-data evidence (2026-11-12, workstation): against a local build of the
live dataset (`c5068838`, 730.3 MB database), `015` was `would_activate` from
2026-11-05 in 328 seconds for both builds: 12,371 to 12,373 concepts, two
added, none removed, two redescribed (G13.1 and I98 lose a double space), a
823.6 MB database and `013`'s rows unchanged. The acceptance cases passed on
2026-11-05, and the search budget's broadest ICD-10 term moved from 1,497,000
to 1,516,000 operations. Its inclusion notes change answers: `cukrzyca typu I`
now finds E10.0 to E10.4, and `nieprawidłowe plemniki` ranks R86.0 to R86.4
before R86.9. The same run found that the processor did not fetch the product
catalogs and grouping dictionaries the live bundle pins, so no candidate could
build on the host; `source_files` now lists them.

The command prints one JSON report with no paths or source text and exits 0
for `would_activate`, 9 for a refusal that names its criterion (`bytes`,
`parse`, `build`, `regression`, `history`, `licence`) and code, and 3 for a
data or input error. Evaluation builds the candidate twice and requires equal
database SHA-256s, keeps only the first bundle, compares its history with the
live bundle, then counts added, removed and redescribed codes.

The history check (#497, `src/minos/ingest/candidate_history.py`) compares
contents, not row counts, for every ordinary table of the live database, search
tables and stored name indexes included. It reads the table list from the
database, so a new table is covered at once. A candidate with other tables,
columns or keys is refused first (`bundle_layout_changed`). Every live row must be in the
candidate unchanged and no row may join a live release
(`live_release_rows_changed`, or `non_terminology_rows_changed` for catalogs,
conditions, statistics and dictionaries). Only what an added release has to
change is allowed for:

- document numbers shift, so a number is compared as the text it names;
- the previous release's `valid_to` must be the new release's start;
- a synonym pinned to the previous release loses that pin and nothing else;
- `build_metadata` says how a bundle was built, so only the supporting sources
  that touch a live release are compared.

Releases share their terminology and search records, so each live
release is read through the views that show it complete. A shared search document
has one number in all releases, so it is compared as the line, language and kind
of text it stands for, also inside a stored name index. Uncoded lines are included: their
position, code, text and kind are compared, not the internal record they belong
to. The order of releases within a dictionary is compared as well. A shared
table that no view shows would be compared whole and refused, not skipped. A
column added later to a shared table is refused (`shared_column_not_compared`)
until the check names it as one the views show.

JGP acts, catalogs and modifiers have no automatic update, so their tables must be
equal as a whole, also the shared ones and any column added later.

The full-text indexes are not read: each build checks them against the rows
this check compares. Until #497, contents were compared for five terminology
tables only, conditions and catalogs by row count, and search tables not at all.

Evidence (2026-12-22, workstation): two stand-ins built once each beside the
870.6 MiB schema 13 bundle, an ICD-9 generation 95 (942.6 MiB) and an ICD-10
`016` (961.3 MiB), each with one changed title, pass the check. One changed row
in `search_jgp_member`, `characteristics_evidence`, `group_base_value` or an
ICD-11 `search_token` is refused. At the processor's 0.5 CPU and 512 MiB the
check takes 15.4 seconds with an 80 MiB peak RSS, against 4.3 seconds and 53 MiB
before, one run each. It has not been timed on the host.

Real-data evidence (2026-10-20, workstation): against the live bundle
(`1fbca86f`, schema 10) with a stand-in `014` derived from `013` by one changed
description, the report was `would_activate` with 12,371 concepts on both
sides, 0 added, 0 removed and 1 changed. Two builds took 276 seconds with a
207 MiB peak RSS. The API served both releases, each with its own wording, and
`/readyz` reported the candidate dataset. The database reached 494.7 MiB of
the then 512 MiB page cap, and public search would have stayed on the previous
release; both are resolved below.

### History Growth And Release Selection

Each RSK ICD-10 release adds about 70 MiB, and nothing is pruned, so the
database bound (`MAX_DATABASE_BYTES` in `src/minos/store/artifact.py`) is now
1 GiB. It sets the build's `max_page_count`, the manifest's size bound and the
host transfer bounds. Search attribution walked every release under one
10-second, 50-million-operation budget; that budget is now per release, with
unchanged output.

Evidence (2026-10-21, workstation, local images from this change): the live
inputs plus seven derived ICD-10 stand-ins (`014`-`020`, one changed
description each, starting yearly from 2027) built in 158.8 seconds with a
212 MiB peak RSS into a 915.9 MiB database with 10 sources. Each bundle was
then served from disk with a cold page cache under the production API limits
(1 CPU, 512 MiB with no swap, read-only, no network):

| Bundle | Ready | `pool_ms` | `trees_ms` | Anonymous memory | Slowest probe | OOM |
| --- | --- | --- | --- | --- | --- | --- |
| live `bundle-184`, 424.4 MiB | 8.7 s | 5,512 | 106 | 258 MiB | 54 ms | none |
| 10 sources, 915.9 MiB | 9.9 s | 6,284 | 544 | 264 MiB | 157 ms | none |

Process memory hardly depends on history. The page cache fills the rest of the
cgroup and is reclaimed (memory.events `max`: 1,136 and 4,336); every probe
returned 200. The host disk is slower than this workstation, so a cold
activation near 1 GiB is still to be timed against the 300-second transition
before Phase C. A manifest holds at most 16 sources. Since #497 the processor
warns before the size or that count is reached; storing less per release is the
rest of that issue.

Release selection follows the owner's rule (2026-10-21): the latest release
unless the question carries a date, and then the release in force that day.
A release governs from its validity start, as a Polish calendar date, until
the next release of its system starts; a day before every archived release
falls to the earliest. Two releases with the same start were ambiguous until
the owner chose the latest on 2026-10-25 (#235): the later validity instant,
then source creation, then fetch time, then release identity.
`/api/v1/releases` therefore lists the release in force today first for each
system and marks it `in_force`, so the website's first-release choice is
today's. A search with `service_date` answers from the release in force that
day, the dictionary page for a dated JGP view renders that release, and the
grouper suggests codes from the release in force on the case's service day.
In the 10-source bundle a search dated 2026-07-01 answered from `013` and one
dated 2031-06-01 from `018`; in Chromium the grouper suggested the `018`
wording for a June 2031 discharge, while search and the dictionary page stayed
on `013`.

Phase B1 reads a local archive root. The host processor (B3) fetches the
same digests from R2 with its own key.

## Shadow ICD-9 Candidate (#141 Phase B2)

```sh
minos data candidate-icd9 --live-bundle <live bundle> \
  --archive-root <archive> --czs-sha256 <digest> \
  [--workbook-sha256 <digest> --workbook-url <NFZ XLSX URL>] \
  --fetched-at <observation time> \
  --policy manifests/policy/czs-icd9-automatic.json --work <new directory>
```

The CZS digest comes from the watcher's `czs_dictionary` record. Evaluation,
the report and the exit codes are those of B1. The candidate adds the new CZS
generation and a same-version NFZ workbook beside the previous pair:

- An unchanged version (`symbol`) reuses the live workbook bytes under a new
  release identity bound to the new generation. A changed version needs the
  archived workbook for that version (`workbook_companion_missing` otherwise).
- CZS has no dictionary-level validity, only a publication time and per-code
  procedure dates, and NFZ backdates some codes (generation 93, published
  2026-09-24, has codes starting 2026-09-01). The new generation therefore
  governs from its earliest changed date: an added code's `data_od`, either
  side of a changed `data_od` or `data_do`, and the publication day for a title,
  status or annotation change. The previous generation closes at that Polish
  midnight, so earlier service dates keep it.
- Refusals: backdating beyond `max_backdating_days` (366, owner policy; history
  `retroactive_amendment_exceeds_bound`), a generation number not newer than
  the live one, an effective day not after the live generation's start
  (`effective_day_not_after_live_release`), a republication with identical entries (`release_content_unchanged`,
  which B3 treats as nothing to do rather than a failure), an edition other
  than the policy's, and every B1 bytes, parse, build, regression and history
  check.
- ICD-9 synonyms pinned to the previous generation become unscoped. An unscoped
  terminology synonym is checked against every searchable release of its
  system; supporting workbooks are never searched, so they are excluded.

Real-data evidence (2026-10-21, workstation): against the live bundle with a
stand-in generation 94 derived from 93 (published 2026-10-15, one title
changed, one code added from 2026-10-01), the report was `would_activate` with
10,179 and 10,180 concepts, 1 added, 0 removed and 1 changed. Two builds took
269 seconds with a 207 MiB peak RSS; the database was 496.0 MiB. Through the
API the new generation was listed first and in force, a search dated 2026-09-15
answered from generation 93 with the old title, one dated 2026-10-01 from 94
with the new one, and the tree, the added code's page and the ICD-9 sitemap
came from generation 94 with the reused workbook hierarchy.

## Shadow Monthly JGP Report (#365 C1)

```sh
minos data candidate-jgp-statistics --live-bundle <live bundle> \
  --archive-root <archive> --report-sha256 <digest> --source-url <XML URL> \
  --resource-id <dane.gov.pl resource> --published-on <date> \
  --fetched-at <observation time> \
  --policy manifests/policy/jgp-statistics-automatic.json \
  --acceptance-directory <folder with the two case files> --work <new directory>
```

`--acceptance-directory` is one folder that holds copies of
`tests/golden/grouping-cases.json` and `tests/evaluation/name-to-points-v1.json`.

The command judges one archived raw report (see
[NFZ Monthly JGP Reports](data-sources.md#nfz-monthly-jgp-reports-283)) and
activates nothing. The report and exit codes are those of B1, with the finished
`pin` and every measured ratio (`measures`) added. The host processor makes the same
judgment on its timer ([step 8](#host-processor-141-phase-b3)). The next reviewed
release keeps the months it activated: `plan` refuses a bundle without
them, and `scripts.copy_live_statistics` copies their pins into the repository.

A candidate is the live dataset with one more pin. The command reads the report
once with the build's parser, which keeps only the current row, takes the pin's month from the file and its counts
from the rows, reads the finished extract back as a build would, and writes it to
the archive create-once, only after every limit below has passed. A new month
must follow the newest live one, and the 37th report drops the oldest from the
bundle, never from the archive. The manifest format holds 36 reports, so the
policy accepts no other `max_reports`. A file for a live month replaces it only
when it is the newest; `removed_month` names the live report that leaves.

`manifests/policy/jgp-statistics-automatic.json` holds the owner's limits
(2026-12-25). The ratios compare with the live bundle, and stays and points are
checked separately:

| Measured | Limit | 13 past updates |
| --- | --- | --- |
| Rows in the group table, against the month before | 0.90 to 1.25 | 0.99 to 1.20 |
| Rows in the section table, against the month before | 0.90 to 1.10 | 1.00 |
| Total of the new month, against the month before in its own report | 0.70 to 1.40 | 0.85 to 1.13 |
| Total of the month before, against its own report | 0.95 to 1.25 | 1.00 to 1.15 |
| Total of the same month a year earlier, against the newest figure held for it | 0.97 to 1.10 | 1.00 (three updates) |
| Each month in a replaced report, against the same month in the replaced file | 0.90 to 1.25 | none so far |
| Group codes no live catalog knows | 5% | 1.4% to 1.9% |
| Disappeared groups' newest-month stays, against the newest live report | 50 (owner approved 2026-12-28, #534) | 0 to 12 |
| Name searches that lose their expected groups | 2 | 0, once 1, once 2 |

The newest figure held for the month a year earlier is the month-before column of the
following month's report, or the month's own report when that one is not held. Before
the owner's decision of 2026-12-25 the limit was 0.97 to 1.03 against the month's own
report. That report is weeks old, and later settlements raised its points by 2.3% to
4.6% in seven months of 2026 and by 14.7% in July 2026.

The report comes from outside, so the parser bounds what it holds: 32 levels, 32 cells
in a row, 512 characters in a cell or a name, 256 names and 256 namespaces. One tag or
comment over about 64 KiB is refused, and an element it does not know takes no memory.
Both `Tabela 2` and `Tabela 4` must appear once, with one `ss:Table` each whose
`ss:ExpandedRowCount` is a plain bounded whole number matching the rows read (header
rows included); nested worksheets and rows outside a worksheet or table are refused
(#534). Files of 16 MiB filled with one hostile shape each (16 shapes) peaked at 33 to 35 MiB
and were refused; before, 16 MiB of `<a/>` took 407 MiB and deep nesting 1,722 MiB. The
fourteen real reports give the reviewed extracts byte for byte at a 36 MiB peak,
against 112 MiB.

Refusals before a build name the criterion and a code. `bytes`:
`report_not_archived`, `report_exceeds_byte_bound` (128 MiB),
`report_url_unsupported`. `history`: `live_bundle_has_no_statistics`,
`report_content_unchanged`, `report_older_than_newest_month`,
`report_skips_a_month`, `report_published_before_live_report`,
`previous_month_not_live`. `parse`: `report_rejected_by_parser`,
`candidate_manifest_invalid` (for example a publication date after the capture
date), `report_extract_invalid` (the figures do not fit the
extract a build reads, for example a Table 4 without any figure). `regression`: one
`..._outside_bound` code per ratio, `unknown_group_codes_exceed_bound`, and
`disappeared_groups_exceed_bound` (combinations of group code and hospital level that
had stays in the newest month of the newest live report, with `<5` counted as 1, and
are absent from the new report altogether).

The history check compares every table outside the statistics as a whole, and
every figure of the kept reports through the views that name its month, section
and level (`non_statistics_rows_changed`, `live_report_rows_changed`). A
statistics column added later is refused until the check names it. The evaluation
also refuses a candidate that differs from the live dataset by more than that one
report (`candidate_is_not_one_new_report`).

Settled stays order the groups in the name search, so a new report can move a
group out of the top five although no name changed. Acceptance therefore asks
every reviewed name with an expected group (`name-to-points-v1.json`) of both
bundles: a case the live bundle answers in its top five and the candidate does
not is lost. Up to two may be lost in one update (owner, 2026-12-25); three are
refused (`name_search_groups_lost`). A search that the candidate answers with an
error is not a lost one: a single error refuses the report (`name_search_failed`),
after a busy or timed-out answer was asked again. The report lists the lost
searches in `lost_searches`, each with the name and the groups that search
expects, both on `would_activate` (an empty list when none) and on
`name_search_groups_lost`. Each update is compared with the live bundle only, so
losses can add up over the months. The golden grouping cases must answer the
same (`grouping_golden_case_changed`).

Real-data evidence (2026-12-25, workstation): each of the 13 past updates,
October 2025 to October 2026, was judged against a bundle holding only the
earlier reports. All 13 end in `would_activate`, and each pin and extract equals
the reviewed one byte for byte. Of the 245 name searches that expect a group,
December 2025 loses one (F14) and July 2026 two (F93, B04); the other eleven
updates lose none.

The 13 updates were repeated through `minos processor run` with the year-earlier limit
of 0.97 to 1.10 and a local stand-in for R2 that hid the reviewed extract (#365 C4).
All 13 end in `would_activate`, store the reviewed extract, hand over a bundle with the
reviewed pin and lose the same searches. A judgment took 5.2 to 5.7 minutes with four
running at once.

At the processor's 0.5 CPU and 512 MiB, in the API image without network and with other
work on the machine, the October 2026 report took 9.9 minutes through the processor.
Sampled every 0.25 seconds, anonymous memory peaked at 468 MiB in the acceptance step
(471 MiB in C1) and stayed below 250 MiB in both builds. No process was killed; the
file cache filled the rest of the limit. Nothing was timed on the host.

## Host Processor (#141 Phase B3)

`minos-processor.timer` starts `/opt/minos/bin/processor_host.py` as root every
six hours (01:30, 07:30, 13:30 and 19:30 with up to 10 minutes of jitter). The
runner takes the shared validation deployment lock, reads the live Compose
model for the reference API bundle, its image and the archive bucket, and runs
one container, `minos processor run`, from that API image. The Alpine watcher
image cannot build a bundle: it has neither the workbook reader nor the
lemmatizer. The container is outside the `minos` Compose project, so watcher
and validation transitions never see it. A deployment started during a run
fails fast with the existing lock message, and a run that finds the lock busy
is skipped.

The container runs as `minos-processor` (UID/GID 10005) with the watcher's
hardening: read-only root, no capabilities, `no-new-privileges`, init, 0.5 CPU,
512 MiB without swap (384 MiB before phase C), 64 PIDs and a 16 MiB `/tmp`. Temporary files go to the
on-disk work directory (`TMPDIR`), because tmpfs pages count against the memory
limit. It mounts the public projections, the live bundle, the R2 key and the
Kuma target read-only; only `/var/lib/minos/processor/{work,state}` are
writable. It joins `minos_monitoring` for Kuma and a separate
`minos-processor-egress` bridge for R2. The runner refuses to start below
4 GiB free disk, kills a run after 4 hours and empties the work directory
on every exit. A run holds the deployment lock throughout, so a deploy started
during a long judgment fails fast. Each finished stage of a judgment (`fetch`,
`propose`, `first_build`, `second_build`, `full_check`, `compare` and, when
acceptance runs, `accept`) writes one journal line with the system, the stage
and its seconds, so the stage after the last line is the one a killed run was in.
`full_check` opens the finished first build with the full JGP conditions check,
whatever its receipt says (#477); a failure is
`rejected <system> build/candidate_check_failed`, stored like any other verdict.

One run:

1. Reads the RSK and NFZ projections through their `current` generation and
   checks each file against the digest in the generation name. The processor
   never opens the watcher control database. The current archived `00CD10`
   product and its basic-info observation are the ICD-10 input (fetch time:
   the entry's first observation). The CZS `ICD9` dictionary and, when its
   digest is not live, the same-version companion workbook are the ICD-9
   input (fetch time: the CZS observation).
   The captured NFZ monthly reports are the third class (step 8).
   A live bundle of another reference schema stops the run with
   `failed: live_schema` (#497); a manifest that cannot be read is
   `failed: live_bundle`.
2. Skips an input whose digest is already a live source. A verdict is keyed by
   the input digests, the live database digest, the policy file digest and
   the processor's rules version, so
   each input is judged once per live bundle and policy.
3. For a new key, pins every live input and the new blobs (a HEAD supplies
   the size, bounded at 64 MiB, 1 MiB for basic-info and, for a monthly report only,
   the 128 MiB of its policy), downloads them with
   checksum mode, and runs the B1 or B2 proposal and evaluation.
4. Stores the reports in `state/verdicts.json` (current keys only) and pushes
   the `data-update` monitor: up with `idle` or
   `would_activate <release_id> +<added> -<removed> ~<retitled>` (codes added,
   codes removed and kept codes whose preferred title changed; the printed
   verdict carries the same three counts),
   down with `rejected <system> <criterion>/<code>` or `failed: <step>`.
   `release_content_unchanged` is reported as `idle`: a red monitor would hide
   the next real alert. A message of more than twelve parts keeps the first
   eleven and ends with `more <n>`, so the push always fits the fixed shapes. The push accepts only those shapes, so no path, URL,
   digest or source text can reach Telegram. A failed step stores nothing and
   is retried next run.
5. Reports JGP catalogs that wait for a manual release. JGP catalogs are not
   built automatically, so a BAW original act or consolidated text in force
   (AutomaticType 1 or 3, `Obowiązujący`) with a workbook whose digest is
   neither a live catalog's 1a nor a live characteristics workbook pushes
   `data-update` down with `manual jgp <document id>` (newest four, after any
   verdicts). Types 4 and 5 repeat earlier attachments and type 6 is the
   amending act, so they are not read; nor are display names, since the
   watcher keeps only the act's ZIPX and its 1a and 9 workbooks. Nothing is
   stored: the alert clears on the first run after a reviewed release serves
   those workbooks. A BAW projection without lineage fails the run
   (`failed: projection`) rather than reporting nothing. On 2026-10-22 every
   in-force type 1 or 3 workbook (43868, 43943, 44042) was live.
6. Reports ICD-11 PL files that wait for a manual release (#53). A current
   RSK `99ICD1` MMS XML or WHO map workbook whose file UUID and size no live
   pin carries pushes `data-update` down with `manual icd11 <RSK version>`.
   The watcher keeps this resource metadata-only, so identity and size, not a
   digest, are compared; the PDFs are ignored. It is silent while the live
   bundle has no ICD-11, and clears on the first run after a reviewed release
   pins the new files.
7. Reports legal grouping dictionaries that wait for review (#282). An `eli`
   entry of the NFZ projection with findings pushes `data-update` down with
   `manual eli <dictionary>`; it clears once the watcher's reviewed sets or a
   re-pin cover the change.
8. Judges an NFZ monthly JGP report (#365). A `statistics` entry of the NFZ projection
   whose captured SHA-256 (`capture`) no live pin carries, for the newest live month or
   a later one, waits. A run judges at most one, the oldest first: the next month, or a
   newer file for the newest live month. An ICD release goes first: a run that judged one, or whose
   accepted ICD bundle still waits, judges no report.
   - The steps are those of
     [Shadow Monthly JGP Report](#shadow-monthly-jgp-report-365-c1), journaled as
     `jgp-statistics`, then `extract`: the extract is written to R2 create-once and
     its size and checksum are read back. Only then is the bundle handed to phase C, so a
     failed upload accepts nothing.
   - `data-update` is up with `would_activate <release_id>`, or down once with
     `rejected jgp-statistics <month> <criterion>/<code>`. Later runs are up with
     `pending statistics <month>`. The journal line lists each report under
     `statistics`; the run that judged adds the ratios and the lost searches.
   - A judgment without a verdict is down once with `failed statistics <month> <step>`:
     `killed` (reported by the next run), `build`, `acceptance` or `extract`. The
     attempt is recorded before it starts and there are at most two, so the second one
     ends as `build/judgment_not_finished` and is not tried again. `fetch` (a file is
     missing in R2) costs no attempt. None of these fails the run or stops an ICD
     release.
   - `manual statistics <month>` is down once for a report that needs the owner: accepted
     but not live one run later, not captured, or waiting behind an earlier report or an
     ICD release. The same holds without an acceptance folder. The step is silent while the live
     bundle has no statistics.
   - Progress sits in `statistics-state.json` beside the verdicts, which an older image
     still reads. A verdict holds for one file, live database, policy, SQLite version
     and rules version; an accepted one also only while its bundle waits.
     An alert counts as sent only after the push succeeded. While the listing is
     unreachable the projection names no report and the known ones stand.
9. Reports ICD-9 releases that wait for a rank review (#410). A canonical CZS
   release of the live bundle in force today or starting later that no
   komunikat binds, in `icd9_release_id` or `additional_icd9_release_ids`,
   pushes `data-update` down with `manual ranks <release id>` (at most two,
   the one in force first; of later releases starting the same Polish day,
   only the one pages will show counts). Its pages show no rank until a reviewed release
   binds the rank list, so the first run after an automatic ICD-9 activation,
   within about six hours, raises it. Nothing is stored: it clears on the first
   run after such a release. It is silent while the live bundle has no rank
   list.
10. Reports a limit the live bundle is close to (#497). It pushes `data-update`
   down once with `manual size <used> of 1024 MiB` when the database takes 70% of
   `MAX_DATABASE_BYTES` (717 MiB) or more, `manual sources <used> of 16` when the
   next ICD-9 update, which adds two sources, would not fit the manifest, and
   `manual catalogs <used> of 8` when the next JGP act would not. A new limit
   comes first in the message, so a long report does not cut it. Later runs stay
   up with `pending ...` and the current figure until a live bundle leaves room.
   The limits told so far sit in `capacity-alert.json` beside the verdicts,
   written only after the push succeeds; a solved limit leaves the file, so it
   alerts again if it returns.

Judging activates nothing; [phase C](#data-only-activation-141-phase-c) does,
for allowlisted classes. Every live input must be in R2: release bundles are built
on the workstation from `data/archive`, and no committed selection proves
that each curated workbook is in the bucket. A missing blob reports
`failed: fetch`, the cue to copy it with the operator key.

Container evidence (2026-10-21, workstation, API image from the tree, the
production limits, network off). A stand-in generation 94 (generation 93
with one `data_do` added) against the live bundle was `would_activate` twice,
with the same database digest: two builds took 678 and 613 seconds (the first
overlapped a full test run) and wrote a 496.0 MiB database. Cgroup memory
reached the 384 MiB limit, filled by page cache from the writes: anonymous
memory peaked at 159 MiB and file cache at 242 MiB, with about 33,000 reclaim
events and no OOM. The work directory peaked at 992 MiB. A bundle near the
1 GiB bound roughly doubles both. A failed run keeps its container for
`docker logs minos-processor` until the next run. In a stand-in network with a fake Kuma, the processor read the
projection as UID 10005, loaded `/app/policy`, pushed `failed: fetch`
(no egress), then `idle` for the live generation, and left the work directory
empty. The watcher image refused the same candidate in 6 seconds for lack of
the workbook reader.

Full check evidence (#477, 2026-12-22, workstation, API images from the trees,
processor limits, network off). A stand-in generation 95 against the live
860 MiB bundle was `would_activate`. At 0.5 CPU, one run each, `full_check` took
11.3 seconds in 183 MiB of anonymous memory, and the check inside each build
about as much; the judgment took 1,066 seconds against 1,034 before. The memory
peaks below were measured at 2 CPUs, not 0.5. Acceptance runs its child beside
the processor and is the peak: 491 to 492 MiB of the 512 MiB limit before, 475
to 478 MiB now, two runs each, no OOM. The second check alone had raised it to
501 MiB, so the processor now returns the heap that the builds freed (about
20 MiB that glibc kept) before acceptance starts.

Schema 13 evidence (#478, 2026-12-22, same setup, on a workstation busy with
other work). The reviewed production manifest builds an 870.6 MiB schema 13
bundle. As the live bundle, a stand-in generation 95 with one changed title was
`would_activate` at 0.5 CPU in 1,143 seconds and at 2 CPUs in 664, one run each,
with the same candidate database digest. Anonymous memory peaked at 226 MiB in
the builds and at 477 and 479 MiB in acceptance, no OOM. The candidate kept
schema 13 and its database was 942.6 MiB, so one ICD-9 generation adds about
72 MiB. By that figure the 1 GiB bound leaves room for two such updates after
this bundle, not three.

Schema 14 evidence (#497, 2026-12-23, workstation, API image runtime, 0.5 CPU
and 512 MiB without swap, network off). One full build of the production dataset
with shared terminology took 626 seconds against 518 for the schema 13 build that
ran beside it, one run each. Process memory peaked at 207 MiB against 218, no
OOM; page cache filled the rest of the limit in both. The schema 14 database had
the digest of two builds outside the limits and is 752.6 MiB instead of 870.6. A
stand-in ICD-10 `016` with one changed title adds 66 MiB, 63 of them in search
tables, against 91 before. Its history check took 21.5 seconds with a 71 MiB peak
RSS. Nothing was timed on the host.

With search rows shared as well (#497, 2026-12-23, same limits), a full build took
457 seconds, one run, against 626 and 661 in two earlier runs of the build above.
Anonymous memory peaked at 190 MiB, no OOM. The database is 490.4 MiB, 95 of them
search tables instead of 358, and a build outside the limits gave the same digest.
A stand-in ICD-10 `016` with one changed title adds 2.7 MiB. Its history check took
27.0 seconds with a 122 MiB peak, more than before because each document number is
compared as the text it names. Nothing was timed on the host.

With JGP conditions, lists and memberships shared as well (#497, 2026-12-23, same
limits), a full build took 221 seconds against 457 for the build above, side by side,
one run each. Anonymous memory peaked at 212 MiB against 181, no OOM. The database is
232.4 MiB, 22 of them JGP tables instead of 279, and two builds outside the limits
gave the same digest. A stand-in JGP act with one changed code and one changed price
adds 4.2 MiB instead of 68, and a stand-in ICD-10 `016` with one changed title 2.7.
Its history check took 24.5 seconds with a 141 MiB peak RSS. The checks of the JGP
records took 14 seconds and those of the conditions 5, as before. Nothing was timed
on the host.

With the procedures of a group stored as shared sets instead of an index by group
(#497, 2026-12-23, same limits), a full build took 218 seconds against 215 for the
build above, side by side, one run each. Anonymous memory peaked at 219 MiB against
216, no OOM. The database is 232.2 MiB. The two new tables take 224 KiB, the index
they replace took 396. Growth and the history check were not measured again.

With statistics, the ICD-11 map and names under short keys and the file packed (#497,
2026-12-23, same limits), a full build took 306 seconds against 288 for the build
above, side by side on a busy workstation, one run each. Anonymous memory peaked at 203
MiB against 206, no OOM. The database is 167.4 MiB, and two builds outside the limits
gave the same digest. Packing needs free disk for a second copy of the database. A
stand-in ICD-10 `016` with one changed title adds 2.5 MiB and a statistics report 0.3.
A stand-in JGP act adds 3.8, measured without the MODTAR bindings, which pin the
real catalogs. The history check took 27 to 30 seconds with a 142 MiB peak RSS for
this build and the one above alike, two runs each, side by side. Nothing was timed on
the host.

Struck-out text check evidence (#536, 2026-12-28, busy workstation, API images from the
trees, 0.5 CPU and 512 MiB without swap, network off, sampled every 0.25 seconds, one run
each). The judgments were a stand-in ICD-10 `016` with one changed title and the real
October 2026 report against a live bundle that ended in September. With the check inside
the processor's own process, the ICD-10 judgment entered acceptance holding 200 MiB,
and the kernel killed the acceptance child at the limit; the run without the check that
was paired with it held 157 MiB. Both runs were made before the processor judged monthly
reports. The check therefore runs in a child process. Both judgments then end in
`would_activate` with the database digests of the code without the check, and none was
killed. The table was measured with the monthly report judgment in the processor:

| Anonymous memory | ICD-10, no check | ICD-10, child | Report, no check | Report, child |
| --- | ---: | ---: | ---: | ---: |
| Builds, peak | 242 MiB | 382 MiB | 238 MiB | 382 MiB |
| Held by the processor when acceptance starts | 156 MiB | 156 MiB | 156 MiB | 156 MiB |
| Acceptance, peak | 477 MiB | 476 MiB | 470 MiB | 470 MiB |
| Both builds together | 868 s | 938 s | 710 s | 787 s |

First production runs (2026-10-21, after the c0e564b API release and
`processor.yml`): the first stopped on Python 3.12 syntax in the runner (fixed
in #206). The second reported `failed: fetch`: 17 of the 23 needed blobs were
in R2, and six live inputs (three MODTAR display pages, the generation 100
MODTAR XML, the modifier binding overlay and the live ICD-10 `013` file) had
only ever been in the workstation archive. They were copied create-once with
the operator key and verified by checksum and size. The third run completed in
29 seconds with `rejected icd10-pl history/not_newer_than_live_release` for
the RSK re-export of `013`, which this change reports as unchanged instead.
The runner, the `minos_monitoring` network, the egress bridge, the read-only
key and the Kuma push all worked on the host. No host build has run yet, so
host build time is still unmeasured.

First host build (2026-11-12, #353). After #352, 21 live inputs (product
catalogs and grouping dictionaries the selection had not fetched) were copied
to R2 create-once with the operator key, which left 58 of 58 pinned blobs
present. The run judging RSK ICD-10 `015` was then killed at the old 75-minute
cap: exit 137, no OOM, and no state written. At minute 64 it used 14% of one
CPU and 210 MiB. The host has one shared vCPU; with nothing of ours busy, its
CPU pressure was about 50% and its I/O pressure about 20%. The same judgment
on a workstation in a systemd scope with the container's limits took 779
seconds and 333 CPU seconds, filled the 512 MiB cgroup with page cache and
returned `would_activate icd10-rsk-015-14aaec5db49f`. The search probe stayed
up, its median latency rising from 294 to 376 ms during the run. The cap is now
4 hours, the unit timeout 270 minutes and the Kuma push window 12 hours; the
stage lines of the next host judgment are the evidence for revisiting them.
That judgment, on 2026-11-12 after the #354 release, took 82 minutes: fetch
26 s, propose 8 s, first build 2381 s, second build 2237 s, compare 37 s and
accept 229 s. It returned `would_activate icd10-rsk-015-14aaec5db49f`, and the
processor activated `015` at 18:52:27Z with receipt 1.

Known limits, before Phase C: Kuma notifies only on a status change, so a
second refusal while the monitor is already down does not reach Telegram
(the durable per-candidate delivery in
[failed data updates](operations.md#failed-data-updates-and-telegram) is still
open). The ICD-9 bound was 92 days until 2026-11-14, when generation 94
(published 2026-11-13) added two codes from 2026-01-01, 316 days back, and
was refused; the owner raised it to 366, the policy model's ceiling (#359). A
generation whose effective day is not after the live generation's start is
still refused (`effective_day_not_after_live_release`), so the effective
bound is the smaller of 366 days and the time since the live generation
started. The processor's reports are the evidence for revisiting it.

## Data-Only Activation (#141 Phase C)

Owner decisions (2026-10-21): the processor's R2 key is read-write, so the
receipt writer needs no second key; activation outcomes go to a second
`data-activation` Kuma push monitor; the live bundle's manifest is the source
of truth; and activation starts disabled, enabled per source class.

After the judging container exits, a `would_activate` candidate has also
passed criterion 4 inside it: each reviewed search gold case for its system
that the live bundle answers in its top five on the new release's first day
must stay there (`regression/search_gold_case_lost`), and every golden real
grouping case must answer identically, since JGP catalogs keep their pinned
terminology release (`regression/grouping_golden_case_changed`). Each bundle
is asked in its own child process through the real HTTP application with one
pool lease; busy answers are asked again, and an answer that stays
unavailable fails the run (`failed: build`) rather than the candidate. The
cases ship in the API image as `/app/acceptance`, with `name-to-points-v1.json` for a
monthly report. The first build then moves
to `/var/lib/minos/processor/accepted/<database SHA-256>` with `request.json`.
An accepted bundle that no current verdict accepts any more, for example after
a policy or rules change, is deleted on the next run.

The runner, still under the deployment lock:

1. Reads `/etc/minos/processor/activation.json`. A class not listed reports
   `disabled <release>` and keeps the bundle; an absent file allows nothing. The
   classes are `icd10-pl`, `icd9-pl` and `jgp-statistics` (#365). A receipt that waits
   in `activation/pending.json` is finalized first, so an unlisted class never holds
   it back.
2. Gives each database at most two attempts, counted in
   `activation/attempts.json` before each try: every observed failed API start
   (#198) succeeded on retry. A spent budget reports
   `activation failed: retries_exhausted` until a newer candidate replaces it.
3. Calls `validation_host` in-process (its command entry point would take the
   lock again): `stage-data` copies and verifies the bundle into
   `/opt/minos/reference` and stages a deployment with the live images, code
   revision and Compose topology under the key `data-<database SHA-256>`; the
   ordinary `activate` starts the other colour, moves the edge after real
   health and restores the previous release on failure. An incomplete
   restoration stops at once (`activation failed: rollback`) and leaves the
   host for explicit operator recovery.
4. Requires the public `/readyz` to serve the candidate's dataset identity
   within a minute, else rolls back (`activation failed: verify`).
5. Writes the host receipt, prunes to the live release and its way back to the
   release before the last code release, data updates in between included (see
   [Retention](../validation/validation-deploy.md#retention)), and deletes the
   accepted copy.
6. Writes `activation/outcome.json` (root-owned, readable by the processor)
   and runs `minos processor finalize`, which appends the receipt to the R2
   `deployment-receipts/` chain and pushes `data-activation`: up with `idle` or
   `disabled <release>`, down with `activation failed: <stage>`. An activation of any
   class pushes `activated <release>` down and then up, because Kuma notifies only
   on a change and has no retries on this monitor, so Telegram names each release. For a
   monthly report the message goes on with `; lost search <name> [<groups>]` for each
   reviewed search it lost, at most two. The judgment writes them to `request.json`,
   since the stored verdict does not keep them; the runner checks their shape and
   copies them into the activation record. Each `deployment-receipts/<sequence>.json`
   names its predecessor's SHA-256; the writer verifies the whole chain first
   and creates the next key with `If-None-Match: *`; the bucket lock keeps
   receipts forever. Data-only receipts are unsigned and carry no release
   manifest (#41 still governs code). A failed receipt write after a
   successful activation reports `activation failed: receipt`: the data
   serves, its record is missing, and the outcome is kept in
   `activation/pending.json` and finalized again on each run until the
   receipt exists.

`inspect` reports the live code revision as before and the data stage as
`live_stage`, and `deploy_validation plan` refuses a bundle that drops a live
release (`bundle drops live releases`): after an activation, add the release
to the repository manifest before the next reviewed release.

Evidence (2026-10-21, workstation, API image from the tree, the processor
limits, network off): acceptance of the live bundle against itself for both
systems, four child pool loads, took 58 seconds with anonymous memory at
281 MiB and no reclaim events. In one process the second pool load reached
480 MiB and was OOM-killed, because a closed pool keeps its native dictionary
memory; hence one child per bundle, and the processor limit is now the API's
512 MiB. The transition, rollback and receipt path ran against the fake
Docker host of the validation tests. Production end to end is unexercised
until RSK or NFZ publishes a new release; no stand-in data goes live.

Host install (2026-10-22, API release bd07e2f, `processor.yml` with both Kuma
targets): the first phase C run took 44 seconds, judged `icd10-pl` as
`release_content_unchanged`, finalized `idle` to `data-activation` and left
`accepted/` empty. The owner then listed `icd10-pl` and `icd9-pl` in
`/etc/minos/processor/activation.json`.

## Schema 14 Release Rehearsal (#497)

Evidence (2026-12-24, workstation shared with other work, one run each unless
stated, nothing on the host). A disposable Compose project ran the real
`processor_host.py` and `validation_host.py` with the live production pair and the
images from the tree. Revision `e78b1b4` was rebuilt from its own source, because
its published images need a registry login. The processor container had 0.5 CPU,
512 MiB, no swap and no network. Paths, names, the registry pull, the archive
reader, Kuma and the receipt bucket were stand-ins. The two updates were stand-ins
too: ICD-10 `016` and ICD-9 generation 95, each with one changed title.

**Judging one update:**

| | Schema 13, ICD-10 | Schema 14, ICD-10 | Schema 14, ICD-9 |
| --- | ---: | ---: | ---: |
| Propose | 1.3 s | 1.5 s | 3.7 s |
| First build | 585 s | 300 s | 297 s |
| Second build | 725 s | 326 s | 298 s |
| Full check | 13.9 s | 6.3 s | 6.3 s |
| Compare with history check | 9.1 s | 30.9 s | 34.2 s |
| Acceptance | 52.3 s | 23.1 s | 22.2 s |
| Whole container | 1,391 s | 694 s | 665 s |
| Process memory, builds | 217 MiB | 242 MiB | 241 MiB |
| Process memory, acceptance | 471 MiB | 466 MiB | 474 MiB |
| Work directory, peak | 2,131 MiB | 731 MiB | 737 MiB |
| Candidate database | 961.7 MiB | 169.9 MiB | 171.2 MiB |

The schema 13 column is the old image, on a busier machine: after the rollback one
judgment there took about 1,050 seconds. No run had an OOM kill, and in each the two
builds gave the same digest. The peak of the work directory includes the packing
step.

- **Free disk.** Two builds, the packed copy and the inputs need 0.8 GiB instead of
  2.1, so the 4 GiB floor leaves room. It stays, because a bundle may still grow to
  1 GiB.
- **The 4-hour cap.** The November judgment took 82 minutes on the host and 779
  seconds on the workstation, 6.3 times as long. By that ratio schema 14 needs about
  75 minutes on the host for one release and schema 13 now 2 to 2.5 hours. One run
  judges both dictionaries, so two waiting releases take about 2.5 hours on schema 14 and
  3.7 on schema 13, close to the cap. These are estimates; the first judgment on the host
  is the measurement.

**The order of the release.** Schema 13 was live with an accepted candidate that no
one had activated. The release to schema 14 took 17 seconds to move the edge. The next
run judged the publisher file again, because a verdict names the live database, dropped
the old candidate, activated the new one and cleared the size warning. A second update
did the same for ICD-9. A further run found nothing to judge; it reported the missing
rank list of generation 95, as for any new generation. The schema 13 bundle and both
images stayed through all cleanups. With the cleanup from before #497 the first update
would have deleted them.

**The way back.** From schema 14 one rollback restored the production pair in 16.5
seconds. After two data updates three rollbacks did, in 10.0, 10.5 and 16.2 seconds,
without a pull. The old processor image then read the state file as the new one had left
it and judged both updates again on schema 13, in 2,085 seconds for the two. It activated
the newer one, ICD-9, and its cleanup removed the schema 14 bundles and images and kept
the production pair. The next run refused ICD-10 (`candidate_build_failed`): with
both updates a schema 13 database passes the 1 GiB bound. So schema 13 has room for one
more dictionary release, with or without a rollback, and schema 14 took both.

**API start and load** (`scripts/measure_api_load.py local`, 512 MiB, measured again on
2026-12-24 at `d0a7f96`; four runs for each cell, old and new in turn). For a cold start
the database was dropped from the page cache first, for a warm one it was read in full;
two starts each. Times run from the start of the container:

| | Old image, schema 13 | New image, schema 14 | New image, schema 13 |
| --- | ---: | ---: | ---: |
| Ready, 1 CPU, cold | 5.7-5.8 s | 3.8-3.9 s | 8.9-9.0 s |
| Ready, 1 CPU, warm | 4.1 s | 3.8 s | 6.5-6.6 s |
| `search_warm`, 1 CPU, cold | 7.0-7.1 s | 4.6 s | 10.1-10.3 s |
| `search_warm`, 1 CPU, warm | 4.8-4.9 s | 4.5 s | 7.2-7.3 s |
| Ready, 0.25 CPU, cold | 20.1-25.3 s | 16.2-18.2 s | 37.2-51.2 s |
| Ready, 0.25 CPU, warm | 20.3-22.9 s | 18.7-19.6 s | 28.5-33.6 s |
| `search_warm`, 0.25 CPU, cold | 24.2-29.9 s | 20.5-21.5 s | 41.2-55.0 s |
| `search_warm`, 0.25 CPU, warm | 23.6-30.2 s | 22.2-23.0 s | 32.8-37.6 s |
| Process memory, start | 316-331 MiB | 324-332 MiB | 318-335 MiB |
| Process memory, after load | 355-357 MiB | 356-366 MiB | 356-358 MiB |

The new image starts more slowly on the schema 13 bundle because that bundle's receipt
names older checking code, so the start runs the full conditions check. A release
never pairs them: the new image comes with its own bundle, and a rollback restores the
old image.

p50, p95 in ms of the answers served, each as the lowest and highest of four runs. Other
work ran on the machine, so read a difference inside the ranges as none. At 0.25 CPU:

| Route | Schema | 1 user | 4 users | 8 users | 16 users |
| --- | --- | ---: | ---: | ---: | ---: |
| Code page | 13 | 4-6, 4-117 | 98-106, 187-808 | 205-386, 396-699 | 408-789, 901-1297 |
| Code page | 14 | 4-6, 75-82 | 98-187, 194-302 | 295-371, 392-802 | 501-609, 703-1099 |
| JGP group page | 13 | 3-6, 6-73 | 120-194, 203-405 | 301-407, 601-1095 | 493-794, 900-1295 |
| JGP group page | 14 | 4, 5-6 | 193-202, 392-498 | 396-593, 691-797 | 599-705, 896-1189 |
| Search | 13 | 7-10, 84-198 | 104-191, 203-306 | 209-408, 398-722 | 500-798, 604-1101 |
| Search | 14 | 7, 75-102 | 106-197, 288-404 | 276-308, 415-599 | 573-703, 801-1199 |
| Gruper | 13 | 9-84, 196-394 | 287-292, 395-1113 | 402-580, 588-1094 | 604-906, 790-1207 |
| Gruper | 14 | 9-12, 189-300 | 201-297, 402-897 | 396-481, 510-804 | 603-796, 803-1194 |
| MCP `search_codes` | 13 | 95-103, 102-190 | 405-519, 993-1612 | 802-1611, 1095-2478 | 1506-2488, 1894-2986 |
| MCP `search_codes` | 14 | 96-98, 98-176 | 406-596, 1000-1415 | 894-1198, 1410-1908 | 1703-1999, 2202-2996 |
| MCP `get_code` | 13 | 7-13, 8-90 | 104-192, 301-901 | 600-1010, 802-1608 | 1585-2414, 1704-3302 |
| MCP `get_code` | 14 | 8-10, 9-86 | 109-201, 294-792 | 791-900, 1191-1704 | 1797-2197, 2414-3078 |
| MCP `group_case` | 13 | 12-92, 87-99 | 203-300, 305-1501 | 489-794, 602-1405 | 700-1091, 893-1577 |
| MCP `group_case` | 14 | 14-86, 86-90 | 202-296, 299-805 | 399-500, 504-900 | 702-801, 802-1007 |

At 1 CPU:

| Route | Schema | 1 user | 4 users | 8 users | 16 users |
| --- | --- | ---: | ---: | ---: | ---: |
| Code page | 13 | 3, 4-5 | 12-20, 58-67 | 21-38, 73-201 | 99-103, 152-201 |
| Code page | 14 | 4-5, 5-8 | 16-20, 64-69 | 33-67, 76-202 | 106-111, 155-203 |
| JGP group page | 13 | 3, 4-8 | 22-56, 68-70 | 73-79, 92-216 | 98-108, 154-195 |
| JGP group page | 14 | 3-4, 5-6 | 24-56, 70-76 | 86-99, 104-256 | 110-124, 171-183 |
| Search | 13 | 6, 22-34 | 17-18, 63-69 | 58-72, 90-94 | 102-107, 152-160 |
| Search | 14 | 5-7, 10-13 | 18-19, 67-71 | 64-71, 94-100 | 111-115, 165-172 |
| Gruper | 13 | 9-10, 47-60 | 31-83, 37-88 | 87-108, 87-200 | 123-133, 123-144 |
| Gruper | 14 | 9-10, 43-48 | 33-79, 33-79 | 35-97, 98-247 | 133-174, 150-192 |
| MCP `search_codes` | 13 | 19-22, 25-56 | 93-98, 100-148 | 185-196, 309-326 | 310-318, 386-460 |
| MCP `search_codes` | 14 | 19-23, 23-24 | 97-100, 106-115 | 197-202, 300-354 | 348-381, 392-483 |
| MCP `get_code` | 13 | 6, 8 | 16-53, 56-63 | 120-128, 276-303 | 323-362, 383-405 |
| MCP `get_code` | 14 | 6-7, 8-9 | 18-23, 64-73 | 170-175, 294-304 | 389-400, 418-475 |
| MCP `group_case` | 13 | 12, 13-15 | 26-38, 28-70 | 98-247, 98-247 | 132-180, 172-206 |
| MCP `group_case` | 14 | 11-13, 12-15 | 26-75, 30-90 | 76-102, 76-108 | 116-184, 116-194 |

| Refused, four runs together | Schema | 1 user | 4 users | 8 users | 16 users |
| --- | --- | ---: | ---: | ---: | ---: |
| Gruper, 0.25 CPU | 13 | 0 of 16 | 15 of 68 (22%) | 16 of 68 (24%) | 39 of 68 (57%) |
| Gruper, 0.25 CPU | 14 | 0 of 16 | 19 of 68 (28%) | 11 of 68 (16%) | 43 of 68 (63%) |
| MCP `group_case`, 0.25 CPU | 13 | 0 of 16 | 19 of 68 (28%) | 19 of 68 (28%) | 20 of 68 (29%) |
| MCP `group_case`, 0.25 CPU | 14 | 0 of 16 | 7 of 68 (10%) | 23 of 68 (34%) | 22 of 68 (32%) |
| Gruper, 1 CPU | 13 | 0 of 16 | 58 of 68 (85%) | 58 of 68 (85%) | 64 of 68 (94%) |
| Gruper, 1 CPU | 14 | 0 of 16 | 64 of 68 (94%) | 55 of 68 (81%) | 62 of 68 (91%) |
| MCP `group_case`, 1 CPU | 13 | 0 of 16 | 62 of 68 (91%) | 62 of 68 (91%) | 56 of 68 (82%) |
| MCP `group_case`, 1 CPU | 14 | 0 of 16 | 56 of 68 (82%) | 61 of 68 (90%) | 58 of 68 (85%) |

No other route refused a request, except one MCP `get_code` at sixteen users (0.25 CPU,
schema 14). MCP `search_codes` reports `BUSY` for a single dictionary inside a 200, which
the tool does not count.

Against the [objectives](../validation/api-load.md#objectives):

| Objective | Result |
| --- | --- |
| No 5xx, no transport failure | met on both, at every concurrency |
| MCP `search_codes` p95 at most 4 s, four users, 0.25 CPU | met: 993-1612 ms on schema 13, 1000-1415 on schema 14 |
| At most 5% refused per route at four users | met on every route but the two groupings, which **miss it on both formats**, as in earlier runs: the grouper admits two cases a second for the whole process |
| Process memory at most 400 MiB, no OOM kill | met: at most 366 MiB, no OOM kill |
| `/readyz` ready after every run | met |
| Latency on the public edge, one and four users | not checked: it needs the released version |
| Host memory before an activation, start on the host | not checked: host only |

CPU time for each request, measured in process on the same 3,247 requests, shows what
the load hides: a code page takes 2.3 ms on schema 14 instead of 2.0, code details
1.25 instead of 1.07, a tree step 1.14 instead of 0.95, and MCP `get_code` 4.9 instead of
4.4. Searches, groupings, JGP pages and comparisons cost the same or a little less.
Under load it shows most in `get_code`: at 1 CPU and eight users its p50 is 170-175 ms
instead of 120-128. At 0.25 CPU the ranges overlap.

**Same answers.** 430,537 requests, refusals included, went to the old image's code on
the live bundle and to this code on the schema 14 bundle. Every status and body was the
same once the dataset and database digests were masked. 17,450 were groupings (16,306
evaluated, 1,144 with an unsupported product report). 1,862 catalog comparisons, asked
in a second pass, were equal too.

## Deferred Target (#21/#141)

The following is the acceptance scope resumed on 2026-10-20. It runs in a
host-side processor container, not GitHub Actions, so step 4's protected-branch
workflow is replaced by that container with its own R2 key.

1. Verify bounded control recovery images and select exact `source_changes`
   rows with source/run/observation/revision identity assertions. Keep capture
   cursors separate from application-processing and activation checkpoints.
2. Persist candidate state, retry/coalescing/fencing and typed incidents with
   durable notification intent. Do not modify the live watcher control database
   from downstream processing or give the watcher GitHub credentials.
3. Generate pinned proposals and R2 transport selections, build/diff candidates,
   and check source-specific interpretation, correspondence, applicability,
   licensing, compatibility and representative resource evidence. Review explicit
   routine/significant-change criteria before enabling promotion. A selected-scope
   #20 diff is not a complete candidate audit.
4. Wire automatic protected-default-branch processing with a scoped read-only
   archive credential. PR jobs receive neither archive nor production credentials.
   A manual retry remains an investigation tool, not the normal update trigger.
5. Promote the exact tested compatible set through the signed/provenance release
   contract, verify actual application changes and historical dates, and restore
   the previous complete compatible set on failed post-activation checks.
6. Deliver distinct per-candidate redacted Telegram failures to the existing
   destination, including when a monitor is already down. Bound and deduplicate
   retries, preserve pending intent during outages and keep delivery failure
   independent of the activation outcome.

## Activation Risk Boundary

#41 is still open: the current validation deployment has exact digest identities
and compatible rollback, but lacks the independently signed complete release
manifest and off-host receipt chain. On 2026-10-20 the owner accepted data-only
activation without #41: data bundles activate with R2 `deployment-receipts/` and
the existing checksums, while code images stay owner-deployed under #41.
Existing source/policy/legal gates are not waived by a successful archive build.
No production configuration or notification secret changes are part of the
first chunk.
