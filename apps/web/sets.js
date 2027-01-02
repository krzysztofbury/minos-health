(function () {
  "use strict";
  var STORAGE_KEY = "minos.grouper.sets.v1";
  var MAX_SETS = 30, MAX_NAME = 60, MAX_CODES = 20, MAX_OWN = 10, MAX_BYTES = 16384, MAX_FRAGMENT = 1024;
  var CODE = /^(?=.*\d)[A-Z0-9][A-Z0-9.\-]{0,15}$/;
  var WARD = /^\d{4}$/;
  var MODIFIER = /^[A-Za-z0-9._-]{1,32}$/;
  var SET_ID = /^[a-z0-9_-]{1,32}$/;
  var OWN_KEY = /^[A-Za-z0-9_-]{1,16}\/[A-Za-z0-9._-]{1,16}$/;
  var MODES = { hospitalization: 1, planned: 1, one_day: 1 };
  var ITEM_KEYS = "hospitalization,id,modifiers,name,own,principal,procedures,secondary,ward";
  var MILLION = 1000000, LOWEST = 500000, HIGHEST = 2000000;

  var READY = Object.freeze([
    Object.freeze({ id: "proteza-biodra", name: "Proteza biodra", ready: true, ward: "4580", hospitalization: "hospitalization", principal: "M16.0", procedures: Object.freeze(["81.512", "00.781"]), secondary: Object.freeze([]), modifiers: Object.freeze([]), own: Object.freeze({}) }),
    Object.freeze({ id: "proteza-kolana", name: "Proteza kolana", ready: true, ward: "4580", hospitalization: "hospitalization", principal: "M17.0", procedures: Object.freeze(["81.542", "00.852"]), secondary: Object.freeze([]), modifiers: Object.freeze([]), own: Object.freeze({}) }),
    Object.freeze({ id: "przepuklina-pachwinowa", name: "Przepuklina pachwinowa", ready: true, ward: "4500", hospitalization: "hospitalization", principal: "K40.9", procedures: Object.freeze(["53.04"]), secondary: Object.freeze([]), modifiers: Object.freeze([]), own: Object.freeze({}) }),
    Object.freeze({ id: "zacma", name: "Zaćma", ready: true, ward: "4600", hospitalization: "one_day", principal: "H25.8", procedures: Object.freeze(["13.49", "13.713"]), secondary: Object.freeze([]), modifiers: Object.freeze([]), own: Object.freeze({}) }),
    Object.freeze({ id: "pecherzyk-zolciowy", name: "Pęcherzyk żółciowy", ready: true, ward: "4500", hospitalization: "hospitalization", principal: "K80.2", procedures: Object.freeze(["51.239"]), secondary: Object.freeze([]), modifiers: Object.freeze([]), own: Object.freeze({}) })
  ]);

  function cleanName(text) {
    if (typeof text !== "string") return "";
    var normalized = text.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
    if (!normalized || normalized.length > MAX_NAME) return "";
    return normalized;
  }

  function validCoefficient(text) {
    if (typeof text !== "string") return null;
    if (window.MinosHospital && typeof window.MinosHospital.coefficient === "function") {
      var parsed = window.MinosHospital.coefficient(text);
      return parsed === null ? null : window.MinosHospital.written(parsed);
    }
    var parts = /^(\d)(?:[.,](\d{0,4}))?$/.exec(text.trim());
    if (!parts) return null;
    var value = Number(parts[1]) * MILLION + Number((parts[2] || "").padEnd(6, "0"));
    if (value < LOWEST || value > HIGHEST) return null;
    return String(value / MILLION).replace(".", ",");
  }

  function cleanCodes(list, unique) {
    if (!Array.isArray(list) || list.length > MAX_CODES) return null;
    var out = [];
    for (var i = 0; i < list.length; i++) {
      if (typeof list[i] !== "string") return null;
      var code = list[i].trim().toUpperCase();
      if (!CODE.test(code)) return null;
      if (!unique || out.indexOf(code) < 0) out.push(code);
    }
    return out;
  }

  function cleanModifiers(list) {
    if (!Array.isArray(list) || list.length > MAX_CODES) return null;
    var out = [];
    for (var i = 0; i < list.length; i++) {
      if (typeof list[i] !== "string") return null;
      var symbol = list[i].trim();
      if (!MODIFIER.test(symbol)) return null;
      if (out.indexOf(symbol) < 0) out.push(symbol);
    }
    out.sort();
    return out;
  }

  function cleanOwn(map, includeOwn) {
    if (!includeOwn) return {};
    if (!map || typeof map !== "object" || Array.isArray(map)) return null;
    var keys = Object.keys(map);
    if (keys.length > MAX_OWN) return null;
    var out = {};
    for (var i = 0; i < keys.length; i++) {
      var key = keys[i];
      if (!OWN_KEY.test(key)) return null;
      var normalized = validCoefficient(map[key]);
      if (normalized === null) return null;
      out[key] = normalized;
    }
    return out;
  }

  function hasContent(set) {
    return Boolean(set && (set.principal || (set.procedures && set.procedures.length) || (set.secondary && set.secondary.length) || set.ward));
  }

  function cleanSet(input, options) {
    options = options || {};
    if (!input || typeof input !== "object" || Array.isArray(input)) return null;
    if (options.strict) {
      if (Object.keys(input).sort().join(",") !== ITEM_KEYS) return null;
      if (typeof input.ward !== "string" || typeof input.hospitalization !== "string" || typeof input.principal !== "string") return null;
      if (!Array.isArray(input.procedures) || !Array.isArray(input.secondary) || !Array.isArray(input.modifiers)) return null;
      if (!input.own || typeof input.own !== "object" || Array.isArray(input.own)) return null;
    }
    var id = typeof input.id === "string" && SET_ID.test(input.id) ? input.id : "";
    if (options.requireId && !id) return null;
    var name = options.requireName ? cleanName(input.name) : (typeof input.name === "string" && input.name.trim() ? cleanName(input.name) : "");
    if (options.requireName && !name) return null;
    if (!options.requireName && typeof input.name === "string" && input.name.trim() && !name) return null;
    var ward = typeof input.ward === "string" ? input.ward.trim() : "";
    if (ward && !WARD.test(ward)) return null;
    var hospitalization = typeof input.hospitalization === "string" ? input.hospitalization : "hospitalization";
    if (!Object.prototype.hasOwnProperty.call(MODES, hospitalization)) return null;
    var principal = typeof input.principal === "string" ? input.principal.trim().toUpperCase() : "";
    if (principal && !CODE.test(principal)) return null;
    var procedures = cleanCodes(input.procedures || [], false);
    var secondary = cleanCodes(input.secondary || [], true);
    var modifiers = cleanModifiers(input.modifiers || []);
    var own = cleanOwn(input.own || {}, options.includeOwn !== false);
    if (!procedures || !secondary || !modifiers || !own) return null;
    var cleaned = { id: id, name: name, ward: ward, hospitalization: hospitalization, principal: principal, procedures: procedures, secondary: secondary, modifiers: modifiers, own: own };
    if (!hasContent(cleaned)) return null;
    return cleaned;
  }

  function sameOwn(a, b) {
    var keysA = Object.keys(a || {}).sort(), keysB = Object.keys(b || {}).sort();
    if (keysA.length !== keysB.length) return false;
    for (var i = 0; i < keysA.length; i++) if (keysA[i] !== keysB[i] || a[keysA[i]] !== b[keysB[i]]) return false;
    return true;
  }

  function sameList(a, b) {
    if (a.length !== b.length) return false;
    for (var i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
  }

  function sameFacts(a, b) {
    if (!a || !b) return false;
    return (a.ward || "") === (b.ward || "")
      && (a.hospitalization || "hospitalization") === (b.hospitalization || "hospitalization")
      && (a.principal || "") === (b.principal || "")
      && sameList(a.procedures || [], b.procedures || [])
      && sameList(a.secondary || [], b.secondary || [])
      && sameList(a.modifiers || [], b.modifiers || [])
      && sameOwn(a.own || {}, b.own || {});
  }

  function store(storage) {
    if (storage) return storage;
    return window.localStorage;
  }

  function removeStorage(storage) {
    try {
      store(storage).removeItem(STORAGE_KEY);
      return true;
    } catch (error) {
      return false;
    }
  }

  function load(storage) {
    var raw;
    try {
      raw = store(storage).getItem(STORAGE_KEY);
    } catch (error) {
      return { ok: false, sets: [], cleared: false, error: "read" };
    }
    if (raw === null) return { ok: true, sets: [], cleared: false };
    if (raw.length <= MAX_BYTES) {
      try {
        var data = JSON.parse(raw);
        if (data && typeof data === "object" && !Array.isArray(data)
          && Object.keys(data).sort().join(",") === "sets,version"
          && data.version === 1 && Array.isArray(data.sets) && data.sets.length <= MAX_SETS) {
          var seen = Object.create(null), list = [], valid = true;
          for (var i = 0; i < data.sets.length; i++) {
            var item = cleanSet(data.sets[i], { strict: true, requireId: true, requireName: true, includeOwn: true });
            if (!item || seen[item.id]) { valid = false; break; }
            seen[item.id] = true;
            list.push(item);
          }
          if (valid) return { ok: true, sets: list, cleared: false };
        }
      } catch (error) { /* Why: malformed storage is dropped rather than trusted. */ }
    }
    removeStorage(storage);
    return { ok: true, sets: [], cleared: true };
  }

  function save(sets, storage) {
    if (!Array.isArray(sets) || sets.length > MAX_SETS) return { ok: false, error: "limit" };
    if (!sets.length) return removeStorage(storage) ? { ok: true } : { ok: false, error: "write" };
    var seen = Object.create(null), out = [];
    for (var i = 0; i < sets.length; i++) {
      var item = cleanSet(sets[i], { strict: false, requireId: true, requireName: true, includeOwn: true });
      if (!item || seen[item.id]) return { ok: false, error: "invalid" };
      seen[item.id] = true;
      out.push(item);
    }
    var encoded = JSON.stringify({ version: 1, sets: out });
    if (encoded.length > MAX_BYTES) return { ok: false, error: "limit" };
    try {
      store(storage).setItem(STORAGE_KEY, encoded);
      return { ok: true };
    } catch (error) {
      return { ok: false, error: "write" };
    }
  }

  function nextId(existing) {
    var used = Object.create(null);
    (existing || []).forEach(function (item) { if (item && item.id) used[item.id] = true; });
    for (var n = 1; n <= MAX_SETS + 100; n++) {
      var candidate = "z" + n;
      if (!used[candidate]) return candidate;
    }
    return "z" + Date.now();
  }

  function encodeFragment(set) {
    // Why: the hospital's own coefficient stays in this browser and never enters a shared link.
    var cleaned = cleanSet(set, { strict: false, requireId: false, requireName: false, includeOwn: false });
    if (!cleaned) return "";
    var params = new URLSearchParams();
    params.set("zestaw", "1");
    if (cleaned.name) params.set("nazwa", cleaned.name);
    if (cleaned.ward) params.set("oddzial", cleaned.ward);
    if (cleaned.hospitalization !== "hospitalization") params.set("tryb", cleaned.hospitalization);
    if (cleaned.principal) params.set("rz", cleaned.principal);
    if (cleaned.procedures.length) params.set("p", cleaned.procedures.join(","));
    if (cleaned.secondary.length) params.set("rw", cleaned.secondary.join(","));
    if (cleaned.modifiers.length) params.set("mod", cleaned.modifiers.join(","));
    var fragment = "#" + params.toString();
    return fragment.length <= MAX_FRAGMENT ? fragment : "";
  }

  function splitParam(value) {
    if (!value) return [];
    return value.split(",").map(function (item) { return item.trim(); }).filter(Boolean);
  }

  function decodeFragment(hash) {
    if (typeof hash !== "string") return null;
    var raw = hash.charAt(0) === "#" ? hash.slice(1) : hash;
    if (!raw || raw.length > MAX_FRAGMENT) return null;
    var params = new URLSearchParams(raw);
    if (params.get("zestaw") !== "1") return null;
    var cleaned = cleanSet({
      name: params.get("nazwa") || "",
      ward: params.get("oddzial") || "",
      hospitalization: params.get("tryb") || "hospitalization",
      principal: params.get("rz") || "",
      procedures: splitParam(params.get("p")),
      secondary: splitParam(params.get("rw")),
      modifiers: splitParam(params.get("mod")),
      own: {}
    }, { strict: false, requireId: false, requireName: false, includeOwn: false });
    if (!cleaned) return null;
    cleaned.shared = true;
    return cleaned;
  }

  function checkCodeHit(system, codeValue, results, serviceDate) {
    var target = String(codeValue || "").trim().toUpperCase();
    var hits = Array.isArray(results) ? results : [];
    var exact = null;
    for (var i = 0; i < hits.length; i++) {
      var hit = hits[i];
      if (hit && hit.kind !== "range" && typeof hit.code === "string" && hit.code.toUpperCase() === target) {
        exact = hit;
        break;
      }
    }
    if (!exact) return { valid: false, reason: "missing", label: "" };
    var label = typeof exact.label === "string" ? exact.label : "";
    if (system === "icd9-pl") {
      var attrs = exact.source_attributes || {};
      if (attrs.status && attrs.status !== "A") return { valid: false, reason: "status", status: String(attrs.status), label: label };
      if (serviceDate && attrs.data_od && serviceDate < attrs.data_od) return { valid: false, reason: "before", from: String(attrs.data_od), label: label };
      if (serviceDate && attrs.data_do && serviceDate > attrs.data_do) return { valid: false, reason: "after", to: String(attrs.data_do), label: label };
    }
    return { valid: true, label: label };
  }

  window.MinosSets = {
    STORAGE_KEY: STORAGE_KEY,
    MAX_SETS: MAX_SETS,
    MAX_NAME: MAX_NAME,
    MAX_CODES: MAX_CODES,
    MAX_OWN: MAX_OWN,
    MAX_BYTES: MAX_BYTES,
    READY: READY,
    cleanName: cleanName,
    cleanSet: cleanSet,
    hasContent: hasContent,
    sameFacts: sameFacts,
    load: load,
    save: save,
    nextId: nextId,
    encodeFragment: encodeFragment,
    decodeFragment: decodeFragment,
    checkCodeHit: checkCodeHit
  };
})();
