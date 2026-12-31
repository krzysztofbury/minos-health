import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../../infra/ansible/files/plausible-init.js", import.meta.url), "utf8");
const SITE = "https://minoshealth.pl";
const HASH = "a".repeat(64);
const ENDPOINT = "https://plausible.io/api/event";

const OPINION_EVENTS = [
  "Opinia: otwarcie", "Opinia: rola kodowanie", "Opinia: rola lekarz", "Opinia: rola rozliczenia",
  "Opinia: rola programowanie", "Opinia: rola inna", "Opinia: e-mail",
];

async function visit(address, { canonical, referrer = "", navigator = {} } = {}) {
  const location = new URL(address, SITE);
  const served = canonical === undefined ? location.pathname : canonical;
  const sent = [];
  const listeners = {};
  const page = { scrollHeight: 1000, offsetHeight: 1000, clientHeight: 500 };
  const listen = (type, handler) => { (listeners[type] ||= []).push(handler); };
  const document = {
    referrer, visibilityState: "visible", body: page, documentElement: page,
    hasFocus: () => true,
    addEventListener: listen,
    querySelector: selector => selector === 'link[rel="canonical"]' && served !== null ? { href: SITE + served } : null,
  };
  const history = { pushState() {} };
  const fetch = (url, request) => {
    assert.equal(url, ENDPOINT);
    assert.deepEqual({ ...request.headers }, { "Content-Type": "text/plain" });
    sent.push(JSON.parse(request.body));
    return Promise.resolve({ status: 202 });
  };
  const context = vm.createContext({
    location, navigator, document, history, localStorage: {}, fetch, URL, innerHeight: 500, scrollY: 0,
    addEventListener: listen, ResizeObserver: class { observe() {} }, console,
  });
  context.window = context;
  const module = new vm.SourceTextModule(source, { context });
  await module.link(() => assert.fail("the served script imports nothing"));
  await module.evaluate();
  const fire = (type, event = {}) => (listeners[type] || []).forEach(handler => handler(event));
  return { window: context, document, sent, fire };
}

async function record(address, { event, ...options } = {}) {
  const page = await visit(address, options);
  if (!event) {
    assert.ok(page.sent.length <= 1);
    return page.sent[0] ?? null;
  }
  const before = page.sent.length;
  page.window.plausible(event.n, event.options);
  const added = page.sent.slice(before).filter(({ n }) => n !== "engagement");
  assert.ok(added.length <= 1);
  return added[0] ?? null;
}
const recorded = async (address, options) => (await record(address, options))?.u.replace(SITE, "") ?? null;
const all = (items, answer) => Promise.all(items.map(answer));
const REVENUE = { amount: 1, currency: "PLN" };

test("every public page family is recorded under its own path", async () => {
  const paths = [
    "/", "/gruper", "/slowniki", "/slowniki/icd-9", "/slowniki/icd-10", "/slowniki/icd-11", "/jgp", "/zrodla",
    "/dla-agentow", "/polityka-prywatnosci", "/regulamin",
    "/slowniki/icd-10/J18.9", "/slowniki/icd-10/A00-A09", "/slowniki/icd-9/00.00001", "/slowniki/icd-11/BA00",
    "/jgp/A01", "/jgp/DU05III", "/zrodla/rsk", "/zrodla/rsk/00CD10", "/zrodla/baw/43718", "/zrodla/nfz",
  ];
  assert.deepEqual(await all(paths, path => recorded(path)), paths);
});

test("dates, editions and page numbers do not split a page into many rows", async () => {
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
  assert.deepEqual(await all(cases, async ([path]) => [path, await recorded(path)]), cases);
});

test("an address no page answers never reaches analytics", async () => {
  assert.equal(await recorded("/jan-kowalski", { canonical: "/404" }), "/404");
  assert.equal(await recorded("/slowniki/icd-10/85010112345", { canonical: "/slowniki/icd-10" }), "/404");
  assert.equal(await recorded("/slowniki/icd-10/85010112345", { canonical: "/unavailable" }), "/unavailable");
  assert.equal(await recorded("/zrodla", { canonical: "/unavailable" }), "/unavailable");
  assert.equal(await recorded("/slowniki/icd-10/J18.9", { canonical: null }), null);
  assert.equal(await recorded("/nowa-strona/tekst"), null);
});

test("queries, fragments and custom data are dropped", async () => {
  const address = "/slowniki/icd-10?q=cukrzyca#kod=E11";
  const pageview = { n: "pageview", v: 37, u: `${SITE}/slowniki/icd-10`, d: "minoshealth.pl", r: null };
  assert.deepEqual(await record(address), pageview);
  const event = { n: "pageview", options: { props: { q: "cukrzyca" }, revenue: REVENUE } };
  assert.deepEqual(await record(address, { event }), pageview);
  assert.equal(await record("/", { event: { n: "Form: Submission" } }), null);
});

