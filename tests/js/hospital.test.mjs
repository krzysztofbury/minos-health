import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../../apps/web/hospital.js", import.meta.url), "utf8");
const window = {};
vm.runInNewContext(source, { window });
const { condition, coefficient, total } = window.MinosHospital;
const DAY = "2026-12-14";

const stay = (base, coefficients = [], final = 0) => ({
  base_points: { total_hundredths: base },
  final_points: { total_hundredths: final, modifiers: coefficients.map(([millionths, outcome]) => ({ coefficient_millionths: millionths, outcome })) },
});

test("a volume threshold names its number, its operations and the previous year", () => {
  const thresholds = [["M6", "H13", 90, "biodrowego"], ["M7", "H15", 60, "kolanowego"], ["M11-H01", "H01", 60, "81.541"], ["M8", "H09", 10, "rewizyjnych"], ["M9", "H09", 50, "rewizyjnych"], ["M_po_8", "D01", 70, "C34"], ["M_po_13", "J02C", 250, "C50"], ["KON-JG", "F30", 75, "C18-C20"], ["PSZ_ONK_3", "F30", 180, "ogólnopolski"], ["PSZ_ONK_10", "PZD01", 20, "operacji"]];
  for (const [symbol, group, count, words] of thresholds) {
    const text = condition(symbol, group, DAY);
    assert.match(text, new RegExp(`\\b${count}\\b`), symbol);
    assert.ok(text.includes(words) && /poprzednim roku/.test(text), `${symbol}: ${text}`);
  }
});

test("one ophthalmology modifier has a separate threshold for each operation", () => {
  for (const group of ["B11", "BU11", "B72"]) assert.match(condition("M14", group, DAY), /co najmniej 250 .*zaćmy/, group);
  for (const group of ["B16", "B16G", "B17", "B17G"]) assert.match(condition("M14", group, DAY), /co najmniej 400 witrektomii/, group);
  assert.equal(condition("M14", "H13", DAY), "");
});

test("every children's share modifier says the same, whatever its group", () => {
  assert.match(condition("17.16PZA01", "PZA01", DAY), /ponad 10%/);
  assert.equal(condition("17.16Q33", "Q33", DAY), condition("17.16PZA01", "PZA01", DAY));
});

test("a modifier that does not depend on the hospital's numbers has no line", () => {
  for (const symbol of ["17.1", "17.10", "17.18", "M10", "M17", "PSZ", "manual-17-6a", "constructor"]) assert.equal(condition(symbol, "H13", DAY), "", symbol);
});

test("a threshold is shown only for the year whose orders were read", () => {
  assert.deepEqual(["2025-12-31", "2026-01-01", "2026-12-31", "2027-01-01"].map(day => condition("M6", "H13", day) !== ""), [false, true, true, false]);
});

test("a coefficient is a plain number from 0.5 to 2 with a comma or a dot", () => {
  const cases = [["1,2", 1200000], ["1.2", 1200000], [" 1,05 ", 1050000], ["1", 1000000], ["0,5", 500000], ["2", 2000000], ["2,0000", 2000000], ["1,2345", 1234500], ["0,4999", null], ["2,0001", null], ["", null], ["1,", null], [",9", null], ["12", null], ["-1", null], ["1e0", null], ["1,2,3", null], ["1,23456", null], ["1 2", null], ["１", null]];
  assert.deepEqual(cases.map(([text]) => [text, coefficient(text)]), cases);
});

test("the own coefficient joins the ticked modifiers by the order's formula", () => {
  assert.equal(total(stay(1460000), 1200000), 1752000);
  assert.equal(total(stay(1460000, [[1200000, "applied"]]), 1200000), 2044000);
  assert.equal(total(stay(1460000, [[1200000, "applied"], [900000, "applied"]]), 800000), 1314000);
  assert.equal(total(stay(1460000, [[1200000, "possible"], [1100000, "rejected"]]), 1200000), 1752000);
  assert.equal(total(stay(1460000), 1000000), 1460000);
});

test("the points are rounded half up once and stay exact for large values", () => {
  assert.equal(total(stay(10), 1050000), 11);
  assert.equal(total(stay(10), 1049900), 10);
  assert.equal(total(stay(900719925474), 1234500), 1111938747998);
});

test("without final points the coefficient works on the catalog points", () => {
  assert.equal(total({ base_points: { total_hundredths: 1460000 }, final_points: null }, 800000), 1168000);
});

test("no catalog points or modifiers with no common total leave no points", () => {
  assert.equal(total(stay(null), 1200000), null);
  assert.equal(total(stay(1460000, [[1200000, "applied"]], null), 1200000), null);
});
