import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../../infra/ansible/files/plausible-init.js", import.meta.url), "utf8");
const SITE = "https://minoshealth.pl";
const HASH = "a".repeat(64);

const OPINION_EVENTS = [
  "Opinia: otwarcie", "Opinia: rola kodowanie", "Opinia: rola lekarz", "Opinia: rola rozliczenia",
  "Opinia: rola programowanie", "Opinia: rola inna", "Opinia: e-mail",
];

function record(address, { canonical, referrer = "", event = {}, navigator = {} } = {}) {
  const location = new URL(address, SITE);
  const served = canonical === undefined ? location.pathname : canonical;
  const window = { location, navigator };
  const document = {
    querySelector: selector => selector === 'link[rel="canonical"]' && served !== null ? { href: SITE + served } : null,
  };
  vm.runInNewContext(source, { window, document, URL });
  return window.plausible.o.transformRequest({ n: "pageview", u: location.href, d: "minoshealth.pl", r: referrer || null, ...event });
}
const recorded = (address, options) => record(address, options)?.u.replace(SITE, "") ?? null;

test("every public page family is recorded under its own path", () => {
  const paths = [
    "/", "/gruper", "/slowniki", "/slowniki/icd-9", "/slowniki/icd-10", "/slowniki/icd-11", "/jgp", "/zrodla",
    "/dla-agentow", "/polityka-prywatnosci", "/regulamin",
    "/slowniki/icd-10/J18.9", "/slowniki/icd-10/A00-A09", "/slowniki/icd-9/00.00001", "/slowniki/icd-11/BA00",
    "/jgp/A01", "/jgp/DU05III", "/zrodla/rsk", "/zrodla/rsk/00CD10", "/zrodla/baw/43718", "/zrodla/nfz",
  ];
  assert.deepEqual(paths.map(path => recorded(path)), paths);
});

test("dates, editions and page numbers do not split a page into many rows", () => {
  const cases = [
    ["/jgp/2026-07-01", "/jgp"],
    ["/jgp/2026-07-01/A01", "/jgp/A01"],
    ["/jgp/2026-07-01/zakres/48", "/jgp/zakres"],
    ["/jgp/2026-07-01/listy/1a/448/1", "/jgp/listy"],
    ["/slowniki/icd-10/A00/jgp/2026-07-01", "/slowniki/icd-10/A00"],
    ["/slowniki/icd-9/45.23/jgp/2026-07-01/1ae/12", "/slowniki/icd-9/45.23"],
    [`/jgp/porownaj/${HASH}/2026-09-30/before/2026-10-01/after/wszystkie/A01`, "/jgp/porownaj"],
    [`/zrodla/rsk/obserwacje/12-${HASH}/00CD10/strona/3`, "/zrodla/rsk/00CD10"],
    [`/zrodla/nfz/obserwacje/12-${HASH}`, "/zrodla/nfz"],
    ["/zrodla/baw/strona/2", "/zrodla/baw"],
  ];
  assert.deepEqual(cases.map(([path]) => [path, recorded(path)]), cases);
});

test("an address no page answers never reaches analytics", () => {
  assert.equal(recorded("/jan-kowalski", { canonical: "/404" }), "/404");
  assert.equal(recorded("/slowniki/icd-10/85010112345", { canonical: "/slowniki/icd-10" }), "/404");
  assert.equal(recorded("/slowniki/icd-10/85010112345", { canonical: "/unavailable" }), "/unavailable");
  assert.equal(recorded("/zrodla", { canonical: "/unavailable" }), "/unavailable");
  assert.equal(recorded("/slowniki/icd-10/J18.9", { canonical: null }), null);
  assert.equal(recorded("/nowa-strona/tekst"), null);
});

test("queries, fragments and custom data are dropped", () => {
  const sent = record("/slowniki/icd-10?q=cukrzyca#kod=E11", { event: { p: { q: "cukrzyca" }, $: { amount: 1 } } });
  assert.deepEqual({ ...sent }, { n: "pageview", u: `${SITE}/slowniki/icd-10`, d: "minoshealth.pl", r: null });
  assert.equal(record("/", { event: { n: "Form: Submission" } }), null);
});

test("a referrer is cut to its origin", () => {
  const cases = [
    ["https://www.google.com/", "https://www.google.com/"],
    ["https://user:secret@example.org/karta/jan-kowalski?q=cukrzyca#x", "https://example.org/"],
    [`${SITE}/slowniki/icd-10/J18.9`, null],
    ["android-app://com.google.android.gm/", null],
    ["not a url", null],
    ["", null],
  ];
  assert.deepEqual(cases.map(([referrer]) => [referrer, record("/", { referrer }).r]), cases);
});

test("each opinion event carries only its name, the site section and that it is not interactive", () => {
  const cases = [
    ["/", "/"], ["/gruper", "/gruper"], ["/slowniki/icd-10/J18.9", "/slowniki"], ["/jgp/2026-07-01/A01", "/jgp"],
    ["/zrodla/rsk/00CD10", "/zrodla"], ["/slowniki/icd-10#kod=E11", "/slowniki"],
  ];
  for (const n of OPINION_EVENTS) {
    for (const [address, section] of cases) {
      const sent = record(address, { referrer: "https://www.google.com/", event: { n, i: false, p: { kod: "J18.9" }, $: { amount: 1 } } });
      assert.deepEqual({ ...sent }, { n, i: false, u: SITE + section, d: "minoshealth.pl", r: null });
    }
  }
  assert.equal(recorded("/jan-kowalski", { canonical: "/404", event: { n: OPINION_EVENTS[0] } }), "/404");
  assert.equal(record("/nowa-strona/tekst", { event: { n: OPINION_EVENTS[0] } }), null);
});

test("an event outside the exact list is dropped", () => {
  for (const n of ["Opinia", "Opinia: rola", "opinia: otwarcie", "Opinia: e-mail ", "Opinia: rola lekarz J18.9", "Form: Submission", "toString"]) {
    assert.equal(record("/", { event: { n } }), null, n);
  }
});

test("Do Not Track or Global Privacy Control stops opinion events and leaves pageviews", () => {
  for (const navigator of [{ doNotTrack: "1" }, { globalPrivacyControl: true }]) {
    for (const n of OPINION_EVENTS) assert.equal(record("/", { navigator, event: { n } }), null);
    assert.equal(recorded("/", { navigator }), "/");
  }
  for (const navigator of [{ doNotTrack: "0" }, { doNotTrack: null, globalPrivacyControl: false }, { doNotTrack: "unspecified" }]) {
    assert.equal(recorded("/", { navigator, event: { n: OPINION_EVENTS[0] } }), "/");
  }
});
