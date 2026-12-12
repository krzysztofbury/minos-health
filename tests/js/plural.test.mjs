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

test("points read the same on every page: spaced thousands, a fraction only when there is one", () => {
  const cases = [[0, "0 pkt"], [5, "0,05 pkt"], [99900, "999 pkt"], [334000, "3 340 pkt"], [343150, "3 431,50 pkt"], [1287172, "12 871,72 pkt"], [1234567890, "12 345 678,90 pkt"], [-133600, "-1 336 pkt"]];
  assert.deepEqual(cases.map(([value]) => [value, window.MinosPoints(value)]), cases.map(([value, text]) => [value, text.replace(/ /g, "\u00a0")]));
  assert.deepEqual([null, undefined, 1.5, "100", Number.MAX_SAFE_INTEGER + 2].map(value => window.MinosPoints(value)), [null, null, null, null, null]);
});

test("suggestions start at three letters, or two characters of a code", () => {
  const queries = [["", false], ["u", false], ["US", false], ["us ", false], ["USG", true], ["żół", true], ["I1", true], ["K40", true], ["45", true], ["4", false], ["45.2", true], ["1A", true], ["AB1", true]];
  assert.deepEqual(queries.map(([query]) => [query, window.MinosSuggestable(query)]), queries);
});

test("suggestions rank across sources by how the words matched, an expansion never first", () => {
  const hit = (code, match_type, label, matched = label) => ({ code, match_type, label, match: { text: matched } });
  const icd10 = [hit("Z94.8", "expanded_tokens", "Stan po przeszczepieniu", "Jelito"), hit("R90.8", "prefix_tokens", "Inne nieprawidłowe wyniki", "Nieprawidłowy wynik badania USG")];
  const icd9 = [hit("45.23", "exact_description", "Kolonoskopia"), hit("95.13", "prefix_tokens", "USG gałki ocznej"), hit("53.01", "morphology_tokens", "Operacja prostej przepukliny")];
  const jgp = [{ code: "FU37", match_type: "procedure_list", label: "Diagnostyczne zabiegi" }];
  const order = Array.from(window.MinosRankSuggestions([icd10, icd9, jgp]), item => item.code);
  assert.deepEqual(order, ["45.23", "95.13", "R90.8", "53.01", "FU37", "Z94.8"]);
});

test("a typed code leads a whole-word title from an earlier source, and a related-word hit comes last", () => {
  const hit = (code, match_type, label) => ({ code, match_type, label, match: { text: label } });
  const icd10 = [hit("K40", "related_tokens", "Przepuklina pachwinowa"), hit("K40.9", "prefix_tokens", "Przepuklina pachwinowa jednostronna")];
  const icd9 = [hit("53.0", "exact_code", "Jednostronna naprawa przepukliny pachwinowej")];
  const jgp = [{ code: "F72", match_type: "procedure_list", label: "Duże zabiegi przepuklin" }];
  const order = Array.from(window.MinosRankSuggestions([icd10, icd9, jgp]), item => item.code);
  assert.deepEqual(order, ["53.0", "K40.9", "F72", "K40"]);
});

test("equally strong suggestions keep their source together, so codes from one dictionary stay in a row", () => {
  const code = (value, label) => ({ code: value, match_type: "prefix_tokens", label, match: { text: label } });
  const order = window.MinosRankSuggestions([[code("I10", "Nadciśnienie"), code("I11", "Nadciśnieniowa choroba serca")], [code("I11", "Albumina glikowana")]]);
  assert.deepEqual(Array.from(order, item => item.label), ["Nadciśnienie", "Nadciśnieniowa choroba serca", "Albumina glikowana"]);
});
