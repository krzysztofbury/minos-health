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
  grouping: { characteristics_knowledge_as_of: "2026-10-13" },
};

function open({ load = false, answer = RELEASES, ok = true } = {}) {
  const line = { textContent: "Wersje słowników", hasAttribute: name => load && name === "data-load" };
  const slots = ["icd10-pl", "icd9-pl", "icd10-gm"].map(version => ({ dataset: { version }, textContent: "" }));
  const asked = [];
  const window = { fetch: async url => { asked.push(url); return { ok, json: async () => answer }; } };
  const document = { getElementById: id => id === "data-versions" ? line : null, querySelector: () => null, querySelectorAll: selector => selector === "[data-version]" ? slots : [], addEventListener() {} };
  vm.runInNewContext(source, { window, document, URLSearchParams });
  return { window, line, slots, asked, settled: () => new Promise(resolve => setTimeout(resolve, 0)) };
}

test("the footer names the release the API lists first, not an older one", async () => {
  const page = open({ load: true });
  await page.settled();

  assert.deepEqual(page.asked, ["/api/v1/releases"]);
  assert.equal(page.line.textContent, "Wersje danych: ICD-10 015, ICD-9 5.91, ICD-11 2026-01, JGP według zarządzeń NFZ sprawdzonych do 13.10.2026");
  assert.deepEqual(page.slots.map(slot => slot.textContent), [", wersja 015", ", wersja 5.91", ""]);
});

test("a page that loads the releases itself asks for them only once", () => {
  const page = open();
  page.window.MinosShowVersions(RELEASES);

  assert.deepEqual(page.asked, []);
  assert.match(page.line.textContent, /ICD-10\s015/);
});

test("a failed or empty answer leaves the plain link without a version", async () => {
  for (const change of [{ ok: false }, { answer: {} }, { answer: { releases: [], grouping: { characteristics_knowledge_as_of: "None" } } }]) {
    const page = open({ load: true, ...change });
    await page.settled();

    assert.equal(page.line.textContent, "Wersje słowników");
    assert.deepEqual(page.slots.map(slot => slot.textContent), ["", "", ""]);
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
