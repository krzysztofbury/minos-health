# Changelog

All notable changes to Minos will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project intends to follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html) after its first
release.

## [Unreleased]

These entries include public validation deployments, not a versioned product
release. No version tags or GitHub Releases have been published; the complete
signed-release and deployment-acceptance gates remain #41/#27.

### Added

- `uv run python -m scripts.deploy_tunnel metrics` reads an allowlisted set of
  `cloudflared` tunnel counters from the live tunnel's loopback `/metrics` endpoint
  without modifying the host or publishing a port (Refs #440, #327). It runs one
  short-lived unprivileged helper container from the digest-pinned `watcher` image
  already on the host (`--pull never`, `--network container:<cloudflared>`,
  `--read-only`, `--cap-drop ALL`, `no-new-privileges`, 32 MiB RAM, 16 PIDs) and
  returns only allowlisted counters and 3-digit `status_code` labels (no hostnames,
  headers or raw text).
- The Gruper lets users fill in a repeated stay with one click from ready and own sets
  (Refs #598). Five ready sets (Proteza biodra, Proteza kolana, Przepuklina pachwinowa,
  Zaćma and Pęcherzyk żółciowy, using codes from #597) fill the ward, hospitalization type,
  principal diagnosis and procedures; every field stays editable and the page names which set
  was used. Users can save the current form as a named own set in the browser
  (`localStorage` key `minos.grouper.sets.v1`, without dates or age), rename or delete it,
  and share any set by a `#` link without accounts or server storage (and without the
  hospital's own coefficient). Codes that are not valid on the service date are kept in the
  form and named explicitly. The privacy policy documents the new browser storage and
  fragment links.
- The Gruper suggests the codes that NFZ reports most often for the same patients, in both
  directions (Refs #597). K40.9 now opens 53.04, 53.05 and 53.03, where nothing opened before,
  and 53.03 opens K40.9. Each such code shows its number of patients, and the list names the
  source, the period and the limits of the numbers. Codes known only from the group conditions
  follow and keep the mark "pasuje do ...". A code with longer codes below it (Q38, which has
  Q38.1) is not offered, unless it is a procedure in the hospital list. When there is nothing to
  offer, the field says so.
  The counts come from NFZ open data (`dane.gov.pl` dataset 4896, CC0 1.0, October 2025 to
  September 2026), reduced to a table of 447 KB that ships with the application: no new bundle,
  schema or R2 file, and the site never calls `dane.gov.pl`. The answer of
  `POST /api/v1/grouping/fitting-codes` is now `minos.fitting-codes.v2`: `codes` also holds
  codes that no group condition links (`matches` 0), counted codes carry `patients`, and
  `patients_source` names the source and the period.
- The Gruper says when a group lacks only one procedure or secondary diagnosis (Refs #566).
  For M16.1 with 81.512 it shows that H13 also needs a procedure from list H1 or H2 and names
  00.781 to 00.785; one press adds the chosen code and counts the result again. A list of
  more than ten codes is a search. It shows at most three groups, only those of the reported
  operation or, without one, of the diagnosis, and no points. A group that a procedure or a
  diagnosis would each complete is shown once with both. A procedure that could not
  count is not offered; one that first needs a ward or a date says so. API answers carry the
  hints as `missing_codes` and `missing_codes_total`; `minos group` prints them. Over MCP,
  a code list that would take the trace over the result limit is replaced by its number of
  codes.
- The data processor judges a captured NFZ monthly JGP report on its timer and hands an
  accepted one to the runner (Refs #365, C4). It goes live only when the owner lists the
  new class `jgp-statistics` in `processor.yml`; until then it shows as `disabled`. An
  ICD release goes first, the extract is stored in R2 before anything is accepted, and a
  judgment that is killed or cannot finish is tried at most twice. A refusal alerts once
  with its reason. The new runner works with the previous API image, so `processor.yml`
  is applied first.
- Telegram names every activated release, ICD-9 and ICD-10 included (Refs #365). For a
  monthly report the message also names the reviewed searches that lost their group.
- The NFZ watcher archives the raw files of the two newest monthly JGP reports
  (Refs #365, C3). It fetches at most one per run through the `minos-dane-gov` Worker,
  which now also streams the exact address of a report file, checks the size against
  the `dane.gov.pl` listing and archives create-once under the SHA-256 of the received
  bytes. The public NFZ projection lists both reports and names each archived copy with
  its SHA-256 and first capture time, which `/zrodla` shows under "Szczegóły". A report
  that cannot be fetched or archived never fails the run: it records a
  `jgp_statistics_file_unavailable` incident, repeated every 7 days. Deploy
  order: API and edge, Worker, watcher. The watcher release is forward
  only: from its first completed NFZ run that reads the listing, with or without a
  capture, an older watcher does not start at all, and RSK and BAW stop with it. The API
  and edge cannot go back past this change from then on either.

- The Gruper explains the modifiers that depend on a hospital's own numbers (Refs #565): next
  to M6 it says that the hospital did at least 90 primary total hip replacements in the
  previous year. An optional field at each qualifying group takes the hospital's own
  coefficient, from 0.5 to 2, and shows the catalog points and the points with it separately,
  marked as given by the user. The value stays on the page: it is not sent or saved. With the
  field empty every result is as before. The API, MCP and command line do not change.
- The Gruper says when it has no modifiers for the service date (Refs #527), as for
  every date from 2028-01-01: the points are base points only, and NFZ orders newer
  than the one it names, the order in force for that date, may change points and
  scopes. The website shows it under the points and in the copied result; the API and
  MCP answers carry it as `tariff_notice`, `null` when modifiers are bound. When no
  group qualifies, it leaves out the sentence about base points. On a phone the result
  bar adds "bazowe" and wraps its text instead of cutting it.
- The Gruper warns next to a group whose catalog row on the service date does not list
  the scope of the reported ward (Refs #527), such as H22 for general surgery from
  2027-01-01. It is only a warning: groups, points and order stay the same. API and MCP
  answers carry it as `warnings` on each group.

### Changed

- The Gruper counts final points for service dates in 2027 (Refs #527). It uses the NFZ
  modifier table for 2027 (MODTAR generation 106, published 2026-12-31), and 2026 dates keep
  generation 105 and their results. A catalog can now hold one modifier set per year, and
  the service date picks it. The notice about missing modifiers stays for dates from
  2028-01-01. In API and MCP answers `sources.tariff_bindings` names only the set of the
  service date's year.
- Reference schema 15 is the only bundle format (Refs #527). This version refuses a schema 14
  bundle and the version before it refuses schema 15, so the image and the bundle are
  released, and rolled back, together.
- Every page runs a fixed copy of Plausible's script from our own site (Refs #473). Before,
  the script came from `plausible.io` without a pinned version, also on the Gruper. The copy
  is Plausible's published package `@plausible-analytics/tracker` 0.4.7, unchanged; a check
  fails when the served file differs from it, and the content security policy no longer
  allows scripts from `plausible.io`. What is sent stays the same: page views, engagement and
  opinion events matched the old script's in a browser comparison.
- The list in "Brakuje jednego kodu" opens by itself (Refs #580): focus, a click or the down
  arrow in the empty search shows the codes by number, all of them up to 100, else the first
  100, and a line on top of the list says so. Before, nothing showed until something was typed. Password managers are asked to leave
  the code and coefficient fields of the Gruper alone.
- The Gruper offers codes that fit the other half of the stay (Refs #580). With 81.512
  entered, the empty principal diagnosis opens with M16.0, M16.1 and S72.0 among eight codes;
  with M16.1 the empty procedure opens with 81.512. In a typed search the fitting codes come
  first and say "pasuje do 81.512", and other matches stay. The order follows how narrow the
  group's lists are, never points, and nothing is chosen for the user. A new route,
  `POST /api/v1/grouping/fitting-codes`, answers from the characteristics in force on the
  service date. It has a limit of its own for all visitors together, so it cannot take search
  or grouping down; past it the field works as before.
- The result of the Gruper includes the hospital's own coefficient (Refs #580). With 0.87 on
  H14, the summary, the card, the phone bar and the copied text read 12,193.05 points, and a
  line under the number says "14 015 pkt z katalogu × Twój współczynnik 0,87". Before, the
  leading number stayed at the catalog points. The summary shows every qualifying group in a
  row of its own, and one press uses the value for the others too. The order of the groups
  does not follow the typed value, and no group is called the highest any more.
- Updated the Python dependencies (Refs #572): at run time `fastapi` 0.169.0, `mcp`
  2.4.1, `httpx2` 2.18.2, `boto3` 1.45.8, `botocore` 1.45.10 and `apscheduler` 3.11.4, and
  in development `basedpyright`, `hypothesis` and three type stub packages. An MCP request
  on protocol `2026-07-28` with a UTF-8 BOM, a UTF-16 body or a lone surrogate escape now
  gets `-32700` (`Parse error`), as on protocol `2025-06-18` and `2025-11-25` before.
  So does JSON nested about 200 levels or deeper, which got a result or a tool error
  before.
- Updated `cloudflared` to `2026.12.2` across the runtime pins, Ansible and CI
  (Refs #458). It is a host release through `scripts/deploy_tunnel.py`; nothing changes
  on the host until the owner approves it.
- The Gruper takes modifiers from NFZ's newest table for 2026, MODTAR generation 105
  (Refs #559). Stays in May and June 2026 that group to PZA04 or PZF13 now have the child
  modifiers `17.10` (1.2, up to 2 years) and `17.11` (1.1, 3 to 8 years), as stays from
  July already had. Other groups and months are unchanged. The JGP knowledge date moves to
  2026-12-30.
- A Gruper result with several valid groups no longer scrolls sideways on a narrow phone
  (Refs #542): the highest-value badge wraps and stays inside its border. With text at
  20px the Gruper's header fits the phone too. The header change applies to every page
  below 640px: where the header is short of room, the name "Minos Health" wraps to two
  lines and the search button keeps its full size, so with text at 20px the name can take
  two lines on the terms, sources and dictionaries pages as well.
- Pages fit a phone 320 to 390px wide with text at 20px (Refs #558). Long words in the
  title of a code or JGP group page and in the name of a chosen JGP scope wrap instead of
  widening the page. Where a list is too narrow for a code beside its name, the name stands
  below the code: in the Gruper's suggestions, the dictionary trees, the code lists, the
  groups of a procedure in the search results and the JGP catalogue, where the points follow
  the name. In the dictionary trees this also happens at the default text size on phones up to
  about 350px wide. Search results no longer cut off long titles and marks. The home shortcuts
  take one column there.
  The open calendar and the sources graph fit there too, and the labels of the graph stay
  larger than at the default text size. Also at the default text size, the JGP statistics no
  longer split numbers, dates and column headings, and the argument tables on the MCP page
  keep words whole. Where one of these tables does not fit, it scrolls in its own box, which
  the keyboard can reach, and a shadow at the edge shows that it goes on. On the page of a
  JGP procedure list the mark "brak odpowiednika w wybranym słowniku" stands on a line below
  the name at every screen width, instead of covering the name and pushing the row number
  under the code. There the row number moves to a line of its own where a long word would
  run into it, and on a phone 320px wide the name has a line of its own. A word longer than
  its line, in a dictionary tree or a search result, breaks instead of leaving its row.
- A release that waits for the owner no longer holds up merges to `main` (Refs #539).
  `deploy_validation` and `deploy_watcher` accept the newest commit of remote `main` or
  an older one, with the same publish and CI proof for that exact commit, and `plan`
  prints `commits_behind_main`. They refuse a commit that is not on remote `main`, a
  revision older than the live one, and a checkout whose tool code is not that of the
  release: run a release from a checkout of its revision, also for the newest commit.
  Remote `main` is only the ref named exactly `refs/heads/main`. Before, a branch such as
  `a/refs/heads/main`, which `git ls-remote` lists first, was taken for it.
- The Gruper sends fewer requests, so more people behind one address, such as a hospital's,
  can use it at once (Refs #553). A page starts a case at most every 2.2 s instead of 1.1 s:
  Cloudflare allows 30 cases in 10 seconds per address since 2026-12-30, 10 before, and
  four people send 20. On the live site that day four people at the page's pace were all
  answered. When Cloudflare refuses the
  address, the page says why and how many seconds to wait, and sends nothing until then.
  `scripts/measure_api_load.py address` checks on the live site that four people at the
  page's pace are answered and that a flood is refused.
- Four people can group at once without being refused as `busy` (Refs #512). The API
  accepts six cases a second for everyone together instead of two, still after a burst
  of eight, and a case that finds both evaluation workers taken waits for one, up to
  three seconds with its upload, instead of being refused at once. At most 12 cases are
  in progress at a time, so slow uploads cannot take the API's room from search. The
  numbers come from load runs at CPU shares on both sides of the host's
  ([API load](docs/validation/api-load.md#grouping-limits-512)). Answers are unchanged.
  The Cloudflare rule per address is separate (#553). `scripts/measure_api_load.py local` now also measures four people grouping
  at the page's pace beside four other users.
- The site names the NFZ order behind the JGP data instead of the day the orders were
  last reviewed (Refs #535): the footer says "JGP: zarządzenie 102/2026" and the note
  under JGP results and pages "Według zarządzenia NFZ 102/2026. Nowsze mogą to
  zmienić.", with the same note in the Gruper's copied result unless the notice about
  missing modifiers there already names the order. On JGP catalog pages the line about
  the catalog's base act now says which order amended it: "Zarządzenie 46/2026/DSOZ po
  zmianach 102/2026, świadczenia od 01.07.2026." The number comes from the bundle; when
  the bundle does not record it, these additions are left out. API and MCP gain
  `order_number` (additive) in the JGP `ruleset`, in `sources` of a grouping answer
  and in `grouping` of `/api/v1/releases`; the `knowledge_as_of` fields and their
  rules are unchanged.
- The Gruper takes modifiers from NFZ's newest table, MODTAR generation 104 of
  2026-11-02 (Refs #537). The rule for bilateral hernia (section 17(6a), 1.4 for F72
  and F73 from 2026-10-01) now comes from that table as `M17` and replaces the
  supplement `manual-17-6a`. Points do not change, and a request that declares the old
  symbol keeps its result. NFZ orders are checked up to 2026-12-28. The Gruper names
  M17 with its paragraph, § 17 ust. 6a, and unticking it also removes the old symbol,
  so a page left open across the data release can take the surcharge off.
- The data build refuses an NFZ attachment (1a, 9 or a product catalog) that still
  carries struck-out text (Refs #536). NFZ marks deletions that way in its drafts, and
  the readers would have imported the deleted values, scopes and groups as valid ones.
  All 36 attachments in use pass; the financed stay of P35, struck in every act since
  101/2025, is the one reviewed exception. The same check refuses an attachment with cell
  comments, which would make it create a cell for each place they refer to. The database
  built from the current manifest is unchanged. The check runs in a child process, so the
  host processor keeps the memory it needs for its acceptance step. The catalog guide now
  lists the steps for loading the next act.
- Every workbook the data build reads is refused when a merged or linked cell range in a
  worksheet part under `xl/worksheets/` reaches past the row or column limit, or a
  hyperlink there has a child element that would replace its range (Refs #536). All
  workbooks in use pass.
- The same check now refuses workbooks whose loader would read a part, sheet or cell the
  size limits never saw (Refs #544): a workbook or shared-strings part named at another
  path, a child element that replaces a checked part name, relationship target or sheet
  identity, a sheet list with other or repeated elements, a row child that is not a
  cell, and XML stored under a binary part name (`.bin`, `.emf`), which skipped the XML
  checks. It also refuses a `type` shorthand on a workbook relationship and a shared
  formula over 256 characters, which the reader writes out again in every cell using it.
  The product catalog and ICD-11 map readers no longer take the row width from the size a
  sheet declares, which could exhaust memory or cut rows short. It also refuses what let
  a small file make the loader read one part over and over: two sheets on one worksheet
  part, two relationships of one part to one entry, a chart in a drawing and a pivot
  cache. One drawing that several sheets name is still read once for each, at most 16
  times. All workbooks in use pass and the built database is unchanged.
- A monthly JGP report is compared with the newest figures held for the same month a year
  earlier, and they may differ by 0.97 to 1.10 (Refs #365, owner's decision). Before, it
  was 0.97 to 1.03 against that month's own first report.
- Monthly JGP report parsing and automatic judgment now refuse reports with missing or
  misplaced rows (Refs #534, #365): `Tabela 2` and `Tabela 4` must each have one
  `ss:Table` whose `ss:ExpandedRowCount` matches the rows read (header rows included),
  nested worksheets and out-of-sheet/out-of-table rows are refused, and automatic
  judgment refuses a report when group and hospital-level combinations that disappeared
  from it altogether had more than 50 newest-month stays in the newest live report
  (`regression/disappeared_groups_exceed_bound`, limit approved by the owner on
  2026-12-28).
- The processor's summary line lists waiting monthly reports under `statistics`, in
  place of `manual_statistics` and `pending_statistics` (Refs #365).
- `scripts.copy_live_statistics` keeps a waiting replacement that was published on the
  same day as the live file but captured later (Refs #365).
- Suggestions list a name that begins as typed above a merely similar word (Refs #529).
  "kolono" now leads with "Kolonoskopia" instead of "koloru" in ICD-10, "prostate" with
  "Prostatektomia". Such a similar word is labelled `partial_tokens` instead of
  `prefix_tokens` in the API, CLI and MCP, and comes last among the procedures of a JGP
  answer to one word. On the live bundle a similar word stood above such a name for 6,223
  of 77,177 ICD-10, ICD-9 and JGP word beginnings before, and for none now.
  `scripts/check_suggestion_order.py` repeats the count. An inflected word the Polish
  dictionary cannot read ("wagotomii", "brachyterapii") is no similar word: it keeps its
  label and place. Typed without its Polish letters ("zatorowosci") it is labelled
  `folded_tokens` and also stays above partial matches, unless it then begins another word
  of ICD-9, ICD-10 or the JGP catalogs ("wrzodow", "wrzodowa"). With ICD-11 ticked, a
  look-alike of the same declension can still stand above an ICD-11 name that begins as
  typed ("antye", "Antyestrogen").
- Search no longer corrects an unfinished or valid word into another one (Refs #525).
  A word that is, or begins, a word of any dictionary or JGP catalog in the bundle is
  never corrected: "kolono" no longer becomes "kolano" in ICD-10. The website, API,
  CLI and MCP share the rule. On the live bundle 4,450 of 77,177 word beginnings were
  wrongly corrected before, 753 of them complete words, and none now. A finished
  misspelling that begins a known word is no longer corrected either: 46 of 7,735
  corrected one-letter typos in a sample. `scripts/check_word_beginnings.py` repeats
  the count.
- Reference schema 14 is the only bundle format (Refs #497). The build writes it for
  every dataset, and the code, queries and tests for bundles with a full copy of each
  release are gone, `scripts.compare_reference_bundles` included. A bundle of schema 2
  to 13 is refused with `reference bundle has schema 13, but this version reads only
  schema 14`; the API logs `UnsupportedSchemaError` and the data processor reports
  `failed: live_schema`. Answers, addresses and limits are the same on the live bundle,
  and a rebuild from the same inputs gives the same database. Rebuild a local bundle of
  an earlier schema with `minos data build`. The way back is the previous image with the
  same bundle. The schema 13 bundle and its images had already left the host, with the
  cleanup of the release of `1a51aac` on 2026-12-24.
- Pages say which data they show in plainer words (Refs #519). The dictionary
  list and a new footer line on every page name the versions of the live data
  instead of fixed text, a JGP answer says that orders newer than the shown date
  may change it, and the results name the button that opens the JGP catalog.
  The dictionary list leaves the sources to the dictionary pages, and labels and
  messages are shorter.
  Points read the same on every page ("4 067 pkt", a fraction only when there is
  one), the days on which the catalog changes have a label, and a closed group
  row on a code page shows the age condition below 18.
- "poniżej 18 r.ż." no longer marks a group an adult can get (Refs #519). F11F, B31
  and BU18G lose the badge in the search as well, because only one of their
  alternatives asks for an age below 18.
- A search that finds nothing shows one line instead of three empty cards: what
  was searched, to check the spelling, and a link to each searched dictionary
  (Refs #519).
- The grouper takes fewer keys and taps (Refs #519). Wards that fit the entered age
  lead the ward suggestions, the ward remembered from the search first; a ward that
  contradicts the age can be changed to its counterpart in one tap ("Zmień na
  4500"). Enter highlights the first suggestion and a second Enter picks it, so
  nothing is picked unseen. Admission, discharge and age follow each other in the
  Tab order, ArrowDown opens the calendar from the field, and the dates are no longer
  cut off.
- Search works from every page and its results start higher (Refs #519). Inner
  pages have a search field in the header, "/" focuses the search everywhere, and
  the home page starts in the search field on a computer. After a search the heading
  gives its space to the results: the first one starts about 175 px higher at 1280 px
  and 145 px higher on a phone. The four source chips share a row at 1280 px.
- Long lists are shorter to work with (Refs #519). "Zakres świadczeń" in the JGP
  catalog can be filtered by typing and puts the remembered ward first. "Mój oddział"
  says that it applies to JGP only. The source page opens with its catalog, about
  1,280 px higher on a phone, and each card shows source, date and status with the rest
  one tap away; failures stay above the catalog and the diagram follows it.
- A dictionary is one click away from every page, two taps on a phone (Refs #519).
  "Słowniki" in the header lists ICD-10, ICD-9 and ICD-11 on hover or keyboard focus
  and in the open menu.
- "Kopiuj wynik" in the grouper copies the leading group, points, reasons, service
  date, catalog date and the reference-result note as plain text (Refs #519). An
  outdated result is not copied, and nothing leaves the browser.
- The NFZ watcher reports a page only when its content changed: the title, date,
  body text, attached files or links of the article (Refs #346). Before, any byte
  of the site template opened an incident, about 20 at a time. A page without a
  complete article fails the run. `minos watcher review-incidents nfz` lists
  the open incidents in the order in which `resolve-incidents` closes them, with
  the old and new text of the changed pages. The first run that reads a page after
  the release records it without comparing it, and opens at most one
  `nfz_content_baseline` incident, which lists the pages whose bytes changed since
  they were last read. The control database schema and the cursor format are
  unchanged, so the previous watcher image still runs on the same database.
- A failed watcher run now says why in `docker logs` (Refs #455). The `Watcher
  run failed`, `expired` and `finalization failed` lines name the source, run
  ID, phase, step, error class, HTTP status, host and attempt, and the
  `reconciliation failed` line names the source, run ID and phase. Before, the
  fields were bound but never printed. Production gets this with a later watcher
  release.
- Fifteen Python dependencies are updated together (Refs #487), among them
  `rapidfuzz` 3.14.7 to 4.0.1, `fastapi` 0.168.3, `uvicorn` 0.58.0, `mcp` 2.4.0
  and `boto3` 1.45.5. Search answers are unchanged: 5,288 queries, most of them
  misspelled, over every dictionary and JGP return the same hits, order,
  scores and corrections on the schema 14 bundle. At 0.25 CPU, API start and
  search latency stay within run-to-run noise, page trees take about 0.15 s
  longer to build at start and memory after load is about 6 MiB higher. No
  package or licence is added.
- A broken `dane.gov.pl` listing no longer stops the NFZ run (Refs #520). On
  2026-12-24 the publisher answered the listing of the monthly JGP reports with
  HTTP 400 and its own error document, "all shards failed". The watcher now
  takes exactly that document for an outage of this one source, with the same
  incident and 7 days as an unreachable `dane.gov.pl`. Any other 400 still fails
  the run at once.
- An RSK outage no longer stops the NFZ watcher (Refs #510). RSK answers
  addresses outside Poland with an HTML page since 2026-12-24, and the NFZ run
  needs RSK only to cross-check the ICD-9 version. It now goes on without that
  check for up to 7 days and records one `rsk_icd9_crosscheck_unreachable`
  incident, then fails. An HTML page in place of RSK data is reported as
  `source_refused` ("refused (HTML page)" in the alert) and retried, no longer
  as `parse_error`. RSK itself stays unread from production until it has a
  Polish route.
- The watcher can read RSK through a Cloudflare Worker placed in Warsaw
  (Refs #510). `infra/cloudflare/rsk-proxy/` answers only the role catalog, the
  basic info of a resource and a file by its identifier, with its own shared
  key, and streams the 17.5 MB ICD-10 file. The RSK watcher and the ICD-9
  cross-check of the NFZ watcher both use it when it is configured, take only
  answers that Cloudflare marks as produced in Warsaw, and record that place with
  the evidence. `deploy_watcher` installs its origin and key with
  `--rsk-proxy-origin` and `--rsk-proxy-key`. Nothing changes in production until
  the Worker is deployed and a watcher release carries both. An NFZ run with less
  than 5 seconds left for the cross-check now skips it with a log line and no
  longer records an RSK outage.
- A bundle can store each fact of the code lists once instead of once per
  release (Refs #497). The dataset manifest turns this on with
  `"record_storage": "shared"` (reference schema 14). The reviewed production
  manifest now does, so the next bundle is schema 14; it goes live with a release
  of its own, and until then the processor keeps building schema 13. On the live
  dataset the database takes 167 MiB instead of 871 with the same rows, and a cold
  API start takes 3.8 s instead of 5.7 on a workstation at the production limits. A new
  ICD-10 release with one changed title adds 2.5 MiB instead of 91, a new JGP act with one changed code and price 3.8 instead of 68, and a monthly
  statistics report 0.3. Building such a bundle needs free disk for a second copy of
  its database. Group pages, statistics, ICD-11 maps, comparisons and groupings are
  the same. In such a bundle the view `jgp_change`
  lists what each act introduced, changed and ended, and `jgp_membership` shows
  which act introduced and ended a code of a group. Search gives the same
  answers in the same order, except that some broad searches which schema 13
  refuses or cuts short at the query limit now finish and show more matches; the
  limit is unchanged. `python -m scripts.compare_reference_bundles OLD NEW`
  compares every row two bundles serve across the two formats. The history check covers the new
  tables, a later table keyed by `id` alone and later columns of `name_index`,
  and refuses a later column of a shared table until it compares that column.
- The cleanup after an unattended data update keeps the way back to the release
  before the last code release (Refs #497). It counted a data update as a release,
  so the first update after a release deleted the bundle and images that a rollback
  of that release needs. `prune --keep` now counts code releases and keeps the data
  updates between them, so each update keeps its bundle until the cleanup after the
  next code release. The processor uses this once its host copy is installed again.
- The escalation policy gives an approver the same answer as the `approver`
  skill (Refs #503). An audit baseline whose counts only go down, and where
  nothing besides the counts changes, no longer escalates; one with a raised
  count or a new file still does. What an `Owner:` comment settles, and when an
  approval still counts after `main` was merged into a branch, now comes from the
  skill's section "The owner's word".
- An unattended data update is refused when it would change any content the live
  bundle serves (Refs #497). The history check now compares the rows of every
  table; before, it compared contents for five terminology tables, conditions
  and catalogs only by row count, and search tables not at all. Stored verdicts
  are judged again once. The `data-update` monitor also warns the owner once, and
  then keeps showing it, when the live bundle takes 70% of its 1 GiB size limit
  or when the next update would not fit the manifest's 16 sources or 8 JGP
  catalogs. At 871 MiB the size warning is sent on the first run after the
  release. No limit, answer or bundle format changes.
- `deploy_validation prune` no longer keeps the API image, edge image and bundle
  of every old watcher, tunnel and Kuma stage (Refs #498), which had left 8
  bundles on the host. It keeps the live release, the rollback chain, all that
  the newest stage of each service names, and older stages' own service images.
  The dry run reports how much is freed, as a range because images share layers.
  `plan` prints a `disk_warning` when the release would leave less free disk
  than the data processor needs. The processor uses the new cleanup once its
  host copy is installed again.
- A bundle can carry its name-search word indexes, so the API loads them
  instead of tokenising every name at each start (Refs #476, #472). The dataset
  manifest turns this on with `"name_index": "stored"` (reference schema 13).
  The reviewed production manifest now does (Refs #478), so the next bundle is
  schema 13; it goes live with a release of its own. On the live dataset the
  pool starts in 4.0 s instead of 5.7 s on a workstation, uses about 9 MiB less
  anonymous memory and the database grows by 10.7 MiB. Answers are identical.
  Startup refuses a schema 13 bundle whose index is missing, altered or of
  another version; bundles up to schema 12 work as before, and an older image
  refuses schema 13.
- An API start no longer re-interprets every JGP conditions release when the
  bundle proves that the same code already did (Refs #477, #472). The build runs
  the full check on the finished rows and records a receipt that names the
  dataset and the checking code. Without a matching receipt the start runs the
  full check, as before, and refuses a bundle that fails it. On the live dataset
  the pool starts in 4.0 s instead of 6.2 s on a workstation; memory, bundle size
  and every stored condition are unchanged. `deploy_validation plan` and the data
  processor now check each finished bundle in full and ignore the receipt, so the
  processor rejects a candidate with wrong conditions (`build/candidate_check_failed`)
  instead of retrying it. The `api_startup` log says which check was used in
  `conditions_check`. No schema change: older images open new bundles.
- Public text no longer calls Minos or its use non-commercial (Refs #485):
  `/llms.txt`, `/regulamin` (now effective 22.12.2026), `/dla-agentow`, the
  ICD-9 dictionary note, the MCP `minos://about` resource and `SPEC.md`.
  `/llms.txt` now asks for the source to be named and its licence followed.
  Source licences, attribution, the reference-only disclaimer and the rule
  that RSK ICD-10 must not back a paid feature are unchanged. The licence
  strings and notices of the bundle manifests follow in #490.
- The licence strings and notices in the source manifests and in both automatic
  activation policies no longer say "noncommercial" (Refs #490). They reach
  code, JGP group and list pages, the API and MCP answers through the bundle, so
  the change is public only after a new bundle is released. The licence name
  `CC BY-NC-SA 3.0 IGO`, attribution, source links, the missing NFZ licence and
  the rule on RSK content and paid features stay; no source pin, code or rule
  changes. A test keeps the word out of the manifests.

### Fixed

- The docstring of `_effective_day` in `minos.ingest.icd9_candidate` now states that the whole
  ICD-9 generation (titles, statuses, annotations and deletions included) switches on its one
  earliest cutover day, and an integration test pins that a backdated addition with a title
  edit still cuts over on that earliest day (Refs #362).
- The NFZ watcher no longer fails as `source_drift` when the newest modifier dictionary on
  the NFZ dictionary site is not the hospital one (Refs #592). On 2026-12-31 NFZ published
  the 2027 dictionaries for hospital stays, KOS-Z and outpatient care in that order, and the
  site's current version became the outpatient one. The watcher now finds the newest hospital
  version of its year in the list on that page, checks it as before (year, generation,
  publication date and file link) and archives both pages. The fix needs a watcher release.
- The tests that activate or roll back a reference release or a data update no longer depend on
  machine speed (Refs #556). They ran a healthy stand-in release against real time limits, such
  as 60 s to retire the old API, and reported a failed activation or rollback when one expired.
  Now only the tool's own waits pass time in them; the tools and their limits are unchanged.
  A stand-in `docker` call that is killed no longer damages its state, and a test of the output
  limit no longer expires its time limit first. The Kuma, tunnel and watcher release tests keep
  the tools' time limits and only get a longer guard against a hang.
- The tunnel and Kuma releases read remote `main` only from the ref named exactly
  `refs/heads/main`, and refuse when there is none (Refs #550). Before, they took the first
  line of `git ls-remote`, where a branch such as `a/refs/heads/main` comes first. They also
  fetch the branch by that full name, so a tag named `main` is no longer fetched instead. No
  release tool stops with a traceback any more because another branch listed with `main` has
  a name that is not UTF-8.
- A test now fails when any of the nine load size limits of the stored name index is removed
  or changed (Refs #494); only the limit on `lemma_words` had one. The limits are unchanged.
  The commit-hook test now writes only the `GIT_` variables it reads to its temporary folder,
  not the whole environment with any tokens in it.
- The real-Nginx route test no longer fails because Docker still lists its container after a
  successful stop (Refs #475), as daemons before 28.3 can (moby issue 50133). It waits up to
  30 s for the container to be removed, running or not, and reports a failed `docker stop`
  with Docker's own error.
- Tests that a commit hook runs in a linked worktree no longer change that repository
  (Refs #549). Git passes the hook `GIT_DIR`, `GIT_INDEX_FILE` and sometimes
  `GIT_WORK_TREE`, so tests that create their own repositories wrote to the real one:
  its config, branches and index. The test run now drops every variable that Git lists as
  bound to one repository before it collects a test.
- Over MCP, `group_case` no longer answers `LIMIT` because a grouping is larger than 256 KiB
  (Refs #573), such as M16.1 with 81.512 or E10.6 alone with `detail="trace"`, or a stay with
  a hundred diagnoses in either detail. It leaves parts out instead, only as many as needed:
  first the long parts of groups that did not qualify, then the preparation lists with their
  reasons and outcomes, and only then whole groups and the trace of groups that decide. The
  ten highest-ranked groups are never left out, and with `detail="trace"` neither are groups
  with a hint or a near miss; `summary` shows neither of the two. Each part is counted as
  `<name>_omitted`, groups left out are named by code in `groups_omitted_codes`, and
  `omitted_note` says where to read a group and its code lists. The limit, `/api/v1/group`
  and the page are unchanged.

### Added

- A reviewed release cannot drop or change a monthly JGP report that is live
  (Refs #365, C2). `deploy_validation plan` names the month and refuses the bundle;
  only the oldest of 36 may leave for a newer month, and a reviewed replacement needs
  `--replace-month`. `inspect` lists the live reports, and
  `scripts.copy_live_statistics` copies their pins into the repository manifests,
  downloading and verifying a raw report the local archive lacks.
- `minos data candidate-jgp-statistics` (operational CLI) judges one archived NFZ
  monthly JGP report against the live bundle without activating it (Refs #365, C1).
  It writes the pin and the extract itself, keeps 36 reports, holds the report to the
  owner's limits in `manifests/policy/jgp-statistics-automatic.json`, builds twice,
  and proves that nothing but that report changed. Up to two reviewed name searches
  may lose their expected group from the first five results, and the report names
  them; a search that answers with an error refuses it. All 13 past updates pass, with pins and extracts equal to the reviewed
  ones.
- Every page asks "Czego brakuje w Minos Health?" in a closed box above the
  footer links, and a link under search and grouper results opens it
  (Refs #462). A visitor can tap a role and write an e-mail with two prefilled
  questions; nothing is stored on the server and the grouper case stays. Seven
  Plausible events without properties count openings, roles and uses of the
  e-mail button. They leave the bounce rate alone, and none is sent with Do Not
  Track or Global Privacy Control on. The privacy policy describes them.
- The API counts MCP sessions and tool calls per day and tool name, with errors
  (#463). Arguments, answers, addresses and client names are not stored. The
  counts live in one file on the host that survives restarts and colour
  switches; `minos mcp-usage` reads them, and no public page shows them.
- The operations guide records where the public MCP server is listed beyond the
  official MCP Registry, how each directory gets its entry and which ones need
  an owner step (Refs #466). The registry entry 1.1.0, the live tool catalog
  and `/dla-agentow` were checked against each other on 2026-12-22 and match.
- `/llms.txt` follows the llmstxt.org format and describes the site as it is
  today (Refs #465). It has a one-paragraph summary, page address patterns,
  rules, and four sections that hold only links. It now names the Gruper, the
  dictionaries hub, ICD-11 search, the API documents and the legal pages, and
  points agents to the MCP server first. It gives the API search request with
  every search system, and `docs/api.md` now documents the same systems instead
  of calling the API ICD-9 only. `scripts/check_llms_txt.py` fails on
  a missing file, a format error or a link that does not answer 200; CI runs it
  against the real edge and API images, and it runs against production after a
  release. `llms-full.txt` was considered and rejected
  ([site audit](docs/validation/site-audit.md#llmstxt-465)).
- Every public page loads Plausible, not only the homepage, the sources page
  and the legal pages (Refs #459). Code and group pages are recorded under
  their own path; dates, list positions and page numbers are dropped, so
  `/jgp/2026-07-01/A01` counts as `/jgp/A01`. An address without a page counts
  as `/404` and a failed read as `/unavailable`, never as the typed address.
  The referrer is no longer erased but cut to its origin, so search engines
  show up as sources. Error pages name `/404` or `/unavailable` as their
  canonical path, and a further page of a code's groups names its own address.
  The privacy policy and `/gruper` describe the wider coverage, and tests
  and the site audit fail when a page ships without the tag.
- JGP statistics now include the NFZ monthly report for October 2026
  (`dane.gov.pl` resource 3219357, published 2026-12-14), so the release
  `jgp-statistics-2581-2025-09-2026-10` covers September 2025 to October 2026
  (Refs #447). NFZ replaced no earlier month, and the reviewed conditions
  manifest already lists every release the processor activated.
- `/zrodla` draws the data flow as a graph (#433, part of #427): four
  columns (publishers, Minos watchers, the data update, what you use) joined
  by curved edges, with equal-size nodes that show only a name and a status.
  Selecting a node opens its detail (what Minos takes, the last check and
  change, the next check, the official site, a link to the catalog filter,
  and the nodes it receives from and passes to) in a side panel on wide
  screens and a bottom sheet on phones and tablets (swipe down or Esc closes
  it, focus returns to the node), and lights the node's upstream and
  downstream path. Dots flow slowly along working edges and one "last run"
  pulse runs the path on load; a failed watcher stops the pulse red and its
  edges turn red and dashed, overdue edges are dotted. Nothing moves under
  reduced motion or in a hidden tab, and a button stops the motion. Without
  JavaScript the graph is still server-rendered and each node links to its
  detail below it; the static edge build shows the graph without live state.
  While the tab is visible the page checks the new exact edge route
  `/api/v1/status/sources` (the watcher's status file, `no-store`) every 50
  seconds and re-renders only the flow when the status changed or a watcher
  passed its grace, keeping an open detail; a hidden tab sends nothing.
- `/zrodla` shows the data flow above the catalog, server-rendered (#432,
  part of #427): each publisher with what Minos takes from it, its watcher and
  schedule in Polish time, the last check, the result and, on failure, a short
  Polish reason and since when; then the watchers and the data update, then
  the dictionaries, grouper and JGP pages. A watcher more than 2 hours past its
  next check reads as "no check since", every watcher past due adds a page
  notice linking `status.minoshealth.pl`, a failed watcher run marks its
  publishers "Ostatnia próba nieudana" beside their last successful check
  instead of keeping them green, and a missing or invalid status file
  keeps the flow and catalog with live state marked unavailable. The static
  edge build shows the same flow without live state.
- `/zrodla` explains why the data is not in one place (#431): who publishes
  ICD-10 PL, ICD-9 PL and the NFZ hospital orders, and where (with the legal
  basis the orders cite), what dane.gov.pl holds and how old it is (datasets
  27, 696 and 2581), and the Polish-address restriction measured from
  2026-11-10 next to the 2026-12-15 probe (both TCP) that no longer saw it.
  Every claim carries a date and an official or public evidence link; the API
  page and the static edge build render the same section, and a test checks
  both.
- The README shows the data flow from each official publisher through the
  watchers and the data update to the served pages as a Mermaid diagram with
  schedules and no live state (#434, part of #427). It is generated from the
  flow definition (`src/minos/domain/source_flow.py`), which now also names the
  served outputs and the arrows between nodes; a test and a pre-commit hook fail
  when the README block differs, and
  `uv run python -m scripts.readme_source_flow write` regenerates it.
- The watcher publishes an allowlisted public status of every source (#430,
  part of #427). After each terminal run and on startup it replaces
  `/var/lib/minos/public/status/sources.json` atomically with, per publisher
  and per watcher, the result (`ok`, `changed`, `failing`, `unknown`), last
  check, failing since, last change, next due run and a reason made only of
  the error class, HTTP status and attempt counts. A failed step is attributed
  to its publisher through the checked-in flow definition
  (`src/minos/domain/source_flow.py`), which now also holds the watcher
  schedules; archive, state and other internal failures stay on the watcher.
  Hosts, steps, run IDs and URLs never enter the file, and a failure to write
  it only logs `watcher_status_projection_failed`. The `/zrodla` page reads it
  in #432.
- `deploy_tunnel` releases the cloudflared configuration as well as its image
  (#438). `plan` renders `cloudflared-config.yml.j2` at the reviewed revision
  with the host's variables and records its SHA-256 next to the live
  configuration and Compose SHA-256; a configuration-only release is valid.
  `stage` validates the candidate with the pinned binary without network,
  `activate` installs it with the live file's owner, group and mode and
  recreates only the tunnel, and a failure or `rollback` restores the exact
  previous bytes. CI requires the release renderer and Ansible to produce
  identical files, and the Docker smoke covers configuration-only releases.
- Sweep keys in `.agents/cos.json` (#435): `bombadil_channel` names the
  notification channel for items that need the owner, and `status_page` is the
  public Uptime Kuma status page the factory sweep reads for monitor outages.
  No code in this repository reads either key.
- Watcher failure reasons (#425): a failed or expired watcher run now names
  what failed in its log line, its incident and its Kuma down push, for example
  `collect failed: nfz:dane_gov_listing HTTP 503, attempt 2/3`. The reason holds
  the phase, the endpoint group (`nfz:listing`, `nfz:baw_order_detail`,
  `baw:file_download`, `rsk:product_download` and others), the error class
  (timeout, refused connection, TLS, HTTP status with its code, parse error,
  archive, state), the host name and the attempt, and never a URL, header,
  body or exception message. `minos watcher status <source> --json` adds
  `latest_failure` and `open_outage` (when the outage began and how many runs
  have failed since), and a `jgp_statistics_unreachable` incident records the
  class of the dane.gov.pl failure it tolerated. The operations guide explains
  the fields and that Kuma's push monitor uptime is a ratio of beats, not time.
- Changed-title ceiling (#361): a terminology candidate whose kept codes
  change more than 1% of their preferred titles is refused as
  `regression/changed_preferred_descriptions_exceed_bound`, and the
  data-update monitor goes down, instead of activating automatically. A
  handful of changed titles (RSK `015`: 2, CZS generation 94: 3) still
  activates. The value and its derivation are in the decision record. The
  printed verdict and the Kuma message now carry the added, removed and
  changed-title counts, e.g. `would_activate icd10-rsk-015-... +2 -0 ~2`;
  the processor's rules version moves to 4, so stored verdicts are judged
  again.
- Browser checks in search acceptance (#407): the manual "Evaluate pinned
  offline search" workflow serves the bundle it builds through the local
  validation stack and runs the search-state and name-to-points browser checks
  against it. A branch that breaks Back or reload restore, folds or the phone
  suggestion layout now fails the workflow. The screenshots stay on the runner
  and are deleted with the bundle.
- Rank review alert (#410): the data-update processor holds its Kuma monitor
  down with `manual ranks <release id>` while a live CZS ICD-9 release, in
  force today or starting later, has no reviewed rank list, so an automatic
  ICD-9 activation that leaves procedure pages without ranks reaches the
  owner's Telegram within one processor run instead of at the next
  `deploy_validation plan`. It clears on the first run after a release binds
  the rank list. Pages still show no rank for an unbound release. A
  `data-update` message of more than twelve parts now ends with `more <n>`
  instead of failing the push. It ships
  with the next API release; the monitor and its Telegram destination are
  unchanged.
- Name search (#403): ICD-10, ICD-9, ICD-11 and JGP search now return names
  matching only some words (fuller matches first), words inside longer words
  ("kolonoskopia" finds "Fiberokolonoskopia") and misspelt words searched as
  their nearest source word, with the correction reported in `spelling`.
  Typed negation, "with"/"without" and numbers are never reversed. JGP search
  reaches groups through the procedures and diagnoses on attachment 9 lists,
  orders adult groups before under-18 ones and commonly settled groups first,
  withholds hospital groups for likely non-hospital names (non-operative ICD-9
  chapters on no defining list), and returns each group's catalog base points
  and the matching procedures; the MCP `search_codes` JGP hits carry the base
  points, `spelling`, `groups_withheld` and the procedures. Compounds,
  abbreviations and eponyms are widened to Polish words through a pinned
  word-formation table and glossary (all entries proposed, not clinically
  reviewed), each use reported with its review status. Results contradicting a
  typed qualifier rank last. Queries accept 16 words; the strict stages share
  the request's operation budget so broad queries answer instead of failing.
  The every-word stages start from the rarest query word and name ranking
  merges postings with set operations. Results are unchanged except where an
  old stage ran out of its budget share, mostly on ICD-11; that stage now
  answers. Four concurrent broad ICD-11 requests take about 250 ms at p95
  (target 300 ms), the other dictionaries under 125 ms (target 150 ms);
  `scripts/check_search_latency.py` checks this.
  `scripts/generate_name_vocabulary.py` proposes glossary terms offline with a
  local language model and filters names proposed elsewhere for ICD-9 codes
  JGP groups and ICD-10 codes; no measured table met the keep rule, so none
  ships.
  `scripts/evaluate_icd10_names.py` scores ICD-10 search on 297 everyday
  diagnosis names (`tests/evaluation/icd10-lay-names-v1.json`) and gates the
  same job.
  `scripts/evaluate_name_search.py` scores 295 price-list names
  (`tests/evaluation/name-to-points-v1.json`) without printing them and gates
  the manual search acceptance job. The indexes are built before readiness:
  about 52 MiB and 3.5 s more per API process. See
  `docs/v0.0.1/name-search.md`.
- Home search shows names as points (#403): for a name, the JGP section leads
  the page; its group rows carry their catalog base points, and the procedures
  a name reaches follow with their groups and points, adult groups first and
  codes on no list last; the rest of a procedure's groups unfold in place.
  The status line above the sections says which typed word was corrected
  ("Pokazuję wyniki dla:") and keeps its height on a phone, so painted points
  stay put while answers arrive; a quieter line in each section names the related
  words its answer searched too ("Szukam też pod pokrewnymi hasłami:"), and the
  JGP section says when groups were withheld for a non-hospital name or
  name ranking ran out of time. `tests/browser/name-points-browser.mjs` checks
  it on a licensed local bundle.
- "Mój oddział" on the home search (#403): a ward picked by its everyday name
  ("chirurgia ogólna", "interna (choroby wewnętrzne)") narrows the JGP groups
  to the catalog's scope of services for that ward. Each JGP group entry
  carries `wards`, positions in the answer's own `wards` list, read from the
  attachment 1a "Zakresy świadczeń" columns through a reviewed ward table (`minos.domain.wards`); the page filters the
  answer it holds, so the ward never leaves the browser. The picker offers the
  wards some catalog group falls in, which `/api/v1/releases` lists as
  `jgp_wards`. The JGP card's count
  line counts the groups it hid ("3 wyniki · 6 ukrytych"), a notice after the
  group list offers "Pokaż wszystkie", and a ward change over groups is announced politely. The choice is remembered for
  90 days in localStorage (`minos.search.ward.v1`) and cleared by its own
  button. `tests/browser/search-state-browser.mjs` checks it.
- Shareable home search (#403): the query, selected sources and ward are kept
  in the URL fragment (`#q=...&zrodla=icd10,icd9,jgp&oddzial=...`), restored
  on load and on Back and Forward, one history entry per search of new words.
  A fragment is never sent to the server, in a referrer or to analytics; the
  query still reaches the API only in POST bodies, and a link changes nothing
  the browser remembers.
- Codes on no JGP list point to their billable codes (#403): the JGP answer's
  procedures carry `billable_children` and `billable_child_count`, the
  listed codes below a code on no list (45.23 to 45.231 and 45.239), and the
  home search greys such a row and links each child's code page. A typed
  procedure code such as "45.23" answers with its own row, its children
  carrying their groups and points.
- MCP tools carry the same facts as the web page (#406): each `search_codes`
  JGP procedure has `billable`, `billable_child_count` and
  `billable_children` (with their group codes under a typed code), and
  `get_case_dictionaries` lists `everyday_wards`, the ward names staff use,
  each with its specialty code. The tool descriptions and output schemas name
  the new fields.
- Adopted Architecture Profile: Tier 1 in `AGENTS.md` and added a deterministic
  AST import-boundary test (`tests/test_architecture_boundaries.py`) enforcing
  dependency direction for `minos.domain`, `minos.store`, and `minos.grouper`
  in `pytest` and CI.

### Security

- The parser of monthly JGP reports holds only the current row and bounds nesting, names,
  cells and text (Refs #365), since the host now reads these outside files. A hostile file
  of 16 MiB stays under 36 MiB of memory; it could take up to 1.7 GiB before. Real reports
  give the same extracts at 36 MiB instead of 112.
- Repaired the two container checks that failed on every branch (#453). The
  watcher image pins Alpine `busybox`, `busybox-binsh` and `ssl_client` to
  `1.37.0-r34`, since Alpine 3.23 no longer serves `1.37.0-r31`, and
  `sqlite-libs` to `3.54.1-r1` (CVE-2026-119373, CVE-2026-119374,
  CVE-2026-119379, CVE-2026-119586; now `3.54.1-r2`, see Fixed). The validation API
  image pins Debian `login` and `passwd` to `1:4.13.1+dfsg1-0+deb12u1`, which fixes
  CVE-2026-150246 (shadow-utils). The validation edge image pins `busybox`,
  `busybox-binsh` and `ssl_client` to `1.37.0-r35` (CVE-2026-124747,
  CVE-2026-38754).
- The production `sshd` accepts only post-quantum hybrid key exchange (#397).
  The hardening drop-in removes classic curve25519, ECDH and finite-field
  Diffie-Hellman from OpenSSH's defaults, so the host (OpenSSH 9.6) offers only
  `sntrup761x25519-sha512@openssh.com` and picks up `mlkem768x25519-sha256` once
  the OS ships OpenSSH 9.9 or newer. A client offering only classic methods is
  refused at the handshake. `site.yml` asserts the effective list before reload
  and CI checks the rendered line for both SSH exposures.

### Fixed

- The Gruper no longer offers a modifier for a stay that its NFZ clause leaves out
  (Refs #571). Ticking one added points that NFZ does not pay, such as 20% for
  `17.16Q41` at age 66. It now checks the age for `17.16*` (under 18) and `17.12` (18 or
  over, and not a same-day stay), the principal diagnosis for `M_po_*`, `KON-P2` and
  `KON-JG`, and the procedure for `M_po_11` (13 colon operations) and `M11-H01` (81.541).
  A declared modifier outside its clause is reported as rejected, with the reason, and
  adds nothing. The other modifiers, groups and base points are unchanged. Website, API,
  MCP and command line share the change.
- The notes next to the points are Polish and carry no issue numbers (Refs #571), on the
  website, in the copied result, the API, MCP and command line. Notes that warned of
  nothing are gone, such as the one on PZF13 and `17.10`. The website says "z
  potwierdzonymi modyfikatorami" only where a modifier counts: before, it also said so
  after a later change of the case left out or rejected the ticked one.
- No reader sees `poniższa lista`, the ingest's own label for a list the source does not
  name (Refs #576); 20 conditions of the current 1a sheet and 7 of the 1ae sheet use one.
  "Dlaczego ta grupa" and its copied text say "z listy źródłowej" (A56 with I64, 04.13
  and G53.0). The group page links such a list as "rozpoznania (lista źródłowa)", its
  condition structure and its own page as "lista źródłowa". The grouping answer
  (`list_labels`, also `minos group --json` and MCP) and the JGP group and list answers
  (`label`) give an empty string; `compare_jgp_group` names such a list by its system
  alone. Named lists read as before.
- The watcher image builds again (Refs #574). It pins Alpine `sqlite-libs` 3.54.1-r2,
  because Alpine 3.23 no longer serves 3.54.1-r1 and the build stopped at the package
  layer. Alpine's r2 also backports the fixes for CVE-2026-154739 and CVE-2026-154740.
- The Gruper adds several modifiers on one stay, as the NFZ order does, instead of
  multiplying them (Refs #563). The points were wrong for such stays, and too high when
  both coefficients were above 1: PZF13 at age 2 with `17.10` and `17.16PZF13` is 20,440
  points, not 21,024. One modifier or none gives the same points as before. The value
  next to an unticked modifier is now what ticking it adds to the total shown, so it
  counts the modifiers already ticked, and a coefficient below 1 shows a plain minus.
  Two pairs that the hospital-network order does not sum, `PSZ_ONK_9` with `PSZ_2D02`
  (D02) and `PSZ_ONK_10` with `PSZ_2PZD01` (PZD01), give no total when both are ticked.
  A stay with no total now lists its modifiers as any other stay does, ticked ones
  first. Website, API, MCP and command line share the change.
- The Gruper reads conditions that take one code from one of several lists, such as
  "procedury z listy dodatkowej H1 lub H2" (Refs #564). A simple hip replacement (M16.1
  with 81.512 and 00.781) now gives H13, 11,234 points, where it showed no group. The
  same wording is now read in E23G, E24G, F11E, F11F, F12, F22, G01, G11, N25, PZF02,
  PZF05, Q42G and BU11, and in B11 for services in May and June 2026. The Gruper now
  confirms these groups or rules them out, and their pages show the structured
  conditions. N25 can only be ruled out, because its age limit in weeks is still not
  evaluated. Wording that stays uncertain, such as two codes from "A lub B", is not read.
  The change takes effect with a new data bundle.
- The validation edge image builds again (Refs #561). It pins Alpine `musl` and
  `musl-utils` 1.2.6-r5, because Alpine 3.24 no longer serves 1.2.6-r3 and every
  publish stopped at the package layer. The new version also completes the fix for
  CVE-2026-107891 and carries the one for OVE-20261229-0001.
- The private RSK capture and its validation work on btrfs, where the directory check
  listed only the entries that existed when the directory was opened (Refs #505). A
  capture there failed and was quarantined, and validation did not see a file added
  after that point.
- The opinion box browser check no longer misses the role button in its forced-colors
  step (Refs #524). It pressed while the box's `toggle` handler or the dictionary tree
  could still move the page. The forced-colors and dark-theme steps now wait for the
  tree, the open box, the handler's count and the end of the box's animations.
- The opinion box browser check no longer presses beside the box when a page's data
  arrives late (Refs #548). Its page opening now waits for the footer's data versions
  and, in a dictionary, for the tree, so every step that runs with JavaScript
  starts after that data is shown.
- A monthly JGP report that declares an unknown encoding is refused as
  `report_rejected_by_parser` instead of ending in a traceback, and a report whose
  publication date lies after its capture is refused (Refs #365).
- The browser checks escape every value they join into page code (Refs #436).
  CodeQL reported nine `js/bad-code-sanitization` alerts in the grouping, search
  and search state checks. None was exploitable: the values go to the headless
  page under test, never into HTML or the Node process. What each check asserts
  is unchanged.
- `check_monitoring` no longer has a `message` field or a `pending` list
  (Refs #457). Both were read from the public Uptime Kuma status page, which
  sends every heartbeat with an empty message, so a `pending statistics` report
  was never listed. A monitor that is not up is still named in `problems`; why
  is in the Telegram alert (and, for a watcher, `minos watcher status`), and
  `pending ...` items are in the processor's summary line in the host journal.
- A healthy release no longer fails `deploy_validation verify` because
  `/site.css` arrives late (Refs #493). The rank browser check waited for the
  page content and the font status, neither of which waits for the stylesheet;
  it now waits for the stylesheet too and still fails when the file is missing.
  The same wait is added to the JGP, JGP conditions and search recovery checks,
  which could measure overflow and take screenshots on an unstyled page.
- Code pages are less alike and easier for crawlers to reach (Refs #464). ICD-11
  chapters list codes under nested blocks (20,229 codes had no link path from
  the hub, now 3,853 extension codes), every code links the codes beside it, and
  WHO map codes missing from the Polish ICD-10 no longer link to a 404. Source
  terms shared by catalogs 1a and 1ae appear once, and each description names
  the code's own groups, inclusions, child codes or place where they fit, with a
  long note cut at a word and ending in `...`. Code links in these lists take
  keyboard focus, and a block that misses codes past the 1,200 limit says so
  under its title. ICD-9 near-copies fall
  from 45% to 23% and ICD-10 from 41% to 32%, measured by the new
  `scripts/measure_code_pages.py`; see
  [search indexing](docs/validation/search-indexing.md).
- Dependabot can propose Python updates again (Refs #468). Its updater runs an
  older uv than the exact `required-version` allowed, so every grouped run
  since 2026-12-08 failed. `required-version` is now the floor `>=0.13.7`; CI,
  the images and local checks stay on uv 0.13.12, which a test enforces, and
  `CONTRIBUTING.md` says how to check a uv bump against Dependabot.
- The NFZ watcher no longer fails as `source_drift` when the newest hospital
  order is not on the first page of the NFZ listing (#451). Since NFZ
  published order 117/2026/DGL on 2026-12-17, page 1 of the search holds only
  other orders and 102/2026/DSOZ moved to page 2. The watcher now reads up to
  five listing pages and stops at the first one with a hospital order; card,
  title, URL and date validation is unchanged, and five pages without a
  hospital order still fail the run. The open `source_drift` incidents from
  the outage stay open for the owner's review.

- The test suite no longer builds up memory across tests (#416). Each
  `PolishMorphology` allocated a native `morfeusz2` analyzer of about 9 MB
  that the library never frees; released analyzers are now reused, so a
  process holds only as many as are alive at once. A stopped API app now
  drops its reference pool, trees and sitemap, which FastAPI's endpoint
  caches otherwise kept alive (about 38 MB per app). The serial suite's
  peak went from more than 4 GB (killed) to about 770 MB. A test guard fails
  and stops the run when one test process passes 1536 MiB.
- Browser checks no longer leave headless Chrome running (#414). A timeout
  wrapper's SIGTERM, a Ctrl-C or a SIGKILL of `node` used to orphan Chrome,
  its helpers and the profile under `/tmp` (seven runs once held about 1 GB of
  RAM and 1.2 GB of tmpfs for 15 hours). All browser scripts now start Chrome
  through `tests/browser/launch-chrome.mjs`, which kills Chrome's process group
  and removes the profile and Chrome's `org.chromium.Chromium.*` or
  `com.google.Chrome.*` socket directory however `node` ends; `TMPDIR` still
  sets where profiles go. Chrome's empty url-fetcher directory and a socket
  directory it never linked stay, as the rollout guide explains. The launcher
  needs util-linux `setsid` and throws without it.
- ICD-9 code pages show their SZP rank again (#408). The 2026 rank list was
  reviewed only against CZS ICD-9 5.90, so since generation 94 (5.91, in force
  from 2026-01-01) went live on 2026-11-14 every procedure page said "Nie
  wybrano wykazu rang". The reviewed manifest now also binds the list to 5.91
  through `additional_icd9_release_ids`; the algorithm stays paired with 5.90
  for grouping, as attachment 9 still is. The build refuses an added release
  that lacks an SZP code ranked in the paired release. `deploy_validation plan` samples a
  rank from the ICD-9 release in force that day, the one the page shows, and
  refuses a bundle whose release in force has no rank list, so `verify` no
  longer checks a rank the page cannot show (#367). Shipping it needs a
  rebuilt bundle and a data release.
- Grouper suggestions reopened after a change of the service day or release
  ask again (#403) instead of showing the answer kept for the old day.
- The grouper's phone result bar moves focus to the result (#403) instead of
  leaving it on the page body, adds no history entry, and points down with an
  arrow rather than a disclosure chevron.
- JGP results name their catalog in words (#403): "katalog 1a", with the
  annex of the NFZ order in its title, instead of a bare "1a".
- The grouper names a ward that does not fit the age (#403): a children's ward
  for an adult, or an adult ward for a child when a children's code exists,
  as with a ward remembered from the home search.
- Home search suggestions show up to two lines of a name (#403), and on a
  phone the whole name under the code and source tag, so similar codes such as
  K40.3, K40.4 and K40.9 no longer end in the same ellipsis.
- Grouper points read like the rest of the site (#403): "3 959 pkt", not
  "3959,00 pkt", from one formatter the home search shares. A short stay says
  so and names the full value ("krótki pobyt (2 dni), bez modyfikatorów;
  pełna wartość 4 067 pkt"); the grouping API adds
  `base_points.standard_hundredths` for it.
- Grouper suggestions open on the phone screen (#403): a list that would fall
  below the screen or the keyboard moves its field to the top once, then
  opens below or above the field, wherever there is room.
- Back from a procedure page, a reload and Back from a newer search return the
  home search to where it was left (#403): the scroll, the open folds, a
  ward's "Pokaż wszystkie" and "Pokaż więcej" ride in the history entry and
  come back once the search has rendered again.
- The home search box no longer jumps up when the first search starts (#403):
  a typed search keeps the heading; a page opened with a search starts without
  it.
- Counts agree with their numbers in Polish (#403): "Wszystkie 33 grupy" (was
  "33 grup"), "3 najlepsze dopasowania" (was "najlepszych dopasowań"), "2
  pozycje najwyższego poziomu" (was "pozycji") and "co najmniej 2 różne listy i
  3 procedury" (was "różnych list i 3 procedur"). The home search, dictionaries and grouper share one rule,
  `window.MinosPlural` in `request.js`, and the server pages share
  `plural_pl` in `minos.http.pages`.
- The NFZ watcher no longer fails every run with `source_drift` at the CZS MODTAR
  display check after slowniki.nfz.gov.pl moved to a new server (#398). The
  current-version redirect may now have an empty body: the observation records
  its `302` status and allowlisted location and archives a body only when one
  is sent. Version-info dates shown as month-first `MM/DD/YYYY` (established from
  pages whose dates were documented earlier and from the SOAP generation date)
  are read and stored as ISO dates; day-first readings, mixed forms and invalid
  dates fail, and the label-to-generation, publication-date and pinned-XML checks
  are unchanged.
- The NFZ watcher no longer fails every run with `source_drift` when the
  President's orders listing carries an "Obwieszczenie Prezesa NFZ" card (a
  consolidated-text announcement, not an order). `parse_hospital_listing` skips a
  card only when its title is exactly that and its link is the matching
  `obwieszczenie-prezesa-nfz,<id>.html` path; any other unrecognised title or a
  mismatched link still fails, a skipped card must carry a valid `dd.mm.yyyy`
  calendar date like an order card, and the 128-card bound counts skipped cards
  (#395).

### Changed

- JGP group pages no longer answer 429 when an agent opens many at once (#467).
  In production, 27 of the 30 page 429s in 46 hours fell in one minute, when a
  client opened 10 to 21 pages within 0.2 s: each cold page read 4.4 MB, and a
  page still queued after 0.5 s was refused. A page now reads 0.5 MB, because the
  bundle's date calendar and MODTAR release details are read once and a group's
  codes are found by key. A queued request waits up to 1.5 s within the same
  2.9 s total, and the API admits 24 requests at once instead of 16. Answers are
  unchanged ([API load](docs/validation/api-load.md)).
- An ICD search loads the context, attributes and supporting sources of all its
  results together instead of about 12 SQL statements per result (#471). Over the
  search gold set the median falls from 162.5 to 50 statements at 10 results and
  no longer grows with the number of results; answers and limits are unchanged.
  Search p50 at four users and 0.25 CPU fell by about 100 ms in each of three
  paired local runs ([API load](docs/validation/api-load.md)).
- `AGENTS.md` Operator Checks: `check_monitoring` shows no push message,
  because the public status page omits it; a watcher failure's reason is in
  the Telegram alert and in `minos watcher status`; `operations.md` no
  longer says it lists a pending statistics report (Refs #451, Refs #457).
- `/zrodla` copy of "Dlaczego dane nie są w jednym miejscu" and "Jak czytać
  daty" rewritten to be easier to read (#449): a one-line intro, shorter
  sentences, one fact per item, and the dane.gov.pl facts grouped under their
  own heading "A co z dane.gov.pl?". No fact, date or evidence link changed.
- Tunnel origin keepalive (#327): cloudflared now closes idle connections to
  the edge after 10 seconds, before nginx's 15-second `keepalive_timeout`, so
  it never reuses a connection nginx has just closed. This is a hypothesis
  for the 520s of 2026-11-03, not a confirmed cause. A validation host keeps
  the old 90-second default until `deploy_tunnel` releases the new file
  (#438).
- The edge-recreation figure in the #192 decision now gives the measured
  production value (about 24 seconds of 502 on 2026-10-19) instead of "about
  one second".
- Agent and release docs (retro of 2026-12-15): an owner approval also covers
  the head a conflict-free `agent-merge --update` of `main` creates
  (`.agents/escalation.md`); the live host takes an `sshd` drop-in change
  through `ssh-tailnet.yml` private stage, then a manual `sshd -T` check;
  the documented Ansible commands pin `uvx --python 3.14`, because
  ansible-core 2.21.4 does not import on Python 3.15; `available_mib` in
  release events is host memory, not disk; Kuma is planned after a tunnel
  release, at a fresh plan path.
- Agent docs (retro of 2026-12-16): an owner approval also covers a `main`
  merge whose only hand-resolved conflict is in `CHANGELOG.md`, after the
  approver checks that outside `CHANGELOG.md` it brings in only the lines of
  the `main` commits and that the pull request's own entry is kept word for
  word (`.agents/escalation.md`); a closing word (close, fix or resolve, in
  any form) goes before an issue number only on the `Closes #N` line, since
  GitHub closes every issue so named in a pull request's title, body or
  commits at merge (`AGENTS.md`).

- Search evaluation pins ICD-10 PL `015` (#407): RSK withdrew `013`, so the
  manual search-evaluation job could not fetch its pinned file. Its
  composition, conditions binding, reviewed synonyms and gold and safety
  fixtures now name `icd10-rsk-015-14aaec5db49f`, the release production
  serves since 2026-11-12. Production data is unchanged.
- Updated `cloudflared` to `2026.12.0` and Uptime Kuma to `2.5.13` across the
  runtime pins, Ansible, CI and docs (#420). Both are host releases through
  `scripts/deploy_tunnel.py` and `scripts/deploy_kuma.py`; nothing changes on
  the host until the owner approves them.
- A designed not-found page (#411): every page 404 a browser can reach, from
  the edge (an unknown address) or the API (an unknown code, a malformed date,
  a JGP membership page past the last one), shows one page that says "Nie ma
  takiej strony" in plain Polish, offers a working search box that opens the
  home search with the query in the URL fragment, and links the ICD-10 and
  ICD-9 dictionaries, the JGP groups and the grouper. An unknown code still
  names the code and the dictionary. Page routes no longer answer the API's
  JSON envelope; API routes keep their JSON errors. It ships with the next
  site and API release.
- The privacy policy says the home search keeps its place (scroll, open
  lists, the "Pokaż wszystkie" and "Pokaż więcej" choices, the followed result
  link and the heading layout) with the query in the tab's history entry, never in the link or on the
  server, and is in force from 12.12.2026 (#403); that date must match the
  release day.
- On a phone with results the home search folds its source chips behind a
  "Źródła (N)" button and moves the patient-data note below the results
  (#403), so the first points of a typed name sit in the first screen.
- Home search suggestions rank by match strength across sources (#403): an
  exact title or code leads, related-word hits come last, and equal matches
  keep their dictionary together ("kolonoskopia" leads with 45.23, not Z94.8).
- The JGP card leads with the groups the best procedures reach (#403): a
  group only weakly matching procedures or partly matching group names reach
  is marked `secondary` in the JGP answer (none on a day without procedure
  lists), follows every other group and
  folds under "Słabiej dopasowane" on the home page; with a ward the card also
  takes the ward's groups from the procedure rows. Price-list top 5 rose from
  183 to 184 of 213, the first group from 129 to 134; development top 5 fell
  from 94 to 92 and high-confidence top 5 from 79 to 77. The evaluation floors
  rose to the new CI-composed result (top 5 0.83, first 0.54, held-out 0.80).
- The grouper asks for a whole stay on one screen (#403): diagnoses and
  procedures picked by name ("przepuklina pachwinowa" finds K40.9) or code,
  the stay's dates, age and ward, and the remaining facts folded under
  "Pozostałe fakty" with defaults preselected (hospitalization, service date
  and reporting month from the discharge date, no discharge mode, a complete
  report without products). Once the required facts are filled the group and
  its points appear without a click and follow every edit: typing settles for
  500 ms, requests start at most once per 1.1 s and neither a busy answer nor
  a busy code suggestion is retried automatically, an edit dims the old answer
  instead of clearing it, and painted points do not move. The result stays in
  view beside the form, and on a phone a bar at the bottom of the screen shows
  the group and points. The ward is found by
  its everyday name ("chirurgia ogólna" is specialty 4500), the home search's
  remembered ward is preselected and only read, and
  `GET /api/v1/grouping/dictionaries` lists the everyday wards as `wards`.
  A `?` explanation opens on click, tap, Enter or hover, not on focus, and
  closes with Escape.
  Case facts still travel only in POST bodies. See
  `docs/v0.0.1/grouping-interface.md`.

- Suggestions start at three letters, or at two characters of a code ("I1",
  "45"), on the home search (two characters for everything before) and in
  the grouper's diagnosis, procedure and ward fields (#403).

- Pinned Debian Bookworm `util-linux` (`2.38.1-5+deb12u4`, `bsdutils`
  `1:2.38.1-5+deb12u4`, CVE-2026-53613) and `glibc` (`libc-bin`/`libc6`
  `2.36-9+deb12u15`, CVE-2026-136270) security updates in
  `packaging/api/Dockerfile`.

- Added `HEL` to `minos-dane-gov`'s `ALLOWED_COLOS` (`WAW,HEL`) after
  Cloudflare moved the production host's Worker traffic from `WAW` to `HEL` on
  2026-11-27, and added bounded per-request retries (3 attempts, 0.5s and 1.5s
  backoff) on transient transport errors and retryable HTTP statuses in
  `src/minos/ingest/watchers/eli/client.py` so intermittent Sejm ELI connection
  resets do not abort the full NFZ watcher run.
- Updated `cloudflared` to `2026.11.1`, Uptime Kuma to `2.5.12` across the
  runtime pins, Ansible, CI and docs, and took the weekly Python dependency
  updates (`fastapi` `0.165.1`, `uvicorn` `0.55.0`, `httpx` `0.29.0`,
  `pydantic` `2.14.4`, `pydantic-settings` `2.16.4`, `boto3`/`botocore`,
  `rapidfuzz`, `pyyaml`, `httpx2`, `pip-licenses`, `ruff`, `zizmor`,
  `hypothesis`, type stubs) while holding `morfeusz2` at `1.99.15` (ignored in
  Dependabot until `MORPHOLOGY_VERSION` is intentionally bumped).
- Sped up CI and validation workflows: parallelized `pytest` with `pytest-xdist`
  (`-n auto -q`), cached `~/.cache/pre-commit`, pinned `uv` `0.13.12` across
  `pyproject.toml`, workflows and Dockerfiles with a drift test, enabled
  `setup-uv` caching in `reference-validation.yml` and `search-acceptance.yml`,
  moved Trivy's cache to `${{ runner.temp }}/trivy-cache` and scoped the sdist
  so `uv build --no-sources` no longer packs Trivy's database, reordered
  Dockerfile layers with push/dispatch-gated BuildKit GHA caching, dropped
  duplicate pre-commit/pytest CI steps, and split `ci.yml` into parallel jobs
  behind the `Verify` gate job.
- Updated `filelock` to `4.3.3` (CVE fixes), pinned Alpine `busybox`/`ssl_client`
  `1.37.0-r31` and `libcrypto3`/`libssl3` `3.5.10-r0` in `Dockerfile`, refreshed
  `packaging/validation-edge/Dockerfile` to `busybox`/`ssl_client` `1.37.0-r32`,
  `libxml2` `2.13.9-r5`, and `libcrypto3`/`libssl3` `3.5.10-r0`, and pinned
  Debian `linux-pam`, `libzstd1`, and `zlib1g` security updates in
  `packaging/api/Dockerfile`.

### Added

- A test and comment audit: comments that only restated the code are gone,
  low-value tests are marked `to_delete` with an issue each, and
  `scripts/audit_ratchet.py` (a pre-commit hook) keeps comment and marker
  counts from rising in Python, SQL, JavaScript, HTML and CSS. Ruff now
  rejects TODO-style comments and commented-out code.
- The validation edge pins Alpine `libexpat` 2.11.0-r0: Alpine 3.24 no longer
  serves 2.10.0-r0, so the edge image could not build. It also pins `libxml2`
  2.13.9-r3 for CVE-2026-86144 (HIGH), which the edge scan found the same day.
- JGP statistics now include the NFZ monthly report for September 2026
  (`dane.gov.pl` resource 3001500, published 2026-11-17), so the release
  covers September 2025 to September 2026. Automatic activation of later
  reports is #365. The reviewed conditions manifest now also pins the releases
  the processor activated: RSK ICD-10 `015` (2026-11-12) and CZS ICD-9
  generation 94 with its NFZ 5.91 workbook (2026-11-14), copied from the live
  bundle's manifest, so a reviewed release no longer drops them.
- The NFZ watcher can read the `dane.gov.pl` dataset 2581 listing through
  `minos-dane-gov`, a Cloudflare Worker that calls `dane.gov.pl` from Warsaw
  (#349). `dane.gov.pl` has answered only Polish addresses since 2026-11-10
  and the host leaves through a Finnish one. The Worker answers only that one
  request, needs a shared key, and reports its Cloudflare location, which the
  evidence records next to the canonical source URL. Outside Warsaw it answers
  503 at once, which keeps the outage inside the 7-day grace. The watcher
  reads the Worker origin and key file from its environment and calls
  `dane.gov.pl` directly without them. `deploy_watcher` installs both with a
  release (`--dane-gov-proxy-origin`, `--dane-gov-proxy-key`).
- Each finished stage of a processor judgment (`fetch`, `propose`, both
  builds, `compare`, `accept`) writes one journal line with its seconds, so a
  run killed at its cap shows the stage it was in (#353).
- RSK ICD-10 corrections activate automatically (#351). RSK replaced `013`
  with `015` under the same 2025-10-17 validity start, so every data-update run
  since 2026-11-11 refused it as `not_newer_than_live_release` and held the
  monitor down. A newer numbered version whose start is not after the live
  release now applies to service dates from its RSK file creation; earlier
  dates keep the live release, which the JGP conditions pin. The parser reads
  the RSK3 export format of `015`: the namespace without a trailing slash,
  modifiers written `M00:1` and `M00.0:1`, a second node block of modifiers and
  the note groups `T10:`, `T12:` and `T14.2:`. Expanded modifiers stay
  modifiers, so `015` adds two codes, M72.3 and M72.5.
- `minos watcher resolve-incidents <source> --category <category>` closes one
  source's reviewed open incidents of one category, oldest first and at most
  1000 per call, with `--created-before` and `--dry-run`, and writes one audit
  event. Nothing closed an incident before, so the NFZ source carried 160 open
  `collection_failure` incidents after one day of retries (#344).
- Agent workflow files: `.agents/cos.json` points the chief-of-staff role at
  the project board, `.agents/escalation.md` lists what the approver role must
  hand to the owner, and `.agents/retro.jsonl` keeps the retro history in the
  repository (union merge in `.gitattributes`).

### Changed

- Automatic CZS ICD-9 activation accepts a generation that applies up to 366
  days before its publication, instead of 92 (#359). Generation 94 (5.91,
  published 2026-11-13) adds two codes from 2026-01-01, 316 days back, and was
  refused, which held the Data Update monitor down. With the new bound it is
  proposed from 2026-01-01 and generation 93 closes there.
- The `dane.gov.pl` Worker smoke in `operations.md` runs from the workstation
  with the release's key file, because the host key file exists only after the
  watcher release. The page also records the first rollout: route
  `dane-gov.minoshealth.pl/*`, and the first proxied NFZ run read from `WAW`
  (#349).
- `AGENTS.md` points substantial reviews at the `reviewer` role skill and its
  TigerStyle profile, which replaced the `pair-programmer` skill.
- `/jgp` and `/jgp/{code}` show today's catalog and group under their own URL
  instead of redirecting to the dated page, and are the indexable JGP pages:
  `index, follow`, self canonical, cached until midnight in Poland. Code pages
  and today's JGP pages link these URLs, `/sitemap-jgp.xml` lists them, and
  `robots.txt` disallows only dated JGP pages and comparisons. Search Console
  had indexed 166 of about 25,000 known pages, and no JGP URL could be indexed
  (#342).
- The `/slowniki/icd-10`, `/slowniki/icd-9` and `/slowniki/icd-11` hubs come
  from the API with plain links to the dictionary's top level, and for ICD-9 to
  the codes outside the workbook hierarchy. The tree loads from `/api/`, which
  crawlers may not fetch, so the hubs linked no code page (#342).

### Fixed

- Treat Cloudflare `522`/`524` origin-timeout answers from `minos-dane-gov` as
  retryable in `src/minos/ingest/watchers/dane_gov/client.py`, with bounded
  per-page retries (3 attempts, 0.5 s and 1.5 s backoff) and 0.5 s pacing
  between listing pages so transient upstream timeouts do not abort a
  paginated NFZ run (#369).
- NFZ watcher now reads every page of the dane.gov.pl dataset 2581 listing
  (bounded by `meta.count` up to 20 pages) and `minos-dane-gov` allows
  `&page=1..20`, so republished old reports on page 1 cannot hide a newer
  monthly JGP report on a later page (#369).
- Operations docs gave the data-update and activation push windows as
  8 hours; the owner confirmed both live monitors at 43200 seconds (12 hours)
  on 2026-12-09, the window the 4-hour processor cap needs (#370).
- FastAPI 0.163.2 for GHSA-f56c-v883-vx8r, a denial of service through
  quadratic processing of query, header and form parameters (published
  2026-11-17, affecting 0.123.2 up to 0.163.1). The weekly Python group
  proposed 0.162.5, which is still affected; this change takes the rest of
  that group (pydantic 2.14.3, loguru 0.8.0, boto3 1.44.2, botocore 1.44.3,
  ruff 0.17.5, zizmor 1.32.0 and test-only updates) with it.
- Uptime Kuma 2.5.11 for GHSA-437w-j82f-9vjh (an admin-only RCE through an
  upstream package) and the Node.js 22.23.5 security release in 2.5.10,
  released through `scripts/deploy_kuma.py`. The Kuma release smoke now
  upgrades from 2.5.9, the release production runs.
- `cloudflared` 2026.11.0 in the runtime pins, Ansible and the CI ingress
  check, released through `scripts/deploy_tunnel.py`.
- The API and standalone CLI take the rebuilt `python:3.14.10-slim-bookworm`
  and `debian:bookworm-slim` digests, and CI takes `sigstore/cosign-installer`
  4.1.3.
- The lockfile takes `opentelemetry-api` 1.45.2 for CVE-2026-126360, which
  `pip-audit` reported for 1.45.1 on 2026-11-13 and which failed every
  pull request. It arrives through FastAPI and the MCP SDK in the `api` extra.
- A processor judgment may run for 4 hours instead of 75 minutes, and the
  unit timeout is 270 minutes (#353). The first host build, of RSK ICD-10
  `015`, was killed at the old cap. The host's one shared vCPU ran it far
  slower than a workstation, which met the same container limits in 13
  minutes. The data-update and data-activation Kuma push windows grow from 8
  to 12 hours to cover a capped run after a quick one.
- The data-update processor fetches the product catalogs and grouping
  dictionaries the live bundle pins (#351). It downloaded every other pinned
  input, so each candidate built against the current live bundle would have
  failed as `build/candidate_build_failed`. A test now requires every blob a
  reviewed build reads to be a fetched input.
- The validation edge pins Alpine `libxslt` 1.1.43-r4 for CVE-2026-87636 and
  CVE-2026-9947 (HIGH): the upstream NGINX 1.31.7 digest ships 1.1.43-r3, and
  the edge image scan blocked every pull request.
- The NFZ watcher no longer goes down when `dane.gov.pl` cannot be reached.
  Since 2026-11-10 that site answers only Polish addresses, and the production
  host leaves through a Finnish one. The run keeps the monthly report state,
  raises one incident and watches its other sources; after 7 days it fails so
  the owner hears of it (#344).
- A failed durable watcher run waits 1 minute before the next claim, doubling
  to 1 hour. It used the in-run 30-second retry cap, so an unreachable upstream
  re-ran the whole NFZ collection about 24 times an hour (#344).
- The validation API image pins Debian `apt` and `libapt-pkg6.0` 2.6.2 for
  CVE-2026-109518 (HIGH, DLA-4880-1): the pinned `python:3.14.10-slim-bookworm`
  base ships 2.6.1, and the API scan blocked every pull request. APT never runs
  in the final image; the pin clears its package record.
- The validation edge also pins Alpine `musl` and `musl-utils` 1.2.6-r3 for
  CVE-2026-107891 and `zlib` 1.4-r0 for CVE-2026-85091 (HIGH): the upstream
  NGINX 1.31.7 digest ships musl 1.2.6-r2 and zlib 1.3.2-r0.
- The first requests after an API release no longer meet a cold disk (#332). The
  new API warms five searches and three code pages after startup and reports
  `search_warm` on `/readyz`; activation moves the edge once it is warm, waiting
  at most 90 seconds and never into the time the edge needs. On 2026-11-04 the
  first verify requests timed out at 2.9 to 6.8 s and took milliseconds a minute
  later.
- The validation edge pins Alpine `libexpat` 2.10.0-r0 for CVE-2026-117610 and
  CVE-2026-118370 (HIGH): the newest upstream NGINX 1.31.7 digest still ships
  2.9.0-r0, and the edge scan blocked every validation publish.
- One slow read no longer shows an error. Pages and search failed at 1 s and 2 s
  on cold reads that took milliseconds a moment later. Each request now has one
  2.4 s limit, so a slow step gets the time it needs and a stalled disk frees its
  connection before the edge gives up, where a page could hold one for 20 s. A page
  that still times out retries by itself. Operation limits are unchanged.
- A JGP group page scanned its whole sheet because of a `trim()` no index could
  serve, about 25 MiB of reads per page. It now uses the existing index.
- The calendar's arrows closed it instead of changing the month or year.
- An NFZ news item, project, JGP notice, JGP file or AOTMiT PDF that left its
  listing and returned, or whose bytes changed back and forth, reused a committed
  ID, which would have failed every later NFZ run. Each run now records its own
  (#289).
- Bursts above about 60 requests get the branded `busy` page instead of a reset
  connection: the edge allows 1,024 connections, and uvicorn's backstop moves to
  600 so its bare text stays out of reach (#296).
- The data update judges stored inputs again after a SQLite change, so a
  rejection made on another engine does not stay until an input changes.
- A Gruper case waiting for a sheet another caller is reading now stops at its
  3 s deadline instead of waiting up to 2.5 s per sheet (#314).
- A code page whose ancestors exceed the 32 the breadcrumb shows now answers
  `limit_exceeded` instead of a path with nodes missing. No current code has
  more than 11 (#315).
- A group's settled points and hospitalizations show "brak danych" (`null` in
  the API) when an NFZ row lacks the value, instead of an exact figure that
  counted it as zero. No row in the current reports lacks either (#283).
- Warm-up gives a sheet 5 s to load instead of a request's one second, and a
  slow sheet no longer blocks other Gruper work (#310).
- The watcher runs Python 3.14.10, which refuses compromised eMudhra CA keys in
  its TLS connections (#301).
- The social preview image is now a JPEG at a new address, because WhatsApp
  fetched the PNG without showing it.
- Far fewer "busy" answers under load: up to 12 requests wait for a database
  connection, matching the 16 the API admits (#296).
- ICD-10 text search and many ICD-11 code pages failed with `limit_exceeded`
  from the schema 12 release on 2026-10-28: on the image's SQLite 3.40 the
  recursive hierarchy walk rebuilt a Bloom filter on every step once the bundle
  carried planner statistics. The walk and the tree listing's owner check now
  read one level at a time with single-table statements (#294).
- `deploy_validation verify` now searches with the full result limit, fails
  when any dictionary answers an error status, which it used to pass, and opens
  an ICD-11 code page (#294).
- A busy API now answers with a branded page that retries a few times by
  itself, or JSON for `/api/`, instead of uvicorn's bare `Service Unavailable`.
  Health checks, sitemaps and the outer `/mcp` call are not counted. Home search
  retries its release lookup. `robots.txt` keeps crawlers off the noindex `/jgp/`
  and dated `/slowniki/*/jgp/` pages, which took most of the API's load (#296).

### Changed

- Agent release gates (`AGENTS.md`): the owner approves a release once in chat
  after the agent lists every command with revisions and digests from command
  output; the approval covers those commands, their `verify` and `rollback`. An
  auto mode classifier denial cannot be approved in `/permissions`, so the owner
  runs any command still denied after one retry. Read-only SSH diagnostics
  (`docker logs`, `docker ps`, a `docker inspect --format` of state, health,
  image or restart fields, `journalctl`, `systemctl status`, `free`, `df`) need
  no approval; environment, configuration, mounts and secrets stay out of it.
- Uptime Kuma 2.5.9 for GHSA-86ch-2247-gr56 (RSS cache poisoning) and its
  monitor fixes, released through `scripts/deploy_kuma.py`. The Kuma release
  smoke now upgrades from 2.5.8, the release production runs, on real data.
- `cloudflared` is pinned to 2026.10.7 in the runtime pins, Ansible and the CI
  ingress check; the tunnel gets its own release through `scripts/deploy_tunnel.py`.
- The Gruper no longer dead-ends on an incomplete product report: the notice offers
  "Potwierdź raport bez produktów" and "Podaj produkty". Discharge mode labels fit
  a 320 px phone, with the official text under the select (#255).
- The chosen `/jgp` date stays in its row and reads as pressed, code lists keep one
  left edge for descriptions, and `/zrodla` drops the duplicate clear button and
  shows its reset and link row only when a filter is active (#255).
- On phones, breadcrumbs, code links, the case card's "Zmień" and nested folds get
  larger touch targets, and the calendar, filters and help buttons react to a press.
- The agents page gains copy buttons and folds each tool, the legal pages gain
  a contents list with their text unchanged, and the Gruper result no longer
  repeats its scope notice (#298).
- Code and group pages start with the answer alone: the reading notes, the
  date the sources were checked to and the dictionary source moved to closed
  rows, and the day sits in the line under the title (#298).
- JGP group pages of groups not interpreted yet link the lists they print and
  the lists their conditions name, by list kind and including ranges such as
  T1-T8 (#298).
- The code page's side column scrolls with the page instead of in its own
  scrollbar, and the open-all button keeps its own row above the groups (#298).
- `/slowniki/*` pages are cached at Cloudflare by their `Cache-Control`, so a
  crawl of code pages reaches the API about once an hour per page and Cloudflare
  location (#296). `deploy_validation verify` reads a code through MCP, which is
  not cached.
- The API image runs the uv-managed Python 3.14.9 with SQLite 3.53.1, the same
  SQLite as development and CI instead of Debian's 3.40, and the smoke test
  fails if they differ (#294). uv moves to 0.13.5.
- Code pages answer first: on ICD-9 and ICD-10 each JGP group with its catalog
  base points, its NFZ condition in the source's own clauses and its catalog
  notes directly under the title, opened by default up to six groups and closed
  above that, with procedural and conservative groups in their own sections.
  Rank, sources and hierarchy moved to a side column, one click away, also on
  ICD-11. The concept API and MCP `get_code` carry the same points, notes and
  conditions; for the long listings past 80 KiB, MCP keeps the hospitalization
  value and points to `get_jgp_group` (#298).
- JGP group pages lead with the points and the NFZ condition in its source
  wording, with direct links to the procedure and diagnosis lists. The rule
  structure, all catalog values, NFZ settlements and release evidence are one
  click away. Source lists read as one line per code, and the catalog keeps
  release evidence folded beside the tree (#298).
- Every page starts with a short head, so its tool is on the first screen.
  Hover styles apply only to devices that can hover, controls answer the press
  itself, and phone viewport units follow the browser's bars (#298).
- Home search: each result section opens and closes from its header, the title
  steps aside once results are on screen, and rows drop the repeated label
  (#298).

### Added

- The NFZ watcher reads the `dane.gov.pl` listing of monthly JGP reports, `/zrodla`
  shows the newest one, and a month no release pins alerts once, then stays listed
  as pending until a reviewed release pins it (#283).
- `scripts/check_search_budget.py` measures the broadest searches of a new bundle
  and fails before release if any nears the 2,000,000 operation limit or is
  refused.
- JGP group pages, `GET /api/v1/jgp/{service_date}/groups/{code}` and the
  `get_jgp_group` MCP tool show NFZ monthly settlement statistics: monthly
  hospitalizations and settled points from the newest report for each
  month, provisional months marked, and the latest twelve settled months
  per hospital level (#283).
- A bounded parser for the NFZ monthly JGP reports (`dane.gov.pl` dataset
  2581): per-group hospitalizations and settled points and per-section
  stay and age figures, each with its month and its age at the report,
  suppressed counts kept apart from missing ones (#283). Reference schema 12
  stores every figure of the twelve pinned reports (September 2025 to August
  2026) with its report month and publication date, built from small reviewed
  per-report extracts (`scripts/extract_jgp_statistics.py`) so the processor
  does not download the 743 MB of raw reports on every run.
- `GET /api/v1/grouping/dictionaries` and the `get_case_dictionaries` MCP tool
  cite each legal dictionary's Dziennik Ustaw act (`eli`) and its authentic
  pinned PDF (`source_url`), and a reviewed snapshot of the served MCP tool
  definitions fails a test on any unreviewed change (#285).
- The NFZ watcher reads the Sejm ELI status of the two legal grouping
  dictionaries (ward specialties, discharge modes) on every run and records
  one review change when an amendment, consolidated text or in-force status
  differs from the reviewed pin; an HTML answer stops the run. `/zrodla` shows
  each dictionary's act status and open findings, and the processor reports
  `manual eli <dictionary>` on the `data-update` monitor until the change is
  reviewed (#282).
- Agent operator checks (#279): `AGENTS.md` names the production health and
  release entrypoints and their human gates (a host-changing command runs only
  after the owner approves that exact command in `/permissions`; Ansible,
  secrets and account settings stay owner-run). `scripts/check_monitoring.py`
  reads the public Kuma status page and `/readyz` without credentials: the same
  six monitors that alert Telegram, plus a Kuma that stopped checking (a stale
  edge heartbeat, when no alert can be sent) and an unreachable status page. A
  test keeps every path, module and link in `AGENTS.md` resolvable.
- Uptime Kuma 2.5.8 and a Kuma-only release (#274): production pinned 2.5.5
  while 2.5.7 (rejects the leaked eMudhra intermediate) and 2.5.8 (admin-only
  RCE, GHSA-v2p3-6f5h-6hhf) were out, and Ansible refuses image changes over
  Kuma's data. `scripts/deploy_kuma.py` with `scripts/kuma_host.py` stops Kuma,
  keeps a stopped copy of `/var/lib/minos/uptime-kuma`, rewrites the data
  image marker and replaces only the Kuma image; automatic recovery and
  rollback restore that copy before the previous image starts. The pins move
  to the multi-arch digest that Dependabot tracks through
  `packaging/runtime-pins/Dockerfile`, a test keeps them equal, and CI runs
  `scripts/smoke_kuma_deploy.py` against real Kuma 2.5.5 and 2.5.8 images on
  real SQLite data. `prune` keeps Kuma rollback images.
- Tunnel release evidence and update alerts (#273): CI runs
  `scripts/smoke_tunnel_deploy.py`, which drives activation, automatic
  recovery, failed recovery with explicit rollback, and activation with
  rollback through Docker Compose using a stand-in `cloudflared` image, and
  checks that Compose keeps an unhealthy container on unchanged configuration
  (why rollback forces recreation). `packaging/runtime-pins/Dockerfile` lets
  Dependabot propose `cloudflared` releases; a test requires every pin to
  equal it, and the nginx pins to equal the validation edge's base image.
- `cloudflared` 2026.10.4 and a tunnel-only release (#270): Cloudflare asked
  every tunnel to move to 2026.10.2 or later because older releases trust
  eMudhra intermediate certificates with weak keys; production ran 2026.9.1.
  The pin changes in the Compose template, `site.yml` and CI, with a test that
  keeps them equal (Dependabot reads none of them).
  `scripts/deploy_tunnel.py` with `scripts/tunnel_host.py` replaces only the
  `cloudflared` image on the live host: the digest must be the pin on remote
  `main`, staging checks platform, reported version and the live ingress with
  the new binary offline, activation recreates only that service with every
  other container unchanged and restores the previous tunnel on failure, and
  `prune` keeps tunnel rollback images.
- MCP tool descriptions rewritten for tool selection (#268): each opens with
  a verb and what it returns, names the sibling tool to use instead, states how
  outputs feed the next call and what the tool does not do, in 250 to 365
  bytes (catalog 20.1 to 19.9 KiB). A test requires every description to name
  an existing sibling.
- MCP Registry listing 1.1.0 (#266): every tool parameter has a short
  description in `tools/list` and on `/dla-agentow` (catalog 18.1 to 20.1 KiB),
  and the listing and MCP `serverInfo` name a 512x512 PNG icon served at
  `/icon-512.png`. MCP server version 1.1.0.
- MCP Registry listing (#264): `server.json` lists the public MCP server as
  `pl.minoshealth/mcp`, a Streamable HTTP remote with no packages, proven by a
  DNS key at the domain apex and published by the owner
  (`docs/v0.0.1/operations.md`). CI validates it with a Sigstore-verified
  `mcp-publisher`, a test keeps its URL, documentation link, title and version
  equal to the server's own, every tool has a `title`, and the MCP server
  version is now `1.0.0`.
- Bounded API load measurement (#42): `scripts/measure_api_load.py` drives a
  browser-shaped mix plus MCP calls through a disposable local runtime at the
  production limits, or a capped public run that stops at the first server
  error. `docs/validation/api-load.md` proposes launch objectives for owner
  review and records the local run: no 5xx or OOM kill up to concurrency 8,
  overload answered as closed `busy`/`BUSY`, API process memory 278 MiB after
  startup and 328 MiB after load. The capped public run meets them for one
  user and for MCP; at four users one Gruper case got an edge 504 (#222).
  `local --api-cpus 0.25` approximates the slower host CPU, and each Gruper
  request logs its phase durations (`upload_ms` to `respond_ms`, never
  content) so time can be placed under load.
- Public MCP server for agents (#216) at `https://minoshealth.pl/mcp`:
  stateless Streamable HTTP, no key, twelve read-only tools that mirror the
  site (`search_codes`, `get_code`, `browse_codes`, `map_icd10_icd11`,
  `get_jgp_group`, `get_jgp_list`, `browse_jgp_catalog`, `compare_jgp_group`,
  `get_case_dictionaries`, `group_case`, `get_source_status`,
  `get_service_info`), two resources and two prompts, closed error codes, a
  256 KiB result bound and a 60-per-minute per-client edge limit. The
  `/dla-agentow` page documents it from the live catalog; the privacy policy
  describes the Gruper and MCP processing. `mcp==2.2.0` (MIT) joins the API
  extra; its `cryptography` chain adds the permissive MIT-0 (`cffi`) and
  Apache-2.0 OR BSD-3-Clause licences to the dependency allowlist.
- ICD-11 PL (#53): pre-released Polish ICD-11 MMS 2026-01 from RSK `99ICD1`
  as a searchable dictionary (titles, inclusions and index terms, verbatim),
  with `/slowniki/icd-11` tree and code pages that carry the WHO URI,
  definition, exclusions, the WHO disclaimer and citation and a
  not-in-force, not-for-NFZ notice. The search filter starts unselected and
  "Przywróć domyślne filtry" restores ICD-10, ICD-9 and JGP. The three WHO
  ICD-10/ICD-11 tables are imported row for row (reference schema 11) and
  shown on ICD-10 and ICD-11 code pages and in the concept API, verbatim and
  attributed to WHO, with no crosswalk of Minos's own. The database grows from
  425 to 676 MiB; API memory is unchanged. The processor reports
  `manual icd11 <version>` while current `99ICD1` files are not pinned live.
- The host processor reports JGP catalogs waiting for a manual release: a BAW
  original act or consolidated text in force whose 1a or 9 workbook no live
  release serves pushes `data-update` down with `manual jgp <document id>`,
  and the next run after a reviewed release serves it clears the alert
  (#141).
- `minos data candidate-icd10` (operational CLI) judges one archived RSK
  ICD-10 release against the live bundle without activating it: the release is
  added beside the previous one, built twice, bounded against removed codes
  and checked for unchanged history, with the owner's class-level licence
  approval in `manifests/policy/rsk-icd10-automatic.json` (#141 phase B1).
  Unscoped terminology synonyms now need their wording in every release.
- `minos data candidate-icd9` judges one archived CZS ICD-9 generation with its
  same-version NFZ workbook against the live bundle, using the B1 evaluation.
  The generation governs from its earliest changed procedure date, and
  backdating beyond the owner's 92-day bound is refused
  (`manifests/policy/czs-icd9-automatic.json`, #141 phase B2).
- Data-only activation (#141 phase C). A `would_activate` candidate must also
  keep the reviewed search gold and golden grouping answers (criterion 4,
  cases shipped as `/app/acceptance`), then the host runner activates it
  through `validation_host`'s new `stage-data` and the existing transition,
  with one retry, a public readiness check, rollback, an R2
  `deployment-receipts/` chain entry and a `data-activation` Kuma report.
  Only source classes in `/etc/minos/processor/activation.json` activate;
  the list starts empty. `deploy_validation plan` refuses a bundle that drops
  a release the live bundle serves, and the processor container's limit is
  512 MiB.
- `minos processor run` and `minos-processor.timer` (#141 phase B3): every six
  hours a hardened container from the live reference API image reads the
  watcher's public RSK and NFZ projections, fetches new inputs and the live
  ones from R2 with its own read-only key, judges each new input once with
  the B1/B2 candidates and reports `idle`, `would_activate <release>`,
  `rejected <system> <criterion>/<code>` or `failed: <step>` to a separate
  `data-update` Kuma monitor. It activates nothing and holds the deployment
  lock while it runs. `infra/ansible/processor.yml` installs it; the API image
  now carries the activation policies in `/app/policy`.
- `/api/v1/releases` marks each release's `valid_from`, `valid_to` and
  `in_force` and lists the release in force today first; a search may carry a
  `service_date` instead of a release and is answered from the release in force
  that day. Dated dictionary pages and grouper code suggestions follow the same
  rule (#141).
- A read-only site audit (`tests/browser/site-audit-browser.mjs`) of every
  public page family: no-JS at three widths, 200% text, clipping, console errors
  and script origins (#80). Release verification now refuses a homepage the
  edge proxy rewrote (`/cdn-cgi/`). See [the audit](docs/validation/site-audit.md).
- Source catalog publisher and file-format filters (including historical
  attachments), name and observation-time sorting, 50-card pages and a shareable
  view link that never carries typed text (#80, #185; deployed at `736ba9f` on
  2026-10-13). See [discovery evidence](docs/validation/source-discovery.md).
- Useful initial no-JS source catalogs, bounded provider/dataset pagination,
  and stable RSK/BAW source, dataset and exact-observation citation URLs (#80,
  #171; deployed with #172 at `088f190` on 2026-10-12). Retained metadata survives
  generation cleanup, with owner-approved 1,024-record / 256 MiB provider
  limits, explicit exhaustion, exact-byte recovery and immutable cited revisions.
  Raw files remain private. Browser refresh preserves an independently failed
  provider's initial HTML; maintenance hides unavailable API-backed detail links.
  Production copied-state recovery and public/browser acceptance passed; see
  [activation evidence](docs/validation/source-citations.md#production-activation).
- Release-pinned concept JSON with source-local hierarchy, separately attributed
  supporting evidence, bounded dated JGP membership and explicit release-scoped
  rank applicability (#23). Deployed through #169 at `da8b675` on 2026-10-12;
  [public acceptance](https://github.com/krzysztofbury/minos-health/issues/23#issuecomment-6121441538)
  passed and the issue is closed.
- Source-backed JGP catalog comparisons with explicit service-date/release
  selectors, scope/group filters, old/new base values and dataset-pinned shared
  URLs, including retroactive 74/2026 versus 102/2026 amendments (#104).
  Delivered through #160/#161/#164 and verified publicly on 2026-10-11 at
  `bc4e9ef`, after the first two candidates were rolled back for comparison
  timeouts. Preloaded comparisons, shared URLs and browser acceptance pass.
- Supported deterministic grouping with reviewed MODTAR binding, explicit
  modifier declarations, source-linked trace and bounded near misses; stdin CLI,
  stateless HTTP endpoint and stepped desktop/mobile encounter builder
  (#146/#147/#150/#154).
- Governing-act product classification and W exclusions in schema 10, product
  explanations in the builder, and 14 reviewed synthetic/pinned-source golden
  cases (#156, deployed for validation 2026-10-09).
- Explicit pinned-release `minos data diff` for verified bundle directories,
  covering terminology, catalog base values/applicability and conditions graph,
  list, correspondence and evidence changes with bounded Markdown/JSON output.
- Private-source ICD-9 5.89/5.90 and conditions 74/102 logical-diff gold checks,
  provenance-safe predecessor pins and an actionable new-base-act review checklist.
- Owner-confirmed 2026-10-05 policy for automatic activation of validated routine
  data-only updates, retaining/rolling back the last good compatible release and
  requiring durable detailed Telegram failure alerts. The #21 pipeline and
  notification integration remain unimplemented and are not enabled here.
- Reviewed service-applicability evidence for BAW amendment `74/2026/DSOZ`,
  separate from publication and entry into force, without inferring dates for
  other documents.
- Publisher-shaped BAW document links derived from a validated legal-act type
  and act number, with legacy or unsupported links withheld rather than sending
  visitors to the BAW application shell.
- Source-specific, bounded BAW provenance as an independent immutable public
  generation with deny-all artifact redistribution; a compact RSK and BAW
  sources directory with shared local search and source tabs.
- A prominent homepage link to the live sources directory and clearer copy
  about what visitors can use before the terminology search ships.
- A compact navy, paper, and cobalt Minos favicon shared by the homepage and
  sources directory, with a canonical fallback for favicon.ico requests.
- A bounded tunnel ingress for `www.minoshealth.com` that uses the existing
  allowlisted, query-safe Minos `.com` redirects instead of returning 404.
- Python 3.14 and uv development environment with Ruff, BasedPyright, mypy,
  pytest, a runnable `minos` command, and terminal/Neovim setup guidance.
- Initial project documentation and development configuration.
- Accepted `v0.0.1` architecture, data, delivery, and operations
  documentation.
- Data-sources reference covering NFZ zarządzenia, komunikaty JGP, ICD-9 PL,
  RSK ICD-10, the NFZ statistics API, and AOTMiT tariff signals, with watcher
  and archive rules.
- Revalidated the watcher source hierarchy against live RSK, NFZ, BAW, CZS,
  AOTMiT, SGA, CGM/UHC, Asseco, Comarch, and KAMSOFT evidence; corrected the
  current hospital-act lineage and replaced browser-first BAW retrieval with
  anonymous JSON and binary APIs.
- Apache-2.0 or MIT dual licensing for repository materials, excluding medical
  datasets and data-bearing artifacts.
- Explicit provenance, privacy, safety, compliance, and data-license
  requirements.
- Reproducible Mikr.us Ansible baseline with pinned host identity, dedicated
  1Password-backed SSH access, an exact IPv4/IPv6 firewall, unattended upgrades,
  bounded persistent host logs, and exact Docker Engine and Compose packages
  with a constrained daemon boundary.
- Exact-digest maintenance edge and Cloudflare Tunnel for canonical
  `minoshealth.pl`, with an allowlisted-path `.com` redirect, truthful
  readiness, restricted tunnel credentials, and no published host application
  port.
- Direct cookie-free Plausible pageviews and aggregate engagement measurements,
  plus Polish privacy-policy and terms pages for the maintenance-stage site.
- Raw-SQL watcher control schema with a canonical current-state DDL, numbered
  transactional up/down migrations, exact-byte checksums, forward-reader
  compatibility, packaged SQL resources, and migration fault-injection tests.
- Single-writer raw-SQL control transactions for canonical source configuration,
  validated UTC schedules, fenced claims, legal run transitions, and atomic
  revisioned observation, cursor, change, incident, and audit commits, including
  recovery-revision fencing before durable local finalization.
- Shared bounded raw-blob staging with atomic local content-addressed storage and
  direct single-part S3 conditional writes, checksum-enabled verification,
  bounded conflict handling, and verified reuse receipts.
- Revisioned SQLite recovery images with integrity and migration validation,
  version-pinned S3 upload, bounded restore selection, trusted operator copies,
  signed inventory chains, and safe restore installation.
- Source-neutral watcher orchestration with one UTC APScheduler worker, durable
  catch-up, stale-claim expiry, pending-run reconciliation, capacity gates, and
  privacy-safe failure handling.
- Hardened watcher Docker and Compose runtime, Mikr.us candidate preflight and
  rollback-safe activation. The watcher AWS Terraform and the disposable AWS
  acceptance harness added then were retired with the move to R2 (#200).
- Private, bounded RSK compatibility capture with schema-bounded response
  models, semantic `00CD10` XML selection, full metadata rotation detection,
  digest-addressed evidence, a privacy-safe checksum projection, and wholly
  synthetic committed fixtures.
- Source-neutral RSK collection with exact all-HCD metadata observations,
  allowlisted streamed `00CD10` XML acquisition, canonical semantic cursors,
  daily and weekly verification semantics, deep rotation checks, and atomic
  observation, cursor, change, recovery, and local finalization integration.
- Fail-closed RSK cursor integrity validation, fresh-snapshot retries for
  metadata rotation, and remaining-claim HTTP connect/read deadline enforcement.
- Filesystem and S3 watcher runtime registration for the RSK collector, plus an
  explicit conflict-safe `watcher bootstrap-rsk` command with canonical source
  configuration and daily and weekly schedules.
- Generic multi-obligation durable source scheduling with independent cursors,
  deterministic weekly-first co-due claims, bounded restart catch-up, and
  fenced concurrent claim protection.
- Persisted retry-not-before state for failed durable obligations, local
  filesystem recovery and local finalization composition, and fail-closed source
  and schedule readiness validation.
- Strict RSK public provenance observations and bounded committed-history
  projection with canonical JSON, complete-revision truncation, immutable
  filesystem generations, atomic activation, startup restoration, and a
  watcher-RW/edge-RO shared volume.
- Exact Nginx `/api/v1/provenance/rsk` delivery and a checked schema-version-1
  empty redistribution manifest, with universal artifact-route denial.
- Responsive Polish `/zrodla` provenance page with strict browser-side schema
  validation, deterministic RSK history, source and observation dates, separate
  metadata and privately archived product checksums, accessible local filters,
  and exact static-asset and analytics routes.
- Read-only bounded watcher status backed by control SQLite, bounded local
  Docker logs, explicit supported live control-schema migration, keyed
  deployment file checksums, a bounded pre-start manual RSK canary, and exact
  post-start provenance byte validation.
- Crash-idempotent filesystem recovery publication that verifies and completes a
  valid destination hard link left before temporary-name cleanup.
- Self-hosted Uptime Kuma 2.5.5 using the pinned official MIT `slim-rootless`
  `linux/amd64` image, a rootless `10003:10003` identity, private monitoring
  network, outbound monitor and notification network, persistent data, a
  conditional default-off public route, and privacy-safe watcher up/down pushes.

### Changed

- `infra/tailscale/policy.hujson` is the Minos part of the tailnet policy; the
  console adds the owner's other servers under the same admin-only TCP 22
  grant, outside this public repository, with no path to or from the Minos
  server (#227).
- Tunnel release receipts report `image_matches` instead of
  `cloudflared_image_matches`; the single-service health and recreation steps
  in `scripts/tunnel_host.py` now also serve the Kuma release (#274).
- `deploy_tunnel plan` defaults `--revision` to remote `main` and `--image`
  to that revision's template pin, and prints both (#272).
- `scripts/` is type-checked by basedpyright and mypy, and the Python hooks run
  on commits that change only scripts (#272).
- One test requires the Ruff Python 3.12 target list to name exactly the host
  programs the deploy tools and playbooks ship, and parses each as 3.12
  (#272); it replaces two hand-kept lists.
- `deploy_validation` keeps every event of a run in
  `test-output/validation-deploy/events/` and prints a long `pruned` event as
  a summary naming that log (#272), so deploy output no longer needs a pipe
  that drops events; every other event prints in full.
- Full CI runs on every push to `main` again (#272): the minutes that removed
  the trigger in #174 are free since the repository went public, and the
  manual dispatch it required was missed for #265. A main push never takes the
  documentation-only path or gets cancelled, and `deploy_tunnel` accepts its
  success like `deploy_watcher`.
- Request-path query plans reviewed against planner statistics (#228): a
  copy of the production bundle with `ANALYZE` ran 948 request statements of
  84 shapes with no full scan of a large table on a per-request lookup, and
  request medians matched the bundle without statistics. The `INDEXED BY`
  pins on ICD-11 map lookups stay: with statistics they cost nothing, and
  without them, unpinned lookups take 2 to 3.5 ms instead of 0.01 ms, while
  application and bundle releases deploy independently. Details in
  `docs/validation/api-load.md`.
- Design re-check fixes (#255). The JGP date controls (catalog, group and
  comparison pages) are DD.MM.RRRR fields with the grouper's Polish calendar,
  now shared in `datepicker.js`, instead of a native date input that showed
  `10/26/2026` in an en-US browser; the catalog heading names the day. The
  grouper lists annex 4 discharge modes 4, 7, 8, 10 and 11 by short labels
  and shows the full official text under the select once chosen (a short
  label applies only while the official name starts as reviewed). The
  service day and reporting month are pills like the hospitalization mode and
  stay unselected until chosen, as `grouping-interface.md` records. The step
  bar has five columns for five steps, the `?` buttons are 24 px, Źródła
  shows Wyczyść and Resetuj filtry only when they would change something and
  its glossary is a plain definition list, Słowniki marks ICD-11 with a "Nie
  do rozliczeń NFZ" badge and links the JGP catalog, Gruper and sources, and
  the legal pages' body shares the heading's left edge.
- Tailnet Lock preparation (#258). The tailnet join stage accepts an auth key
  pre-signed with `tailscale lock sign` (up to 1024 bytes; a plain key was
  capped at 256), so the server can rejoin once the lock is on. The Ansible
  README documents enabling the lock with two owner signing nodes, storing
  the disablement secrets, signing existing devices, and the pre-signed
  rejoin, whose key wraps a signing key and is handled like one.
- Tailnet hardening after the "Tailworm" report (#253). The report spreads
  through policy-granted Tailscale SSH, which the server never ran
  (`--ssh=false`, OpenSSH only, no grant from the server). The policy now drops
  its unused `ssh` section, so Tailscale SSH is denied tailnet-wide, and `sshd`
  refuses Unix-socket forwarding (`AllowStreamLocalForwarding no`, asserted in
  the effective configuration) beside the TCP forwarding it already refused.
  The runbook names deleting the node in the admin console as the compromise
  response. On the running host the drop-in lands through the
  `ssh-tailnet.yml` private stage, not `site.yml`, which never runs over an
  active validation deployment.
- Repository security baseline: Dependabot watches the uv locks (root and
  standalone CLI), GitHub Actions and the digest-pinned base images instead of
  `pip`; `virtualenv` and the standalone `setuptools` move past their advisories;
  the JGP comparison link encodes each path segment (CodeQL `js/xss-through-dom`).
  SECURITY.md lists the enabled protections.
- Dependency updates: FastAPI 0.160.0, Pydantic 2.14.1, MCP 2.3.0, HTTPX2
  2.16.0, boto3 1.43.117 and the dev tools (Ruff 0.17.1, mypy 2.4.0,
  BasedPyright 1.40.2). FastAPI 0.160 stops validating omitted `Query`,
  `Header`, `Cookie` and `Form` defaults; Minos uses none of them (routes take
  path parameters or the raw request, and bodies go through Minos' own
  Pydantic models), so no validation moved. Ruff 0.17 also formats Python
  blocks in Markdown.
- Patch updates (#257): FastAPI 0.161.1, boto3 1.43.118, Ruff 0.17.2 and
  Hypothesis 6.170.8.
- Base images are pinned by tag and digest. An untagged digest made Dependabot
  propose `latest`: Debian trixie for the standalone CLI builder and
  Debian-based NGINX for the validation edge, where `apk` cannot run. The
  builder and its smoke OS move together to the current `bookworm-slim`, the
  edge to the current `1.31.7-alpine` rebuild. It still ships brotli-libs
  1.2.0-r1 and curl 8.22.0-r0 (CVE-2026-92392, high), so its layer pins
  brotli-libs 1.2.1-r0 and curl and libcurl 8.23.0-r0. Dependabot no longer proposes Python 3.15
  (`requires-python` is `<3.15`) or image-only uv bumps, which would drift from
  the `setup-uv` pins.
- The maintenance edge (the stock NGINX that `site.yml` runs before a
  validation deployment replaces it) moves from its 2026-09-18 Alpine 3.24.1
  digest, with eight fixable high findings and not scanned in CI, to the
  current `1.31.7-alpine` rebuild. That leaves brotli-libs and curl, which the
  static configuration loads no module for. It takes effect at the next
  maintenance `site.yml` run, which never runs over an active validation
  deployment; a later first cutover renders against the same digest.
- The validation API image moves to Python 3.14.9 (`3.14.9-slim-bookworm`), a
  patch release on the 3.14 line Dependabot may now propose (#256).
- The validation API image pins Debian's fixed OpenSSL 3.0.22-1~deb12u2
  (CVE-2026-84782, high) beside the PCRE2 and Perl fixes, because the pinned
  Python 3.14.7 bookworm base still ships 3.0.20 and the container gate refused
  it.
- Prepared the repository for public visibility (#244): the README states it
  holds no datasets or deployment credentials and how to run tests and a local
  site, a retired cloud account id is gone from two records, and the clean-path
  public load run (four-user search p95 214 ms, all objectives met) is recorded.
  NOTICE.md now credits ICD-11 PL (CC BY-ND 4.0) and the WHO ICD-10/ICD-11
  tables (CC BY-ND 3.0 IGO), Morfeusz2 with SGJP (BSD-2-Clause) and the vendored
  MiniSearch (MIT); it still said no WHO dataset was included.
- Cloudflare provider-retention audit re-read on 2026-10-25 (#28), read-only:
  no Logpush, retention control unavailable on Free, NEL, RUM and obfuscation
  off, Zaraz without tools and nothing injected into pages; the rollout record
  no longer says the zone was never audited.
- Reference bundles carry SQLite planner statistics (#228): the builder runs
  `ANALYZE` on the final rows before hashing, and two builds of the same inputs
  stay byte-identical. It applies from the next bundle build; the live bundle
  and the `INDEXED BY` pin on ICD-11 map lookups are unchanged until then, when
  request-path query plans get reviewed.
- Status documents agree on what is open (#238): the README and Ansible
  runbook no longer call the delivered watcher, status route, push delivery and
  browser verification pending, and name the two open gates (the empty-host
  recovery drill, #49, and launch-capacity load, #42); the decisions log no
  longer says empty-host recovery was tested.
- AWS and Terraform leftovers after the R2 move are gone (#239): the unused
  `mise.toml` pins for `aws-cli` and `terraform`, a CI-security check for a
  Terraform step no workflow has, and present-tense AWS, IAM and Terraform
  statements in this changelog and the archive, CI-budget and R2 documents;
  the R2 cutover reads as the completed 2026-10-19 record.
- SSH left the public internet on 2026-10-23 (#227). `infra/ansible/ssh-tailnet.yml`
  joins the host to a Tailscale tailnet in userspace mode with a one-time
  tagged key, proves a login over it, and only then makes `sshd` listen on
  loopback and removes the firewall's SSH rule, rolling back on any failure
  before that. The materializer derives `ssh_exposure` from the address and
  pins port 22 under the bare host name, as OpenSSH looks it up; `site.yml`
  keeps either state and never reopens SSH on a tailnet host. The tailnet
  policy is reviewed in `infra/tailscale/policy.hujson`. The site stays on the
  Cloudflare Tunnel. Both owner-approved stages ran: the provider IPv4 port
  now times out, `sshd` listens on loopback only and UFW allows no inbound
  traffic. The join stage's tmpfs staging now applies only to the remote auth
  key copy (the first run stopped on the workstation-side check), and recovery
  goes through Mikr.us M.A.R.I.A.N, not the panel's WebSSH.
- Load objectives adopted (#42, `docs/validation/api-load.md`): one user is
  the experience to protect (public p95: search 500 ms, pages and Gruper 1 s,
  MCP call 1.5 s), four users may slow down but stay correct (search, pages
  and Gruper 1.5 s, closed deadline answers at most 5% per route), eight
  users must shed cleanly. At any load: no edge-generated 5xx, transport
  failure or API 500. Public load runs now stop only on those, not on the
  API's closed `query_timeout`/`evaluation_timeout` answers.
- The terms of service (`/regulamin`, effective 23.10.2026) cover ICD-11 PL,
  JGP groups, the Gruper and the MCP server: their scope, anonymised input
  only, query limits, and the ICD-11 PL, WHO map and NFZ material rights.
- ICD-11 search ranks extension codes (chapter X) after stem codes, so
  "cholera" lists 1A00 before the vaccine and agent codes; they remain
  findable and exact code lookups are unchanged. ICD-11 blocks and windows
  are tree levels in the dictionary and on code pages, so chapter X shows its
  14 blocks instead of the first 400 of 2,767 codes (#53).
- `TODO.md` is retired: its open items moved to GitHub issues (#2, #3, #27,
  #28, #38, #41, #42, #49, #126, #141, #158 and the new #212, #213, #214),
  and `AGENTS.md` now keeps open work in issues.
- A dictionary listing marks every entry that has codes, however long the
  listing: one capped probe of the children's children left ICD-11 chapters
  25, 26, V and X without an expand arrow. The processor fetches live inputs
  up to the source bound (the 117 MB ICD-11 PL export failed every run with
  `failed: fetch` after the 7ddb4b0 release), and map URIs on code pages
  lost a stray separator line (#53).
- An RSK file with the live ICD-10 release's version and start whose nodes and
  relations parse identically is `release_content_unchanged`, and the
  processor reports that verdict as `idle`. The first production run held the
  `data-update` monitor red over RSK's content-identical `013` re-export
  (#184), which would hide the next real alert (#141).
- The data-update processor's host runner parses on the host's Python 3.12:
  Ruff had rewritten one `except` clause into the unparenthesized 3.14 form,
  so the first production run stopped with a `SyntaxError`. The runner now has
  the `py312` Ruff target and the host-grammar test of the other host scripts.
- A CZS generation whose effective day is not after the live generation's
  start is refused as `effective_day_not_after_live_release`, apart from an
  older generation number (`not_newer_than_live_release`), so the alert names
  the check (#141).
- certifi 2026.10.19 in `uv.lock` (was 2026.7.22) for PYSEC-2026-4320, which
  `pip-audit` reported on 2026-10-21.
- virtualenv 21.14.12 in `uv.lock` (was 21.7.13, a pre-commit development
  dependency) for CVE-2026-113722, -113725, -113726, -113732 and -113776,
  which `pip-audit` reported on 2026-10-22; packaging and python-discovery
  moved with it.
- The reference database bound is 1 GiB (was 512 MiB), and the search
  attribution budget is per release, so terminology history can accumulate.
  A 915.9 MiB 10-source bundle kept the API at 264 MiB anonymous memory under
  its 1 CPU/512 MiB limits (#141).

- The Kuma login and admin paths on `status.minoshealth.pl` now require
  Cloudflare Access for the owner. The tunnel route covered the whole host, so
  `/dashboard` and `/socket.io` had been reachable from the internet behind the
  Kuma password and 2FA; the public status page is unchanged.
- Watcher down pushes to Uptime Kuma now read `failed: <category>`, one of the
  fixed run failure classes such as `source_drift` or `archive_failure`, so the
  Telegram alert tells upstream drift from storage or network failure. The
  client refuses any other text before sending (#141 phase A).
- The owner resumed unattended data activation (#141, 2026-10-20): host-side,
  data-only, ICD-10/ICD-9 first and JGP after shadow evidence. It is not
  enabled yet; see [the decision](docs/v0.0.1/decisions.md#unattended-data-activation-resumed-2026-10-20).
- The archive moved from AWS S3 to one EU-jurisdiction Cloudflare R2 bucket
  (#200). R2 has no object versions, so integrity rests on SHA-256 keys,
  create-once writes with native checksums, bucket lock rules against overwrite
  and delete, and ETag-pinned recovery downloads. `MINOS_WATCHER_S3_ENDPOINT`
  (an R2 account endpoint only) replaces `AWS_REGION` and the bucket-owner
  setting, which R2 answers with `501`. The archive selection is schema 2
  (endpoint, no version IDs) and the signed recovery inventory drops its version
  field. The trusted recovery copy is a verified download plus a create-once
  upload, because R2 `CopyObject` ignores `If-None-Match`. `deploy_watcher`
  gains a rollback-safe one-time storage migration and accepts dispatch-run
  main CI (#174). The AWS Terraform stacks, operator scripts, real-AWS harness
  and their tests are removed; CI no longer installs Terraform. R2 checks bucket
  lock rules before `If-None-Match`, so every create-once writer now treats
  `409 ObjectLockedByBucketPolicy` for an existing key like `412` and verifies
  the stored SHA-256 and size; before this, a watcher run re-archiving unchanged
  metadata would have failed. The watcher moved to R2 at `36402de` on 2026-10-19
  and Minos's AWS resources were retired on 2026-10-20.
- Design critique (#196): the Gruper shows its rule-scope limit as a callout
  above the form and again with the result; the case card lists only the facts
  entered, leaving progress to the stepper. Visible dates read DD.MM.RRRR (or
  MM.RRRR) on JGP, dictionary, search and source pages, while URLs and
  attributes keep ISO. The source catalog keeps its tabs and text filter and
  moves publisher, format and order behind "Więcej filtrów". On the home page,
  "Przywróć wszystkie filtry" appears only while a source is switched off, the
  placeholder fits a phone, and shortcuts sit 4 across or 2×2.
- A failed API start keeps its evidence before rollback (#198): the API logs the
  startup exception class only, and the host records the candidate's running,
  OOM and restart state, that class and its cgroup memory counters.
- The validation edge image moved to the upstream NGINX 1.31.7 / Alpine 3.24.2
  rebuild, which fixes `CVE-2026-77214` (libexpat 2.9.0-r0) and
  `CVE-2026-88806` (libx11 1.8.14-r0) found by the image scan, and ships
  tiff 4.7.2-r0, so the extra tiff layer is gone. FastAPI 0.143.2 is included.
- Validation releases start the new API colour (`reference-api-blue` or
  `reference-api-green`) beside the live one and retire the old colour only
  after the new API and edge are healthy (#192). The API startup (87 to 270
  seconds on the host) no longer returns 502; only the edge swap remains, about
  0.5 seconds in the disposable container smoke and about 24 seconds in
  production (2026-10-19, accepted as a known limit). Rollback reuses a still-running
  previous colour. The public-edge Kuma monitor now retries 3 times at 20-second
  intervals before alerting, so one failed check no longer pages.
- Cloudflare zones (#28, #80, owner-approved 2026-10-14): Email Address
  Obfuscation, Web Analytics auto-install and Network Error Logging are off,
  and `www` hosts redirect in one hop to `https://minoshealth.pl` with the path
  and without the query string.
- `/gruper` without JavaScript shows only the explanation instead of step
  controls that cannot work, and long attachment names wrap inside source cards
  (#80).
- Hash the reference database once per API process instead of once per pool
  connection, re-hashing any file whose stat identity changes, and index
  characteristics evidence in one pass. Validation is unchanged; local readiness
  under production limits fell from about 12 to 8.5 seconds. Startup phase
  timings are logged with fixed fields (#189).
- Bind MODTAR generation 103 (published 2026-10-09) to every 2026 catalog under
  the owner rule "MODTAR as published wins": PZA04 and PZF13 gain 17.10 (1.2)
  and 17.11 (1.1) for July-December, settling that #129 difference for those
  months. Catalog and characteristics knowledge horizons move to 2026-10-13 on
  BAW evidence that no act after 102/2026 exists. The ICD-10 reader accepts the
  rsk3 export namespace; the RSK 013 re-export is content-identical, so the
  deployed ICD-10 pin stays (#184).
- Stop re-running full CI on pushes to `main`; releases dispatch full CI on
  their commit instead (#174, #186).
- Bound activation and rollback startup readiness: API first, then edge, under
  one 300-second deadline, tolerating initial unhealthy status only while the
  process stays alive (#181, #182). First production activation completed in
  212.7 seconds at `736ba9f` on 2026-10-13.
- Transfer the tested API/edge images to the private validation publisher instead
  of rebuilding them, with same-run artifact identity, bounded one-day image
  retention and post-push identity verification (#174, #180). Hosted acceptance
  passed; level-1 transport compression (#183) cut the publish job to 45 seconds.
- Scope documentation-only CI to document/security checks while retaining full
  checks for runtime, workflow and unknown changes. Cancel obsolete PR validation
  without cancelling serialized manual publication (#174, #178).
- Remove the blanket knowledge-cutoff warning and repeated cutoff copy from
  JGP and attachment-9 pages, keeping concrete source/version and applicability
  details. Bundle/API knowledge fences remain enforced; this does not advance
  data freshness or enable automatic data activation (#80, #172; deployed at
  `088f190` on 2026-10-12).
- Add a bounded NFZ/CZS/AOTMiT publication metadata projection and a separate
  source-catalog filter, preserving observation, publication and declared-validity
  dates without inferring settlement applicability (#92). Deployed through
  #167/#168 at `0bf9b31` on 2026-10-12; watcher and public/browser acceptance
  passed and the issue is closed. See [metadata evidence](docs/validation/nfz-publication-metadata.md).
- Preserve structured host refusals and bounded, privacy-safe Compose failure
  diagnostics. Rollback verifies both validation services, exact running images
  and operational isolation; explicit retries retain their original baseline,
  and complete rollback requires public readiness and homepage checks (#162).
  Deployed through #166, with actual-host recovery acceptance completed and the
  issue closed. The original #161/#164 failure causes remain unconfirmed.
- Preload bounded immutable JGP comparison schedules before API readiness.
  Cache ownership follows the verified bundle; incomplete or over-budget
  construction fails startup. Date/release validation and request budgets remain
  in place, without per-request source projection or JSON decoding (#104).
- Avoid serializing unused offline audit categories in dated JGP comparisons;
  keep the same source reads, schedule values and request budgets after #160's
  comparison timeout caused a guarded validation rollback.
- Continue independent grouping warm-up entries after a timeout and retry
  unfinished entries once, with privacy-safe stage diagnostics and accurate
  partial counts. Cancel between steps and finish active readers before closing
  the SQLite pool; request and source-validation budgets are unchanged (#157).
- Reconciled README, TODO, specification status and delivery documents with
  the verified #156 release and GitHub backlog (2026-10-11). Practitioner builder
  acceptance from closed #39 is explicitly tracked in #158. A subsequent
  2026-10-12 reconciliation records #157/#162/#92/#23 as delivered and closed,
  #169 as the latest verified validation deployment, and #171 as pending review
  and activation. Full release, capacity and ward-evidence gates remain open.
- Replaced the planned Lambda, ECR, CloudFront, frontend-S3, and QNAP topology
  with one dedicated Mikr.us `3.0` Docker Compose host behind Cloudflare Tunnel;
  AWS then provided only versioned source storage, narrow IAM, budgets, and
  Terraform state, all retired for Cloudflare R2 in #200.
- Replaced S3 sidecar and S3-hosted compare-and-swap watcher state with a mutable
  SQLite control plane on Mikr.us, revisioned S3 database recovery images, and
  APScheduler;
  GitHub Actions remains build and test infrastructure only.
- Removed the paid external watcher-monitoring SaaS dependency. Detailed state
  remains in SQLite incidents, the read-only CLI status, and bounded host-local
  logs, while self-hosted Uptime Kuma provides coarse status and notifications.
  Because Kuma runs on the same Mikr.us host, a total host, network, or power
  outage cannot be detected or notified by this stack; that limitation is
  accepted for now.
- Superseded an earlier plan that split web delivery between a private
  S3/CloudFront frontend and a Lambda-hosted API.
- Made security, correctness, and measured performance co-equal release
  requirements, with evidence-based tradeoffs, representative benchmarks, and
  developer convenience following them; adopted unit, targeted mutation,
  integration, and pair-programmer review gates for incremental work.
- Recorded the phased client and commercial direction: one responsive PWA,
  immutable offline reference-data synchronization, centrally enforced online
  calculation allowances, and separately licensed organization/hospital
  offline calculation.
- Expanded the target repository layout with explicit web, raw reference SQL,
  compatibility-test, manifest, infrastructure, and future application-data
  boundaries.
- Replaced the planned Rust workspace with one Python 3.14 application using
  strict domain, store, ingestion, CLI, HTTP, and grouper package boundaries.
  Rust is frozen until 2027-08-21 unless measured product requirements prove
  Python cannot satisfy them.
- Replaced Cargo/Clippy CI and binary terminology with Ruff, mypy, pytest, and
  standalone Python application bundles.
- Reframed the project (2026-08-06) from a Polish ICD-10 terminology reference
  (Apollo Codebook) into Minos, an explainable JGP settlement intelligence
  platform: terminology plus JGP knowledge base in `v0.0.1`, grouper engine
  with rule trace in `v0.0.2`, completeness-framed optimizer in `v0.0.3`.
- Selected Minos as the provisional public brand pending trademark counsel
  review; repository renamed to `minos-health`.
- Adopted a bitemporal data model and a composite ruleset-release concept to
  handle retroactive NFZ amendments and per-reporting-month version pairing.
- Moved source ingestion to a watchers-first model with immutable raw
  archiving and reviewed data pull requests.
- Cut semantic/vector search from scope; plain SQLite with FTS5 became the
  default engine candidate.
- Earlier reframe retained for history: from Polish drug substitution to a
  medical terminology platform, with AWS Lambda as the primary production
  target.

### Fixed

- `deploy_watcher plan` downloads the release artifact into the system
  temporary directory instead of a fixed `/tmp/opencode`, and a refused
  watcher, tunnel or Kuma health/isolation check names the failed check
  (`preserved`, `healthy`, image match) instead of empty details (#282).
- msgpack 1.2.4 in the development lock (#272): CVE-2026-114613 in 1.2.2,
  reached through `pip-audit`'s cache, failed the dependency audit.
- MCP `get_code` and `browse_codes` answer with the requested ICD-9 code
  (#242). They reused the CZS concept's node number in the tree, which for
  ICD-9 browses the NFZ workbook's hierarchy with other numbers, so
  `get_code(53.03)` returned the title, path and children of 53.8 beside 53.03's
  rank and JGP lists. They now resolve the code in the browsed hierarchy, as the
  code pages do. On the production bundle all 58,122 ICD-9, ICD-10 and ICD-11
  codes resolve to themselves. Present since the MCP server shipped (#216).
- The local and CI Compose watcher health check allows 30 s like production
  instead of 5 s; the check takes about 3 s on a workstation and intermittently
  timed out on slower CI runners.
- The validation edge pins Alpine `brotli-libs` 1.2.1-r0 for CVE-2026-111497
  (HIGH): the newest upstream NGINX 1.31.7 digest still ships 1.2.0-r1, so a
  package layer bridges until upstream rebuilds. The development dependency
  `filelock` moves to 4.2.4 for CVE-2026-112907, -112913 and -112940; it ships
  in no image.
- Small source and test cleanups (#237, #240): the XML streaming test now
  checks the validator's element cap (accepted at the cap, refused one above)
  instead of asserting nothing; two stale comments match the code (activation
  outcomes are always pushed, and schema 7 answers carry the reviewed MODTAR
  binding); `SearchResult.search_version` defaults to the current version; an
  unreachable page label and an unused receipt pattern are gone.
- The filter, conditions, JGP search and search-recovery browser harnesses read
  the Chromium DevTools port through the shared `waitForDevToolsPort` (#236),
  which refuses an empty or partial port line; they still read it themselves,
  so the race behind hosted run 37361709208 stayed open there.
- The source catalog badges BAW orders `BAW NFZ` instead of `NFZ` (#234), so
  they no longer look like the NFZ / CZS / AOTMiT publication cards; the
  no-JavaScript pages already named the three apart.
- Host reference measurement cleanup no longer depends on a `docker ps` that can
  fail (#233): it removes the owned container by name and then its scratch
  directory, never raising, so neither stays behind and a finished
  measurement is not discarded.
- A failed or OOM-killed API start keeps its evidence when reading it outlasts
  the startup deadline (#232); the handler replaced the whole record with a
  generic timeout, dropping the #198 diagnostics exactly when they mattered.
- `scripts/expire_kuma_ssh_setup.py` reloads SSH even when the temporary
  forwarding block is already gone (#231). A failed reload after rewriting the
  file left `sshd` forwarding, and the retry reported "Already absent" without
  reloading. The Kuma tunnel snippet now uses the tailnet address (#227).
- The data processor's cap of two activation attempts holds per database
  (#230): it rewrote the attempt file with only the database it was trying, and
  cleared the whole file on success, so a second database gave the first one
  fresh attempts. Latent until unattended activation is enabled (#141).
- Releases of one system that start on the same Polish day resolve to the
  latest (owner decision 2026-10-25, #235): later validity instant, then source
  creation, fetch time and release identity. Search refused that day while the
  dictionary pages, MCP tools, search page and Gruper each guessed differently;
  all now use the one rule, MCP calls it directly and the Gruper drops its CZS
  override. Latent: current manifests have no shared start day.
- API logs no longer carry MCP tool arguments (#220). The MCP SDK called
  `logging.basicConfig` on startup, so the in-process client's request lines,
  whose URLs hold codes from `get_code`, `browse_codes` and the JGP tools,
  reached stdout, and every Minos log line appeared twice. The server now
  restores the root logger, `httpx`/`httpcore` log at WARNING only, and `/mcp`
  requests log under their own route name. Query text and encounter data were
  never logged; they travel in POST bodies.
- Intermittent API activation failures (#198): each release in the JGP
  comparison preload ran under the one-second request budget, nested inside
  a 5 s total, and the one-CPU host crossed it while the previous API colour
  was still running (`QueryTimeoutError`, exit code 3). Raising only the total
  to 30 s (#223) did not help, and the next activation failed the same way;
  now each release shares the 30 s preload deadline, still failing closed
  before readiness. Memory was ruled out: limits down to 288 MiB start
  normally and 256 MiB ends in an OOM kill, not exit code 3.
- Search no longer answers with deadline timeouts under concurrent load
  (#225). The one CPU was full of work that depends only on the immutable
  bundle, redone per request: serialising the dataset manifest for every log
  line, rebuilding every JGP group's selector reachability for each code page,
  re-reading search membership counts, and an ICD-11 map lookup that scanned
  half its table because bundles carry no planner statistics (#228). The API's
  verified pool now caches them, and a test compares the cached JGP lists with
  the full query for every listed code. A browser-and-MCP cycle takes 75 ms of
  CPU instead of 129 ms; at a host-like 0.25 CPU, four users see search p95
  203 ms instead of 1,687 ms and no deadline answers, eight users none instead
  of 7 of 110.
- Gruper cases no longer pile up at the 3 s deadline under concurrent load
  (#222). Every request revalidated and reconciled the whole MODTAR modifier
  dictionary for each valid group, 85% of its CPU, although startup already
  validates the immutable bundle. The grouper now keeps one validated
  reference per MODTAR and catalog release, guarded against any other
  binding: a warm case takes 8.8 ms instead of 37.5 ms, and at a host-like
  0.25 CPU four users see Gruper p95 598 ms instead of 2,317 ms and MCP
  `group_case` 501 ms instead of 3,000 ms. Search deadline answers under
  contention remain (#225).
- `opentelemetry-api` 1.45.1 fixes CVE-2026-114603 in a FastAPI and MCP
  dependency; the API image runs with the OpenTelemetry SDK disabled.
