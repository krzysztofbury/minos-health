import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const hospitalSource = await readFile(new URL("../../apps/web/hospital.js", import.meta.url), "utf8");
const setsSource = await readFile(new URL("../../apps/web/sets.js", import.meta.url), "utf8");
const window = {};
vm.runInNewContext(hospitalSource, { window });
vm.runInNewContext(setsSource, { window, URLSearchParams });
const sets = window.MinosSets;
const plain = value => JSON.parse(JSON.stringify(value));

function memoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem: key => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => { map.set(key, String(value)); },
    removeItem: key => { map.delete(key); },
    keys: () => Array.from(map.keys()),
  };
}

test("five ready sets cover the expected procedures and carry no patient facts", () => {
  assert.deepEqual(
    plain(sets.READY.map(item => item.name)),
    ["Proteza biodra", "Proteza kolana", "Przepuklina pachwinowa", "Zaćma", "Pęcherzyk żółciowy"],
  );
  for (const item of sets.READY) {
    assert.ok(sets.hasContent(item), item.name);
    assert.match(item.ward, /^\d{4}$/, item.name);
    assert.ok(item.principal && item.procedures.length >= 1, item.name);
    assert.deepEqual(plain(item.own), {}, item.name);
    assert.equal(sets.cleanSet(item, { includeOwn: true }).principal, item.principal, item.name);
  }
});

test("own sets round-trip through storage and deleting the last removes the key", () => {
  const storage = memoryStorage();
  const sample = {
    id: sets.nextId([]),
    name: "Proteza biodra - oddział",
    ward: "4580",
    hospitalization: "planned",
    principal: "m16.0",
    procedures: ["81.512", "00.781"],
    secondary: ["i10"],
    modifiers: ["M6"],
    own: { "1a/H13": "1.15" },
  };
  assert.deepEqual(plain(sets.save([sample], storage)), { ok: true });
  assert.deepEqual(storage.keys(), [sets.STORAGE_KEY]);

  const loaded = plain(sets.load(storage));
  assert.equal(loaded.ok, true);
  assert.equal(loaded.cleared, false);
  assert.equal(loaded.sets.length, 1);
  assert.equal(loaded.sets[0].principal, "M16.0");
  assert.deepEqual(loaded.sets[0].secondary, ["I10"]);
  assert.deepEqual(loaded.sets[0].own, { "1a/H13": "1,15" });

  assert.deepEqual(plain(sets.save([], storage)), { ok: true });
  assert.deepEqual(storage.keys(), []);
});

test("storage rejects tampered records carrying extra patient fields or bad bounds", () => {
  const badEntries = [
    JSON.stringify({ version: 2, sets: [] }),
    JSON.stringify({
      version: 1,
      sets: [{
        id: "z1", name: "Test", ward: "4500", hospitalization: "hospitalization",
        principal: "K40.9", procedures: ["53.04"], secondary: [], modifiers: [], own: {},
        admitted_on: "2027-01-01",
      }],
    }),
    JSON.stringify({
      version: 1,
      sets: [{
        id: "z1", name: "Test", ward: "4500", hospitalization: "hospitalization",
        principal: "K40.9", procedures: ["53.04"], secondary: [], modifiers: [],
        own: { "1a/F72": "9,9" },
      }],
    }),
    JSON.stringify({
      version: 1,
      sets: [{
        id: "z1", name: "Test", ward: "4500", hospitalization: "hospitalization",
        principal: { pesel: "123" }, procedures: ["53.04"], secondary: [], modifiers: [], own: {},
      }],
    }),
    JSON.stringify({
      version: 1,
      sets: [{
        id: "z1", name: "Test", ward: "4500", hospitalization: 999,
        principal: "K40.9", procedures: null, secondary: [], modifiers: [], own: null,
      }],
    }),
    JSON.stringify({
      version: 1,
      sets: [
        { id: "z1", name: "A", ward: "4500", hospitalization: "hospitalization", principal: "K40.9", procedures: [], secondary: [], modifiers: [], own: {} },
        { id: "z1", name: "B", ward: "4500", hospitalization: "hospitalization", principal: "K40.9", procedures: [], secondary: [], modifiers: [], own: {} },
      ],
    }),
    "{not json",
  ];
  for (const raw of badEntries) {
    const storage = memoryStorage({ [sets.STORAGE_KEY]: raw });
    const loaded = plain(sets.load(storage));
    assert.deepEqual(loaded, { ok: true, sets: [], cleared: true });
    assert.deepEqual(storage.keys(), []);
  }
});

