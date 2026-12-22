# Search indexing of code pages (#464)

Measured 2026-12-22. Search Console figures come from the owner's read-only
capture of 2026-12-21 (data to 2026-12-18), recorded in #464. Page figures come
from rendering all 58,247 undated code pages of the bundle built 2026-12-16.

## Search Console

| Measure | 2026-11-09 (#342) | 2026-12-18 |
| --- | --- | --- |
| Indexed | 166 | 160 |
| Not indexed | about 25,300 | about 6,900 |
| Discovered, currently not indexed | 18,458 | 0 |
| Crawled, currently not indexed | 3,946 | 3,952 |
| Excluded by noindex (by design) | 2,918 | 2,918 |
| Server error / 404 | 11 / 2 | 11 / 2 |

Of 1,000 "Crawled, currently not indexed" examples, 521 are ICD-10 and 478
ICD-9 code pages. The capture has no indexed count per template. Google last
crawled 985 of the examples on 5-8 November, before the #342 release of
9 November, so the December figures do not show that release's effect.

## Causes in the pages

`uv run python -m scripts.measure_code_pages --bundle <bundle> --workers 8`
renders every page and takes about a minute. A near-copy shares at least 90% of
its five-word runs with one of the ten pages on either side of it.

| Measure | Dictionary | Before | After |
| --- | --- | --- | --- |
| Near-copies | ICD-10 (12,373) | 5,037 (40.7%) | 3,926 (31.7%) |
| | ICD-9 (10,182) | 4,594 (45.1%) | 2,315 (22.7%) |
| | ICD-11 (35,692) | 0 | 0 |
| No link path from the hub | ICD-11 | 20,229 | 3,853 |
| At most one inbound link | ICD-10 | 5,339 | 7 |
| | ICD-9 | 8,261 | 222 |
| | ICD-11 | 24,157 | 629 |
| Links to pages that do not exist | ICD-11 | 564 | 0 |

- Text: the median ICD-10 or ICD-9 page had about 3% of its word runs to
  itself. The JGP cards were 73% of all ICD-10 text; source terms and reading
  notes were 42% of ICD-9 text, partly because catalogs 1a and 1ae come from one
  workbook and its terms were printed twice. They are now stated once.
- Links: an ICD-11 chapter listed one level of uncoded blocks, so codes under a
  deeper block had no link. Chapters now list nested blocks, up to 1,200 codes a
  page. Only chapter X exceeds that; its 3,853 unreached codes are extension
  codes, which WHO does not allow alone. There, each of the 169 blocks that miss
  entries says so under its title; a block that is empty in the source does not.
  Each page also links the codes just before and after it.
- Keyboard: links in these lists had no box of their own (`display: contents`),
  so Tab skipped them. They now take focus, and
  `tests/browser/site-audit-browser.mjs` checks this on every audited page.
- Missing pages: the WHO map names ICD-10 codes the Polish release lacks. They
  stay as text without a link.
- Descriptions ended in one fixed sentence. They now name the code's JGP groups
  and points, inclusions, child codes or place, and are at most 200 characters
  unless the name alone is longer. A fact that does not fit is left out; points
  go first and the groups stay. A source note over 80 characters is cut at a
  word and ends in `...`.
- Response time: 45 random code pages, none in the edge cache, answered in
  0.12-0.26 s on 2026-12-22. That is one quiet moment from one place. Load
  shedding under a crawl burst is #467.

The added links cost little: on a workstation the median render rose from 3.0 to
3.3 ms (ICD-10), 2.6 to 2.8 ms (ICD-9) and 1.1 to 1.2 ms (ICD-11). The two
largest ICD-11 chapters rose most: X from 7 to 34 ms and 18 to 252 kB of HTML,
26 from 2 to 26 ms and 7 to 230 kB, both before compression. The marks on cut
blocks and the block titles past the limit then took X from 255 to 275 kB (31 kB
compressed, as before) and, in a separate run, from 14.8 to 16.5 ms. Not measured
on the production host.

Whether duplication is why Google leaves these pages out stays a hypothesis.
The next capture tests it.

## Causes outside the pages

The domain has been visible since October 2026 and has few external links. Google
made one request in the 24 hours before 2026-12-21. Content and outreach work
have to raise that demand.

## What stays

- Codes in the same JGP groups still share those groups' text. On pages with
  more than six groups the cards are closed. Leaving their conditions and
  secondary values to the group page would cut ICD-10 near-copies to about
  22.8%, but would take those values off the code page: an owner decision.
- Bing Webmaster Tools is used: the site and its sitemaps were added on
  2026-12-21.
- IndexNow is not used. Google does not take part, Bing already reads the
  sitemaps, and code pages change with a data release, not by the hour. It would
  add a key and an outbound call to production. Reconsider it if Bing's reports
  show that it finds changes late.

## Next measurement

Two to four weeks after the release, capture the same Search Console table with
examples per template. The sitemaps were submitted one by one on 2026-12-21, so
a change can come from that step as well as from these pages.
