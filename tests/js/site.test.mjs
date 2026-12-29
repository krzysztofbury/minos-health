import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../../apps/web/site.js", import.meta.url), "utf8");
const RELEASES = {
  releases: [
    { system: "icd9-pl", source_version: "5.91" },
    { system: "icd10-pl", source_version: "015" },
    { system: "icd10-pl", source_version: "013" },
    { system: "icd11-pl", source_version: "2026-01" },
  ],
  grouping: { characteristics_knowledge_as_of: "2026-10-13", order_number: "102/2026" },
};

function open({ load = false, answer = RELEASES, ok = true, stored = null } = {}) {
  const line = { textContent: "Wersje danych", hasAttribute: name => load && name === "data-load" };
  const slots = ["icd10-pl", "icd9-pl", "icd10-gm", "icd11-pl"].map(version => ({ dataset: { version }, textContent: "" }));
  const asked = [];
  const window = { fetch: async url => { asked.push(url); return { ok, json: async () => answer }; }, localStorage: { getItem: key => key === "minos.search.ward.v1" ? stored : null } };
  const document = { getElementById: id => id === "data-versions" ? line : null, querySelector: () => null, querySelectorAll: selector => selector === "[data-version]" ? slots : [], addEventListener() {} };
  vm.runInNewContext(source, { window, document, URLSearchParams });
  return { window, line, slots, asked, settled: () => new Promise(resolve => setTimeout(resolve, 0)) };
}

test("the footer names the release the API lists first, not an older one", async () => {
  const page = open({ load: true });
  await page.settled();

  assert.deepEqual(page.asked, ["/api/v1/releases"]);
  assert.equal(page.line.textContent, "Dane: ICD-10 015, ICD-9 5.91, ICD-11 2026-01, JGP: zarządzenie 102/2026");
  assert.deepEqual(page.slots.map(slot => slot.textContent), [", wersja 015", ", wersja 5.91", "", " (2026-01)"]);
});

test("the footer leaves JGP out when the bundle does not record the order", async () => {
  const page = open({ load: true, answer: { ...RELEASES, grouping: { characteristics_knowledge_as_of: "2026-10-13", order_number: null } } });
  await page.settled();

  assert.equal(page.line.textContent, "Dane: ICD-10 015, ICD-9 5.91, ICD-11 2026-01");
});

test("a page that loads the releases itself asks for them only once", () => {
  const page = open();
  page.window.MinosShowVersions(RELEASES);

  assert.deepEqual(page.asked, []);
  assert.match(page.line.textContent, /ICD-10\s015/);
});

test("a failed or empty answer leaves the plain link without a version", async () => {
  for (const change of [{ ok: false }, { answer: {} }, { answer: { releases: [], grouping: { order_number: null } } }]) {
    const page = open({ load: true, ...change });
    await page.settled();

    assert.equal(page.line.textContent, "Wersje danych");
    assert.deepEqual(page.slots.map(slot => slot.textContent), ["", "", "", ""]);
  }
});

test("a search from any page opens the home search in the fragment", () => {
  const { window } = open();
  const cases = [
    ["J18", "/#q=J18"],
    ["  zapalenie   płuc ", "/#q=zapalenie+p%C5%82uc"],
    ["a&q=b#c", "/#q=a%26q%3Db%23c"],
    ["", "/"],
    [" \t\n", "/"],
  ];
  assert.deepEqual(cases.map(([query]) => [query, window.MinosHomeSearch(query)]), cases);
});

test("a remembered ward counts only in the exact shape and time the home search writes", () => {
  const day = 24 * 60 * 60 * 1000, good = { version: 1, ward: "kardiologia", expires_at_ms: Date.now() + 90 * day - 1000 };
  const read = record => open({ stored: typeof record === "string" ? record : JSON.stringify(record) }).window.MinosRememberedWard();
  assert.equal(read(good), "kardiologia");
  for (const bad of [
    "{", "null", "[]", JSON.stringify(good) + " ".repeat(200),
    { ...good, version: 2 }, { ...good, ward: 7 }, { ...good, name: "x" }, { ...good, expires_at_ms: Date.now() - 1 },
    { ...good, expires_at_ms: Date.now() + 91 * day }, { ...good, expires_at_ms: String(good.expires_at_ms) },
  ]) assert.equal(read(bad), "", JSON.stringify(bad));
  assert.equal(open().window.MinosRememberedWard(), "");
});