test("storage enforces MAX_SETS, MAX_BYTES and unique IDs on save", () => {
  const storage = memoryStorage();
  const make = n => ({ id: "z" + n, name: "Zestaw " + n, ward: "4500", hospitalization: "hospitalization", principal: "K40.9", procedures: ["53.04"], secondary: [], modifiers: [], own: {} });
  const tooMany = Array.from({ length: sets.MAX_SETS + 1 }, (_, i) => make(i + 1));
  assert.deepEqual(plain(sets.save(tooMany, storage)), { ok: false, error: "limit" });
  assert.deepEqual(plain(sets.save([make(1), make(1)], storage)), { ok: false, error: "invalid" });
  const big = Array.from({ length: 25 }, (_, i) => ({
    ...make(i + 1),
    name: "N".repeat(60),
    procedures: Array.from({ length: 20 }, (_, j) => `53.${String(j).padStart(2, "0")}`),
    secondary: Array.from({ length: 20 }, (_, j) => `E11.${j}`),
    modifiers: Array.from({ length: 20 }, (_, j) => `MOD_${j}`),
  }));
  assert.deepEqual(plain(sets.save(big, storage)), { ok: false, error: "limit" });
  assert.deepEqual(storage.keys(), []);
});

test("storage read and write errors are reported without throwing", () => {
  const broken = {
    getItem() { throw new Error("denied"); },
    setItem() { throw new Error("quota"); },
    removeItem() { throw new Error("denied"); },
  };
  assert.deepEqual(plain(sets.load(broken)), { ok: false, sets: [], cleared: false, error: "read" });
  assert.deepEqual(
    plain(sets.save([{ id: "z1", name: "A", ward: "4500", hospitalization: "hospitalization", principal: "K40.9", procedures: [], secondary: [], modifiers: [], own: {} }], broken)),
    { ok: false, error: "write" },
  );
});

test("shared link fragment carries only set facts and never the hospital coefficient", () => {
  const fragment = sets.encodeFragment({
    name: "Biodro M6",
    ward: "4580",
    hospitalization: "planned",
    principal: "M16.0",
    procedures: ["81.512", "00.781"],
    secondary: ["I10"],
    modifiers: ["M6"],
    own: { "1a/H13": "1,25" },
  });
  assert.ok(fragment.startsWith("#zestaw=1"));
  assert.equal(fragment.includes("1,25"), false);
  assert.equal(fragment.includes("1.25"), false);
  assert.equal(fragment.includes("H13"), false);

  const decoded = plain(sets.decodeFragment(fragment));
  assert.deepEqual(decoded, {
    id: "",
    name: "Biodro M6",
    ward: "4580",
    hospitalization: "planned",
    principal: "M16.0",
    procedures: ["81.512", "00.781"],
    secondary: ["I10"],
    modifiers: ["M6"],
    own: {},
    shared: true,
  });

  assert.equal(sets.decodeFragment("#q=K40.9"), null);
  assert.equal(sets.decodeFragment("#zestaw=1&wiek=55&przyjecie=2027-01-01"), null);
  assert.equal(sets.decodeFragment("#zestaw=1&oddzial=4500&wiek=55").ward, "4500");
  assert.equal("wiek" in sets.decodeFragment("#zestaw=1&oddzial=4500&wiek=55"), false);
});

test("sameFacts detects edits to codes, ward, mode, modifiers or own coefficient", () => {
  const base = sets.cleanSet(sets.READY[0], { includeOwn: true });
  assert.equal(sets.sameFacts(base, Object.assign({}, base)), true);
  assert.equal(sets.sameFacts(base, Object.assign({}, base, { ward: "4500" })), false);
  assert.equal(sets.sameFacts(base, Object.assign({}, base, { procedures: ["81.512"] })), false);
  assert.equal(sets.sameFacts(base, Object.assign({}, base, { modifiers: ["M6"] })), false);
  assert.equal(sets.sameFacts(base, Object.assign({}, base, { own: { "1a/H13": "1,1" } })), false);
});

test("checkCodeHit names missing, retired and out-of-window codes without dropping them", () => {
  assert.deepEqual(
    plain(sets.checkCodeHit("icd10-pl", "M16.0", [{ code: "M16.0", kind: "category", label: "Koksartroza" }], "2027-01-02")),
    { valid: true, label: "Koksartroza" },
  );
  assert.deepEqual(
    plain(sets.checkCodeHit("icd10-pl", "Z99.9", [{ code: "Z99", kind: "range", label: "Zakres" }], "2027-01-02")),
    { valid: false, reason: "missing", label: "" },
  );
  assert.deepEqual(
    plain(sets.checkCodeHit("icd9-pl", "53.04", [{ code: "53.04", kind: "classification", label: "Operacja", source_attributes: { status: "U", data_od: "2020-01-01" } }], "2027-01-02")),
    { valid: false, reason: "status", status: "U", label: "Operacja" },
  );
  assert.deepEqual(
    plain(sets.checkCodeHit("icd9-pl", "53.04", [{ code: "53.04", kind: "classification", label: "Operacja", source_attributes: { status: "A", data_od: "2027-02-01" } }], "2027-01-02")),
    { valid: false, reason: "before", from: "2027-02-01", label: "Operacja" },
  );
  assert.deepEqual(
    plain(sets.checkCodeHit("icd9-pl", "53.04", [{ code: "53.04", kind: "classification", label: "Operacja", source_attributes: { status: "A", data_od: "2020-01-01", data_do: "2026-12-31" } }], "2027-01-02")),
    { valid: false, reason: "after", to: "2026-12-31", label: "Operacja" },
  );
});
