import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../../apps/web/not-found.js", import.meta.url), "utf8");
const window = {};
vm.runInNewContext(source, { window, document: { getElementById: () => null }, URLSearchParams });

test("a search from the not-found page opens the home search in the fragment", () => {
  const cases = [
    ["J18", "/#q=J18"],
    ["  zapalenie   płuc ", "/#q=zapalenie+p%C5%82uc"],
    ["a&q=b#c", "/#q=a%26q%3Db%23c"],
    ["", "/"],
    [" \t\n", "/"],
  ];
  assert.deepEqual(cases.map(([query]) => [query, window.MinosNotFoundTarget(query)]), cases);
});
