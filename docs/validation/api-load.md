# API Load And Startup Memory (#42, #198)

Status: objectives adopted 2026-10-23 (the owner delegated their review),
local and public evidence. Not launch-capacity acceptance; #42 stays open.

## Objectives

They describe the free validation site with the MCP server (#216) on one
host CPU and 2 GiB, not a paid service. Realistic demand is a few people at
once, so the levels have distinct meanings: one user is the experience to
protect, four users is a busy moment that may slow down but stays correct,
and eight users is overload that must shed cleanly. Latency targets apply
only up to four users.

| Kind | Objective |
| --- | --- |
| Correctness, any concurrency | No edge-generated 5xx (an nginx 502, 503 or 504 without the API's JSON), no transport failure, no API 500 or `unavailable` 503 |
| Shedding | Overload answers are closed: `busy` (429), MCP `BUSY`, or the API's JSON deadline answers `query_timeout` and `evaluation_timeout` (504). At four users these stay at most 5% per route; at eight users they are not bounded |
| Readiness | `/readyz` ready after every run |
| One user, public edge, p95 | Search at most 500 ms; code and JGP pages at most 1 s; Gruper at most 1 s; one MCP tool call at most 1.5 s |
| Four users, public edge, p95 | Search at most 1.5 s; code and JGP pages at most 1.5 s; Gruper at most 1.5 s, half its 3 s evaluation deadline |
| Four users, local at 0.25 CPU, p95 | MCP `search_codes` at most 4 s (local only: one client cannot fan MCP out past the edge limit, and the CPU share does not calibrate MCP latency, see Method) |
| API memory | No OOM kill; process (anon) memory at most 400 MiB of the 512 MiB limit after load |
| Host headroom | `available_mib` at least the deploy floor (300 MiB plus one API limit) before an activation |
| Startup | Pool ready within the 120 s health start period; nine of the next ten deploys activate without a rollback in the deploy output, tracked in #198 comments |

A p95 at a deadline means most requests nearly time out, so no latency
target equals a deadline. Page cache filling the API's cgroup is not a
failure: it is reclaimed on demand, so `memory.peak` at the limit and
thousands of `memory.events max` appear on every healthy start.

## Method

`scripts/measure_api_load.py` sends a browser-shaped cycle (four searches
across ICD-10, ICD-9 and JGP plus ICD-11, a code detail, a JGP group, a
Gruper case) plus three MCP calls (`search_codes`, `get_code`, `group_case`).
Local runs add HTML code and group pages, which hold one lease across many
queries; public runs leave them out because Cloudflare answers cached pages.
Reports keep route kinds, statuses, closed error codes, timings and cgroup
memory; never queries, codes or bodies.

- `local` runs the API and edge images on a pinned bundle in a disposable
  Compose project at the production limits (API 1 CPU, 512 MiB, no swap; edge
  0.5 CPU, 64 MiB), at concurrency 1, 4, 8 and 16. Then four people group for 15 s,
  one case per 1.1 s each (the page's pace until #553, kept so that runs compare), in turn on the site and through MCP,
  while four other users send everything else (#512). It sets `CF-Connecting-IP` per
  worker to emulate distinct agents, because the edge keys the MCP limit on it.
- `public` sends 40 requests at concurrency 1, 120 at concurrency 4, then 12
  sequential MCP calls to `https://minoshealth.pl`, and stops at the first
  transport failure or 5xx other than the API's closed deadline answers. One client cannot exceed the edge's 60 per minute
  MCP limit, so MCP fan-out under load is a local measurement only.

- `address` checks the edge's limit on cases from one address (#553): four people group
  on `https://minoshealth.pl` at the page's pace, one case per 2.2 s each, for 22 s or
  until the first refusal; after 12 s a flood of 5 cases a second, under the API's own 6,
  stops at its first refusal or after 60 cases. The report says whether all the people's
  cases were answered and whether the edge refused the flood. It takes most of the
  Gruper's room for up to 12 s, so run it at a quiet time.

Bundle copies for local runs are written with `O_DIRECT`, so the container,
not the workstation, is charged for reading the database, as on the host.

The host CPU is several times slower than a workstation core. `local
--api-cpus 0.25` approximates it for the API: one-user Gruper cases take
204 ms there against a 281 ms host median that includes the network. MCP does
not scale the same way (host 882 ms against 186 ms locally for one
`search_codes` call), so MCP latency at this share is not a host estimate.

Each Gruper request logs its phases on the request line (#222): `upload_ms`,
`queue_ms`, `parse_ms`, `borrow_ms`, `evaluate_ms`, `render_ms` and
`respond_ms`, durations only. A failed or timed-out request charges its open
interval to the phase that was running, so a 3 s timeout appears in
`evaluate_ms`. Local reports add their percentiles per load phase as
`grouping_phases`, timed-out and served requests together.

## Local Evidence, 2026-10-23

API image with the #220 logging fix, production bundle `1c8f1fa1`, on an
8-core AMD Ryzen 7 255 workstation. Recent host activations loaded the
pool in 41 to 58 s against about 5 s here, so these latencies are a floor, not host
evidence. Report: `evidence/api-load/local-2026-10-23.json`.

| Phase | Search p95 | Gruper p95 | MCP `search_codes` p95 | Refusals |
| --- | ---: | ---: | ---: | --- |
| Concurrency 1, 60 requests | 22 ms | 67 ms | 64 ms | none |
| Concurrency 4, 240 requests | 521 ms | 685 ms | 1,067 ms | Gruper `busy` 1, MCP `group_case` `BUSY` 11 of 21 |
| Concurrency 8, 240 requests | 796 ms | 950 ms | 1,689 ms | search `busy` 10, Gruper 3, MCP `group_case` 14 of 21 |

- No 5xx, transport failure or OOM kill; `/readyz` ready afterwards.
- API process memory 278 MiB after startup, 328 MiB after the load.
- Gruper refusals come from its process-wide admission (burst 8, two per
  second, two workers), shared by the site and MCP. The cycle asks for about
  2.7 groupings per second, so the later MCP call usually finds the bucket
  empty. Agents get `BUSY` and retry; this is the designed bound.
- MCP `search_codes` is the slowest path: one call searches four
  dictionaries in turn.

## Gruper Under Contention (#222)

The public run's edge 504 came from Gruper cases sitting at their 3 s
evaluation deadline. At 0.25 CPU with the release image, the phase log put
nearly all of a four-user Gruper request in evaluation: `evaluate_ms` p50
1,902 ms and p95 2,690 ms, every other phase near zero. A profile of one
warm request showed 85% of its CPU in `reviewed_group_modifiers`, which
validated and reconciled the whole MODTAR dictionary again on every request
and for every valid group. Startup already validates it once per database
digest, and the bundle is immutable and checked on every lease, so the
grouper now keeps one validated reference per MODTAR and catalog release in
its release-static cache. A warm request fell from 37.5 ms to 8.8 ms with
identical answers.

Same bundle, 0.25 CPU, release image against the fix. Reports:
`evidence/api-load/local-cpu025-before-2026-10-23.json` (its phase names
predate `parse_ms` and `respond_ms`) and `local-cpu025-after-2026-10-23.json`.

| Phase | Gruper p95 | MCP `group_case` p95 | Search p95 | Search `query_timeout` |
| --- | ---: | ---: | ---: | ---: |
| Four users, before | 2,317 ms | 3,000 ms | 1,807 ms | 11 of 110 |
| Four users, after | 598 ms | 501 ms | 1,687 ms | 1 of 110 |
| Eight users, before | 3,106 ms, 1 `evaluation_timeout` | 3,195 ms | 2,194 ms | 8 of 110 |
| Eight users, after | 1,396 ms | 1,495 ms | 2,291 ms | 7 of 110 |

- No edge-generated 5xx, transport failure, API 500 or OOM kill in either
  run; `/readyz` ready afterwards. Anon memory 278 MiB after startup and
  302 MiB after the load.
- Search at this share still answered some requests with its closed
  `query_timeout`: 0.9% at four users, inside the objective, and more at
  eight. The next section removes that (#225).
- The local run never reproduced the host's edge 504 itself; #222 closes on
  the four-user public rerun.

## Release-Static Work Under Contention (#225)

Search itself was cheap: about 5 ms of CPU per request in process. At four
users the one CPU was full, and much of it was work that depends only on the
immutable bundle, repeated per request. CPU per browser-and-MCP cycle, measured
through the real app on one thread:

| Repeated work | Where | Fix |
| --- | --- | --- |
| `dataset_identity` serialised the 111 KB dataset manifest (about 1.1 ms) | every request log line, MCP's in-process calls included | remembered per frozen manifest, guarded by a weak reference |
| `MEMBERSHIP_SQL` rebuilt every group's selector reachability from condition JSON (about 9 ms) | code pages, dated JGP lists, MCP `get_code` | reachability cached per release and catalog; the per-code SQL is unchanged and an equivalence test compares it with the full query for every listed code |
| `map_rows` scanned half of `icd11_map_row` per code (3.8 ms) because bundles carry no planner statistics (#228) | code pages, MCP `get_code` | `INDEXED BY` the matching map index (0.004 ms) |
| `membership_counts` re-parsed the conditions manifests and the code count table | every word search | both cached; the dated selection still runs per request |

The caches belong to the API's verified pool and reach requests through its
leases, never a module-global release cache. Synthetic fixtures reach lists
directly, so `tests/compatibility/test_jgp_membership_cache.py` also proves the
cached JGP lists on a real bundle (`MINOS_GROUPER_BUNDLE`): every selector link
of every release and catalog, where selectors nest and about 220 lists are
shared between groups, plus every 50th listed code end to end. It passed on
the production bundle `1c8f1fa1`. One cycle fell from 129 ms to
75 ms of CPU: code page 6.8 to 1.0 ms, MCP `get_code` 28 to 6 ms, MCP
`search_codes` 31 to 19 ms.

Same bundle, 0.25 CPU, against the #222 report above. Report:
`evidence/api-load/local-cpu025-release-static-2026-10-23.json`.

| Phase | Search p95 | Search `query_timeout` | MCP `search_codes` p95 | Phase duration |
| --- | ---: | ---: | ---: | ---: |
| Four users, before | 1,687 ms | 1 of 110 | 3,498 ms | 40.9 s |
| Four users, after | 203 ms | 0 of 110 | 1,203 ms | 11.7 s |
| Eight users, before | 2,291 ms | 7 of 110 | 4,902 ms | 30.8 s |
| Eight users, after | 509 ms | 0 of 110 | 1,691 ms | 12.0 s |

- No edge 5xx, API 500 or OOM kill; `/readyz` ready afterwards; anon memory
  296 MiB after the load.
- The same requests now finish about 3.5 times faster, so the Gruper's
  process-wide admission (two per second) refuses more of them: `busy` 9 of 22
  at four users. That is its designed bound, unchanged.
- The host already met the four-user search objective before this change
  (977 ms, no deadline answers), so the 0.25 CPU share is harsher on search
  than the host. A public rerun needs the owner's approval.

## Waiting For A Lease (#296)

With four leases and four waiters the API refused requests it had already
admitted: at eight users 11 of 174 searches got `busy`, although a read takes
milliseconds. Raising the waiters to 12 makes the room match the 16 requests the
in-flight limit admits. `/readyz`, MCP tree lookups and start-up warm-up use the
pool outside that count, so a saturated pool can still refuse.

Commit `f4f91dc`, built twice with only the limit changed, production bundle,
0.25 CPU, phases 1, 4, 8 and 16, two runs each. `busy` totals across both runs,
MCP `BUSY` included, then the two runs' p95 of served requests:

| Phase | Search | Code and group pages | JSON code and group | MCP `get_code` | Search p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Four users, 4 waiters | 0 of 174 | 0 of 102 | 0 of 68 | 0 of 34 | 297, 303 ms |
| Four users, 12 waiters | 0 of 174 | 0 of 102 | 0 of 68 | 0 of 34 | 298, 299 ms |
| Eight users, 4 waiters | 11 of 174 | 5 of 102 | 4 of 68 | 1 of 34 | 500, 504 ms |
| Eight users, 12 waiters | 0 of 174 | 2 of 102 | 0 of 68 | 0 of 34 | 497, 498 ms |
| Sixteen users, 4 waiters | 153 of 174 | 94 of 102 | 58 of 68 | 32 of 34 | not comparable |
| Sixteen users, 12 waiters | 51 of 174 | 27 of 102 | 24 of 68 | 19 of 34 | not comparable |

- Sixteen-user p95s cover served requests only, and far more are served with 12
  waiters, so they do not compare. Served pages stayed at or below 1.6 s against
  the edge's 3 s read timeout. MCP `search_codes` p95 at sixteen users was 2.2
  to 2.8 s; it reports `BUSY` per dictionary inside a 200, so the table omits it.
- Anon memory after the load rose from 299 and 301 MiB to 304 and 305 MiB. No
  OOM kill, `/readyz` ready after every run.
- One group page answered 504 at sixteen users with 12 waiters, in the first
  run, before the tool told the API's page from the edge's, so its origin is
  unknown. Then 1,920 more requests at sixteen users with the classifying tool
  gave no 5xx from either. `query_timeout` on the JSON group route appeared at
  sixteen users with both limits.
- The Gruper keeps its own admission: 9 against 12 of 34 cases `busy` at eight
  users, and at four users 4 against 6, above the 5% objective as before.

Local evidence only, on code before the host run. Reports are attached to #296.

## Search Details In One Batch (#471)

A search used to load the context, attributes and supporting sources of its
results one result at a time, about 12 SQL statements each. It now reads them
for all results together, one hierarchy level per statement, so the count
depends on the depth of the dictionary and not on the number of results.

In process, the 44 searches of `tests/evaluation/search-gold-v1.json` on
`bundle-a2a3ee1`, SQLite 3.53.1, three alternating runs of each version pinned
to one core of a workstation that other jobs were also using:

| Results | Version | Statements, median and max | p50, three runs | p95, three runs |
| --- | --- | ---: | ---: | ---: |
| 10 | before | 162.5, 196 | 5.7, 5.6, 8.6 ms | 10.9, 10.6, 15.3 ms |
| 10 | after | 50, 75 | 4.4, 4.8, 4.8 ms | 7.9, 8.7, 8.5 ms |
| 20 | before | 286, 339 | 6.8, 6.5, 6.6 ms | 10.5, 10.7, 10.3 ms |
| 20 | after | 50, 75 | 5.3, 5.3, 5.3 ms | 9.7, 10.0, 8.9 ms |

`local --api-cpus 0.25`, both images at the same time on separate copies of the
bundle, three rounds, search route only:

| Users | Version | p50, three rounds | p95, three rounds | `busy`, all rounds |
| --- | --- | ---: | ---: | ---: |
| 1 | before | 9, 7, 18 ms | 103, 101, 188 ms | 0 of 72 |
| 1 | after | 8, 7, 14 ms | 108, 98, 118 ms | 0 of 72 |
| 4 | before | 200, 207, 295 ms | 313, 403, 493 ms | 0 of 261 |
| 4 | after | 101, 110, 195 ms | 207, 298, 400 ms | 0 of 261 |
| 8 | before | 397, 509, 495 ms | 607, 802, 778 ms | 0 of 261 |
| 8 | after | 208, 303, 397 ms | 403, 599, 682 ms | 0 of 261 |
| 16 | before | 702, 707, 699 ms | 906, 1,092, 896 ms | 72 of 261 |
| 16 | after | 594, 717, 595 ms | 708, 1,200, 795 ms | 35 of 261 |

- No 5xx, transport failure or OOM kill in any run; `/readyz` ready after each;
  anon memory 355 to 357 MiB with both versions.
- One user shows no clear difference: the 0.25 CPU quota pauses the API for up
  to 100 ms at a time, which hides a millisecond.
- The Gruper refused more cases at four users, 15 of 102 against 5, MCP
  included. It admits two cases a second, and faster searches make the same
  clients send cases sooner: refusals followed the offered rate in all six runs,
  from none below 2 a second to 9 at 3.1. Both versions miss the 5% objective, as
  in earlier runs.

Local evidence only; no host run.

## Bursts Of Group Pages (#467)

The API log of 2026-12-20 02:34 to 2026-12-22 00:14 UTC holds 47 refusals and
timeouts in 50,400 answers, health checks aside: 30 `busy` and 17 `query_timeout`. All 30 `busy` were
`/jgp` pages, 27 of them in one minute. In that minute a client opened 10 to 21
pages within 0.2 s, three times. The four leases served cold pages in 0.3 to
0.9 s against 12 ms when warm, so pages still queued at the fixed 0.5 s lease wait
were refused just before a lease freed, and a few met the limit of 16 requests in
flight. Bursts of the same size over warm pages answered in full. Neither
Cloudflare nor sustained load was the cause.

A cold group page read 4.4 MB of the database, more than SQLite's 2 MB cache per
connection, so every page went back to the file. Median of 19 groups, each on a
new connection, `bundle-a2a3ee1`:

| Read per page | Before | After |
| --- | ---: | ---: |
| Date calendar, a scan of every group row | 1,712 KiB | once per bundle |
| MODTAR release and binding, behind their manifest and overlay | 1,316 KiB | once per bundle |
| A group's codes, matched on `system \|\| ':' \|\| code` | 877 KiB | by primary key |
| Whole page | 4,454 KiB | 495 KiB |

A request may now also wait up to 1.5 s for a lease. What it waits beyond 0.5 s
comes off its 2.4 s read limit, so it still ends within 2.9 s, before the edge's
3 s. The API admits 24 requests at once, four leases and 20 waiters, because the
largest burst was 21.

The burst replayed: that many different group pages at once, the database dropped
from the page cache before each burst, six bursts of each size, 0.25 CPU, 512 MiB,
no edge:

| Pages at once | Version | 200 | 429 | Served p50 | Served p95 |
| --- | --- | ---: | ---: | ---: | ---: |
| 14 | before | 55 | 29 | 489 ms | 787 ms |
| 14 | after, 16 in flight | 84 | 0 | 197 ms | 387 ms |
| 14 | after, 24 in flight | 84 | 0 | 185 ms | 392 ms |
| 22 | before | 57 | 75 | 502 ms | 808 ms |
| 22 | after, 16 in flight | 96 | 36 | 201 ms | 403 ms |
| 22 | after, 24 in flight | 132 | 0 | 288 ms | 593 ms |

Mixed load, `local --api-cpus 0.25`, both images at the same time, two rounds.
`busy` totals are both rounds together, the p95s one per round:

| Users | Version | `busy`, all but the Gruper | `busy`, Gruper | Group page p95 | Search p95 |
| --- | --- | ---: | ---: | ---: | ---: |
| 4 | before | 0 of 412 | 9 of 68 | 798, 1,097 ms | 304, 296 ms |
| 4 | after | 0 of 412 | 17 of 68 | 300, 301 ms | 301, 293 ms |
| 8 | before | 0 of 412 | 14 of 68 | 906, 1,097 ms | 496, 594 ms |
| 8 | after | 0 of 412 | 22 of 68 | 604, 599 ms | 496, 488 ms |
| 16 | before | 96 of 412 | 36 of 68 | 1,097, 1,101 ms | 1,000, 800 ms |
| 16 | after | 0 of 412 | 30 of 68 | 805, 1,004 ms | 888, 902 ms |

No 5xx, transport failure or OOM kill; `/readyz` ready after each run; anon memory
356 to 357 MiB with both versions. The Gruper refused more at four and eight users.
It admits two cases a second whatever the load, and faster pages make the same
clients send cases sooner, as with #471; both versions miss the 5% objective.

3,479 answers were byte-identical before and after: every JGP group page and API
answer for today, each group on one of seven dates, catalog, scope and list pages,
and every 40th ICD-10 and ICD-9 code page.

An edge cache for `/jgp/` was considered first and would not have prevented this:
a burst asks for different pages, and on `/slowniki/` the same rule served 12 hits
of 8,213 requests (next section). The 17 timeouts are a separate matter: they came
at one to three requests at a time, across pages and search, so they look like
stalls of the host's disk, which is not confirmed.

Local evidence and one production log; the released version is not measured yet.

## Grouping Limits (#512)

Four people grouping at once were refused as `busy` by two fixed limits: the refill
of 2 cases a second for everyone together, and a third case refused at once while
two were being evaluated. Neither had been measured again since a warm grouping
became four times cheaper in #222. Now six cases a second are accepted, after the same
burst of 8, and a case may wait for a worker: its upload and this wait share three
seconds. Two evaluations at a time stay. At most 12 cases are in progress at once.

**What the host was measured at**, from its API log on 2026-12-29 (release `eae44ca`)
and the public runs of 2026-12-24:

| | Host | 0.15 CPU here | 0.25 CPU | 0.50 CPU |
| --- | ---: | ---: | ---: | ---: |
| Pool ready after a start, beside the old copy on the host | 14.5 s | 16.2 to 16.9 s | 9.4 s, 14.7 to 15.2 s beside a build | 6.9 to 7.1 s |
| Requests a second at four users | 25 to 27 | 11 | 15 to 18 | 31 to 35 |
| A warm case alone, evaluation | 11 to 15 ms | not comparable | 7 ms | 7 ms |

So the host under four users lies between 0.25 and 0.50 of a workstation core. The
numbers were chosen to hold at both, and 0.15 was checked as the worst case. The public
cycle has no pages and no MCP, so its rate is only a rough match.

**Choosing the rate.** Live bundle, API image of `eae44ca` with only the limits
changed, edge in front, versions side by side. Refused cases, site and MCP together, with
a wait of one second for a worker in every candidate (figures marked * with the final
shared wait):

| Load | CPU | Before | 4 a second | 6 a second | 8 a second |
| --- | ---: | ---: | ---: | ---: | ---: |
| Four people grouping beside four other users | 0.25 | 114 of 275 | 0 of 54 | 4 of 373 | 0 of 54 |
| The same | 0.50 | 73 of 165 | 0 of 165 | 0 of 110 | 0 of 165 |
| Four users, the tool's cycle twice more after the burst is used up | 0.50 | 42 of 68 | 12 of 68 | 0 of 68* | 0 of 68 |
| Four users, the tool's cycle | 1.00 | 21 of 34 | not run | 6 of 34* | 0 of 34 |

- Four a second runs out once the burst is used up. Eight gains nothing at the host's
  speed; its only gain is at a full workstation core, which answers about 70 requests a
  second against the host's 25 to 27. Should the host become that fast, measure again.
- With no bucket the API groups about 11 cases a second at 0.25 CPU (169 in 15 s, four
  clients, nothing else running), so six leave almost half of the processor to the rest.
- Eight clients sending cases without a pause beside four other users, 0.25 CPU, one run
  each: search p95 1,175 ms before, 995 ms at six*, 997 ms at eight. Before, a refused
  client came back at once, 1,020 requests in 15 s; now it waits in line, 71 requests.

**Choosing the wait.** Four people grouping, 6 a second:

| CPU | Refused at once | Wait of 1 s | Upload and wait share 3 s |
| ---: | ---: | ---: | ---: |
| 0.25 | 8 of 55 | 4 of 373 | 0 of 108 |
| 0.15 | not run | 9 of 116 | 0 of 72 |

The shared limit was taken: a case never takes longer than with the one-second wait (6.5 s
against the edge's 7 s), but a quick upload leaves more of it for waiting.

**The result.** Two rounds of each version at each share, side by side, before and after
in every cell, p95 in ms of the served requests of both rounds:

| CPU | Load | Refused, site | Refused, MCP | Gruper | MCP `group_case` | Search | Code | JGP |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.25 | 4 users | 0 of 34, 0 of 34 | 0 of 34, 0 of 34 | 799, 700 | 509, 1,094 | 390, 398 | 303, 305 | 312, 289 |
| 0.25 | 8 users | 0 of 34, 0 of 34 | 0 of 34, 0 of 34 | 1,002, 823 | 992, 1,207 | 714, 689 | 713, 801 | 713, 698 |
| 0.25 | 16 users | 9 of 34, 9 of 34 | 14 of 34, 7 of 34 | 1,093, 1,202 | 1,391, 1,702 | 1,182, 1,194 | 1,084, 1,088 | 1,191, 1,090 |
| 0.25 | 4 people grouping, 4 others | 25 of 54, 0 of 54 | 20 of 56, 0 of 55 | 598, 1,118 | 1,127, 1,143 | 407, 495 | 501, 621 | 401, 498 |
| 0.50 | 4 users | 14 of 34, 0 of 34 | 12 of 34, 0 of 34 | 388, 418 | 586, 266 | 176, 182 | 126, 160 | 118, 184 |
| 0.50 | 8 users | 23 of 34, 0 of 34 | 19 of 34, 0 of 34 | 327, 418 | 720, 462 | 324, 309 | 314, 330 | 331, 297 |
| 0.50 | 16 users | 19 of 34, 0 of 34 | 21 of 34, 0 of 34 | 603, 607 | 691, 821 | 510, 586 | 583, 507 | 511, 597 |
| 0.50 | 4 people grouping, 4 others | 24 of 54, 0 of 54 | 24 of 56, 0 of 56 | 284, 313 | 339, 441 | 179, 195 | 201, 202 | 187, 213 |

- At four users, and with four people grouping, nothing was refused at either share; before,
  up to 44% of the cases were, site and MCP together (48 of 110, four people grouping at
  0.50 CPU). Every p95 up to four users is inside its objective. With four people
  grouping at 0.25 CPU, search, code and JGP pages took about 90 to 120 ms longer, because
  the API now answers the cases it used to refuse.
- At sixteen users and 0.25 CPU overload is still refused as `busy`, 16 of 68 cases. No 5xx,
  transport failure or OOM kill at any level, and no other route refused a request.
- API memory after the load is 367 to 370 MiB with both versions, `/readyz` ready each time.
- At 0.15 CPU, slower than the host was at four users, four people grouping were never refused
  (0 of 72), but their p95 was 2.4 s on the site and 3.2 s through MCP, above the 1.5 s
  objective. Before it was 1.4 and 1.5 s for the half that got an answer.

**What a public run cannot show.** The 9 and 10 refusals of 15 cases in the public runs of
2026-12-24 carry no API code, so the edge answered them, not this limit. They fit the
Cloudflare rule of that time, 10 cases in 10 seconds per address, because all test users share one
address: 5 cases passed at one user and 5 or 6 more right after. The local runs give
every user an address of their own. People behind one hospital address still share one
limit, whatever the API allows; it is 30 cases since 2026-12-30 ([below](#one-address-553)).

The result rounds started the API at one CPU, waited for its warm-up and only then applied
the share, to measure a warm API as visitors meet it. Other work ran on the workstation
throughout (load 10 to 33 on 16 cores), which is why versions were always run side by side.
Local evidence only; the released version is not measured yet.

## One Address (#553)

The Cloudflare rule allows 30 cases in 10 seconds per address since 2026-12-30; before, it
allowed 10. Measured on the live site on 2026-12-30 at about 08:18 UTC, on release
`3f57168` with the new rule, by `address` from one address with an artificial case:

| Phase | Result |
| --- | --- |
| Four people at 2.2 s each, 23.7 s | 40 of 40 cases answered, p95 441 ms |
| Flood of 5 cases a second | refused at case 37; 36 answered |

`people_answered` and `flood_refused_by_edge` are both `true`.

Before the change, on 2026-12-29, with the rule of 10 and the previous release:

| Run | Result |
| --- | --- |
| 15 cases one after another, 4.6 s | all answered |
| Up to 40 one after another | refused at the 21st, after 4.4 s |
| `address`, four people at 2.2 s each | refused at the 21st, after about 11 s |
| `address`, flood | 20 sent in 3.7 s, the last 2 refused |

- The rule was documented as 10 cases in 10 seconds, but it refused later than the 11th
  each time. Do not count on the difference.
- A refusal is plain text (`error code: 1015`) with `Retry-After: 10`. Asked again after
  5 s and 9 s it said 5 and 1, and a case after 10.5 s was answered, so asking during the
  block did not extend it.
- So the page's slower pace alone did not let four people work without a pause. The rule
  had to allow at least 20; see the
  [decision](../v0.0.1/decisions.md#several-people-behind-one-address-553-2026-12-29).

To repeat the check on the live site:

```sh
uv run python -m scripts.measure_api_load address --output test-output/api-load-address.json
```

`people_answered` and `flood_refused_by_edge` must both be `true`.

## Host Run And Crawlers (#296)

Release `4f2c7a1`, 12 waiters, public path, 2026-10-31, warm caches. 0% loss and
8.6 ms to the Cloudflare address.

| Phase | Search p95 | Code JSON p95 | JGP JSON p95 | Gruper p95 |
| --- | ---: | ---: | ---: | ---: |
| One user, 40 requests | 416 ms | 287 ms | 481 ms | 401 ms |
| Four users, 120 requests | 419 ms | 306 ms | 926 ms | 742 ms |

No 5xx, `/readyz` ready, and every public objective met. Six Gruper 429s at four
users carry no API code, which fits the Cloudflare per-IP rule, since the workers
share one IP. This mix has no HTML pages and four users do not reach the 12
waiters, so it shows no regression rather than the benefit above.

Six hours of Cloudflare analytics before the fixes and on 2026-11-01:

| Measure | 2026-10-31 | 06:00 to 12:00 UTC |
| --- | ---: | ---: |
| All requests per hour | about 2,400 | 1,369 |
| Dated `/slowniki/*/jgp/` pages | about 6,700 | 1,458 |
| 409 comparison answers | about 1,390 | 125 |
| 504 answers | about 790 | 38 |

- `robots.txt` did this, not the Cache Rule. The rule took effect, but it served
  12 hits of 8,213 requests, with 5,025 misses: crawlers read each long-tail URL
  once, so there is rarely a second reader.
- Applebot fetched `robots.txt` 16 times at 16:00 UTC, then its dated pages fell
  from about 310 to about 70 an hour, and both disallowed paths stopped after its
  fetch at 05:00.
- Amazonbot's `/jgp/` and `/slowniki/*/jgp/` requests stopped together in the
  09:00 hour, from about 750 an hour, and its total fell to about 120. No
  `robots.txt` fetch carried its user agent in 23 hours, so that link is inferred
  from timing.
- Both crawlers dropped the wildcard path along with the plain prefix, so both
  honour `*` so far, on 2.5 hours of data for Amazonbot.
- The remaining `/jgp/` traffic comes from other readers. The remaining 504s are
  scattered single URLs, mostly `/jgp/` group pages.

## Edge Connection Limit (#296)

`worker_connections 128` allowed about 60 proxied requests at once, because each
holds a client and an upstream connection. That cap also hid uvicorn's limit of
64, which answers bare text. Raising only the edge brought that page back, so
both move together. Bursts of one code page through the rendered edge config:
API built from this branch with the production bundle, 1.0 CPU, 512 MiB; edge 0.5
CPU, 64 MiB:

| Edge, uvicorn | 120 at once | 200 | 400 |
| --- | ---: | ---: | ---: |
| 128, 64 | 45 resets | 140 resets | 341 resets |
| 1024, 64 | 94 bare 503 | 147 bare 503 | 399 bare 503 |
| 1024, 600 | none | none | none |

With 1024 and 600 every answer was a 200 or the API's branded `busy`. The API
peaked at 295 MiB of 512, and a stub API peaked the edge at 14 MiB of 64. A test
keeps uvicorn's limit at or above what the edge can send. Past about 500 at once
the edge resets connections. Local evidence, not a host run; cloudflared was not
in this path.

## Search Budget Margin

`scripts/check_search_budget.py` runs every letter and the 25 commonest words of
each dictionary at the API's limit of 20, and refuses at 95% of the 2,000,000
operations a search may use. On `bundle-048c57a` the broadest is `z` in ICD-11 at
about 1.76M, 88%, the same under `uv run` and in the API image, both SQLite 3.53.1.
It covers single terms only: longer queries of common words reach further and
some answer `limit_exceeded`, which is the closed answer the budget exists to give.

## Planner Statistics Review (#228)

On 2026-10-26 the production bundle (`b8a7ffdb112b`, built 2026-10-22 without
statistics) was copied and given `ANALYZE`, as the builder now does, and the
real app was driven in process through search in every system, ICD-10, ICD-9
and ICD-11 code pages, JGP API, catalog and group pages, grouping
dictionaries, a grouping and the three MCP tools: 948 statements of 84 shapes.
`EXPLAIN QUERY PLAN` for each found no full scan of a large table on a
per-request lookup. Two passes over whole small sets remain and are measured:
the JGP date calendar unions `catalog_release` and the 3,627 rows of
`group_definition` (0.55 ms, with or without statistics), and word search
walks the `concept` covering index inside its ranked query (search medians 2
to 6 ms, unchanged).

Request medians on one lease, analyzed copy against the original bundle,
were within noise for every path (for example ICD-10 text search 6.2 against
6.1 ms, JGP catalog page 8.0 against 9.6 ms, code pages under 1 ms). The two
`INDEXED BY` pins on ICD-11 map lookups:

| Lookup | Pinned, statistics | Unpinned, statistics | Pinned, none | Unpinned, none |
| --- | --- | --- | --- | --- |
| ICD-10 to ICD-11 | 0.011 ms | 0.011 ms | 0.025 ms | 3.5 ms |
| ICD-11 to ICD-10 | 0.009 ms | 0.009 ms | 0.008 ms | 2.0 ms |

With statistics the planner picks the pinned indexes on its own, so the pins
cost nothing; without them, the bundle in production today, dropping the pins
makes each lookup about 140 to 220 times slower. Application and bundle
releases deploy independently, so the pins stay.

## Startup Memory (#198)

The same bundle, each API started alone; two probes per image at 512 MiB, one per tighter limit:

| Image | Memory limit | Outcome | Anon after startup |
| --- | --- | --- | ---: |
| `a6f1e6f` (before MCP) | 512 MiB | ready in 8 to 9 s | 206 and 254 MiB |
| `987f22f` (MCP) | 512 MiB | ready in 9 to 10 s | 257 and 276 MiB |
| #220 fix | 384, 320, 288 MiB | ready in about 10 s | 262 to 277 MiB |
| #220 fix | 256 MiB | OOM kill, exit 137, `OOMKilled` true | |

Memory pressure ends in an OOM kill, never in Uvicorn's exit code 3, so
the exit-3 failures were an exception raised during startup, not the memory
limit. The MCP image is 28 MB larger on disk; its process memory difference is
within the probe noise, roughly 20 to 50 MiB, and inside the proposed 400 MiB
objective.

The first 2026-10-23 activation then failed the same way and the #199
diagnostics named the class: `QueryTimeoutError`, no memory events. The
comparison preload in `ReferencePool` ran under a 5 s total deadline and,
nested inside it, the one-second request budget for each release; the host
took 3.5 s for five releases alone on 2026-10-11, and the previous colour
shares the one CPU during activation. The guarded retry activated at
08:43:10Z. Raising only the total to 30 s (#223) was not enough: the
activation of `14e489f` failed with the same class and rolled back. Each
release now shares the 30 s preload deadline, still failing closed well
inside the 120 s health start period; a fake-clock test reproduces the
failure without the fix.

## Public Run, 2026-10-23

Release `2e35218` on the host, run from the workstation with the owner's
approval. Report: `evidence/api-load/public-2026-10-23.json`. Host
`available_mib` was 1,158 before and 1,168 after.

| Phase | Search p95 | Code p95 | JGP p95 | Gruper p95 | Outcome |
| --- | ---: | ---: | ---: | ---: | --- |
| Concurrency 1, 40 requests | 326 ms | 145 ms | 256 ms | 710 ms | all 200 |
| Concurrency 4, stopped at 64 of 120 | 1,296 ms | 1,204 ms | 1,345 ms | 3,577 ms | search `busy` 6, code `busy` 1, Gruper edge 504 1 |
| 12 sequential MCP calls | 882 ms (`search_codes`) | 888 ms (`get_code`) | | 1,321 ms (`group_case`) | all answered |

Single-user and MCP results met the proposed objectives of the time. Four
concurrent users did not: one Gruper case outlasted the edge's 7 s timeout
and the run stopped there, as designed. Served Gruper cases sat at their 3 s
evaluation deadline (median 2,981 ms); the cause and its fix are under Gruper
Under Contention. Search refusals at four users are the closed `busy` answer.
The four-user rerun on the fixed release is recorded in #222.

## Public Reruns After The Fixes, 2026-10-23

Both owner-approved, same capped mix. Reports:
`evidence/api-load/public-f9828a5-2026-10-23.json` and
`public-0cde6b7-2026-10-23.json`.

- `f9828a5` (#222 fix): 120 of 120 at four users, no 5xx. One user p95:
  search 293 ms, code 197 ms, JGP 196 ms, Gruper 731 ms; four users: search
  977 ms, code 896 ms, JGP 903 ms, Gruper 917 ms. Five Gruper 429s came from
  the Cloudflare per-IP rule, because the four workers share one IP. Every
  public objective met.
- `0cde6b7` (#225 caches): every request answered (40, 120 and 12 MCP calls),
  no 5xx, no deadline answer; correctness only. Its latencies are not
  evidence: the workstation saw 20% loss and a 591 ms average round trip to the
  Cloudflare address serving the site (0% and 8 ms to 1.1.1.1), and
  `/cdn-cgi/trace`, answered by the edge alone, took up to 2.6 s. A latency
  rerun needs a clean client path (#225).

## Public Rerun On A Clean Path, 2026-10-25

Release `a8f8662` (#225 caches and #242), owner-approved, 0% loss and about
8 ms to the Cloudflare address before and after. Report:
`evidence/api-load/public-a8f8662-2026-10-25.json`. Every request answered, no
5xx. One user p95: search 282 ms, code 426 ms, JGP 194 ms, Gruper 879 ms (the
first case after the deploy builds its caches). Four users p95: search 214 ms,
code 139 ms, JGP 204 ms, Gruper 172 ms, against 977, 896, 903 and 917 ms on
`f9828a5`. Ten Gruper 429s came from the Cloudflare per-IP rule, since all
workers share one IP. Every public objective is met.

To repeat it:

```sh
uv run python -m scripts.deploy_validation inspect
uv run python -m scripts.measure_api_load public --output test-output/api-load-public.json
uv run python -m scripts.deploy_validation inspect
```