test("a referrer is cut to its origin", async () => {
  const cases = [
    ["https://www.google.com/", "https://www.google.com/"],
    ["https://user:secret@example.org/karta/jan-kowalski?q=cukrzyca#x", "https://example.org/"],
    [`${SITE}/slowniki/icd-10/J18.9`, null],
    ["android-app://com.google.android.gm/", null],
    ["not a url", null],
    ["", null],
  ];
  assert.deepEqual(await all(cases, async ([referrer]) => [referrer, (await record("/", { referrer })).r]), cases);
});

test("each opinion event carries only its name, the site section and that it is not interactive", async () => {
  const cases = [
    ["/", "/"], ["/gruper", "/gruper"], ["/slowniki/icd-10/J18.9", "/slowniki"], ["/jgp/2026-07-01/A01", "/jgp"],
    ["/zrodla/rsk/00CD10", "/zrodla"], ["/slowniki/icd-10#kod=E11", "/slowniki"],
  ];
  for (const n of OPINION_EVENTS) {
    for (const [address, section] of cases) {
      const event = { n, options: { interactive: false, props: { kod: "J18.9" }, revenue: REVENUE } };
      const sent = await record(address, { referrer: "https://www.google.com/", event });
      assert.deepEqual(sent, { n, v: 37, i: false, u: SITE + section, d: "minoshealth.pl", r: null });
    }
  }
  assert.equal(await recorded("/jan-kowalski", { canonical: "/404", event: { n: OPINION_EVENTS[0] } }), "/404");
  assert.equal(await record("/nowa-strona/tekst", { event: { n: OPINION_EVENTS[0] } }), null);
});

test("an event outside the exact list is dropped", async () => {
  for (const n of ["Opinia", "Opinia: rola", "opinia: otwarcie", "Opinia: e-mail ", "Opinia: rola lekarz J18.9", "Form: Submission", "toString"]) {
    assert.equal(await record("/", { event: { n } }), null, n);
  }
});

test("Do Not Track or Global Privacy Control stops opinion events and leaves pageviews", async () => {
  for (const navigator of [{ doNotTrack: "1" }, { globalPrivacyControl: true }]) {
    for (const n of OPINION_EVENTS) assert.equal(await record("/", { navigator, event: { n } }), null);
    assert.equal(await recorded("/", { navigator }), "/");
  }
  for (const navigator of [{ doNotTrack: "0" }, { doNotTrack: null, globalPrivacyControl: false }, { doNotTrack: "unspecified" }]) {
    assert.equal(await recorded("/", { navigator, event: { n: OPINION_EVENTS[0] } }), "/");
  }
});

test("the engagement sent after a pageview repeats its cleaned address and adds only depth and time", async () => {
  const page = await visit("/slowniki/icd-10/J18.9?q=cukrzyca#kod=E11", { referrer: "https://www.google.com/" });
  assert.equal(page.sent.length, 1);
  page.document.visibilityState = "hidden";
  page.fire("visibilitychange");
  assert.equal(page.sent.length, 2);
  const { e, ...engagement } = page.sent[1];
  assert.ok(Number.isInteger(e) && e >= 0);
  assert.deepEqual(engagement, { n: "engagement", v: 37, sd: 50, d: "minoshealth.pl", u: `${SITE}/slowniki/icd-10/J18.9` });
});

test("a page outside the allowlist sends no engagement either", async () => {
  const page = await visit("/nowa-strona/tekst");
  page.document.visibilityState = "hidden";
  page.fire("visibilitychange");
  assert.deepEqual(page.sent, []);
});

test("links, downloads and forms are never counted", async () => {
  const page = await visit("/gruper");
  const form = { tagName: "FORM", hasAttribute: () => true, checkValidity: () => true, parentNode: null };
  page.fire("submit", { type: "submit", target: form });
  for (const href of ["https://example.org/", `${SITE}/plik.pdf`]) {
    const link = { tagName: "A", href, host: new URL(href).host, parentNode: null };
    page.fire("click", { type: "click", button: 0, target: link });
  }
  assert.deepEqual(page.sent.map(({ n }) => n), ["pageview"]);
});

test("the opinion box finds the counter and the opt-out answer on the window", async () => {
  const { window } = await visit("/");
  assert.equal(typeof window.plausible, "function");
  assert.equal(window.plausibleOptedOut(), false);
  assert.equal((await visit("/", { navigator: { doNotTrack: "1" } })).window.plausibleOptedOut(), true);
});
