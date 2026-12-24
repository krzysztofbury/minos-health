import assert from "node:assert/strict";
import test from "node:test";
import { runInThisContext } from "node:vm";
import { jsLiteral } from "./js-literal.mjs";

const everyCodeUnit = Array.from({ length: 0x10000 }, (_, code) => String.fromCharCode(code)).join("");
const values = [
  "", "interna", "E11.0 · ", "Próbna etykieta Łódź", 'quote " back \\ slash `tick` ${x}',
  "</script><!-- -->", "\u2028\u2029", "\\u003c", "\u{1F600}", everyCodeUnit,
  [], ["fold-a", "</fold>"], 0, -1.5, true, null,
];

test("page code reads back exactly the value that was put in", () => {
  for (const value of values) assert.deepStrictEqual(runInThisContext(`(${jsLiteral(value)})`), value);
});

test("a literal holds no character that can end the code around it", () => {
  for (const value of values) assert.doesNotMatch(jsLiteral(value), /[<>\u2028\u2029]/);
});

test("a missing value fails instead of becoming the word undefined", () => {
  assert.throws(() => jsLiteral(undefined), TypeError);
});
