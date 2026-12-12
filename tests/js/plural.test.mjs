import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../../apps/web/request.js", import.meta.url), "utf8");
const window = {};
vm.runInNewContext(source, { window });

test("a count takes the Polish form its last digits ask for", () => {
  const forms = [[0, "grup"], [1, "grupa"], [2, "grupy"], [4, "grupy"], [5, "grup"], [11, "grup"], [12, "grup"], [14, "grup"], [21, "grup"], [22, "grupy"], [25, "grup"], [33, "grupy"], [101, "grup"], [112, "grup"], [122, "grupy"]];
  assert.deepEqual(forms.map(([count]) => [count, window.MinosPlural(count, "grupa", "grupy", "grup")]), forms);
});

test("suggestions start at three letters, or two characters of a code", () => {
  const queries = [["", false], ["u", false], ["US", false], ["us ", false], ["USG", true], ["żół", true], ["I1", true], ["K40", true], ["45", true], ["4", false], ["45.2", true], ["1A", true], ["AB1", true]];
  assert.deepEqual(queries.map(([query]) => [query, window.MinosSuggestable(query)]), queries);
});
