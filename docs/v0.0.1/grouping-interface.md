# Grouping API, Builder And Trace

Issues #39 and #36. The browser entry point is `/gruper`; scripts use
`POST /api/v1/group`, and the offline CLI uses `minos group --data BUNDLE`.
All three evaluate the same verified bundle and serializer. No case is stored.

## Version 1 Request

An artificial example, not clinical validation:

```sh
curl --fail-with-body https://minoshealth.pl/api/v1/group \
  -H 'Content-Type: application/json' --data-binary @- <<'JSON'
{
  "schema_version": 1,
  "service_date": "2026-10-02",
  "reporting_month": "2026-10-01",
  "declared_modifiers": [],
  "encounter": {
    "admitted_on": "2026-09-30",
    "discharged_on": "2026-10-02",
    "age_completed_years": 51,
    "hospitalization_type": "hospitalization",
    "principal_diagnosis": {"code": "K40.9", "hospitalization_level": true},
    "stays": [{
      "identifier": "surgery", "department": "4500",
      "admitted_on": "2026-09-30", "discharged_on": "2026-10-02"
    }],
    "procedures": [{"code": "53.03", "performed_on": "2026-10-01", "stay_id": "surgery"}],
    "product_reporting": "complete",
    "settlement_products": []
  }
}
JSON
```

The same JSON goes to standard input of `minos group --data BUNDLE --json`.
Omitting `--json` prints the human trace. Do not put encounter data into command
arguments or URL parameters. The public route becomes available only after
activation of the corresponding API and edge images and a grouping-capable bundle.

The [encounter contract](grouper-encounter.md) defines facts and engineering
limits. The envelope is strict: duplicate keys, extra fields, coercible types,
non-first-of-month reporting dates, and service dates outside the episode fail.
Declared modifier symbols are bounded, distinct, explicit assertions of all
required provider/encounter conditions, following the 2026-10-07 decision.

The builder is one screen (#403): diagnoses and procedures, then the stay
(admission, discharge, age and ward), with the remaining facts folded under
"Pozostałe fakty", whose summary line names their current values. The result
sits beside the form on wide screens, where it stays in view while the form
scrolls, and below it on a phone, where a one-row bar at the bottom of the
screen names the group and points, or what is missing, and "Wynik ↓" moves
the page and focus to the result without a history entry or a fragment in the
address; the bar always takes its row, so nothing moves when it changes, and
the page's bottom scroll padding keeps a field reached with Tab clear of it. Once the
principal diagnosis, both dates, the age and a ward are filled, the result
appears without a click and follows every change. Typing settles for 500 ms
before a request; requests start at most once per 2.2 s with one in flight, so
one person sends at most 5 in 10 s and four people send 20 of the 30 the edge allows
per address (#553). A `busy`
answer is never retried behind the page's back: the page says the grouper is
busy and offers "Spróbuj ponownie", paced like any edit. When Cloudflare refuses
the address (a `429` without the API's code), the page says that too many requests
came from this network and how many seconds to wait, from `Retry-After`, or 10
without it. It sends nothing until then; a click or an edit in the meantime is sent
once, when the wait ends, and the page says so. A busy code
suggestion lookup is not retried either; the field says suggestions are
unavailable and an exact code still works. An answer
that arrives for facts no longer on screen is discarded. An edit dims the
painted answer and says what is missing or that it is being recalculated
instead of clearing it, and the result head and status keep a reserved
height, so painted points do not move. Until the case is complete the result
lists the missing facts as buttons that move focus to each field. A field shows
its error only after the user has left or changed it, and typing clears it.
Points read as on the home search and the JGP pages (`window.MinosPoints` in
`request.js`): spaced thousands and a fraction only when there is one, "3 959
pkt", "+1 583,60 pkt". When a short-stay column set the base, the points say
so and name the full value: "krótki pobyt (2 dni), bez modyfikatorów; pełna
wartość 4 067 pkt".

Defaults are preselected and shown, each the value a stay most often has:

- Hospitalization type "Hospitalizacja": the ordinary admission; planned
  admission and one-day treatment are the exceptions a coder knows.
- Service date and reporting month follow the discharge date, shown with its
  value: the service date is usually the discharge date and a stay is reported
  in its discharge month. Another date or month stays one choice away.
- Discharge mode "Nie podano": few rules read it, and an unstated mode leaves
  those conditions unresolved rather than guessed.
- Product report "Raport bez produktów" (a complete report without
  products): most stays report none, and "Raport niepełny" withholds
  eligibility and points, so it cannot be the default.
- With one ward the stay takes the hospitalization dates, diagnoses are
  hospitalization-level and procedures are attributed to that ward. A second
  ward shows each ward's own dates and the attribution selects (diagnoses
  default to the whole hospitalization, procedures to "Nie określono").
- The diagnosis, dates and age have no default: a guessed value would give a
  confident wrong result.

The ward is found by the everyday names of the home search's "Mój oddział"
(`minos.domain.wards`), such as "chirurgia ogólna" or "interna (choroby
wewnętrzne)". Each everyday ward names one annex 2 specialty code, part VIII
of the department code (chirurgia ogólna 4500, interna 4000); a children's
ward takes the odd code one above its adult ward by paragraph 9 section 4
(chirurgia dziecięca 4501). The dictionaries answer lists
them as `wards` (`slug`, `name`, `specialty`), only those whose code the
bundle lists; MCP `get_case_dictionaries` lists them as `everyday_wards`
(`name`, `specialty`). The search offers matching everyday names first, then official
specialty names, each in code order, and a typed number matches code prefixes. With
an age entered, the wards that contradict it come last (the children's ones for an
adult, the adult ones with a children's code for a child), so "chir" for a patient
of 54 starts with 4500; the ward remembered from the home search leads the ones
that fit and says "Twój oddział" (#519). The ward remembered
on the home search (localStorage `minos.search.ward.v1`) is the default ward;
the grouper only reads that key, with the home search's checks (exactly the
three fields, version 1, a ward this bundle offers, an expiry no more than 90
days ahead), and writes nothing. Each ward names an age mismatch under its
field: a children's ward (a code derived by § 9 ust. 4, or a name for
children, newborns or paediatrics) with an age of 18 or more, or an adult ward
whose children's code exists with an age under 18, which the note names
("Dla dzieci: 4501"). When that counterpart exists, "Zmień na 4501" under the note
sets it in one tap. The note never blocks grouping; it stays in the page as
a polite live region that describes the ward field, empty and taking no room
when there is no mismatch, so a screen reader hears it when it appears.
Diagnoses and procedures
are found by name or code through the POST search API's name search, showing
eight suggestions without ranges and without a category whose subcodes are
offered, and saying which typed word was corrected. Enter never picks a suggestion that is not
highlighted (#519): the first Enter or an arrow key highlights one, the next Enter
picks it, and a held Enter does nothing. The highlighted row has a frame that a row
under the pointer does not. A closed suggestion list
opens again on ArrowDown, and on focus while the field holds text that is not
a picked suggestion (the ARIA combobox pattern). Reopening reuses the last
answer for the same text, service day and release, an empty one included, a held ArrowDown opens it
once, and a lookup after a failure waits for the settle delay. Suggestions start at three
letters, or at two characters of a code ("I1", "45"). A list that would open
below the visible screen (the visual viewport, so above an on-screen keyboard,
and above the phone result bar) scrolls its field to the top under the header
once per field; the room is measured again after that move, since the result
bar sits at the form's end once the end is in view. The list then opens below
or above the field, whichever holds more, and scrolls within the room left; it
flips above when fewer than three rows fit below, and when neither side holds
three rows it shrinks to the room below, down to one row; only when less than
a row fits does it reach over the result bar.

Every field has one label row (label, an optional marker and a `?` tooltip)
above its control, so controls in a row align; explanations live in tooltips
that open on tap, click, Enter or hover, not on focus alone, so tabbing past a
`?` covers no field. An open tooltip sits above its `?` when there is room,
so it leaves the field and the ward's age note uncovered. The pointer can
move onto it, at an angle too: a hovered tooltip closes 150 ms after the
pointer leaves both, and a band bridges the gap to the `?`. Each `?` answers
taps across 44 px without taking the field's own taps, and Escape closes the
tooltip with focus left on its `?`. Dates are typed
as DD.MM.RRRR (months MM.RRRR) whatever the browser language and can be picked
from a Polish calendar (keyboard: arrows, PageUp/PageDown, Enter, Escape), which
opens from its button or with ArrowDown in the field. Admission, discharge and age
follow each other in the Tab order; their two calendar buttons and the age `?` come
right after them (#519), placed over their fields by grid area. The
service date and the reporting month default to the discharge date (shown with
its value), with another date as the other choice. Discharge mode is a select of the official annex 4 codes; ward
specialty is a search over annex 2 names, hospital wards first, with derived
children's codes marked (#151). Both come from `GET /api/v1/grouping/dictionaries`,
which cites each table's Dziennik Ustaw act as `eli` (`DU/2019/173`,
`DU/2025/1588`) and its authentic pinned PDF as `source_url` (#285);
a bundle without dictionaries keeps the interim choices.

Modifiers are not typed. For each qualifying group the result lists the
possible and applied modifiers returned by the rules; confirming one adds it to
`declared_modifiers` and re-evaluates. The value next to an unticked modifier
(`would_add_hundredths`) is what ticking it adds to the total shown, negative for a
coefficient below 1 (#563). It is `null` when no total would follow: the page then
says that the modifier does not combine with the ticked one, or, when the ticked
modifiers already give no total, that its value is not established ("wartość
nieustalona"). The points say "z potwierdzonymi modyfikatorami" only for a group where a
modifier is applied: a tick that a later change of the case leaves out or rejects reads
"bez modyfikatorów", on the page and in the copied result (#571). A modifier that depends on the hospital's own numbers has one line with
its condition, for M6 the 90 primary total hip replacements in the previous year (#565);
`hospital.js` holds the texts, for service dates in 2026 only
([sources](decisions.md#hospital-conditions-and-own-coefficient-2026-12-30)).

Each qualifying group also has an optional field for the hospital's own coefficient, 0.5
to 2 with up to four decimal places (#565). The result number then includes it wherever
the number stands (#580): in the summary, the card, the phone bar and the copied text. A line
under the number always says what it holds, "14 015 pkt z katalogu × Twój współczynnik 0,87",
and a group without a value beside one that has it says "bez Twojego współczynnika". The
summary has one row per qualifying group in the server's order, which a typed value never
changes, as the line above the cards says. Nothing names a highest group. One press offers
the value to the other qualifying groups; it is copied, not linked, and offered again after a
later edit. A value out of range counts as not typed. The page counts the points itself: the
value is in no request, address or analytics, "Wyczyść przypadek" and leaving the page
forget it unless saved in an own browser-local set, and the API answer does not change. It joins the ticked modifiers by the order's
formula. A copied result names it as given by the user and gives the catalog points beside
it. With modifiers that have no common total the points read "nieustalone".

The builder also offers "Zestawy" (sets, #598) to fill in the repeated part of a stay with
one click: ward, hospitalization type, principal diagnosis, procedures, secondary diagnoses,
declared modifiers and, for browser-local own sets, the hospital's own coefficient. A set
never holds dates, age, discharge mode, settlement products or any patient fact. Five ready
sets ship with the page (Proteza biodra, Proteza kolana, Przepuklina pachwinowa, Zaćma and
Pęcherzyk żółciowy), backed by NFZ co-occurrence counts from #597 and clearly framed as a
typing shortcut rather than coding advice. Users can save the current form as a named own
set in `localStorage` (`minos.grouper.sets.v1`, up to 30 sets, strictly validated on read
and cleared when the last set is deleted), rename or delete it, and share any set by a `#`
URL fragment (`#zestaw=1&...`) without accounts or server storage. Shared links never carry
dates, age or the hospital's own coefficient. Every field stays editable after applying a
set, the active set bar names which set was used (and whether it was edited), and any code
in the set that is not valid in the dictionary on the service date is kept in its field and
named explicitly rather than silently dropped.

The result lists qualifying groups first,
then a plain-language condition checklist in catalog vernacular (list labels,
`< 18 r.ż.`), a missing code, documentation checks, other candidates with their first failing or
unresolved condition, and technical details.

When one procedure or secondary diagnosis is all that a group lacks, "Brakuje jednego
kodu" names the group and the source lists (#566): for M16.1 with 81.512, H13 needs a
procedure from list H1 or H2, 00.781 to 00.785 with their names. Up to ten codes are
listed, each a button; a longer list is a search within that list, by parts of the name or
code. The empty search opens on focus, a click or ArrowDown (#580) with the list in code
order: all of it up to 100 codes, else the first 100. A line on top of the open list says which
of the two it is, and that typing narrows it. One press puts the code in the stay as an ordinary row, without a date (an empty row
is used first), focus moves to the result, which is counted again, and the status names the
code added. When the added procedure does not count yet, the status also asks for what is
missing: "Podaj też oddział wykonania tej procedury." A hint whose facts are no longer on
screen adds nothing. The section shows no points, and codes are always in code order.

An empty field for the principal diagnosis or a procedure offers codes for the other half of the
stay already entered, at most eight, as soon as it gets focus. First come the codes that NFZ reports
most often for the same patients (#597), each with its number of patients; then the codes that fit
(#580): a diagnosis and a procedure fit when one condition of a group asks for both. A code that
fits says "pasuje do 81.512", with or without a number; with several procedures a number also says
"z jedną z procedur". The line above the list names the known code and NFZ and asks for the code
from the documentation; above procedures it begins with "Zabiegi", since of ICD-9 only chapters 00
to 86 are counted. The line below the list names the period, says that hospital and outpatient care
are counted together, that a frequent code need not be right and that a patient of two providers
counts twice. Nothing is chosen for the user. A list without numbers keeps the line of #580. Typed
search puts the same codes first, in the same way, with the same line below the list; when other
codes match too, at least three of the eight places stay for them. A screen reader hears these lines
with the hint under the field. When there is nothing to offer, that hint says "Brak podpowiedzi.
Wpisz kod.", short enough not to wrap, so the next control does not move when the field is left;
when every suggestion is already entered, it says nothing new; when the answer fails, the field
works as an ordinary search without a message. The order is a recorded decision
([#597](decisions.md#codes-reported-for-the-same-patients-lead-the-suggestions-597-2027-01-01),
[#580](decisions.md#codes-that-fit-the-other-half-of-the-stay-580-2026-12-31)).

The codes come from `POST /api/v1/grouping/fitting-codes`, with `service_date` (today in Poland when
absent) and either `principal_diagnosis` or `procedures` (1 to 50, the first 50 of a stay). The
answer (`minos.fitting-codes.v2`) has the `characteristics_release_id` in force on that day and, in
`codes`, the codes reported together and then every other fitting code, in the order the page shows.
A code that has longer codes in the dictionary is left out of both, since a report carries the
longer one; a procedure in the hospital (SZP) rank list stays. The dictionary is the one that the
group characteristics in force on that date name, which can be an older edition than the one search
uses. Each has `title` (null for a code without one in the dictionary), `matches` (how many of the
given codes it fits, 0 for a code no group condition links) and `specific` (false for a code known
only from long lists, which is marked in a search but not offered before typing). A code from the
NFZ counts also has `patients`; with several procedures it is the largest of its counts among the
procedures whose 12 kept codes include it. `patients_source` names the publisher, the address, the
licence and the first and last month. A date without characteristics gets 422 `no_ruleset_for_date`.
The request body holds the codes, so no address or log does. The page asks once per set of codes and
service date.

All visitors together may ask eight times at once and then four times a second, apart from the
limit of groupings. One question is worked on at a time, and the next waits up to a second for
its turn. Past that the answer is `429` `busy`, and the page falls back to the ordinary search
without a message. One client that uses up the limit therefore takes the suggestions from
others, but not search, code pages or grouping.

"Kopiuj wynik" under the leading group copies that result as plain text (#519): group
code and name, points and what they include, applied modifiers and notes, the catalog
and product code, the other qualifying groups with their points, the condition
checklist as painted, the service date, the day up to which NFZ acts were checked, and
the API's own reference-result disclaimer. The text goes to the clipboard only; nothing
is sent, stored or counted, and it holds no field of the case beyond what the
checklist shows (matched codes, age, length of stay, discharge mode). A result that no
longer matches the form is refused with "Nie skopiowano, wynik nieaktualny.", and
no button appears without a qualifying group.

The builder supports repeated diagnoses, procedure occurrences and ward stays.
It does not collect a stay's optional `service_code` (the API and CLI accept it).
The pinned SZP dictionary has 94 specialty codes, all in the 1xxx range, whose
exclusion depends on service token 4; from the builder those stays remain
unresolved, as do unattributed facts. Whether coders report such codes on SZP
stays is an open question for practitioner validation (#39). If they do, the
owner-chosen design is an optional field shown only for those specialty codes.
Missing procedure dates remain unknown, and so does a fact the coder leaves
unattributed when the stay has two or more wards. No products are inferred: an incomplete (`unknown`) report
receives `unsupported_product_report` with no eligibility or points, because a
missing product could exclude procedures. A complete report may list products
with their codes and optional dates; the form shows one row per product. When the
bundle holds no product catalogs of the act governing the service date, reported
products receive `product_catalog_unavailable`, also without evaluation (#145).

## Response Contract

Success has `schema="minos.grouping.v1"`, `schema_version=1`. Integer points are
hundredths; coefficients are millionths. Unknown values remain JSON `null`.

- `status`: `evaluated`, `unsupported_product_report` or
  `product_catalog_unavailable`.
- `dataset_id`, `database_sha256`, `sources`: immutable composite and component
  identities, engine and algorithm versions, source knowledge dates and tariff
  binding identities. `sources.order_number` (#535) is the NFZ order of the
  characteristics that answered, such as `102/2026`, or `null` when their act
  number does not name one; `tariff_notice` and the website's copied result name
  it. `sources.product_catalogs` names the release, BAW document
  and file checksums (with `parsed=false` for a pinned legacy file whose codes
  stay unknown) of the act whose catalogs bound the preparation, or is `null`
  when the binding is unbound. A source/date mismatch fails without fallback.
- `groups`: every derived candidate, with `valid`, `invalid` or `undetermined`
  status, separate conditions/routing verdicts, source rows, root identities,
  directional evidence, base points and optional final points. `base_points`
  names its `reason` and catalog `measure`; when a short-stay column set it
  (`reason="short_stay_value"`), `standard_hundredths` carries the group's full
  value for the same settlement mode (`null` otherwise or when that column is
  blank), so a reader can compare the two.
- `trace`: all consulted condition nodes, deterministically ordered by identity.
  Each event includes its source rows, parameters, matched codes, observed
  scalars/count, selector/list identities, directional list labels
  (`list_labels`, aligned with `list_ids`; an empty string for a list the source does
  not name) and indexes into prepared facts.
  Shared subexpressions are represented once; expressions refer to child IDs.
- `preparation`: preserved fact occurrences, ranks, exclusions, age, ward-adjusted
  duration, and source-linked preparation events with readable explanations.
  Ward stays are ordered by admission, discharge and identifier, matching the
  one-based ward trace ordinals. Condition fact indexes are zero-based.
  `product_binding` and `products` report each product's code, dates, class
  (`W`, `neutral`, `unknown`, or `unclassified` when unbound), catalog sheet and
  official name; a JGP product code is named by its group.
- `ranking`: every valid group in deterministic point order. `ranking_basis`
  distinguishes final from base points; `choice="provider"` implements paragraph
  113. The first result is not an automatically selected settlement group.
- `tariff_status`: `bound` or `unbound`. Unbound final points stay absent; base
  points are never relabeled final. Possible/unknown modifiers and owner-approved
  tariff assumptions remain visible. Invalid groups are never ranked.
  `unapplied_declared_modifiers` exposes declarations not applied to each group.
- `tariff_notice` (#527): a Polish sentence for `tariff_status="unbound"`, `null`
  otherwise. It says that Minos has no modifiers for the service date and that the
  points are base points only, and names the NFZ order in force for the date, since
  a newer order can also change points and scopes. When no group qualifies, so that
  `ranking` is empty, the sentence about base points is left out; candidates that
  do not qualify still carry their `base_points`. The number is read from the
  `act_number` of the characteristics release that answered; when that has another
  form, the two sentences about the order are left out. The website shows the notice
  under the points and copies it with the result, or, when no group qualifies, above
  the candidates, where there is no result to copy; the CLI prints it.
- `groups[].warnings` (#527): a list, empty when there is nothing to say. The one
  code so far, `ward_scope_not_listed`, means that the group's catalog row on the
  service date lists the scope of none of the reported wards; `wards` names them
  and `message` is the Polish text. It never changes `status`, points or ranking,
  because a ward code is not proof of the contract scope. Ward codes map to catalog
  scopes through the reviewed table in `minos.domain.wards`. A code outside the
  table gives no warning, and neither does a row without scope marks or with a
  label the table does not know, or a group with several catalog rows in force on
  the service date. The API warns on every candidate; the website shows the warning
  next to valid and undetermined groups only.
- `not_evaluated` and `underivable`: explain groups outside candidate evaluation.
  `not_evaluated` has one entry per reason with its explanation and the
  governing catalog's groups keyed by catalog. Failure to hit a directional
  list is not a proof of clinical ineligibility.
- `near_misses`: a bounded subset of documentation checks for reported age,
  duration or discharge mode. Age and duration are checked only one year or day
  from the reported value; discharge mode 9 (death) is never checked. Each is
  emitted only after whole-group reevaluation (including routing) changes an
  invalid group to valid. It gives the affected
  fact and rule, never a proposed replacement value or code. This is not an
  exhaustive enumeration of possible coding changes; `near_miss_coverage` says so.
- `missing_codes` (#566): the hints of at most three groups. A group that a procedure or a
  diagnosis would each complete has two, one after the other, and either is enough. Each
  has the group, `kind` (`procedure` or `diagnosis`, always a secondary one), `lists`
  (source labels, alternatives). An unmet requirement is left out when another one alone
  already offers all of its codes (of two that offer the same codes, the one with the
  lower node identity is kept); `lists` is empty when a requirement that is kept writes out
  bare codes, as B31 does, or uses a list the source does not name, as A56 does, since
  naming the other lists would claim those codes. A hint also has the unmet trace `nodes`
  and `codes` in code order with their Polish `title` (`null` when the dictionary in force
  lacks the code). `needs` lists what has to be reported with an added procedure before it counts: `ward`, `date`, both or
  nothing. With one ward the procedure belongs to it. A code is listed only when adding it,
  with those facts for at least one ward or day of the stay, makes the whole group valid on
  reevaluation, routing included; a procedure that no ward or day of the stay would let
  count (all wards excluded, type W products on every day) is not. So a group that lacks
  two parts gives no hint, and neither does an undetermined one. A principal diagnosis is
  never offered: a stay has one already, so that would replace a fact. Only groups that
  list a reported procedure count; `missing_codes_total` counts the groups with a hint,
  also those beyond the three shown. Without such a procedure, the groups of the reported
  diagnosis count, but more than three of them give no hint. A stay with more than 50
  reported procedures gets none, so that a hint never uses up the evaluation limit. MCP
  `group_case` returns the hints only with `detail="trace"`. Where they would take that
  result over 256 KiB, the codes of a hint are left out, the longest list first: `codes`
  is empty and `codes_omitted` gives their number, beside the group, `kind` and `lists`.
  If even that does not fit, `missing_codes` is empty and `missing_codes_total` still
  counts the groups. A trace that is too large without any hint is still `LIMIT` (#573).
- `disclaimer` and `limitations`: assessment scope and completeness framing.

The domain events are frozen Python data classes, independent of transport and
Pydantic. `minos.grouper.pipeline.group_request` returns them to both adapters;
the explicit serializer in `minos.cli.grouping_output` controls the wire schema. Scalar sensitivity
checks are never mixed into the trace of the actual reported encounter.

## Resource And Privacy Boundary

- JSON body limit: 256 KiB at both edge and API, with a two-second stream read
  timeout. Compressed request bodies are unsupported.
- Two simultaneous grouping workers, a process-wide token bucket of eight with
  six tokens per second, and at most 12 cases in progress, from the upload to the
  answer (#512). A token and a place are taken before the upload; a worker is taken
  only after the complete body arrives. The upload and the wait for a worker share
  three seconds. No per-user/IP state in the API, so one client above six requests per
  second can exhaust the shared bucket. Owner decision 2026-10-08: per-client
  limits belong to a Cloudflare per-IP rate-limit rule for `POST /api/v1/group`, a
  separate edge change required before release. The four-lease reference pool
  leaves capacity for search. Busy requests receive `429` and the shared browser
  request helper uses its existing bounded recovery.
- Whole-evaluation budget: three seconds, 200,000 cooperative work checkpoints,
  and 20 million SQLite VM operations. SQL readers share the enclosing deadline.
  Limits return explicit errors rather than partial results.
- Release-static inputs (algorithm tables, characteristics graphs and directional
  indexes) are decoded and validated once per running app, which serves exactly
  one verified bundle (#149). The first request after a start builds them.
  Before this, production evaluations took 1.4-3.3 s and some exceeded the
  budget; locally, repeated requests fell from about 240 ms to about 38 ms.
- Response limit: 4 MiB, refused as a whole when exceeded. Error codes are fixed:
  `invalid_request` (400), `body_too_large` (413), `json_required` or
  `content_encoding_unsupported` (415), `no_ruleset_for_date`,
  `grouping_unavailable` or `evaluation_limit` (422), `busy` (429),
  `evaluation_timeout` (504), `unavailable` (503), `request_timeout` (408).
- No body/query logging, encounter persistence or analytics of its content;
  Plausible counts only the pageview of `/gruper` and the opinion box events
  (#462), which carry no part of the case. By default the page writes no
  localStorage or sessionStorage and reads only `minos.search.ward.v1`;
  explicitly saved own sets (#598) stay in `localStorage` (`minos.grouper.sets.v1`)
  and never include dates, age or patient facts, and shared set links use only
  the `#` fragment without the hospital's own coefficient. JSON is returned only to the caller. Edge request buffering
  and response buffering are disabled, and request buffers cover the body cap.
  The route rejects URL query parameters. API responses are `no-store`.
- Every edit marks the painted result stale at once; obsolete responses cannot
  replace newer state. The builder clears its case on page exit and offers
  explicit reset.

These are engineering limits, not validated clinical maxima or a host-capacity
claim. The browser uses the existing POST search API, source selection rules,
request recovery helper, suggestion styling and 220 ms search debounce.

## Verification And Activation

`tests/integration/test_grouping_interface.py` owns CLI/HTTP schema equivalence,
log privacy across valid/invalid/exception paths, parser rejection, resource
refusal, search capacity during grouping and recovery after errors.
`tests/unit/test_grouper_trace.py` owns condition-branch completeness, source/fact
references, stable ordering and whole-group near-miss sensitivity.
`tests/unit/test_grouper_missing_codes.py` owns which codes a hint offers.

`scripts/smoke_grouping_web.py OUTPUT` runs synthetic source fixtures through the
actual bounded API and nginx images, tests body/query/method refusals, concurrent
grouping, log privacy and Chromium desktop/mobile interaction. It is wired into
the existing private image verification workflow. `--bundle BUNDLE` uses the
pinned publisher bundle with an artificial hernia case and records timing,
memory and screenshots. It copies the bundle into disposable runtime space;
the original archive and bundle are not modified.

Local verification on 2026-10-08:

- Full repository checks used a clean locked environment; the final test suite
  passed 1,868 tests, with 34 opt-in/environment cases skipped.
- Eleven opt-in pinned-source grouper checks passed; the source bundle database
  digest was `55e1936c4f9bb3aadcae07f65119560fd9afad50a105d11675addfdba2033bab`.
- Synthetic and pinned-source grouping ran through actual API/nginx images;
  the installed-wheel CLI returned the same JSON as HTTP. Chromium checked
  desktop/mobile, keyboard search, trace display, stale-response refusal,
  unsupported products, reset, no storage and same-origin POST-only case data.
  Desktop/mobile screenshots were visually reviewed.
- With the existing one-CPU/512 MiB API container limit, the artificial pinned
  hernia case took 325-350 ms cold across two runs. Four simultaneous calls
  produced two 200 results in 861-887 ms and two admission-limit 429 results in
  about 3-5 ms. Peak API memory was 221,868,032 bytes. These samples are local boundary evidence, not clinical,
  comparative performance, or production-host capacity acceptance.
- A direct HTTP stress probe preserved 1,000 repeated procedure occurrences
  (200, 1,083,534 response bytes); a 1,000-distinct-code probe returned an explicit
  `evaluation_limit` (422). Readiness succeeded immediately after both.
- Existing search/filter/dictionary/JGP/rank browser checks, bounded search load,
  log privacy and stopped-API recovery passed through the same edge images.

### Deployed Evidence And Remaining Acceptance (reconciled 2026-10-11)

#39's implementation is deployed and closed. The 2026-10-08 production check
verified the Cloudflare per-IP rule (429 from the 11th request within 10 seconds;
on 2026-12-29 it let more through before refusing, and since 2026-12-30 it allows
30, see [API load](../validation/api-load.md#one-address-553)),
public Tunnel POST and encounter log privacy. The
[#156 activation receipt](https://github.com/krzysztofbury/minos-health/pull/156#issuecomment-6077733204)
records the 2026-10-09 schema-10 release, five passing pinned-source golden cases
through the Tunnel and desktop/mobile product/trace checks with paced clicks.

Practitioner entry-time and explanation acceptance was not demonstrated by those
checks. It is explicitly carried from #39 into #158, including the question about
service-code entry for 1xxx specialties. Real ward outcome agreement remains #38.
The startup warm-up timeout and isolated JGP-page timeout are recorded in #157;
representative host capacity remains #42. Historical local measurements above
do not replace these outstanding gates.

The [#157 investigation and bounded recovery](../validation/grouping-warmup.md)
records the local contention reproduction, unchanged reader/request budgets,
per-stage diagnostics and actual-host recovery in #160. Both #160 and #161
activations were rolled back for the separate comparison timeout, so successful
compatible activation remains pending.
