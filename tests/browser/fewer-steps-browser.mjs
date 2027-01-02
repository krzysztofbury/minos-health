import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import path from "node:path";
import { waitForDevToolsPort } from "./devtools-port.mjs";
import { jsLiteral } from "./js-literal.mjs";
import { launchChrome } from "./launch-chrome.mjs";
import { stylesheetsApplied } from "./stylesheets-applied.mjs";

const [, , executable, url, output, only = ""] = process.argv;
assert.ok(executable && url && output);
const origin = new URL(url).origin;
// Why: a headless Chrome on Linux reports no mouse, so the pointer is named and touch emulation turns it off.
const POINTER = "--blink-settings=primaryPointerType=4,availablePointerTypes=4,primaryHoverType=2,availableHoverTypes=2";
const args = ["--headless=new", POINTER, "--no-sandbox", "--disable-gpu", "--disable-background-networking", "--disable-extensions", "--no-first-run", "--remote-debugging-port=0", "about:blank"];
if (new URL(url).protocol === "http:") args.unshift("--host-resolver-rules=MAP minoshealth.pl 127.0.0.1", `--unsafely-treat-insecure-origin-as-secure=${origin}`);
const chrome = launchChrome(executable, "fs-", args);
const { browser, profile } = chrome;
browser.stdout.resume(); browser.stderr.resume();
const WIDTHS = [["desktop", 1280, 800], ["phone", 390, 844], ["narrow", 320, 640]];
const KEYS = { Tab: 9, Enter: 13, Escape: 27, ArrowDown: 40, ArrowUp: 38, Backspace: 8, "/": 191 };

let socket;
try {
  const port = await waitForDevToolsPort(browser, profile);
  let target;
  for (let i = 0; i < 100 && !target; i++) {
    target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(item => item.type === "page");
    if (!target) await new Promise(resolve => setTimeout(resolve, 50));
  }
  assert.ok(target);
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener("open", resolve, { once: true }); socket.addEventListener("error", reject, { once: true }); });
  let id = 0;
  const pending = new Map(), errors = [];
  socket.addEventListener("message", ({ data }) => {
    const message = JSON.parse(data);
    if (message.id) {
      const callback = pending.get(message.id); pending.delete(message.id);
      if (message.error) callback.reject(new Error(message.error.message)); else callback.resolve(message.result);
    } else if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.exception?.description);
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => { const value = ++id; pending.set(value, { resolve, reject }); socket.send(JSON.stringify({ id: value, method, params })); });
  const evaluate = async expression => {
    const result = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    assert.ok(!result.exceptionDetails, `${expression}: ${result.exceptionDetails?.exception?.description}`);
    return result.result.value;
  };
  const wait = async expression => {
    for (let i = 0; i < 200; i++) { if (await evaluate(expression)) return; await new Promise(resolve => setTimeout(resolve, 50)); }
    throw new Error("fewer steps condition timed out: " + expression);
  };
  const open = async route => {
    await send("Page.navigate", { url: "about:blank" });
    await wait("location.href === 'about:blank'");
    await send("Page.navigate", { url: origin + route });
    await wait(`location.pathname === ${jsLiteral(route.split("#")[0])} && document.readyState === 'complete' && document.fonts.status === 'loaded' && ${stylesheetsApplied}`);
  };
  const size = (width, height, mobile = width < 500) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile });
  const key = async (name, options = {}) => {
    const code = KEYS[name] ?? name.toUpperCase().charCodeAt(0);
    const text = name === "Enter" ? "\r" : name.length === 1 ? name : undefined;
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: name, code: name === "/" ? "Slash" : name, windowsVirtualKeyCode: code, ...(text ? { text } : {}), ...options });
    await send("Input.dispatchKeyEvent", { type: "keyUp", key: name, code: name === "/" ? "Slash" : name, windowsVirtualKeyCode: code, ...options });
  };
  const shot = async name => {
    const image = await send("Page.captureScreenshot", { format: "png" });
    await writeFile(path.join(output, `fewer-steps-${name}.png`), Buffer.from(image.data, "base64"));
  };
  const fits = async where => assert.equal(await evaluate("document.documentElement.scrollWidth > innerWidth"), false, `no sideways scroll ${where}`);
  const answered = "[...document.querySelectorAll('.result-group')].length > 0 && [...document.querySelectorAll('.result-group')].every(node => node.dataset.searchState !== 'pending')";

  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable");
  await send("Network.setBlockedURLs", { urls: ["*plausible.io*"] });
  await send("Browser.grantPermissions", { origin, permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"] });

  const modifierCase = async (released, items, others = [], missing = []) => {
    await send("Emulation.setFocusEmulationEnabled", { enabled: true });
    const nfz = " zarządzenia w sprawie określenia warunków zawierania i realizacji umów w rodzaju leczenie szpitalne oraz leczenie szpitalne - świadczenia wysokospecjalistyczne";
    const other = { symbol: "17.18", source_citation: "§ 17 ust. 17" + nfz, would_add_hundredths: 69139 };
    const bundles = [
      [other, { symbol: "manual-17-6a", source_citation: "46/2026/DSOZ, section 17(6a)", would_add_hundredths: 162680 }],
      [other, { symbol: "M17", source_citation: "§ 17 ust 6a" + nfz, would_add_hundredths: 162680 }],
    ];
    if (items) bundles[Number(released)] = items;
    const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
      const real = window.fetch, json = value => new Response(JSON.stringify(value)), bundles = ${JSON.stringify(bundles)};
      window.released = ${released}; window.sent = [];
      window.fetch = async (address, options) => {
        if (address === "/api/v1/grouping/dictionaries") return json({ specialties: { entries: [] }, discharge_modes: { entries: [] }, wards: [] });
        if (address === "/api/v1/group") {
          const declared = JSON.parse(options.body).declared_modifiers;
          window.sent.push(declared);
          await window.gate;
          const modifiers = bundles[Number(window.released)].map(item => ({ ...item, outcome: declared.includes(item.symbol) || item.symbol === "M17" && declared.includes("manual-17-6a") ? "applied" : "possible" }));
          const excluded = modifiers.filter(item => item.excludes && declared.includes(item.excludes));
          modifiers.forEach(item => { if (item.coefficient) { item.would_add_hundredths = Math.round(406700 * (item.coefficient - 1)); item.coefficient_millionths = Math.round(item.coefficient * 1000000); } });
          const total = excluded.some(item => item.outcome === "applied") ? null : modifiers.reduce((sum, item) => sum + (item.outcome === "applied" ? item.would_add_hundredths : 0), 406700);
          modifiers.forEach(item => { if (total === null || excluded.includes(item)) item.would_add_hundredths = null; });
          const others = ${JSON.stringify(others)};
          const value = hundredths => ({ total_hundredths: hundredths, base_hundredths: hundredths, standard_hundredths: null, reason: "standard_value", measure: "hospitalization", explanation: "Standardowa wartość katalogowa." });
          const group = { catalog: "1a", group: "F72", title: "Operacje przepuklin", status: "valid", conditions: "met", catalog_row: 208, product_code: "5.51.01.0006072", base_points: value(406700), final_points: { total_hundredths: total, notes: [], modifiers }, trace: [], roots: [], routing_trace: null, reasons: [], explanations: [] };
          return json({ schema: "minos.grouping.v1", schema_version: 1, status: "evaluated", tariff_status: "bound", service_date: "2026-12-14", groups: [group, ...others], ranking: [group, ...others].map(({ catalog, group: code }) => ({ catalog, group: code })), near_misses: [], missing_codes: ${JSON.stringify(missing)}, missing_codes_total: ${missing.length}, not_evaluated: [], limitations: [], preparation: { products: [], procedures: [], trace: [], ward_adjusted_days: 3 }, disclaimer: "Wynik referencyjny, nie decyzja NFZ.", sources: { catalog_knowledge_as_of: "2026-12-28" }, dataset_id: "x", database_sha256: "x" });
        }
        if (address !== "/api/v1/releases") return real(address, options);
        return json({ ...await (await real(address, options)).json(), grouping: { available: true } });
      };
    })()` });
    const current = "document.querySelector('.result-lead') && !document.querySelector('.grouper-result.is-stale')";
    const input = symbol => `document.querySelector(${jsLiteral(`input[data-symbol="${symbol}"]`)})`;
    const set = (selector, text) => evaluate(`(() => { const field = document.querySelector(${jsLiteral(selector)}); field.value = ${jsLiteral(text)}; field.dispatchEvent(new Event("input", { bubbles: true })); field.dispatchEvent(new Event("change", { bubbles: true })); })()`);
    const tick = async (symbol, checked) => {
      await evaluate(`${input(symbol)}.click()`);
      await wait(`${current} && ${input(symbol)}.checked === ${checked}`);
    };
    return {
      set, tick, input, current,
      fill: async () => {
        await open("/gruper");
        await wait("!document.getElementById('group-fields').disabled");
        for (const [selector, text] of [["#admitted", "12.12.2026"], ["#discharged", "14.12.2026"], ["#age", "51"], ["#wards input[role=combobox]", "4500"], ["#principal input", "K40.9"]]) await set(selector, text);
        await wait(current);
      },
      boxes: () => evaluate("[...document.querySelectorAll('.modifier')].map(label => [label.querySelector('input').checked, label.querySelector('.modifier-name').textContent, label.querySelector('.group-help').textContent].map(part => String(part).replace(/\\u00a0/g, ' ')))"),
      lead: () => evaluate("document.querySelector('.lead-points strong').textContent.replace(/\\u00a0/g, ' ')"),
      sent: () => evaluate("window.sent[window.sent.length - 1]"),
      copied: async () => {
        await evaluate("navigator.clipboard.writeText('before').then(() => document.querySelector('#result-head .result-copy button').click())");
        await wait("document.querySelector('#result-head .result-copy [role=status]').textContent === 'Skopiowano'");
        return evaluate("navigator.clipboard.readText()");
      },
      done: async () => {
        await send("Emulation.setFocusEmulationEnabled", { enabled: false });
        await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
      },
    };
  };

  const checks = {
    async "empty results"() {
      const asked = "bbbqqq " + "pseudohipoparatyreoidyzm".repeat(4);
      for (const [name, width, height] of WIDTHS) {
        await size(width, height);
        await open("/");
        await wait("!document.getElementById('query').disabled");
        await evaluate("window.realFetch = window.fetch; window.answer = {}; window.fetch = (address, options) => address === '/api/v1/search' ? Promise.resolve(new Response(JSON.stringify({ results: [], truncated: false, ...window.answer[JSON.parse(options.body).system] }))) : window.realFetch(address, options); true");
        const search = async text => {
          await evaluate(`(() => { document.getElementById('query').value = ${jsLiteral(text)}; document.getElementById('search-form').requestSubmit(); })()`);
          await wait(answered);
        };
        await search(asked);
        const status = "document.getElementById('results-status')";
        assert.equal(await evaluate(`${status}.textContent`), `Brak wyników dla „${asked}”. Sprawdź pisownię albo zajrzyj do: JGP, ICD-10, ICD-9.`);
        assert.deepEqual(await evaluate(`[...${status}.querySelectorAll('a')].map(link => link.getAttribute('href'))`), ["/jgp", "/slowniki/icd-10", "/slowniki/icd-9"]);
        assert.deepEqual(await evaluate("[...document.querySelectorAll('.result-group')].map(card => card.checkVisibility())"), [false, false, false], "no empty card stays");
        await fits(`with a long empty query at ${width}`);
        await shot(`empty-${name}`);
        for (let length = 1; length <= 24; length += 1) {
          await search("b".repeat(length));
          assert.deepEqual(await evaluate(`[...${status}.querySelectorAll('a')].map(link => link.getClientRects().length)`), [1, 1, 1], `each link stays whole after ${length} letters at ${width}`);
        }
        await evaluate("window.answer = { 'icd9-pl': { suggestions: ['kolonoskopia'] } }; true");
        await search("kolonskopia");
        assert.deepEqual(await evaluate("[...document.querySelectorAll('.result-group')].filter(card => card.checkVisibility()).map(card => card.dataset.system)"), ["icd9-pl"], "a suggestion stays in sight");
        await evaluate("window.answer = { 'icd10-pl': { results: [{ code: 'J18', label: 'Zapalenie płuc', match_type: 'exact_code' }] } }; true");
        await search("j18");
        assert.deepEqual(await evaluate("[...document.querySelectorAll('.result-group')].map(card => card.checkVisibility())"), [true, true, true], "one answer keeps every searched source in sight");
        assert.ok(!(await evaluate(`${status}.textContent`)).includes("Brak wyników dla"));
        await search("<b>x</b>");
        assert.equal(await evaluate(`${status}.querySelector('b')`), null, "the query is text, never markup");
        await evaluate("window.fetch = window.realFetch; true");
      }
    },
    async "grouper fields"() {
      const ward = (code, name, derived = false) => ({ code, name, derived, section: "Oddziały szpitalne" });
      const dictionaries = {
        specialties: { entries: [ward("4100", "Oddział kardiologiczny"), ward("4421", "Oddział neonatologiczny"), ward("4500", "Oddział chirurgiczny ogólny"), ward("4501", "Oddział chirurgiczny ogólny", true), ward("4530", "Oddział chirurgii naczyniowej"), ward("4540", "Oddział chirurgii onkologicznej"), ward("4541", "Oddział chirurgii onkologicznej", true)] },
        discharge_modes: { entries: [{ code: 9, name: "zgon pacjenta" }] },
        wards: [["chirurgia dziecięca", "4501"], ["chirurgia naczyniowa", "4530"], ["chirurgia ogólna", "4500"], ["chirurgia onkologiczna", "4540"], ["chirurgia onkologiczna dla dzieci", "4541"], ["neonatologia", "4421"]].map(([name, specialty]) => ({ name, specialty, slug: name.normalize("NFD").replace(/[^a-z ]/g, "").replaceAll(" ", "-") })),
      };
      const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
        const real = window.fetch, json = value => new Response(JSON.stringify(value));
        window.fetch = async (address, options) => {
          if (address === "/api/v1/grouping/dictionaries") return json(${JSON.stringify(dictionaries)});
          if (address === "/api/v1/search") return json({ results: [{ code: "K40.9", label: "Jednostronna przepuklina pachwinowa" }, { code: "K41.9", label: "Jednostronna przepuklina udowa" }], truncated: false });
          if (address !== "/api/v1/releases") return real(address, options);
          return json({ ...await (await real(address, options)).json(), grouping: { available: true } });
        };
      })()` });
      const field = "document.querySelector('#wards input[role=combobox]')";
      const offered = "[...document.querySelectorAll('#wards [role=option] .code-chip')].map(node => node.textContent)";
      const marked = "[...document.querySelectorAll('#wards [aria-selected=true] .code-chip')].map(node => node.textContent)";
      const type = async (target, text) => {
        await evaluate(`(() => { const input = ${target}; input.focus(); input.select(); })()`);
        await key("Backspace");
        await send("Input.insertText", { text });
      };
      const wards = async (text, age) => {
        await type("document.getElementById('age')", age);
        await type(field, text);
        await wait(`${offered}.length > 0`);
        return evaluate(offered);
      };
      const active = () => evaluate("document.activeElement.id || document.activeElement.dataset.input || document.activeElement.getAttribute('aria-label') || document.activeElement.textContent");
      const remember = slug => evaluate(`localStorage.setItem("minos.search.ward.v1", JSON.stringify({ version: 1, ward: ${jsLiteral(slug)}, expires_at_ms: Date.now() + 60000 }))`);
      const load = async () => { await open("/gruper"); await wait("!document.getElementById('group-fields').disabled && document.querySelector('#discharge-select option[value=\"9\"]')"); };

      for (const [name, width, height] of WIDTHS) {
        await size(width, height);
        await load();
        assert.deepEqual(await wards("chir", "54"), ["4500", "4530", "4540", "4501", "4541"], `an adult's wards lead at ${width}`);
        assert.deepEqual(await wards("chir", "18"), ["4500", "4530", "4540", "4501", "4541"], "18 is an adult");
        assert.deepEqual(await wards("chir", "17"), ["4501", "4530", "4541", "4500", "4540"], "a child's wards lead");
        assert.deepEqual(await wards("chir", ""), ["4500", "4501", "4530", "4540", "4541"], "no age, no preference");
        await fits(`with the ward list at ${width}`);

        await wards("chir", "54");
        assert.equal(await evaluate("document.querySelector('#wards .field-hint').textContent"), "Enter zaznacza, drugi Enter wybiera.");
        assert.deepEqual(await evaluate(marked), [], "nothing is highlighted on its own");
        await key("Enter");
        assert.deepEqual([await evaluate(marked), await evaluate(`${field}.value`)], [["4500"], "chir"], "the first Enter highlights and picks nothing");
        assert.deepEqual(await evaluate("[...document.querySelectorAll('#wards [role=option]')].map(node => getComputedStyle(node).outlineStyle)"), ["solid", "none", "none", "none", "none"], "the highlight is more than the tint of a hovered row");
        await key("Enter", { autoRepeat: true });
        assert.equal(await evaluate(`${field}.value`), "chir", "a held Enter picks nothing");
        await key("ArrowDown");
        assert.deepEqual(await evaluate(marked), ["4530"]);
        await key("ArrowUp"); await key("ArrowUp");
        assert.deepEqual(await evaluate(marked), ["4541"], "arrows wrap from the first to the last");
        await key("ArrowDown"); await key("Enter");
        assert.equal(await evaluate(`${field}.value`), "4500");
        await wards("chir", "54"); await key("ArrowUp");
        assert.deepEqual(await evaluate(marked), ["4541"], "Up from the field goes to the last");
        await type("document.querySelector('#principal input')", "przepuklina");
        await wait("document.querySelector('#principal [role=option]')");
        await key("Enter");
        assert.equal(await evaluate("document.querySelector('#principal input').value"), "przepuklina");
        await key("Enter");
        assert.equal(await evaluate("document.querySelector('#principal input').value"), "K40.9", "a code follows the same rule");

        const swap = "document.querySelector('#wards .ward-swap')";
        await type("document.getElementById('age')", "54"); await type(field, "4501");
        await wait(`${swap}.checkVisibility()`);
        assert.equal(await evaluate(`${swap}.textContent`), "Zmień na 4500");
        assert.ok(await evaluate("document.querySelector('.ward-age-note').textContent.includes('Dla dorosłych: 4500')"));
        await fits(`with the ward change at ${width}`);
        await evaluate(`${swap}.scrollIntoView({ block: "center" })`);
        await shot(`ward-swap-${name}`);
        await evaluate(`${swap}.click()`);
        assert.deepEqual(await evaluate(`[${field}.value, ${swap}.checkVisibility(), document.querySelector('.ward-age-note').textContent, document.querySelector('#wards .field-hint').textContent]`), ["4500", false, "", "chirurgia ogólna: Oddział chirurgiczny ogólny"]);
        await type("document.getElementById('age')", "5");
        await wait(`${swap}.textContent === "Zmień na 4501"`);
        await evaluate(`${field}.focus()`); await key("Escape"); await key("Tab");
        assert.equal(await active(), "Zmień na 4501", "the change is the next Tab stop");
        await key("Enter");
        assert.deepEqual([await evaluate(`${field}.value`), await evaluate(`document.activeElement === ${field}`)], ["4501", true], "the keyboard keeps its place");
        await type("document.getElementById('age')", "54"); await type(field, "4421");
        await wait("document.querySelector('.ward-age-note').textContent.includes('Sprawdź oddział')");
        assert.equal(await evaluate(`${swap}.checkVisibility()`), false, "no counterpart, no change offered");

        await evaluate("document.getElementById('admitted').focus()");
        const walk = [];
        for (let i = 0; i < 5; i++) { await key("Tab"); walk.push(await active()); }
        assert.deepEqual(walk, ["discharged", "age", "admitted", "discharged", "Wyjaśnienie: wiek"], "two presses reach the age, then both calendars and the help");
        for (const input of ["admitted", "discharged"]) {
          const lines = await evaluate(`(() => { const box = document.getElementById("${input}").getBoundingClientRect(), button = document.querySelector("[data-input=${input}]").getBoundingClientRect(); return { inside: button.left >= box.left && button.right <= box.right && button.top >= box.top && button.bottom <= box.bottom }; })()`);
          assert.ok(lines.inside, `the ${input} calendar button sits in its field at ${width}`);
          assert.equal(await evaluate(`document.querySelector("[data-input=${input}]").title`), "Kalendarz (klawisz ↓)");
          const room = await evaluate(`(() => { const input = document.getElementById("${input}"), style = getComputedStyle(input), pen = document.createElement("canvas").getContext("2d"); pen.font = style.font; return input.offsetWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - 2 - pen.measureText(input.placeholder).width; })()`);
          assert.ok(room >= 0, `the ${input} placeholder is not cut off at ${width}: ${room}`);
        }
        await evaluate("document.getElementById('discharged').focus()");
        await key("ArrowDown");
        assert.equal(await evaluate("!document.getElementById('picker').hidden && document.activeElement.classList.contains('picker-cell')"), true, "Down opens the calendar from the field");
        await key("Enter");
        assert.ok(await evaluate("document.activeElement.id === 'discharged' && /^[0-9.]{10}$/.test(document.activeElement.value) && document.getElementById('admitted').value === ''"));
        await evaluate("document.querySelector('[data-input=admitted]').click()");
        await key("Escape");
        assert.equal(await active(), "admitted", "the button serves its own field");

        await remember("chirurgia-onkologiczna");
        await load();
        assert.equal(await evaluate(`${field}.value`), "4540");
        assert.ok(await evaluate("document.querySelector('#wards .field-hint').textContent.endsWith('(Twój oddział)')"));
        assert.deepEqual(await wards("chir", "54"), ["4540", "4500", "4530", "4501", "4541"], "the remembered ward leads");
        assert.equal(await evaluate("document.querySelector('#wards [role=option] .suggestion-meta:last-child').textContent"), "Twój oddział");
        assert.deepEqual(await wards("chir", "5"), ["4501", "4530", "4541", "4540", "4500"], "but not when it contradicts the age");
        await evaluate("localStorage.clear()");
      }
      for (const width of [961, 1000, 1100, 577, 768]) {
        await size(width, 800); await load();
        assert.ok(await evaluate(`["admitted", "discharged"].every(id => { const input = document.getElementById(id), style = getComputedStyle(input), pen = document.createElement("canvas").getContext("2d"); pen.font = style.font; return input.offsetWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - 2 >= pen.measureText(input.placeholder).width; })`), `no date is cut off at ${width}`);
        await fits(`at ${width}`);
      }
      await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
    },
    async "search anywhere"() {
      const pages = ["/slowniki", "/slowniki/icd-10", "/jgp", "/gruper", "/zrodla", "/dla-agentow", "/regulamin"];
      const media = async fine => { await send("Emulation.setTouchEmulationEnabled", { enabled: !fine, maxTouchPoints: 1 }); };
      const focus = () => evaluate("document.activeElement.id");
      const field = "document.getElementById('header-query')", toggle = "document.getElementById('find-toggle')";
      const long = "zapalenie płuc & <b> # ? " + "ż".repeat(95);
      for (const [name, width, height] of [...WIDTHS, ["tablet", 768, 1024], ["menu edge", 1025, 800]]) {
        await size(width, height); await media(width > 700);
        for (const page of pages) {
          await open(page);
          assert.equal(await evaluate(`${field}.disabled`), false, page);
          assert.equal(await evaluate(`${field}.checkVisibility()`), width > 640, `${page} at ${width}`);
          assert.equal(await evaluate(`${toggle}.checkVisibility()`), width <= 640, `${page} at ${width}`);
          assert.equal(await evaluate("document.querySelector('.site-header-inner').scrollWidth <= document.querySelector('.site-header-inner').clientWidth"), true, `the header fits on ${page} at ${width}`);
          await fits(`on ${page} at ${width}`);
          await evaluate("document.activeElement.blur()");
          const hinted = await evaluate("document.querySelector('.header-find .search-key').checkVisibility()");
          assert.equal(hinted, width > 700, `the / hint shows where there is a keyboard, at ${width}`);
          await key("/");
          assert.deepEqual([await focus(), await evaluate(`${field}.value`)], ["header-query", ""], `/ on ${page} at ${width}`);
          assert.ok(await evaluate(`${field}.checkVisibility()`), page);
          if (page === "/jgp") await shot(`header-${name.replace(" ", "-")}`);
          await fits(`with the header search open on ${page} at ${width}`);
        }
        await key("/");
        assert.equal(await evaluate(`${field}.value`), "/", "a / typed in a field is a /");
        await evaluate(`${field}.value = ${jsLiteral(long)}`);
        await key("Enter");
        await wait("location.pathname === '/' && document.getElementById('query')?.disabled === false");
        const asked = long.slice(0, 120).replace(/\s+/g, " ").trim();
        assert.equal(await evaluate("document.getElementById('query').value"), long.replace(/\s+/g, " ").trim(), "the whole query arrives");
        assert.equal(await evaluate("new URLSearchParams(location.hash.slice(1)).get('q')"), asked);
        assert.equal(await evaluate("location.search"), "");
      }

      await size(390, 844); await media(false);
      await open("/slowniki");
      const before = await evaluate("document.querySelector('main').getBoundingClientRect().top");
      await evaluate(`${toggle}.click()`);
      assert.deepEqual([await focus(), await evaluate(`${toggle}.getAttribute('aria-expanded')`), await evaluate("document.querySelector('main').getBoundingClientRect().top")], ["header-query", "true", before], "one tap opens the field and moves nothing");
      await key("Escape");
      assert.deepEqual([await focus(), await evaluate(`${field}.checkVisibility()`)], ["find-toggle", false]);
      await evaluate(`${toggle}.click(); document.querySelector('.menu').open = true`);
      await wait(`!${field}.checkVisibility()`);
      await evaluate(`${toggle}.click()`);
      assert.equal(await evaluate("document.querySelector('.menu').open"), false, "the menu and the field never cover each other");
      await evaluate(`${toggle}.click()`);
      assert.equal(await evaluate(`${field}.checkVisibility()`), false);

      const shown = () => evaluate(`[${field}.checkVisibility(), ${toggle}.getAttribute("aria-expanded")]`);
      const middle = node => evaluate(`(() => { const box = ${node}.getBoundingClientRect(); return [box.x + box.width / 2, box.y + box.height / 2]; })()`);
      const mouse = (type, [x, y]) => send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
      const press = async place => { await mouse("mousePressed", place); await mouse("mouseReleased", place); };
      const look = () => evaluate(`(() => { const style = getComputedStyle(${toggle}); return [style.color, style.backgroundColor, style.borderTopColor].join(); })()`);
      const settled = () => evaluate("Promise.all(document.getAnimations().map(animation => animation.finished)).then(() => true)");
      await settled();
      const closed = await look();
      await evaluate(`${toggle}.click()`);
      await settled();
      assert.notEqual(await look(), closed, "the button shows that its field is open");
      await shot("header-open-phone");
      await key("Tab", { modifiers: 8 });
      assert.deepEqual([await focus(), await shown()], ["find-toggle", [true, "true"]], "the button belongs to the open field");
      await key("Escape");
      assert.deepEqual([await focus(), await shown()], ["find-toggle", [false, "false"]], "Escape on the button closes the field too");
      await evaluate(`${toggle}.click()`);
      await key("Tab");
      assert.deepEqual(await shown(), [true, "true"], "the field's own button keeps it open");
      await key("Tab");
      assert.deepEqual([await evaluate("document.activeElement.className"), await shown()], ["menu-toggle", [false, "false"]], "Tab out of the field closes it");
      await evaluate(`${toggle}.click()`);
      await press(await middle(field));
      assert.deepEqual([await focus(), await shown()], ["header-query", [true, "true"]], "a press in the field keeps it");
      await evaluate(`${field}.blur()`);
      assert.deepEqual(await shown(), [true, "true"], "leaving the window keeps the field for the return");
      assert.equal(await evaluate("document.elementFromPoint(200, 32).closest('a, button, input, summary, [tabindex]')"), null);
      await press([200, 32]);
      assert.deepEqual(await shown(), [false, "false"], "a press on a bare spot closes the field");
      await press(await middle(toggle));
      assert.deepEqual([await focus(), await shown()], ["header-query", [true, "true"]], "a press on the button opens it");
      for (const button of [toggle, "document.querySelector('.header-find button')"]) {
        const place = await middle(button);
        await mouse("mousePressed", place);
        await wait(`getComputedStyle(${button}).transform === "matrix(0.97, 0, 0, 0.97, 0, 0)"`);
        await mouse("mouseReleased", [195, 700]);
        await wait(`getComputedStyle(${button}).transform === "none"`);
      }

      await size(1280, 800); await media(true);
      await open("/gruper");
      await wait("document.querySelector('.grouper').hidden === false");
      await evaluate("document.querySelector('.tip').focus()");
      await key("/", { modifiers: 2 });
      assert.notEqual(await focus(), "header-query", "Ctrl+/ is not ours");
      await evaluate("document.getElementById('group-fields').disabled = false; document.querySelector('[data-input=admitted]').click()");
      await key("/");
      assert.notEqual(await focus(), "header-query", "an open calendar keeps the keyboard");
      await open("/slowniki/icd-12/A01");
      await key("/");
      assert.equal(await focus(), "not-found-query", "the page's own search comes first");

      for (const [width, height, fine] of [[1280, 800, true], [390, 844, false]]) {
        await size(width, height); await media(fine);
        await open("/");
        await wait("!document.getElementById('query').disabled");
        assert.equal(await focus(), fine ? "query" : "", "only a keyboard and mouse start in the field");
        assert.equal(await evaluate("document.querySelector('.search-hero').classList.contains('is-compact')"), false);
        const tops = await evaluate("[...document.querySelectorAll('.filter')].map(node => Math.round(node.getBoundingClientRect().top))");
        if (fine) assert.equal(new Set(tops).size, 1, "all four source chips share a row at 1280");
        await evaluate("window.realFetch = window.fetch; window.fetch = (address, options) => address === '/api/v1/search' ? Promise.resolve(new Response(JSON.stringify({ results: [{ code: 'J18', label: 'Zapalenie płuc', match_type: 'exact_code' }], truncated: false }))) : window.realFetch(address, options); document.getElementById('query').value = 'j18'; document.getElementById('search-form').requestSubmit(); true");
        await wait(answered);
        const first = await evaluate("Math.round(document.querySelector('.result-group').getBoundingClientRect().top + scrollY)");
        assert.ok(first <= 420, `the first card starts at ${first} px at ${width}`);
        assert.equal(await evaluate("document.querySelector('h1').getBoundingClientRect().height"), 1, "the heading stays for assistive technology");
        assert.ok(await evaluate("[...document.querySelectorAll('.search-help')].some(note => note.checkVisibility() && note.textContent.includes('Nie wpisuj danych pacjentów'))"));
        await shot(`compact-${width}`);
      }
      await size(1280, 800); await media(true);
      const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", { source: "(() => { const real = window.fetch; window.fetch = async (address, options) => { if (address === '/api/v1/releases') await new Promise(resolve => { window.release = resolve; }); return real(address, options); }; })()" });
      await open("/");
      await wait("Boolean(window.release)");
      await evaluate("document.querySelector('.brand').focus(); window.release()");
      await wait("!document.getElementById('query').disabled");
      assert.equal(await evaluate("document.activeElement.className"), "brand", "focus the visitor placed stays there");
      await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
      await send("Emulation.setEmulatedMedia", { features: [] });
    },
    async filters() {
      const shown = "[...document.querySelectorAll('.jgp-scopes li[data-wards]')].filter(item => item.checkVisibility()).map(item => item.querySelector('a').firstChild.textContent)";
      const box = "document.getElementById('jgp-scope-filter')", panel = "document.querySelector('.jgp-scopes')";
      for (const [name, width, height] of WIDTHS) {
        const fine = width > 700;
        await size(width, height); await send("Emulation.setTouchEmulationEnabled", { enabled: !fine, maxTouchPoints: 1 });
        await open("/jgp");
        await evaluate("localStorage.clear()");
        await open("/jgp");
        await evaluate(`${panel}.querySelector("summary").click()`);
        await wait(`${box}.checkVisibility()`);
        const names = await evaluate(shown);
        assert.ok(names.length > 1);
        assert.equal(await evaluate("document.querySelector('.jgp-scopes .badge')"), null, "no ward remembered, none marked");
        assert.equal(await evaluate(`document.activeElement === ${box}`), fine, "only a keyboard and mouse start in the filter");
        await evaluate(`${box}.focus()`);
        const wanted = names.at(-1), typed = wanted.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replaceAll("ł", "l").toUpperCase();
        await send("Input.insertText", { text: `  ${typed} ` });
        const left = await evaluate(shown);
        assert.ok(left.includes(wanted) && left.length < names.length, `"${typed}" narrows the scopes at ${width}`);
        assert.equal(await evaluate("document.getElementById('jgp-scope-status').textContent"), `${left.length} z ${names.length} zakresów`);
        await fits(`with the scopes open at ${width}`);
        assert.ok(await evaluate("(() => { const button = document.querySelector('.jgp-scopes summary').getBoundingClientRect(), list = document.querySelector('.jgp-scopes-panel').getBoundingClientRect(); return list.left <= button.left + 1 && list.right >= button.right - 1; })()"), `the list opens under its button at ${width}`);
        await shot(`scopes-${name}`);
        await evaluate(`${box}.select()`);
        await send("Input.insertText", { text: "nie ma takiego zakresu" });
        assert.deepEqual([await evaluate(shown), await evaluate("document.getElementById('jgp-scope-status').textContent")], [[], "Brak takiego zakresu."]);
        await key("Enter");
        await key("Escape");
        assert.deepEqual(await evaluate(`[${panel}.open, document.activeElement === ${panel}.querySelector("summary")]`), [false, true]);
        await evaluate(`${panel}.querySelector("summary").click()`);
        await wait(`${box}.checkVisibility()`);
        await evaluate(`${box}.focus()`);
        await send("Input.insertText", { text: "nie ma takiego zakresu" });
        await wait(`${shown}.length === 0`);
        await evaluate(`${panel}.querySelector("summary").click()`);
        await wait(`${box}.value === ""`);
        await evaluate(`${panel}.querySelector("summary").click()`);
        await wait(`${box}.checkVisibility()`);
        await wait(`${shown}.length === ${names.length}`);
        await evaluate(`${box}.focus()`); await key("Enter");
        await send("Input.insertText", { text: "i" });
        assert.ok((await evaluate(shown)).length > 1);
        await key("Enter");
        assert.equal(await evaluate("location.pathname"), "/jgp", "Enter with no text or several matches opens nothing");

        const [ward, own] = await evaluate(`(() => { const items = [...document.querySelectorAll(".jgp-scopes li[data-wards]")], ward = items.at(-1).dataset.wards.split(" ")[0]; return [ward, items.filter(item => item.dataset.wards.split(" ").includes(ward)).map(item => item.querySelector("a").firstChild.textContent)]; })()`);
        assert.ok(ward);
        for (const [stored, expected] of [[{ expires_at_ms: "Date.now() + 60000" }, own], [{ expires_at_ms: "Date.now() - 1" }, []]]) {
          await evaluate(`localStorage.setItem("minos.search.ward.v1", JSON.stringify({ version: 1, ward: ${jsLiteral(ward)}, expires_at_ms: ${stored.expires_at_ms} }))`);
          const record = await evaluate("localStorage.getItem('minos.search.ward.v1')");
          await open("/jgp");
          await evaluate(`${panel}.querySelector("summary").click()`);
          await wait(`${box}.checkVisibility()`);
          assert.deepEqual(await evaluate("[...document.querySelectorAll('.jgp-scopes li:has(.badge) a')].map(link => link.firstChild.textContent)"), expected, "the remembered ward is marked");
          assert.deepEqual((await evaluate(shown)).slice(0, expected.length), expected, "and leads the list");
          assert.equal(await evaluate("localStorage.getItem('minos.search.ward.v1')"), record, "the page only reads the record");
        }
        await evaluate("localStorage.clear()");
      }
      await size(1280, 800); await send("Emulation.setTouchEmulationEnabled", { enabled: false });
      await open("/jgp");
      await evaluate(`${panel}.querySelector("summary").click()`);
      await wait(`document.activeElement === ${box}`);
      const all = await evaluate(shown), folded = all.map(text => text.toLowerCase());
      const only = all.find(text => folded.filter(other => other.includes(text.toLowerCase())).length === 1);
      await send("Input.insertText", { text: only });
      await key("Enter");
      await wait("location.pathname.includes('/zakres/') && Boolean(document.getElementById('jgp-scope-value'))");
      assert.equal(await evaluate("document.getElementById('jgp-scope-value').textContent"), only, "Enter opens the only match");
      await open("/");
      assert.equal(await evaluate("document.querySelector('label[for=ward-select]').innerText"), "Mój oddział (tylko JGP)");
    },
    async "dictionary menu"() {
      const hub = path => `.site-nav a[href='${path}']`, item = path => `document.querySelector(${jsLiteral(hub(path))})`;
      const ICD = ["/slowniki/icd-10", "/slowniki/icd-9", "/slowniki/icd-11"];
      const seen = `${jsLiteral(ICD)}.map(path => document.querySelector(".site-nav a[href='" + path + "']").checkVisibility({ visibilityProperty: true }))`;
      const all = value => `${seen}.every(shown => shown === ${value})`;
      const at = expression => evaluate(`(() => { const box = ${expression}.getBoundingClientRect(); return [box.x + box.width / 2, box.y + box.height / 2]; })()`);
      const mouse = async (type, [x, y], more = {}) => send("Input.dispatchMouseEvent", { type, x, y, ...more });
      const click = async spot => { for (const type of ["mousePressed", "mouseReleased"]) await mouse(type, spot, { button: "left", clickCount: 1 }); };
      for (const width of [1280, 1025]) {
        await size(width, 800);
        await mouse("mouseMoved", [5, 700]);
        await open("/regulamin");
        assert.deepEqual(await evaluate(seen), [false, false, false], "the list waits for the pointer or the keyboard");
        await key("Escape");
        await fits(`in the header at ${width}`);
        assert.ok(await evaluate("[...document.querySelectorAll('.site-nav > a, .site-nav > div > a')].every(link => link.getClientRects().length === 1 && link.getBoundingClientRect().height <= 48)"), `no header link wraps at ${width}`);
        const top = await at(item("/slowniki")), target = async path => at(item(path));
        await mouse("mouseMoved", top);
        await wait(all(true));
        await shot(`dictionaries-${width}`);
        const goal = await target("/slowniki/icd-9");
        for (let step = 1; step <= 8; step++) await mouse("mouseMoved", [top[0] + (goal[0] - top[0]) * step / 8, top[1] + (goal[1] - top[1]) * step / 8]);
        assert.deepEqual(await evaluate(seen), [true, true, true], "the way to the list does not close it");
        await key("Escape");
        await wait(all(false));
        await mouse("mouseMoved", [5, 700]); await mouse("mouseMoved", top);
        await wait(all(true));
        await mouse("mouseMoved", goal);
        await click(goal);
        await wait("location.pathname === '/slowniki/icd-9'");
      }
      await mouse("mouseMoved", [5, 700]);
      await open("/regulamin");
      await evaluate("document.documentElement.style.fontSize = '200%'");
      await fits("in the header with text at 200%");
      await evaluate("document.documentElement.style.fontSize = ''");
      await evaluate(`${item("/slowniki")}.focus()`);
      await wait(all(true));
      await key("Tab");
      assert.equal(await evaluate("document.activeElement.getAttribute('href')"), ICD[0], "Tab enters the list");
      await key("Escape");
      assert.equal(await evaluate("document.activeElement.getAttribute('href')"), "/slowniki", "Escape returns to the link");
      await wait(all(false));
      await key("Tab");
      assert.equal(await evaluate("document.activeElement.getAttribute('href')"), "/jgp", "a closed list is not in the way");
      await evaluate(`${item("/slowniki")}.focus()`);
      await wait(all(true));
      for (const path of [...ICD, "/jgp"]) { await key("Tab"); assert.equal(await evaluate("document.activeElement.getAttribute('href')"), path); }
      await wait(all(false));
      await evaluate(`${item("/slowniki")}.focus()`);
      await key("Enter");
      await wait("location.pathname === '/slowniki'");

      for (const [width, height] of [[390, 844], [320, 640], [844, 390]]) {
        await size(width, height); await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 1 });
        await open("/regulamin");
        await evaluate("document.querySelector('.menu summary').click()");
        const menu = "[...document.querySelectorAll('.menu-nav a')]";
        assert.deepEqual(await evaluate(`${menu}.map(link => link.getAttribute('href'))`), ["/", "/slowniki", ...ICD, "/jgp", "/gruper", "/zrodla"]);
        assert.ok(await evaluate(`${menu}.every(link => link.checkVisibility() && link.getBoundingClientRect().height >= 44)`), "every link is a full touch target");
        assert.ok(await evaluate("document.querySelector('.menu-nav').getBoundingClientRect().bottom <= innerHeight"), `the menu fits ${width}x${height}`);
        await fits(`with the menu open at ${width}`);
        await shot(`menu-${width}`);
        await evaluate(`${menu}.find(link => link.getAttribute('href') === '/slowniki/icd-11').click()`);
        await wait("location.pathname === '/slowniki/icd-11'");
      }
      await send("Emulation.setTouchEmulationEnabled", { enabled: false });
    },
    async "copy result"() {
      await send("Emulation.setFocusEmulationEnabled", { enabled: true });
      const base = (total, more = {}) => ({ total_hundredths: total, base_hundredths: total, standard_hundredths: null, reason: "standard_value", measure: "hospitalization", explanation: "Standardowa wartość katalogowa.", ...more });
      const rule = (node, kind, verdict, more = {}) => ({ node, kind, verdict, parameters: {}, observed: {}, matched_codes: [], selector: null, explanation: "", ...more });
      const title = "Operacje przepuklin jamy brzusznej z wszczepem, w tym wewnątrzbrzuszne i rewizyjne, z długą nazwą źródłową *";
      const modifiers = [{ symbol: "17.18", outcome: "possible", source_citation: "", would_add_hundredths: 69139 }, { symbol: "manual-17-6a", outcome: "possible", source_citation: "46/2026/DSOZ, section 17(6a)", would_add_hundredths: 162680 }];
      const group = (code, name, points, more = {}) => ({ catalog: "1a", group: code, title: name, status: "valid", conditions: "met", catalog_row: 208, product_code: "5.51.01.0006072", base_points: base(points), final_points: { total_hundredths: points, notes: [], modifiers: [] }, trace: [], roots: [], routing_trace: null, reasons: [], explanations: [], ...more });
      const first = group("F72", title, 412350, {
        base_points: base(406700), final_points: { total_hundredths: 412350, notes: ["Uwaga do punktów."], modifiers }, roots: [1],
        trace: [
          rule(1, "all", "met", { parameters: { children: [2, 3] } }),
          rule(2, "procedure_presence", "met", { selector: { list_labels: ["F72"] }, matched_codes: ["53.04"] }),
          rule(3, "any", "met", { parameters: { children: [4, 5] } }),
          rule(4, "patient_age", "met", { parameters: { unit: "completed_years", comparison: "ge", threshold: 18 }, observed: { completed_years: 54 } }),
          rule(5, "discharge_mode", "not_met", { parameters: { allowed_reported_codes: [9] }, observed: { discharge_mode: null } }),
        ],
      });
      const answer = groups => ({ schema: "minos.grouping.v1", schema_version: 1, status: "evaluated", tariff_status: "bound", service_date: "2026-12-05", groups, ranking: groups.map(({ catalog, group }) => ({ catalog, group })), near_misses: [], not_evaluated: [], limitations: [], preparation: { products: [], procedures: [], trace: [], ward_adjusted_days: 4 }, disclaimer: "Wynik referencyjny, nie decyzja NFZ.", sources: { catalog_knowledge_as_of: "2026-10-13", order_number: "102/2026" }, dataset_id: "x", database_sha256: "x" });
      const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
        const real = window.fetch, json = value => new Response(JSON.stringify(value));
        window.asked = []; window.reply = ${JSON.stringify(answer([first, group("F73", "Inne operacje przepuklin", 300000)]))};
        window.fetch = async (address, options) => {
          window.asked.push(address);
          if (address === "/api/v1/grouping/dictionaries") return json({ specialties: { entries: [{ code: "4500", name: "Oddział chirurgiczny ogólny", derived: false, section: "Oddziały szpitalne" }] }, discharge_modes: { entries: [] }, wards: [] });
          if (address === "/api/v1/group") {
            const confirmed = JSON.parse(options.body).declared_modifiers;
            window.reply.groups.forEach(group => group.final_points && group.final_points.modifiers.forEach(item => { item.outcome = window.refused ? "rejected" : confirmed.includes(item.symbol) ? "applied" : "possible"; }));
            return json(window.reply);
          }
          if (address !== "/api/v1/releases") return real(address, options);
          return json({ ...await (await real(address, options)).json(), grouping: { available: true } });
        };
      })()` });
      const current = "document.querySelector('.result-lead') && !document.querySelector('.grouper-result.is-stale')", box = "document.querySelector('input[data-symbol=\"17.18\"]')";
      const copy = "document.querySelector('#result-head .result-copy button')", said = "document.querySelector('#result-head .result-copy [role=status]').textContent";
      const message = "document.querySelector('#result-head .result-copy [role=status]')";
      const readable = async where => assert.deepEqual(await evaluate(`(() => {
        const text = ${message}.firstChild, broken = [];
        for (const word of text.data.matchAll(/\\S+/g)) {
          const range = document.createRange(); range.setStart(text, word.index); range.setEnd(text, word.index + word[0].length);
          if (range.getClientRects().length !== 1) broken.push(word[0]);
        }
        let opacity = 1;
        for (let node = ${message}; node; node = node.parentElement) opacity *= getComputedStyle(node).opacity;
        return [broken, opacity];
      })()`), [[], 1], `whole words at full strength ${where}`);
      const set = (selector, text) => evaluate(`(() => { const input = document.querySelector(${jsLiteral(selector)}); input.value = ${jsLiteral(text)}; input.dispatchEvent(new Event("input", { bubbles: true })); input.dispatchEvent(new Event("change", { bubbles: true })); })()`);
      const saidToCount = () => evaluate("[[...document.querySelectorAll('#group-answer > p')].map(node => node.textContent).find(text => text.startsWith('Kolejność')), ...[...document.querySelectorAll('.verdict-group')].map(card => card.querySelector('.verdict-points .group-help').textContent)]");
      const bare = ["Kolejność według punktów bez modyfikatorów.", "bez modyfikatorów", "bez modyfikatorów"];
      const fill = async () => {
        await open("/gruper");
        await wait("!document.getElementById('group-fields').disabled");
        assert.equal(await evaluate(copy), null, "nothing to copy before a result");
        for (const [selector, text] of [["#admitted", "01.12.2026"], ["#discharged", "05.12.2026"], ["#age", "54"], ["#wards input[role=combobox]", "4500"], ["#principal input", "K40.9"]]) await set(selector, text);
        await wait(current);
        assert.deepEqual(await saidToCount(), bare, "with nothing ticked no points claim a modifier");
        await evaluate(`${box}.click()`);
        await wait(`${current} && ${box}.checked && document.querySelector('.lead-basis').textContent === "z potwierdzonymi modyfikatorami"`);
        assert.deepEqual(await saidToCount(), ["Kolejność według punktów z potwierdzonymi modyfikatorami.", "z potwierdzonymi modyfikatorami", "bez modyfikatorów"], "a tick claims a modifier only for the group that counts it");
      };
      const wanted = [
        `Grupa JGP: F72 ${title}`,
        "Punkty: 4 123,50 pkt, z potwierdzonymi modyfikatorami; bazowe 4 067 pkt",
        "Zastosowano: modyfikator 17.18",
        "Uwaga do punktów.",
        "Katalog 1a, produkt 5.51.01.0006072",
        "2 grupy spełniają warunki; wybór należy do świadczeniodawcy.",
        "Inne możliwe grupy: F73 Inne operacje przepuklin (3 000 pkt)",
        "",
        "Dlaczego ta grupa:",
        "- spełniony: Wszystkie poniższe warunki",
        "  - spełniony: Procedura z listy F72 (w przypadku: 53.04)",
        "  - spełniony: Co najmniej jeden z poniższych warunków",
        "    - spełniony: Wiek ≥ 18 r.ż. (w przypadku: 54 lata)",
        "    - niespełniony: Tryb wypisu 9 (w przypadku: brak danych)",
        "",
        "Dzień świadczenia: 05.12.2026",
        "Według zarządzenia NFZ 102/2026. Nowsze mogą to zmienić.",
        "Wynik referencyjny, nie decyzja NFZ.",
        "minoshealth.pl/gruper",
      ].join("\n");
      for (const [name, width, height] of WIDTHS) {
        await size(width, height);
        await fill();
        assert.equal(await evaluate(`${copy}.textContent`), "Kopiuj wynik");
        assert.ok(await evaluate(`${copy}.getBoundingClientRect().height >= 44`));
        await fits(`with a result at ${width}`);
        const before = await evaluate("[window.asked.length, document.querySelector('#group-answer').getBoundingClientRect().top - document.querySelector('#result-head').getBoundingClientRect().top]");
        await evaluate(`navigator.clipboard.writeText("before").then(() => { ${copy}.focus(); ${copy}.scrollIntoView({ block: "center" }); })`);
        await key("Enter");
        await wait(`${said} === "Skopiowano"`);
        assert.equal(await evaluate("navigator.clipboard.readText()"), wanted, `copied at ${width}`);
        assert.deepEqual(await evaluate("[window.asked.length, document.querySelector('#group-answer').getBoundingClientRect().top - document.querySelector('#result-head').getBoundingClientRect().top]"), before, "nothing is sent and nothing moves");
        assert.equal(await evaluate(`document.activeElement === ${copy}`), true, "focus stays");
        await readable(`after a copy at ${width}`);
        await shot(`copy-${name}`);
        await wait(`${said} === ""`);
        await evaluate(`navigator.clipboard.writeText = () => { delete navigator.clipboard.writeText; return Promise.reject(new Error("denied")); }; ${copy}.click()`);
        await wait(`${said} === "Nie udało się skopiować."`);
        await fits(`with a refused copy at ${width}`);
        await readable(`after a failed copy at ${width}`);
        await key("Enter");
        await wait(`${said} === "Skopiowano"`);
        await set("#age", "");
        await wait("document.querySelector('.grouper-result.is-stale')");
        await evaluate(`navigator.clipboard.writeText("before").then(() => ${copy}.click())`);
        await wait(`${said} === "Nie skopiowano, wynik nieaktualny."`);
        assert.equal(await evaluate("navigator.clipboard.readText()"), "before", "an outdated result is never copied");
        await wait("getComputedStyle(document.querySelector('.result-lead .lead-rows')).opacity === '0.5'");
        await new Promise(resolve => setTimeout(resolve, 3200));
        assert.equal(await evaluate(said), "Nie skopiowano, wynik nieaktualny.", "an earlier copy does not clear the refusal");
        await readable(`after an outdated copy at ${width}`);
        await shot(`copy-outdated-${name}`);
        await set("#age", "54");
        await wait("!document.querySelector('.grouper-result.is-stale')");
        assert.equal(await evaluate(said), "", "the refusal goes when the result is current again");
      }
      await evaluate("window.refused = true");
      await set("#age", "53");
      await wait(`${current} && !${box}`);
      assert.deepEqual([await evaluate("document.querySelector('.lead-basis').textContent"), ...await saidToCount()], ["bez modyfikatorów", ...bare], "a ticked modifier the next answer rejects is no longer claimed");
      await evaluate(`${copy}.click()`);
      await wait(`${said} === "Skopiowano"`);
      const dropped = await evaluate("navigator.clipboard.readText()");
      assert.match(dropped, /\nPunkty: 4 123,50 pkt, bez modyfikatorów; bazowe 4 067 pkt\n/);
      assert.ok(!dropped.includes("potwierdzonymi") && !dropped.includes("Zastosowano"), "nor in the copied result");
      await evaluate("window.refused = false");
      await evaluate(`window.reply.groups[0].final_points.modifiers = []; window.reply.groups[1].final_points.modifiers = [{ symbol: "M5", outcome: "possible", source_citation: "", would_add_hundredths: 1 }]; true`);
      await set("#age", "52");
      const lower = "document.querySelector('input[data-symbol=\"M5\"]')";
      await wait(`${current} && ${lower}`);
      await evaluate(`${lower}.click()`);
      await wait(`${current} && ${lower}.checked`);
      assert.deepEqual(await saidToCount(), ["Kolejność według punktów z potwierdzonymi modyfikatorami.", "bez modyfikatorów", "z potwierdzonymi modyfikatorami"], "a lower group that counts a modifier is named above the cards");
      const own = "document.querySelector('.verdict-group[data-group=F72] input[data-own]')";
      await evaluate(`${own}.value = "1,2"; ${own}.dispatchEvent(new Event("input", { bubbles: true })); window.kept = window.reply; true`);
      assert.match(await evaluate("document.querySelector('.lead-row').textContent"), /Twój współczynnik 1,2$|Twój współczynnik 1,2Twój/);
      await evaluate(`window.reply = ${JSON.stringify({ ...answer([group("F73", "Inne operacje przepuklin", 300000, { roots: [1, 2], routing_trace: { reason: "routing_allowed" }, explanations: ["Ścieżka zabiegowa."], final_points: null, trace: [rule(1, "procedure_presence", "met", { selector: { list_labels: ["F73"] } }), rule(2, "diagnosis_presence", "undetermined", { selector: { list_labels: ["Lista Ogólna"] }, explanation: "Brak daty." })] })]), sources: { catalog_knowledge_as_of: "2026-10-13", order_number: null } })}; true`);
      await set("#age", "55");
      await wait("document.querySelector('.result-lead .group-code').textContent === 'F73' && !document.querySelector('.grouper-result.is-stale')");
      await evaluate(`${copy}.click()`);
      await wait(`${said} === "Skopiowano"`);
      const sole = await evaluate("navigator.clipboard.readText()");
      assert.ok(!sole.includes("zarządzeni"), "an answer that names no order copies no note about one");
      assert.match(sole, /^Grupa JGP: F73 Inne operacje przepuklin\nPunkty: 3 000 pkt, punkty bazowe\nKatalog 1a, produkt 5\.51\.01\.0006072\nJedyna grupa, której obsługiwane warunki są spełnione\.\n\nDlaczego ta grupa:\n- spełniony: Jedna z alternatyw w źródle\n  - spełniony: Procedura z listy F73\n  - nierozstrzygnięty: Rozpoznanie z listy ogólnej \(Brak daty\.\)\nŚcieżka grupowania: Ścieżka zabiegowa\.\n\nDzień/);
      assert.ok(!sole.includes("współczynnik") && !(await evaluate("document.getElementById('group-result').innerText")).includes("Twój współczynnik"), "the value of a group that no longer fits is not counted, copied or offered");
      await evaluate("window.reply = window.kept; true");
      await set("#age", "62");
      await wait(`${own} && !document.querySelector('.grouper-result.is-stale')`);
      assert.deepEqual(await evaluate(`[${own}.value, document.querySelector('.own-offer').textContent]`), ["1,2", "Użyj 1,2 także dla F73"], "it returns with its group");
      const unnamed = (node, labels) => rule(node, "diagnosis_presence", "met", { parameters: { role: "secondary" }, selector: { list_labels: labels }, matched_codes: ["G53.0"] });
      await evaluate(`window.reply = ${JSON.stringify(answer([group("A56", "Nazwa", 300000, { final_points: null, roots: [1], trace: [rule(1, "all", "met", { parameters: { children: [2, 3] } }), unnamed(2, [""]), unnamed(3, ["H8", ""])] })]))}; true`);
      await set("#age", "56");
      await wait("document.querySelector('.result-lead .group-code').textContent === 'A56' && !document.querySelector('.grouper-result.is-stale')");
      await evaluate(`${copy}.click()`);
      await wait(`${said} === "Skopiowano"`);
      const nameless = "Rozpoznanie współistniejące z listy źródłowej";
      assert.deepEqual(await evaluate("Array.from(document.querySelectorAll('.result-lead ~ * .rule-text, #group-result .rule-text')).map(node => node.textContent).filter(text => text.startsWith('Rozpoznanie')).slice(0, 2)"), [nameless, nameless], "one list without a name leaves the condition without any list name");
      assert.ok((await evaluate("navigator.clipboard.readText()")).includes(`  - spełniony: ${nameless} (w przypadku: G53.0)\n  - spełniony: ${nameless} (w przypadku: G53.0)\n`), "the copied reasons are the painted ones");
      const ward = text => ({ warnings: [{ code: "ward_scope_not_listed", wards: [], message: text }] }), plain = { final_points: null };
      await evaluate(`window.reply = ${JSON.stringify({ ...answer([group("H22", "Pierwsza", 200000, { ...plain, ...ward("Brak zakresu 1.") }), group("H23", "Druga", 100000, { ...plain, ...ward("Brak zakresu 2.") }), group("H83", "Trzecia", 90000, plain), group("H24", "Nierozstrzygnięta", 1, { ...plain, ...ward("Brak zakresu 3."), status: "undetermined" }), group("H25", "Niespełniona", 1, { ...plain, ...ward("Brak zakresu 4."), status: "invalid" })]), tariff_status: "unbound", tariff_notice: "Brak modyfikatorów." })}; window.reply.ranking.length = 3; true`);
      await set("#age", "58");
      await wait("document.querySelector('.result-lead .group-code').textContent === 'H22' && !document.querySelector('.grouper-result.is-stale')");
      assert.deepEqual(await evaluate("Array.from(document.querySelectorAll('#group-result .group-notice, #group-result .candidate-notice')).map(node => [(node.closest('[data-group]') || { dataset: { group: 'lead' } }).dataset.group, node.textContent, getComputedStyle(node).borderLeftWidth !== '0px' || getComputedStyle(node).backgroundColor !== 'rgba(0, 0, 0, 0)'])"), [["lead", "Brak modyfikatorów.", true], ["H22", "Brak zakresu 1.", true], ["H23", "Brak zakresu 2.", true], ["H24", "Brak zakresu 3.", false]], "each warning stands next to its group, boxed only where the group qualifies, none where conditions fail");
      await evaluate("document.querySelector('.other-candidates').open = true");
      for (const [name, width, height] of WIDTHS) { await size(width, height); await fits(`with notices at ${width}`); await shot(`notices-${name}`); }
      assert.equal(await evaluate("document.getElementById('peek-text').textContent"), "H22 · 2\u00a0000\u00a0pkt, bazowe");
      await evaluate(`${copy}.click()`);
      await wait(`${said} === "Skopiowano"`);
      const noticed = await evaluate("navigator.clipboard.readText()");
      assert.match(noticed, /^Grupa JGP: H22 Pierwsza\nPunkty: 2 000 pkt, punkty bazowe\nBrak modyfikatorów\.\nBrak zakresu 1\.\nKatalog[^]*\nH23: Brak zakresu 2\.\n\nDlaczego/);
      assert.ok(!noticed.includes("Według zarządzenia NFZ"), "the tariff notice names the order, so the copy does not repeat it");
      await evaluate(`window.reply = ${JSON.stringify({ ...answer([group("HK14", "Najdłuższy tekst paska", 1234567, plain)]), tariff_status: "unbound", tariff_notice: "Brak modyfikatorów." })}; true`);
      await set("#age", "61");
      await wait("document.querySelector('.result-lead .group-code').textContent === 'HK14' && !document.querySelector('.grouper-result.is-stale')");
      for (const root of ["", "20px"]) {
        await evaluate(`document.documentElement.style.fontSize = ${jsLiteral(root)}`);
        for (const width of [320, 360, 375, 390]) {
          await size(width, 640);
          assert.deepEqual(await evaluate("(() => { const text = document.getElementById('peek-text'), bar = document.getElementById('result-peek'); return [bar.checkVisibility(), text.scrollWidth <= text.clientWidth, text.scrollHeight <= text.clientHeight, bar.offsetHeight <= parseFloat(getComputedStyle(document.documentElement).scrollPaddingBottom)]; })()"), [true, true, true, true], `the whole phone bar text shows and the bar stays within the scroll padding at ${width} ${root}`);
          if (width === 320 || width === 390) assert.equal(await evaluate("innerWidth"), width, `the page is no wider than the screen at ${width} ${root}`);
          await shot(`peek-${width}-${root || "16px"}`);
        }
      }
      await evaluate("document.documentElement.style.fontSize = ''");
      await size(1280, 800);
      await evaluate(`window.reply = ${JSON.stringify({ ...answer([group("H26", "Jedyna", 100000, { ...plain, ...ward("Brak zakresu 5.") })]), tariff_status: "unbound", tariff_notice: "Brak modyfikatorów." })}; true`);
      await set("#age", "60");
      await wait("document.querySelector('.result-lead .group-code').textContent === 'H26' && !document.querySelector('.grouper-result.is-stale')");
      assert.deepEqual(await evaluate("Array.from(document.querySelectorAll('#group-result .group-notice')).map(node => [Boolean(node.closest('.result-lead')), node.textContent])"), [[true, "Brak modyfikatorów."], [true, "Brak zakresu 5."]], "a sole group's warning stands once, next to the points");
      await evaluate(`window.reply = ${JSON.stringify(answer([group("F74", "Bez warunków w źródle", 100000)]))}; true`);
      await set("#age", "57");
      await wait("document.querySelector('.result-lead .group-code').textContent === 'F74' && !document.querySelector('.grouper-result.is-stale')");
      await evaluate(`${copy}.click()`);
      await wait(`${said} === "Skopiowano"`);
      assert.match(await evaluate("navigator.clipboard.readText()"), /Dlaczego ta grupa:\nBrak warunków do oceny w źródle\.\n\nDzień/);
      await evaluate(`window.reply = ${JSON.stringify(answer([]))}; true`);
      await set("#age", "56");
      await wait("document.querySelector('.result-lead.is-empty')");
      assert.equal(await evaluate(copy), null, "no group, nothing to copy");
      assert.equal(await evaluate("document.querySelector('#group-result .group-notice')"), null, "bound modifiers, no notice");
      await evaluate(`window.reply = ${JSON.stringify({ ...answer([]), tariff_status: "unbound", tariff_notice: "Brak modyfikatorów." })}; true`);
      await set("#age", "63");
      await wait("document.querySelector('#group-result .group-notice') && !document.querySelector('.grouper-result.is-stale')");
      assert.deepEqual(await evaluate("Array.from(document.querySelectorAll('#group-result .group-notice')).map(node => node.textContent)"), ["Brak modyfikatorów."], "without any candidate the notice still shows");
      await evaluate(`window.reply = ${JSON.stringify({ ...answer([group("H24", "Nierozstrzygnięta", 1, { ...plain, status: "undetermined" })]), ranking: [], tariff_status: "unbound", tariff_notice: "Brak modyfikatorów." })}; true`);
      await set("#age", "59");
      await wait("document.querySelector('.result-lead.is-empty') && document.querySelector('.other-candidates') && !document.querySelector('.grouper-result.is-stale')");
      assert.deepEqual(await evaluate("Array.from(document.querySelectorAll('#group-result .group-notice')).map(node => node.textContent)"), ["Brak modyfikatorów."], "without a qualifying group the notice stays above the candidates");
      await send("Emulation.setFocusEmulationEnabled", { enabled: false });
      await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
    },
    async "narrow screen"() {
      const group = (code, points) => ({ catalog: "1a", group: code, title: "Operacje przepuklin jamy brzusznej z wszczepem, w tym wewnątrzbrzuszne i rewizyjne", status: "valid", conditions: "met", catalog_row: 208, product_code: "5.51.01.0006072", base_points: { total_hundredths: points, base_hundredths: points, standard_hundredths: null, reason: "standard_value", measure: "hospitalization", explanation: "Standardowa wartość katalogowa." }, final_points: null, trace: [], roots: [], routing_trace: null, reasons: [], explanations: [] });
      const groups = [group("F72", 98765432), group("F73", 406700), group("F83", 300000), group("F84", 200000), group("F85", 100000)];
      groups.forEach(item => Object.assign(item.base_points, { reason: "short_stay_value", measure: "same_day_discharge", standard_hundredths: 99999999 }));
      const answer = { schema: "minos.grouping.v1", schema_version: 1, status: "evaluated", tariff_status: "bound", service_date: "2026-12-05", groups, ranking: groups.map(({ catalog, group }) => ({ catalog, group })), near_misses: [], not_evaluated: [], limitations: [], preparation: { products: [], procedures: [], trace: [], ward_adjusted_days: 4 }, disclaimer: "Wynik referencyjny, nie decyzja NFZ.", sources: { catalog_knowledge_as_of: "2026-10-13", order_number: "102/2026" }, dataset_id: "x", database_sha256: "x" };
      const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
        const real = window.fetch, json = value => new Response(JSON.stringify(value));
        window.fetch = async (address, options) => {
          if (address === "/api/v1/grouping/dictionaries") return json({ specialties: { entries: [] }, discharge_modes: { entries: [] }, wards: [] });
          if (address === "/api/v1/group") return json(${JSON.stringify(answer)});
          if (address !== "/api/v1/releases") return real(address, options);
          return json({ ...await (await real(address, options)).json(), grouping: { available: true } });
        };
      })()` });
      const root = value => evaluate(`document.documentElement.style.fontSize = ${jsLiteral(value)}`);
      // Why: phone emulation widens innerWidth with the content, so fits() cannot see a page wider than the screen.
      const pageWidth = () => evaluate("[innerWidth, document.documentElement.scrollWidth]");
      const header = "['.brand', '.find-toggle', '.menu-toggle'].map(name => document.querySelector(name)).every(node => { const box = node.getBoundingClientRect(); return box.width >= 43.5 && box.left >= 0 && box.right <= document.documentElement.clientWidth; })";
      // Why: a clipping ancestor leaves every box in place, so only a hit test shows the cut; scrollIntoView would scroll it back into view.
      const uncut = `(node => {
        window.scrollBy(0, node.getBoundingClientRect().top - innerHeight / 2);
        const range = document.createRange();
        range.selectNodeContents(node);
        return [...range.getClientRects()].every(line => [line.left + 1, line.right - 1].every(x => [line.top + 1, line.bottom - 1].every(y => node.contains(document.elementFromPoint(x, y)))));
      })`;
      for (const width of [320, 360, 375, 390]) {
        for (const rootSize of ["", "20px"]) {
          const where = `at ${width} ${rootSize || "16px"}`;
          await size(width, 800);
          await open("/gruper");
          await wait("!document.getElementById('group-fields').disabled");
          await root(rootSize);
          for (const [selector, text] of [["#admitted", "01.12.2026"], ["#discharged", "05.12.2026"], ["#age", "54"], ["#wards input[role=combobox]", "4500"], ["#principal input", "K40.9"]]) {
            await evaluate(`(() => { const input = document.querySelector(${jsLiteral(selector)}); input.value = ${jsLiteral(text)}; input.dispatchEvent(new Event("input", { bubbles: true })); input.dispatchEvent(new Event("change", { bubbles: true })); })()`);
          }
          await wait("document.querySelectorAll('.verdict-group').length === 5 && !document.querySelector('.grouper-result.is-stale')");
          assert.deepEqual(await pageWidth(), [width, width], `a result with five valid groups is no wider than the screen ${where}`);
          await evaluate(`(() => { const own = document.querySelector("input[data-own]"); own.value = "1,9999"; own.dispatchEvent(new Event("input", { bubbles: true })); document.querySelector(".own-offer button").click(); })()`);
          assert.deepEqual(await evaluate("[document.querySelector('.lead-points').textContent.replace(/\\u00a0/g, ' '), document.querySelector('.own-offer').textContent, [...document.querySelectorAll('.lead-basis')].filter(node => node.textContent.includes('współczynnik 1,9999; pełna')).length]"), ["1 975 209,87 pktkrótki pobyt (wypis w dniu przyjęcia), 987 654,32 pkt z katalogu × Twój współczynnik 1,9999; pełna wartość 999 999,99 pkt", "Wpisano 1,9999 także dla pozostałych grup.", 5], `the longest numbers carry the value to every group ${where}`);
          assert.deepEqual(await pageWidth(), [width, width], `nor with the longest numbers ${where}`);
          assert.ok(await evaluate("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => { const padding = getComputedStyle(document.documentElement).scrollPaddingBottom, root = parseFloat(getComputedStyle(document.documentElement).fontSize), probe = document.createElement('div'); probe.style.cssText = `position:absolute;height:${padding}`; document.body.append(probe); const room = probe.offsetHeight, bar = document.getElementById('result-peek').offsetHeight; probe.remove(); done(room === Math.max(bar, 5.5 * root)); })))"), `the scroll padding is as high as the longest phone bar and no higher ${where}`);
          assert.ok(await evaluate("[...document.querySelectorAll('.lead-row .lead-title')].every(node => Math.round(node.offsetHeight / parseFloat(getComputedStyle(node).lineHeight)) === 2)"), `a long group name takes two lines in the summary ${where}`);
          assert.equal(await evaluate(`[...document.querySelectorAll(".lead-row strong, .lead-row .lead-basis, .lead-note, .verdict-points strong, .verdict-points .group-help, .own-passed")].every(${uncut})`), true, `every number and its basis show whole ${where}`);
          await evaluate("document.querySelector('.verdict-group').scrollIntoView({ block: 'center' })");
          await shot(`narrow-result-${width}-${rootSize || "16px"}`);
          await evaluate("window.scrollTo(0, 0)");
          assert.equal(await evaluate(header), true, `the header controls stay on the screen at full touch size ${where}`);
          assert.equal(await evaluate(`[...document.querySelectorAll(".brand-name, .menu-label")].filter(node => node.getBoundingClientRect().width > 1).every(${uncut})`), true, `the header words show whole ${where}`);
          if (!rootSize) assert.deepEqual(await evaluate("[document.querySelector('.menu-label').getBoundingClientRect().width > 1, document.querySelector('.brand-name').getBoundingClientRect().height < 1.5 * parseFloat(getComputedStyle(document.querySelector('.brand-name')).lineHeight)]"), [width > 352, true], `the header looks as before at the default text size ${where}`);
          await evaluate("document.querySelector('.menu summary').click()");
          assert.equal(await evaluate("(() => { const box = document.querySelector('.menu-nav').getBoundingClientRect(); return box.width > 0 && box.left >= 0 && box.right <= document.documentElement.clientWidth; })()"), true, `the open menu stays on the screen ${where}`);
          await shot(`narrow-menu-${width}-${rootSize || "16px"}`);
        }
      }
      await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
    },
    async "page width"() {
      await open("/jgp");
      const scope = await evaluate("document.querySelector('.jgp-scopes a[href*=\"/zakres/\"]').getAttribute('href')");
      const day = scope.split("/zakres/")[0];
      const long = "Cystoureteroskopia wewnątrzprześwitowa radioimmunoterapia";
      const beside = "Pierwotna wymiana stawu";
      // Why: phone emulation widens innerWidth with the content, so fits() cannot see a page wider than the screen.
      const pageWidth = () => evaluate("[innerWidth, document.documentElement.scrollWidth]");
      const name = (selector, text) => evaluate(`document.querySelectorAll(${jsLiteral(selector)}).forEach(node => { node.textContent = ${jsLiteral(text)}; })`);
      const whole = selector => evaluate(`[...document.querySelectorAll(${jsLiteral(selector)})].flatMap(node => {
        const words = [];
        const texts = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
        for (let text; (text = texts.nextNode());) for (const word of text.data.matchAll(/[\\p{L}\\p{N}\\u00a0.]+/gu)) {
          const range = document.createRange();
          range.setStart(text, word.index); range.setEnd(text, word.index + word[0].length);
          if (new Set([...range.getClientRects()].map(line => Math.round(line.top))).size > 1) words.push(word[0]);
        }
        return words;
      })`);
      const starts = selector => evaluate(`new Set([...document.querySelectorAll(${jsLiteral(selector)})].map(node => Math.round(node.getBoundingClientRect().left))).size`);
      const unbroken = "Pneumonoultramicroscopicsilicovolcanoconiosis".repeat(2);
      const below = (row, chip, label) => evaluate(`[...new Set([...document.querySelectorAll(${jsLiteral(row)})].filter(node => node.checkVisibility() && node.querySelector(${jsLiteral(chip)}) && node.querySelector(${jsLiteral(label)})).map(node => node.querySelector(${jsLiteral(label)}).getBoundingClientRect().top >= node.querySelector(${jsLiteral(chip)}).getBoundingClientRect().bottom))]`);
      const table = `<div class="fold-body jgp-statistics"><div class="table-scroll"><table class="jgp-statistics-levels"><caption>Według poziomu szpitala (PSZ), od 11.2024 do 10.2025 (12 mies.)</caption><thead><tr><th>Poziom</th><th>Hospitalizacje</th><th>Punkty (pkt)</th></tr></thead><tbody><tr><td>SZPITAL PULMONOLOGICZNY</td><td>38\u00a0144</td><td>301\u00a0002\u00a0962</td></tr></tbody></table></div><div class="table-scroll"><table class="jgp-statistics-months"><thead><tr><th>Miesiąc</th><th>Hospitalizacje</th><th>Punkty (pkt)</th><th>Raport</th></tr></thead><tbody><tr><td>10.2026</td><td>7\u00a0983</td><td>66\u00a0528\u00a0248</td><td>10.2026 (dane wstępne)</td></tr></tbody></table></div></div>`;
      const nested = `<div class="fold-body" id="nested"><ul class="code-list"><li class="code-block"><span class="result-label">Nowotwory</span><ul class="code-list"><li class="code-block"><span class="result-label">Nowotwory krwi</span><ul class="code-list"><li><a class="code-link" href="/"><span class="code-chip">2A20</span> <span class="result-label">Nowotwory mieloproliferacyjne przewlekłe</span></a></li><li><a class="code-link" href="/"><span class="code-chip">2A21.0Z</span> <span class="result-label">Nowe guzy</span></a></li></ul></li></ul></li></ul></div>`;
      const cues = async where => {
        const boxes = await evaluate("[...document.querySelectorAll('.table-scroll')].flatMap((box, at) => box.checkVisibility() && box.scrollWidth > box.clientWidth ? [at] : [])");
        assert.ok(boxes.length > 0, `a table scrolls: ${where}`);
        for (const at of boxes) {
          const strip = async (side, scrolled) => {
            const clip = await evaluate(`(() => {
              const box = document.querySelectorAll('.table-scroll')[${at}];
              box.firstElementChild.style.visibility = "hidden";
              box.scrollLeft = ${scrolled ? "box.scrollWidth" : 0};
              const { left, right, top } = box.getBoundingClientRect();
              return { x: Math.round({ left, middle: (left + right) / 2, right: right - 4 }["${side}"] + scrollX), y: Math.round(top + scrollY + 20), width: 4, height: 4, scale: 1 };
            })()`);
            return (await send("Page.captureScreenshot", { format: "png", clip, captureBeyondViewport: true })).data;
          };
          const plain = await strip("middle", false);
          assert.equal(await strip("left", false), plain, `no shadow at the start of table ${at}: ${where}`);
          assert.notEqual(await strip("right", false), plain, `a shadow shows that table ${at} goes on: ${where}`);
          assert.equal(await strip("right", true), plain, `no shadow at the end of table ${at}: ${where}`);
          assert.notEqual(await strip("left", true), plain, `a shadow shows where table ${at} came from: ${where}`);
          await evaluate(`(() => { const box = document.querySelectorAll('.table-scroll')[${at}]; box.scrollLeft = 0; box.firstElementChild.style.visibility = ""; })()`);
        }
      };
      const pages = {
        "/": {},
        "/slowniki": {},
        "/slowniki/icd-10": { labels: ".tree-label", rows: [".tree-text", ".code-chip", ".tree-label"], stacked: 340, widths: [320, 340, 360, 390] },
        "/slowniki/icd-9": { labels: ".tree-label", rows: [".tree-text", ".code-chip", ".tree-label"], stacked: 340, widths: [320, 340, 360, 390] },
        "/slowniki/icd-9/AA": { labels: ".code-link .result-label", rows: [".code-link", ".code-chip", ".result-label"], widest: 320 },
        "/slowniki/icd-9/88": { into: ".answer-main", extra: nested, titled: true },
        "/jgp": { labels: ".jgp-name", dated: true },
        [scope]: { chosen: true },
        "/jgp/H21": { into: ".answer-main", extra: table, dated: true, titled: true },
        [`${day}/listy/1a/1/1`]: { source: ".jgp-source-list li > span:not(.code-chip, .badge, .jgp-rows)", widths: [320, 340, 360, 390, 768] },
        "/zrodla": { widths: [320, 344, 355, 360, 390] },
        "/regulamin": {},
        "/polityka-prywatnosci": {},
        "/dla-agentow": {},
        "/gruper": { dated: true },
      };
      for (const [route, { labels, rows, into, extra, source, dated, titled, chosen, widest = 390, stacked = 0, widths = [320, 360, 390] }] of Object.entries(pages)) {
        await size(320, 800);
        await open(route);
        if (labels) await wait(`document.querySelector(${jsLiteral(labels)})`);
        if (route === "/zrodla") await wait("document.querySelector('.graph .node-name')");
        await evaluate("document.querySelectorAll('main details').forEach(node => { node.open = true; })");
        if (extra) await evaluate(`document.querySelector(${jsLiteral(into)}).insertAdjacentHTML("beforeend", ${jsLiteral(extra)})`);
        for (const width of widths) {
          await size(width, 800, width < 800);
          for (const rootSize of ["", "20px"]) {
            const where = `${route} at ${width} ${rootSize || "16px"}`;
            await evaluate(`document.documentElement.style.fontSize = ${jsLiteral(rootSize)}`);
            if (labels) await name(labels, long);
            assert.deepEqual(await pageWidth(), [width, width], `no wider than the screen: ${where}`);
            if (rows) {
              await name(labels, beside);
              assert.deepEqual(await below(...rows), [width <= (rootSize ? widest : stacked)], `a code stands above its name only without room beside it: ${where}`);
            }
            if (stacked) {
              if (!rootSize) {
                await name(labels, "Kryptosporydioza immunologiczna");
                assert.deepEqual(await whole(labels), [], `names in the tree keep words whole: ${where}`);
              }
              await name(labels, unbroken);
              assert.deepEqual(await pageWidth(), [width, width], `an endless name in the tree breaks: ${where}`);
            }
            if (titled) {
              const title = await evaluate("document.querySelector('.answer-title h1').textContent");
              await name(".answer-title h1", unbroken);
              assert.deepEqual(await pageWidth(), [width, width], `an endless title breaks: ${where}`);
              await name(".answer-title h1", title);
            }
            if (chosen) {
              await name("#jgp-scope-value", "neonatologia/neonatologia-drugi p.ref./neonatologia-trzeci p. ref.");
              assert.deepEqual(await pageWidth(), [width, width], `the chosen scope wraps: ${where}`);
            }
            if (route === "/jgp") assert.equal(await evaluate("[...document.querySelectorAll('.jgp-row')].filter(row => row.checkVisibility()).every(row => { const [chip, label, points] = ['.code-chip', '.jgp-name', '.jgp-points, .jgp-absent'].map(part => row.querySelector(part).getBoundingClientRect()); return points.top < chip.bottom || (chip.bottom <= label.top && label.bottom <= points.top); })"), true, `points without room beside the code stand below the name: ${where}`);
            if (route === "/") assert.deepEqual(await whole(".start-link"), [], `the shortcuts keep words whole: ${where}`);
            if (route === "/zrodla") {
              assert.deepEqual(await evaluate("[...document.querySelectorAll('.graph-node')].filter(node => node.checkVisibility()).flatMap(node => [...node.querySelectorAll('.node-name, .node-status')].filter(label => { const range = document.createRange(); range.selectNodeContents(label.lastChild); return [...range.getClientRects()].some(line => line.right > node.getBoundingClientRect().right); }).map(label => label.textContent))"), [], `no label leaves its box: ${where}`);
              if (!rootSize) assert.equal(await evaluate("parseFloat(getComputedStyle(document.querySelector('.node-name')).fontSize) > 12"), true, `the default text size keeps the steps as large as before: ${where}`);
              assert.deepEqual(await whole(".node-name, .node-status"), [], `every step keeps its name and status whole: ${where}`);
              if (rootSize) assert.equal(await evaluate("[['.node-status:not(.is-path)', 14.9], ['.node-status.is-path', 11.9]].every(([label, least]) => parseFloat(getComputedStyle(document.querySelector(label)).fontSize) > least)"), true, `larger text enlarges the labels of the graph: ${where}`);
            }
            if (route === "/dla-agentow") assert.deepEqual(await whole(".mcp-table th"), [], `the headings of the tool tables keep words whole: ${where}`);
            if (route === "/dla-agentow" && width === 320 && rootSize) {
              assert.equal(await evaluate("[...document.querySelectorAll('.table-scroll')].every(node => node.tabIndex === 0 && node.getAttribute('role') === 'region' && node.getAttribute('aria-label'))"), true, `every table box takes the focus and has a name: ${where}`);
              await cues(where);
            }
            if (extra === nested) {
              assert.deepEqual(await whole("#nested .result-label"), [], `names in a nested code list stay whole: ${where}`);
              assert.equal(await evaluate("(() => { const [chip, label] = document.querySelector('#nested li:last-child > .code-link').children; return label.getBoundingClientRect().top >= chip.getBoundingClientRect().bottom; })()"), Boolean(rootSize), `a short nested name stands beside its code where there is room: ${where}`);
              if (width === 390 && !rootSize) {
                assert.equal(await starts("#nested .code-link .result-label"), 1, `nested names start at one edge: ${where}`);
                assert.equal(await evaluate("[...document.querySelectorAll('#nested .code-link')].every(({ children: [chip, label] }) => label.getBoundingClientRect().left - chip.getBoundingClientRect().right > 5)"), true, `a gap parts a nested code from its name: ${where}`);
              }
              await name("#nested li:last-child > .code-link .result-label", unbroken);
              assert.deepEqual(await pageWidth(), [width, width], `an endless nested name breaks: ${where}`);
              await name("#nested li:last-child > .code-link .result-label", "Nowe guzy");
            }
            if (dated) {
              await evaluate("document.querySelector('.picker-button').click()");
              await wait("document.querySelector('.picker')?.checkVisibility()");
              assert.deepEqual(await pageWidth(), [width, width], `the open calendar fits the screen: ${where}`);
              assert.equal(await evaluate("(() => { const box = document.querySelector('.picker').getBoundingClientRect(); return box.left >= 0 && box.right <= innerWidth && [...document.querySelectorAll('.picker button')].every(node => { const { left, right } = node.getBoundingClientRect(); return left >= box.left && right <= box.right; }); })()"), true, `every day and both arrows of the calendar are on the screen: ${where}`);
              if (!rootSize) assert.equal(await evaluate("document.querySelector('.picker').offsetWidth"), 300, `the default text size keeps the calendar as wide as before: ${where}`);
              await key("Escape");
              await wait("!document.querySelector('.picker')?.checkVisibility()");
            }
            if (extra === table) {
              if (width === 320 && rootSize) await cues(where);
              assert.equal(await evaluate("(() => { const range = document.createRange(); range.selectNodeContents(document.querySelector('.jgp-statistics-levels caption')); return range.getBoundingClientRect().right <= document.querySelector('.jgp-statistics-levels').parentElement.getBoundingClientRect().right; })()"), true, `the caption of the hospital levels stays in view: ${where}`);
              assert.deepEqual(await whole(".jgp-statistics-levels th, .jgp-statistics-months th"), [], `the headings of the statistics stay whole: ${where}`);
              assert.deepEqual(await whole(".jgp-statistics td"), [], `numbers, dates and hospital levels of the statistics stay whole: ${where}`);
              if (!rootSize && width >= 360) assert.equal(await evaluate("[...document.querySelectorAll('.jgp-statistics-levels')].every(({ parentElement: box }) => box.scrollWidth <= box.clientWidth)"), true, `the hospital levels show every column: ${where}`);
            }
            if (source) {
              await name(source, "Przeszczep kostny");
              assert.deepEqual(await evaluate("[...new Set([...document.querySelectorAll('.jgp-source-list li')].map(row => row.querySelector('.jgp-rows').getBoundingClientRect().top < row.querySelector('.code-chip').getBoundingClientRect().bottom))]"), [true], `the row number stays on the line of the code: ${where}`);
              const atRight = () => evaluate("[...document.querySelectorAll('.jgp-source-list li')].every(row => Math.abs(row.querySelector('.jgp-rows').getBoundingClientRect().right - row.getBoundingClientRect().right) < 1)");
              assert.equal(await atRight(), true, `row numbers end at the right edge: ${where}`);
              if (width === 768) assert.equal(await evaluate(`[...document.querySelectorAll(".jgp-source-list .badge")].every(mark => {
                const range = document.createRange();
                range.selectNodeContents(mark);
                const style = getComputedStyle(mark);
                const lines = new Set([...range.getClientRects()].map(line => Math.round(line.top))).size;
                return lines === 1 && mark.getBoundingClientRect().width - range.getBoundingClientRect().width <= parseFloat(style.paddingLeft) + parseFloat(style.paddingRight) + 1;
              })`), true, `a mark stays on one line, only as wide as its text: ${where}`);
              if (width === 320) assert.equal(await starts(".jgp-source-list :is(.code-chip, .badge)"), 1, `marks stand under the codes: ${where}`);
              if (width === 320) assert.equal(await evaluate("[...document.querySelectorAll('.jgp-source-list .badge')].every(mark => mark.getBoundingClientRect().width >= mark.parentElement.getBoundingClientRect().width - 1)"), true, `a wrapped mark takes the whole row on the narrowest phone: ${where}`);
              if (width > 320 && !rootSize) assert.equal(await starts(`.jgp-source-list li:first-child > :is(span:not(.code-chip, .badge, .jgp-rows), .badge)`), 1, `names and marks start at one edge: ${where}`);
              await name(source, unbroken);
              assert.deepEqual(await pageWidth(), [width, width], `an endless name breaks: ${where}`);
              await name(source, "Przeszczep kostny (heterogenny), wewnątrzczaszkowego");
              assert.deepEqual(await whole(source), [], `names in a JGP list stay whole: ${where}`);
              assert.equal(await atRight(), true, `a row number on a line of its own ends at the right edge: ${where}`);
              await name(source, "Operacja prostej przepukliny pachwinowej (wszczep)");
              assert.equal(await evaluate(`[...document.querySelectorAll(".jgp-source-list li")].every(row => {
                const parts = [...row.children].map(node => {
                  const range = document.createRange();
                  range.selectNodeContents(node);
                  return range.getBoundingClientRect();
                });
                return parts.every((part, at) => parts.slice(at + 1).every(other => part.right <= other.left || other.right <= part.left || part.bottom <= other.top || other.bottom <= part.top));
              })`), true, `the code, name, mark and row number stay apart: ${where}`);
            }
            if (width === 320 && rootSize) await shot(`page-width-${route.split("/").join("-")}`);
          }
        }
      }
      await size(320, 800);
      await open("/");
      await wait("!document.getElementById('query').disabled");
      const hits = [{ code: "H13", label: "Endoprotezoplastyka pierwotna", catalog: "1a", href: "/jgp/H13", hospitalization_hundredths: 1123400, match_type: "related_tokens", synonym_source_wording: "endoprotezoplastyka" }, { code: "P01", label: unbroken, match_type: "exact_code" }];
      const lines = [{ code: "N01", label: "Leczenie urazów wielonarządowych", href: "/jgp/N01", hospitalization_hundredths: 1123400, under_18: true }];
      const procedures = { status: "ok", results: [{ code: "81.51", label: "Całkowita wymiana stawu biodrowego", groups: lines, group_count: 1 }, { code: "81.6", label: "Inna operacja", match_type: "exact_code", groups: [], billable_children: [{ code: "81.611", label: "Leczenie urazów wielonarządowych", groups: lines, group_count: 1 }], billable_child_count: 1 }] };
      await evaluate(`window.realFetch = window.fetch; window.fetch = (address, options) => address === "/api/v1/search" ? Promise.resolve(new Response(JSON.stringify({ results: ${jsLiteral(hits)}, procedures: ${jsLiteral(procedures)}, service_date: "2026-12-31", truncated: false }))) : window.realFetch(address, options); document.getElementById("query").value = "endoproteza"; document.getElementById("search-form").requestSubmit();`);
      await wait(answered);
      for (const width of [320, 360, 390]) {
        await size(width, 800);
        for (const rootSize of ["", "20px"]) {
          const where = `${width} ${rootSize || "16px"}`;
          await evaluate(`document.documentElement.style.fontSize = ${jsLiteral(rootSize)}`);
          assert.equal(await evaluate("[...document.querySelectorAll('.result-meta .badge')].some(node => node.textContent === 'powiązana procedura: endoprotezoplastyka' && node.checkVisibility())"), true, `the long mark is among the results at ${where}`);
          assert.deepEqual(await evaluate("[...document.querySelectorAll('.result-group')].filter(box => box.scrollWidth > box.clientWidth).map(box => [box.scrollWidth, box.clientWidth])"), [], `no search result is cut off at ${where}`);
          assert.deepEqual(await pageWidth(), [width, width], `search results are no wider than the screen at ${where}`);
          for (const row of [".procedure-group", ".procedure-child"]) assert.deepEqual(await below(row, ".code-chip", ".procedure-group-name"), [Boolean(rootSize) && width <= 360], `a name stands below its code in ${row} only without room beside it at ${where}`);
          assert.equal(await evaluate("[...document.querySelectorAll('.procedure-child .code-chip')].every(chip => chip.getBoundingClientRect().width < chip.parentElement.getBoundingClientRect().width / 2)"), true, `a code of a procedure stays as narrow as its text at ${where}`);
          assert.deepEqual(await whole(".procedure-group-name"), [], `the groups of a procedure keep words whole at ${where}`);
          assert.equal(await evaluate("[...document.querySelectorAll('.procedure-group')].filter(row => row.checkVisibility()).every(row => { const [chip, label, value, age] = [...row.children].map(part => part.getBoundingClientRect()); return chip.width < row.getBoundingClientRect().width / 2 && value.top >= label.bottom && age.top >= value.bottom; })"), true, `code, name, points and mark follow each other at ${where}`);
          if (width === 320 && rootSize) await shot("page-width-search");
        }
      }
    },
    async "missing code"() {
      const value = { total_hundredths: 1123400, base_hundredths: 1123400, standard_hundredths: null, reason: "standard_value", measure: "hospitalization", explanation: "Standardowa wartość katalogowa." };
      const group = (code, status) => ({ catalog: "1a", group: code, title: "Endoprotezoplastyka pierwotna całkowita biodra", status, conditions: status === "valid" ? "met" : "not_met", catalog_row: 208, product_code: null, base_points: value, final_points: null, trace: [], roots: [], routing_trace: null, reasons: [], explanations: [] });
      const hint = (code, kind, lists, codes, needs = []) => ({ catalog: "1a", group: code, kind, nodes: [1], lists, codes, needs, explanation: "Dodaj kod tylko z dokumentacji." });
      const fixation = [1, 2, 3, 4, 5].map(digit => ({ code: `00.78${digit}`, title: `Operacje stawu biodrowego, mocowanie ${digit}` }));
      const many = Array.from({ length: 11 }, (_, at) => ({ code: `E11.${at}`, title: at === 10 ? null : `Cukrzyca z powikłaniem ${at}` }));
      const hints = [hint("H13", "procedure", ["H1", "H2"], fixation), hint("H88", "procedure", ["H4"], many.slice(0, 2)), hint("H88", "diagnosis", ["Lista Ogólna"], many), hint("H99", "procedure", ["H9"], many.slice(0, 10), ["ward", "date"])];
      const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
        const real = window.fetch, json = value => new Response(JSON.stringify(value));
        window.bodies = [];
        window.fetch = async (address, options) => {
          if (address === "/api/v1/grouping/dictionaries") return json({ specialties: { entries: [] }, discharge_modes: { entries: [] }, wards: [] });
          if (address === "/api/v1/group") {
            const stay = JSON.parse(options.body).encounter, whole = stay.procedures.some(item => item.code === "00.781");
            window.bodies.push(stay);
            const groups = [${JSON.stringify(group("H13", "valid"))}, ${JSON.stringify(group("H88", "invalid"))}];
            if (!whole) groups[0].status = "invalid";
            return json({ schema: "minos.grouping.v1", schema_version: 1, status: "evaluated", tariff_status: "bound", service_date: "2026-12-05", groups, ranking: whole ? [{ catalog: "1a", group: "H13" }] : [], near_misses: [], missing_codes: ${JSON.stringify(hints)}.slice(whole ? 1 : 0), missing_codes_total: whole ? 2 : 5, not_evaluated: [], limitations: [], preparation: { products: [], procedures: stay.procedures.map(item => ({ ...item, outcome: item.code !== "E11.1" && (item.code !== "E11.0" || item.performed_on) ? "retained" : "unresolved" })), secondary_diagnoses: stay.secondary_diagnoses.map(item => ({ ...item, outcome: "unresolved" })), trace: [], ward_adjusted_days: 4 }, disclaimer: "Wynik referencyjny.", sources: {}, dataset_id: "x", database_sha256: "x" });
          }
          if (address !== "/api/v1/releases") return real(address, options);
          return json({ ...await (await real(address, options)).json(), grouping: { available: true } });
        };
      })()` });
      const current = "document.querySelector('.result-lead') && !document.querySelector('.grouper-result.is-stale')";
      const set = (selector, text) => evaluate(`(() => { const field = document.querySelector(${jsLiteral(selector)}); field.value = ${jsLiteral(text)}; field.dispatchEvent(new Event("input", { bubbles: true })); field.dispatchEvent(new Event("change", { bubbles: true })); })()`);
      const codes = where => evaluate(`[...document.querySelectorAll(${jsLiteral(where + " input[role=combobox]")})].map(input => input.value)`);
      const sent = count => wait(`window.bodies.length === ${count} && ${current}`);
      const first = "document.querySelector('.missing-code')";
      for (const [name, width, height] of [WIDTHS[0], WIDTHS[2]]) {
        await size(width, height);
        await open("/gruper");
        await wait("!document.getElementById('group-fields').disabled");
        for (const [selector, text] of [["#principal input", "M16.1"], ["#procedures input[role=combobox]", "81.512"], ["#admitted", "01.12.2026"], ["#discharged", "05.12.2026"], ["#age", "65"], ["#wards input[role=combobox]", "4580"]]) await set(selector, text);
        await sent(1);
        assert.deepEqual(await evaluate("[...document.querySelectorAll('.missing-groups > li')].map(item => [item.dataset.group, [...item.querySelectorAll(':scope > p:not(.missing-group)')].map(line => line.textContent), item.querySelectorAll('.missing-group').length, item.querySelectorAll('.missing-code').length, item.querySelectorAll('input[role=combobox]').length])"), [
          ["H13", ["Potrzebna jest jeszcze jedna procedura z listy H1 lub H2."], 1, 5, 0],
          ["H88", ["Wystarczy jedno z dwojga: procedura albo rozpoznanie.", "Potrzebna jest jeszcze jedna procedura z listy H4.", "Potrzebne jest jeszcze jedno rozpoznanie współistniejące z listy ogólnej."], 1, 2, 1],
          ["H99", ["Potrzebna jest jeszcze jedna procedura z listy H9."], 1, 10, 0],
        ], "ten codes are listed, eleven are searched, and a group with two ways is one item");
        const spoken = (await send("Accessibility.getFullAXTree")).nodes.find(item => item.role?.value === "combobox" && item.name?.value.startsWith("Szukaj na tej"));
        assert.equal(spoken.name.value, "Szukaj na tej liście (11 kodów) H88", "a list search is named after its group");
        assert.match(spoken.description.value, /^Potrzebne jest jeszcze jedno rozpoznanie współistniejące z listy ogólnej\. Wpisz/, "a list search says what is needed");
        assert.deepEqual(await evaluate(`[...document.querySelectorAll('.missing-groups > li:first-child .missing-code')].map(item => [item.querySelector('.code-chip').textContent, item.querySelector('.missing-title').textContent])`), fixation.map(item => [item.code, item.title]));
        const text = await evaluate("document.querySelector('.missing-box').textContent");
        assert.doesNotMatch(text, /pkt/, "a hint names no points");
        assert.match(text, /Takich grup jest 5, pokazujemy 3\./, "more groups than hints are counted");
        assert.equal(await evaluate("[...document.querySelectorAll('.missing-code')].every(item => { const box = item.getBoundingClientRect(); return box.height >= 44 && box.right <= document.documentElement.clientWidth; })"), true, `every code is a full touch target on the screen at ${width}`);
        assert.equal(await evaluate("[...document.querySelectorAll('.missing-code')].every(item => item.querySelector('.missing-title').getBoundingClientRect().top >= item.querySelector('.code-chip').getBoundingClientRect().bottom)"), true, `a code's name has a line of its own at ${width}`);
        await fits(`with missing codes at ${width}`);
        await evaluate("document.querySelector('.missing-box').scrollIntoView()");
        await shot(`missing-code-${name}`);
        const search = ".missing-box input[role=combobox]";
        await evaluate(`document.querySelector(${jsLiteral(search)}).focus()`);
        await send("Input.insertText", { text: "powikłaniem cukrz" });
        await wait("document.querySelectorAll('.missing-box [role=option]').length === 8");
        assert.equal(await evaluate("(() => { const list = document.querySelector('.missing-box .suggestions').getBoundingClientRect(); return list.height >= 132 && list.top >= document.querySelector('.site-header').getBoundingClientRect().bottom && list.bottom <= innerHeight; })()"), true, `the search opens at least three rows on the screen at ${width}`);
        assert.match(await evaluate("document.querySelector('.missing-box .field-hint').textContent"), /^Pokazuję 8 z 10 pasujących\./);
        // Why: the page waits over two seconds between two cases, so what a press does is checked at the narrowest width only.
        if (width !== WIDTHS[2][1]) continue;
        await key("Escape");

        await evaluate(`(() => { ${first}.click(); [...document.querySelectorAll("#procedures .link-button")].at(-1).click(); })()`);
        await set("#age", "");
        await evaluate(`document.querySelector(${jsLiteral(search)}).value = ""`);
        await evaluate(`document.querySelector(${jsLiteral(search)}).focus()`);
        await send("Input.insertText", { text: "e11 10" });
        await wait("document.querySelectorAll('.missing-box [role=option]').length === 1");
        await key("ArrowDown"); await key("Enter");
        assert.deepEqual(await evaluate(`[document.querySelector(${jsLiteral(search)}).value, document.querySelector('.missing-box .field-hint').textContent, document.querySelectorAll('#secondary input[role=combobox]').length]`), ["", "Wpisz fragment nazwy lub kod.", 0], "a search for earlier facts adds nothing and does not look taken");
        const pressed = await evaluate(`(() => { ${first}.scrollIntoView({ block: "center" }); const box = ${first}.getBoundingClientRect(); return { x: box.left + box.width / 2, y: box.top + box.height / 2 }; })()`);
        await send("Input.dispatchMouseEvent", { type: "mousePressed", button: "left", clickCount: 1, ...pressed });
        assert.equal(await evaluate(`getComputedStyle(${first}).backgroundColor === getComputedStyle(document.body).backgroundColor`), true, "a press shows on the code row");
        await send("Input.dispatchMouseEvent", { type: "mouseReleased", button: "left", clickCount: 1, ...pressed });
        await set("#age", "66");
        await evaluate(`${first}.click()`);
        assert.deepEqual(await codes("#procedures"), ["81.512"], "a hint for earlier facts adds nothing");
        await sent(2);
        assert.match(await evaluate("document.getElementById('group-status').textContent"), /^Gotowe: /, "a code taken back at once is not said to be added");
        await evaluate("document.getElementById('add-procedure').click()");
        await set("#procedures .code-row:last-child .date-pl", "02.12.2026");
        await wait(current);
        await evaluate(`(() => { const add = ${first}; add.click(); add.click(); })()`);
        assert.deepEqual(await codes("#procedures"), ["81.512", "", "00.781"], "one press adds the code once, and never takes over a date typed for something else");
        assert.equal(await evaluate("document.activeElement.id"), "result-head", "focus moves to the result");
        await sent(3);
        assert.deepEqual(await evaluate("window.bodies[2].procedures.map(item => [item.code, 'performed_on' in item])"), [["81.512", false], ["00.781", false]]);
        assert.match(await evaluate("document.getElementById('group-status').textContent"), /^Dodano 00\.781\. Gotowe: 1 grupa spełnia/);
        assert.equal(await evaluate("document.querySelector('.missing-box').textContent.includes('Takich grup jest')"), false);

        await evaluate("document.getElementById('add-secondary').click()");
        await evaluate(`document.querySelector(${jsLiteral(search)}).focus()`);
        await send("Input.insertText", { text: "e11 10" });
        await wait("document.querySelectorAll('.missing-box [role=option]').length === 1");
        await key("ArrowDown"); await key("Enter");
        assert.deepEqual(await codes("#secondary"), ["E11.10"], "an empty row takes the code");
        await sent(4);
        assert.deepEqual(await evaluate("window.bodies[3].secondary_diagnoses.map(item => item.code)"), ["E11.10"]);
        assert.match(await evaluate("document.getElementById('group-status').textContent"), /^Dodano E11\.10\. Gotowe: /, "nothing is asked for when the hint named nothing");
        await set("#age", "67");
        await sent(5);
        assert.match(await evaluate("document.getElementById('group-status').textContent"), /^Gotowe: /, "a later result does not repeat what was added");
        const last = "[...document.querySelectorAll('[data-group=H99] .missing-code')]";
        await evaluate(`${last}[1].click()`);
        await sent(6);
        assert.match(await evaluate("document.getElementById('group-status').textContent"), /^Dodano E11\.1\. Podaj też oddział i datę wykonania tej procedury\. Gotowe: /, "the status says what the added code still needs");
        await fits(`with what the added code needs at ${width}`);
        await evaluate("document.getElementById('group-status').scrollIntoView({ block: 'center' })");
        await shot(`missing-code-needs-${name}`);
        await evaluate(`(() => { ${last}[0].click(); const field = [...document.querySelectorAll("#procedures .date-pl")].at(-1); field.value = "03.12.2026"; field.dispatchEvent(new Event("input", { bubbles: true })); field.dispatchEvent(new Event("change", { bubbles: true })); })()`);
        await sent(7);
        assert.match(await evaluate("document.getElementById('group-status').textContent"), /^Dodano E11\.0\. Gotowe: /, "what is already filled in is not asked for");
        await evaluate("document.getElementById('add-ward').click(); document.getElementById('add-procedure').click()");
        await set("#wards > :last-child input[role=combobox]", "4260");
        await evaluate("(() => { const dates = [...document.querySelectorAll('#wards .date-pl')]; ['01.12.2026', '04.12.2026', '04.12.2026', '05.12.2026'].forEach((day, at) => { dates[at].value = day; dates[at].dispatchEvent(new Event('input', { bubbles: true })); dates[at].dispatchEvent(new Event('change', { bubbles: true })); }); })()");
        await sent(8);
        await evaluate(`(() => { document.querySelector("#procedures .code-row:last-child select").selectedIndex = 1; ${last}[2].click(); })()`);
        assert.deepEqual((await codes("#procedures")).slice(-2), ["", "E11.2"], "a code never takes over a ward picked for something else");
      }
      await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
    },
    async "fitting codes"() {
      await send("Emulation.setFocusEmulationEnabled", { enabled: true });
      const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
        const real = window.fetch, json = (value, status = 200) => new Response(JSON.stringify(value), { status });
        const fit = (code, title, matches = 1, specific = true) => ({ code, title, matches, specific });
        const fractures = [fit("S72.0", "Złamanie szyjki kości udowej"), fit("S72.1", "Złamanie przezkrętarzowe")];
        window.hip = [fit("M16.0", "Pierwotna, obustronna koksartroza"), fit("M16.1", "Inne pierwotne koksartrozy"), fit("S79.8", "Inny uraz: złamanie uda", 1, false), ...fractures, fit("X00.0", null), ...Array.from({ length: 8 }, (_, at) => fit("M87." + at, "Martwica " + at)), ...Array.from({ length: 1500 }, (_, at) => fit("Z" + at, "Pozycja " + at, 1, false)), fit("K56.6", "Niedrożność jelit", 1, false)];
        const counted = (code, title, patients, matches = 0, specific = false) => ({ ...fit(code, title, matches, specific), patients });
        const counts = { publisher: "Narodowy Fundusz Zdrowia", url: "https://dane.gov.pl/pl/dataset/4896", licence: "CC0 1.0", period_from: "2025-10", period_to: "2026-09" };
        const hernias = [counted("K40.9", "Jednostronna lub nieokreślona przepuklina pachwinowa bez niedrożności i zgorzeli", 11435), counted("K66.8", "Inne określone choroby otrzewnej", 1268, 1), fit("K43.9", "Przepuklina brzuszna"), fit("K45.8", "Inna przepuklina", 1, false)];
        window.asked = []; window.searched = 0; window.found = [{ code: "M16.1", label: "Inne pierwotne koksartrozy" }, { code: "S02.0", label: "Złamanie kości sklepienia czaszki" }, { code: "S72.1", label: "Złamanie przezkrętarzowe" }, { code: "S12.0", label: "Złamanie pierwszego kręgu szyjnego" }];
        window.fetch = async (address, options) => {
          if (address === "/api/v1/grouping/dictionaries") return json({ specialties: { entries: [] }, discharge_modes: { entries: [] }, wards: [] });
          if (address === "/api/v1/search") { window.searched += 1; return window.down ? json({}, 503) : json({ results: window.found }); }
          if (address === "/api/v1/grouping/fitting-codes") {
            const body = JSON.parse(options.body), known = body.procedures || [body.principal_diagnosis];
            window.asked.push(body);
            await window.gate;
            if (known[0] === "99.99") return json({ error: { code: "busy" } }, 429);
            if (known.join() === "99.04,93.18") return json({ codes: [] });
            if (known.join() === "53.03,54.21") return json({ patients_source: counts, codes: [counted("K40.9", "Przepuklina", 11435, 2, true), counted("K66.8", "Inne", 268)] });
            if (known.length === 2) return json({ codes: [{ ...fractures[0], matches: 2 }, fractures[1]] });
            return json({ patients_source: counts, codes: { "53.03": hernias, "81.512": window.hip, "M16.1": [fit("81.512", "Całkowita wymiana biodra"), fit("00.781", "Operacje biodra")], "K40.9": [counted("53.04", "Operacja przepukliny pachwinowej", 27525)], "E11.9": [fit("00.99", "Inne operacje", 1, false)] }[known[0]] || [] });
          }
          if (address !== "/api/v1/releases") return real(address, options);
          return json({ ...await (await real(address, options)).json(), grouping: { available: true } });
        };
      })()` });
      const field = kind => `document.querySelector('#${kind} input[role=combobox]')`, open8 = "document.querySelector('.suggestions:not([hidden])')";
      const rows = `[...document.querySelectorAll('.suggestions:not([hidden]) [role=option]')].map(row => [row.querySelector('.code-chip').textContent, row.querySelector('.suggestion-fits')?.textContent ?? ''].join(' ').trim())`;
      const marks = `[...document.querySelectorAll('.suggestions:not([hidden]) [role=option]')].map(row => [row.querySelector('.code-chip').textContent, row.querySelector('.suggestion-meta')?.textContent ?? ''].join(': ').replace(/\\u00a0/g, ' '))`;
      const notes = `[...document.querySelectorAll('.suggestions:not([hidden]) .suggestions-note')].map(note => note.textContent)`;
      const put = (selector, text) => evaluate(`(() => { const box = ${selector}; box.value = ${jsLiteral(text)}; box.dispatchEvent(new Event("input", { bubbles: true })); })()`);
      const quiet = () => evaluate("new Promise(done => setTimeout(done, 60))");
      const hint = kind => evaluate(`${field(kind)}.closest(".field").querySelector(".field-hint").textContent`);
      const wrapped = new Set();
      for (const [name, width, height] of [WIDTHS[0], WIDTHS[2]]) {
        await size(width, height);
        await open("/gruper");
        await wait("!document.getElementById('group-fields').disabled");
        await evaluate(`${field("principal")}.focus()`);
        await put(field("procedures"), "81.512");
        assert.deepEqual(await evaluate("window.asked"), [], "an empty stay asks for nothing");
        await evaluate(`${field("procedures")}.focus(); ${field("principal")}.focus()`);
        await wait(open8);
        assert.deepEqual(await evaluate(rows), ["M16.0", "M16.1", "S72.0", "S72.1", "M87.0", "M87.1", "M87.2", "M87.3"], `the empty diagnosis offers eight fitting codes in the order of the answer at ${width}`);
        assert.equal(await evaluate(`${field("principal")}.value`), "", "nothing is chosen");
        assert.equal(await evaluate(`(() => { const list = ${open8}, note = list.firstElementChild, box = list.getBoundingClientRect(); return note.textContent.startsWith("Pasują do 81.512") && note.textContent.includes("To nie zalecenie") && note.getAttribute("aria-hidden") === "true" && box.bottom <= innerHeight && box.top >= document.querySelector(".site-header").getBoundingClientRect().bottom; })()`), true, `the list says why and stays on the screen at ${width}`);
        assert.match(await hint("principal"), /^Pasują do 81\.512 .* Enter zaznacza/, "a screen reader hears the same");
        await fits(`with fitting codes at ${width}`);
        await shot(`fitting-${name}`);
        if (width === 320) {
          for (const phone of [320, 360, 390]) {
            await size(phone, height);
            for (const rootSize of ["", "20px"]) {
              await evaluate(`document.documentElement.style.fontSize = ${jsLiteral(rootSize)}`);
              assert.deepEqual(await evaluate("[...new Set([...document.querySelectorAll('.suggestions:not([hidden]) [role=option]')].map(row => row.querySelector('.suggestion-label').getBoundingClientRect().top >= row.querySelector('.code-chip').getBoundingClientRect().bottom))]"), [Boolean(rootSize)], `a code stands above its name only with larger text at ${phone} ${rootSize || "16px"}`);
            }
            if (phone === 320) await shot("fitting-narrow-20px");
          }
          await evaluate("document.documentElement.style.fontSize = ''");
          await size(width, height);
        }
        await key("ArrowDown");
        assert.equal(await evaluate(`document.getElementById(${field("principal")}.getAttribute("aria-activedescendant")).querySelector(".code-chip").textContent`), "M16.0", "the down arrow marks the first code");
        await key("ArrowUp");
        assert.equal(await evaluate(`document.querySelector("[aria-selected=true] .code-chip").textContent`), "M87.3", "and the up arrow goes round to the last");
        await key("Escape");
        await key("ArrowDown");
        await wait(open8);
        assert.equal(await evaluate("window.asked.length"), 1, "the same question is asked once");
        const order = `[...document.querySelectorAll("a[href], button, input, select, summary, [tabindex='0']")].filter(node => node.checkVisibility() && !node.disabled && node.tabIndex >= 0)`;
        await key("Tab");
        assert.deepEqual(await evaluate(`[document.activeElement === ${order}[${order}.indexOf(${field("principal")}) + 1], ${open8} === null]`), [true, true], `Tab goes from the open list straight to the next control at ${width}`);
        await evaluate(`${field("principal")}.focus()`);
        await wait(open8);
        assert.ok(await evaluate(`(() => { const list = ${open8}; list.scrollTop = 999; return list.scrollTop > 0; })()`), `the open list scrolls at ${width}`);
        await send("Input.insertText", { text: "zła" });
        await wait("window.searched === 1 && document.querySelector('.suggestion-fits')");
        assert.deepEqual(await evaluate(rows), ["S72.0 pasuje do 81.512", "S72.1 pasuje do 81.512", "M16.1 pasuje do 81.512", "S79.8 pasuje do 81.512", "S02.0", "S12.0"], `fitting matches lead, titles that start with the words first, are marked and leave the others at ${width}`);
        assert.equal(await evaluate(`${open8}.scrollTop`), 0, `a new list starts at its first code at ${width}`);
        await shot(`fitting-typed-${name}`);
        await evaluate("window.found = ['S02.0', 'S12.0', 'S22.0', 'S32.0', 'S42.0'].map(code => ({ code, label: 'Martwica' })); true");
        await put(field("principal"), "martwica");
        await wait(`${rows}.length === 8 && ${rows}[0].startsWith("M87.0")`);
        assert.deepEqual((await evaluate(rows)).slice(4), ["M87.4 pasuje do 81.512", "S02.0", "S12.0", "S22.0"], "three places stay for codes that do not fit");
        await evaluate("window.found = [{ code: 'S02.0', label: 'Martwica' }]; true");
        await put(field("principal"), "martwica ");
        await wait(`${rows}.at(-1) === "S02.0"`);
        assert.equal((await evaluate(rows)).filter(row => row.startsWith("M87")).length, 7, "and no place stays empty for them");
        await evaluate("window.found = [{ code: 'S02.0', label: 'Inne' }, { code: 'X00.0', label: 'Tytuł z wyszukiwarki' }, { code: 'K56.6', label: 'Niedrożność jelit' }]; true");
        await put(field("principal"), "niedro");
        await wait(`${rows}.length === 3`);
        assert.deepEqual(await evaluate(rows), ["K56.6 pasuje do 81.512", "X00.0 pasuje do 81.512", "S02.0"], "a fitting code far down a long answer, or without a title in it, is marked and leads when the search finds it");
        assert.match(await evaluate(`document.querySelectorAll(".suggestions:not([hidden]) [role=option]")[1].textContent`), /Tytuł z wyszukiwarki/, "a code without a title in the answer takes the one of the search");
        await evaluate("window.found = [{ code: 'S02.0', label: 'Martwica' }]; true");
        await put(field("principal"), "x00");
        await wait(`${rows}.at(-1) === "S02.0"`);
        assert.deepEqual(await evaluate(rows), ["S02.0"], "a code without any title is not offered");
        await evaluate("window.down = true; true");
        await put(field("principal"), "przezkr");
        await wait(`${rows}.join() === "S72.1 pasuje do 81.512"`);
        await evaluate("window.down = false; true");
        await put(field("principal"), "");
        await evaluate(`${field("principal")}.blur()`);
        assert.equal(await hint("principal"), "Wpisz nazwę lub kod.", "an empty field left behind keeps no heading");
        await put("document.getElementById('discharged')", "14.12.2026");
        await evaluate(`${field("principal")}.focus()`);
        await wait(open8);
        assert.deepEqual(await evaluate("window.asked.map(body => body.service_date ?? null)"), [null, "2026-12-14"], "another service day asks again");
        await put("document.getElementById('discharged')", "15.12.2026");
        await evaluate("window.gate = new Promise(done => setTimeout(done, 100)); true");
        await put(field("principal"), "przezkr");
        await wait(rows + ".length > 0");
        assert.equal((await evaluate(rows))[0], "S72.1 pasuje do 81.512", "a field already filled asks for the fits as soon as it is edited");
        await put(field("principal"), "M16.1");
        await evaluate("window.gate = new Promise(done => { window.release = done; }); document.getElementById('add-procedure').click(); document.querySelectorAll('#procedures input[role=combobox]')[1].focus(); true");
        await evaluate(`${field("principal")}.focus(); window.release(); true`);
        await quiet();
        assert.equal(await evaluate(`${rows}.some(row => row.startsWith("00.781"))`), false, "a late answer opens nothing in a field already left");
        await evaluate("document.querySelectorAll('#procedures input[role=combobox]')[1].focus()");
        await wait(open8);
        assert.deepEqual(await evaluate(rows), ["00.781"], "a code already entered is not offered again");
        await put("document.querySelectorAll('#procedures input[role=combobox]')[1]", "00.781");
        await put(field("principal"), "");
        await evaluate(`${field("procedures")}.focus(); ${field("principal")}.focus()`);
        await wait(open8);
        assert.deepEqual(await evaluate(rows), ["S72.0 pasuje do 2 z 2 procedur", "S72.1 pasuje do 1 z 2 procedur"], "two procedures say how many of them a code fits");
        await put("document.querySelectorAll('#procedures input[role=combobox]')[1]", "81.512");
        await evaluate(`${field("procedures")}.focus(); ${field("principal")}.focus()`);
        await wait(open8);
        assert.deepEqual([(await evaluate(rows))[0], await evaluate("window.asked.at(-1).procedures")], ["M16.0", ["81.512"]], "a procedure entered twice counts once");
        await put("document.querySelectorAll('#procedures input[role=combobox]')[1]", "");
        for (const unlinked of ["99.98", "99.99"]) {
          await put(field("procedures"), unlinked);
          await evaluate(`${field("procedures")}.focus(); ${field("principal")}.focus()`);
          await wait(`window.asked.at(-1).procedures[0] === ${jsLiteral(unlinked)}`);
          await quiet();
          assert.deepEqual([await evaluate(`${open8} === null`), await hint("principal")], [true, unlinked === "99.98" ? "Brak podpowiedzi. Wpisz kod." : "Wpisz nazwę lub kod."], `nothing opens for ${unlinked}, and the field says so only when the answer is known`);
          await evaluate(`${field("principal")}.blur()`);
          assert.equal(await hint("principal"), "Wpisz nazwę lub kod.", "a field left behind says what it takes");
        }
        const ask = "Wpisz kod z dokumentacji.", keys = "Enter zaznacza, drugi Enter wybiera.", foot = "Dane NFZ od 10.2025 do 09.2026, szpitale i poradnie razem. Częsty kod nie musi być właściwy. Pacjent leczony w dwóch miejscach liczy się dwa razy.", second = "document.querySelectorAll('#procedures input[role=combobox]')[1]";
        const silent = async (diagnosis, line, message) => {
          await put(field("principal"), diagnosis);
          await evaluate(`${field("principal")}.focus(); ${second}.focus()`);
          await wait(`window.asked.at(-1).principal_diagnosis === ${jsLiteral(diagnosis)}`);
          await quiet();
          assert.deepEqual([await evaluate(`${open8} === null`), await evaluate(`${second}.closest(".field").querySelector(".field-hint").textContent`)], [true, line], message);
          await evaluate(`${second}.blur()`);
        };
        await put(field("procedures"), "");
        await silent("E11.9", "Brak podpowiedzi. Wpisz kod.", "codes known only from long lists leave nothing to offer, and the field says so");
        await put(field("procedures"), "53.04");
        await silent("K40.9", "Wpisz nazwę lub kod.", "a field says nothing when every suggestion is already entered");
        await evaluate(`${field("procedures")}.focus()`);
        await put(field("procedures"), "");
        await wait(open8);
        assert.equal((await evaluate(notes))[0], `Zabiegi najczęściej razem z K40.9 (dane NFZ). ${ask}`, "the list of procedures says it holds operations and treatments");
        await evaluate(`${field("procedures")}.blur()`);
        await put(field("principal"), "");
        const readable = async name => {
          for (const phone of width === 320 ? [320, 390] : [width]) {
            await size(phone, height);
            for (const rootSize of ["", "20px"]) {
              await evaluate(`document.documentElement.style.fontSize = ${jsLiteral(rootSize)}`);
              await fits(`with patients in the list at ${phone} ${rootSize || "16px"}`);
              assert.deepEqual(await evaluate(`[${open8}, ...${open8}.querySelectorAll("li, .suggestion-meta")].filter(node => node.scrollWidth > node.clientWidth && node.clientWidth).length`), 0, `no count is cut off at ${phone} ${rootSize || "16px"}`);
              // Why: the dot is drawn left of the mark, so a mark that starts its line has it clipped and no line ends with one.
              for (const [below, placed] of await evaluate(`[...${open8}.querySelectorAll(".suggestion-counted > .suggestion-fits")].map(mark => { const row = mark.parentElement, box = row.getBoundingClientRect(), own = mark.getBoundingClientRect(), below = own.top > box.top + 1, left = own.left - box.left; return [below, getComputedStyle(row).overflowX === "hidden" && getComputedStyle(mark, "::before").content === '"·" / ""' && !row.textContent.includes("·") && (below ? left < 1 : left > 8)]; })`)) {
                assert.ok(placed, `the dot stands only between a count and a mark beside it at ${phone} ${rootSize || "16px"}`);
                wrapped.add(below);
              }
            }
            await shot(`${name}-${phone}-20px`);
          }
          await evaluate("document.documentElement.style.fontSize = ''");
          await size(width, height);
        };
        await put(field("procedures"), "53.03");
        await evaluate(`${field("procedures")}.focus(); ${field("principal")}.focus()`);
        await wait(open8);
        assert.deepEqual(await evaluate(marks), ["K40.9: 11 435 pacjentów z 53.03", "K66.8: 1 268 pacjentów pasuje do 53.03", "K43.9: pasuje do 53.03"], `codes reported together lead with their patients, then a narrow fit at ${width}`);
        assert.deepEqual(await evaluate(notes), [`Najczęściej razem z 53.03 (dane NFZ). ${ask}`, foot], "the list names the source, the period and its limits");
        assert.equal(await hint("principal"), `Najczęściej razem z 53.03 (dane NFZ). ${ask} ${foot} ${keys} Wpisz nazwę lub kod.`, "a screen reader hears both notes");
        assert.equal(await evaluate(`${field("principal")}.value`), "", "nothing is chosen");
        await shot(`coded-together-${name}`);
        await readable("coded-together");
        await evaluate("window.found = [{ code: 'K45.8', label: 'Inna przepuklina' }, { code: 'K42.9', label: 'Przepuklina pępkowa' }]; true");
        await put(field("principal"), "przepuklina");
        await wait(`${marks}.length === 4`);
        assert.deepEqual(await evaluate(marks), ["K43.9: pasuje do 53.03", "K40.9: 11 435 pacjentów z 53.03", "K45.8: pasuje do 53.03", "K42.9: "], "a typed search shows the patients too and marks a fit only where a group asks for both");
        assert.deepEqual(await evaluate(notes), [foot], "and names their source and limits");
        assert.equal(await hint("principal"), `${foot} ${keys}`, "a screen reader hears them in a typed search too");
        await shot(`coded-together-typed-${name}`);
        if (width === 320) await fits("with the typed search notes at 320");
        await put("document.querySelectorAll('#procedures input[role=combobox]')[1]", "54.21");
        await put(field("principal"), "");
        await evaluate(`${field("procedures")}.focus(); ${field("principal")}.focus()`);
        await wait(open8);
        assert.deepEqual([await evaluate(marks), (await evaluate(notes))[0].startsWith("Najczęściej razem z podanymi procedurami (dane NFZ). ")], [["K40.9: 11 435 pacjentów z jedną z procedur pasuje do 2 z 2 procedur", "K66.8: 268 pacjentów z jedną z procedur"], true], "two procedures say that the patients had one of them, with a fit mark or without");
        await readable("coded-together-two");
        await put("document.querySelectorAll('#procedures input[role=combobox]')[1]", "");
        await evaluate("window.found = [{ code: 'S02.0', label: 'Martwica' }]; true");
        await put(field("principal"), "martwica");
        await wait(`${rows}.join() === "S02.0"`);
        await put(field("procedures"), "81.512");
        await evaluate(`${field("procedures")}.focus(); ${field("principal")}.focus()`);
        await wait(`${rows}[0] === "M87.0 pasuje do 81.512"`);
      }
      assert.deepEqual([...wrapped].sort(), [false, true], "marks were seen beside their count and under it");
      // Why: a note kept for a chosen code must not pile up each time its list opens again.
      const expanded = `${field("principal")}.getAttribute("aria-expanded") === "true"`;
      await evaluate(`${field("procedures")}.value = "53.03"; window.found = [{ code: "K42.9", label: "Przepuklina pępkowa" }]; true`);
      await put(field("principal"), "przepuklina");
      await wait(expanded);
      await evaluate(`[...${open8}.querySelectorAll("[role=option]")].find(row => row.textContent.startsWith("K40.9")).click()`);
      for (const _ of [1, 2]) {
        await key("ArrowDown");
        await wait(expanded);
        assert.equal((await hint("principal")).split("Dane NFZ").length, 2, "the spoken note is said once");
        await key("Escape");
      }
      // Why: leaving a field puts its idle line back, so a taller line while it has focus moves the next control under a press.
      await open("/gruper");
      await wait("!document.getElementById('group-fields').disabled");
      await evaluate("document.getElementById('add-procedure').click()");
      const procedure = at => `document.querySelectorAll('#procedures input[role=combobox]')[${at}]`, next = "Math.round(document.getElementById('add-procedure').getBoundingClientRect().top + scrollY)";
      const line = target => `${target}.closest(".field").querySelector(".field-hint").lastChild.textContent`, none = "Brak podpowiedzi. Wpisz kod.", idle = "Wpisz nazwę lub kod.";
      for (const phone of [320, 360, 390, 430]) {
        await size(phone, 640);
        for (const rootSize of ["", "20px"]) {
          await evaluate(`document.documentElement.style.fontSize = ${jsLiteral(rootSize)}`);
          for (const [what, diagnosis, codes, target, said, listed] of [
            ["nothing for one code", "", ["99.98", ""], field("principal"), none, false],
            ["nothing for two codes", "", ["99.04", "93.18"], field("principal"), none, false],
            ["a list of diagnoses", "", ["53.03", ""], field("principal"), idle, true],
            ["a list of procedures", "K40.9", ["", ""], procedure(0), idle, true],
          ]) {
            await evaluate(`[[${field("principal")}, ${jsLiteral(diagnosis)}], [${procedure(0)}, ${jsLiteral(codes[0])}], [${procedure(1)}, ${jsLiteral(codes[1])}]].forEach(([box, text]) => { box.value = text; })`);
            await evaluate(`${target}.focus()`);
            await wait(listed ? open8 : `${line(target)} === ${jsLiteral(said)}`);
            const before = await evaluate(next);
            assert.equal(await evaluate(line(target)), said, `${what}: the line under the field at ${phone} ${rootSize || "16px"}`);
            await evaluate(`${target}.blur()`);
            assert.equal(await evaluate(next), before, `${what}: nothing moves when the field is left at ${phone} ${rootSize || "16px"}`);
          }
        }
      }
      await evaluate("document.documentElement.style.fontSize = ''");
      await send("Emulation.setFocusEmulationEnabled", { enabled: false });
      await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
    },
    async "missing code list"() {
      const listed = (count, name) => Array.from({ length: count }, (_, at) => ({ code: `${name}.${String(at).padStart(4, "0")}`, title: `Pozycja ${at}` }));
      const page = await modifierCase(true, [], [], [["H14", listed(48, "00")], ["L81", listed(2749, "N1")]].map(([group, codes]) => ({ catalog: "1a", group, kind: group === "H14" ? "procedure" : "diagnosis", nodes: [1], lists: [], codes, needs: [], explanation: "Dodaj kod tylko z dokumentacji." })));
      const field = at => `document.querySelectorAll('.missing-box input[role=combobox]')[${at}]`, rows = "[...document.querySelectorAll('.missing-box [role=option] .code-chip')].map(chip => chip.textContent)";
      for (const [name, width, height] of [WIDTHS[0], WIDTHS[2]]) {
        await size(width, height);
        await page.fill();
        await evaluate(`${field(0)}.focus()`);
        const all = await evaluate(rows);
        assert.deepEqual([all.length, all], [48, [...all].sort()], `an empty list search offers the whole list by number at ${width}`);
        assert.equal(await evaluate("(() => { const list = document.querySelector('.missing-box .suggestions:not([hidden])').getBoundingClientRect(); return list.height >= 132 && list.top >= document.querySelector('.site-header').getBoundingClientRect().bottom && list.bottom <= innerHeight; })()"), true, `the open list stays on the screen at ${width}`);
        const heading = at => evaluate(`(() => { const list = ${field(at)}.parentElement.querySelector(".suggestions"), note = list.firstElementChild, box = note.getBoundingClientRect(), hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2); return hit === note && box.top >= list.getBoundingClientRect().top ? note.textContent : ""; })()`);
        assert.equal(await heading(0), "Cała lista według numerów. Możesz też wpisać fragment nazwy lub kod.", `the open list says on its top that it is whole at ${width}`);
        await fits(`with the open list at ${width}`);
        const spots = await evaluate(`(() => { const box = document.querySelector('.missing-box .suggestions:not([hidden])').getBoundingClientRect(); return [[box.left + 40, box.top + 20], [box.right - 6, box.bottom - 20]]; })()`);
        for (const [x, y] of spots) for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
        assert.equal((await evaluate(rows)).length, 48, `a press on the heading or the scrollbar leaves the list open at ${width}`);
        await shot(`missing-list-${name}`);
        await key("ArrowUp");
        assert.equal(await evaluate(`(() => { const row = document.getElementById(${field(0)}.getAttribute("aria-activedescendant")), box = row.getBoundingClientRect(), list = row.parentElement.getBoundingClientRect(); return row.querySelector(".code-chip").textContent === "00.0047" && box.top >= list.top - 1 && box.bottom <= list.bottom + 1; })()`), true, `the last code is in reach of the keyboard at ${width}`);
        await key("Escape");
        assert.deepEqual(await evaluate(rows), [], "Escape closes the list");
        await key("ArrowDown");
        assert.equal((await evaluate(rows)).length, 48, `the down arrow opens an empty search at ${width}`);
        await key("Escape");
        const at = await evaluate(`(() => { const box = ${field(0)}.getBoundingClientRect(); return { x: box.left + 20, y: box.top + box.height / 2 }; })()`);
        for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, button: "left", clickCount: 1, ...at });
        assert.equal((await evaluate(rows)).length, 48, `a click opens an empty search at ${width}`);
        await send("Input.insertText", { text: "pozycja 47" });
        await wait(`${rows}.length === 1`);
        await evaluate(`${field(0)}.select()`);
        await key("Backspace");
        assert.equal((await evaluate(rows)).length, 48, `a search emptied again offers the whole list at ${width}`);
        await evaluate(`${field(1)}.focus()`);
        assert.equal((await evaluate(rows)).length, 100, `a very long list offers its first codes at ${width}`);
        assert.match(await evaluate(`${field(1)}.closest(".field").querySelector(".field-hint").textContent`), /^Pokazuję pierwsze 100 z 2749 kodów\. Wpisz fragment nazwy lub kod, aby zawęzić\./, "and says that typing narrows it");
        assert.equal(await evaluate(`${field(1)}.closest(".field").querySelector(".field-hint").lastChild.textContent`), "Enter zaznacza, drugi Enter wybiera.", `the line under a list search still names the keys at ${width}`);
        assert.equal(await heading(1), "Pokazuję pierwsze 100 z 2749 kodów. Wpisz fragment nazwy lub kod, aby zawęzić.", `also to the eye, on top of the open list at ${width}`);
      }
      assert.deepEqual(await evaluate("[...document.querySelectorAll('.grouper input[role=combobox], .grouper input[data-own]')].filter(input => !input.hasAttribute('data-1p-ignore')).map(input => input.id)"), [], "a password manager is asked to stay out of the code and coefficient fields");
      await page.done();
    },
    async "modifier paragraph"() {
      const page = await modifierCase(true);
      for (const [name, width, height] of WIDTHS) {
        await size(width, height);
        await page.fill();
        assert.deepEqual((await page.boxes()).map(box => box[1]), ["Potwierdzam warunki: modyfikator 17.18", "Potwierdzam warunki: modyfikator M17 (§ 17 ust. 6a)"], `M17 alone names its paragraph at ${width}`);
        await page.tick("17.18", true);
        await page.tick("M17", true);
        assert.match(await page.copied(), /^Zastosowano: modyfikator 17\.18, modyfikator M17 \(§ 17 ust\. 6a\)$/m, `the copied result names the paragraph at ${width}`);
        await fits(`with the named paragraph at ${width}`);
        await evaluate(`${page.input("M17")}.scrollIntoView({ block: "center" })`);
        await shot(`modifier-paragraph-${name}`);
      }
      await page.done();
    },
    async "modifier worth"() {
      const page = await modifierCase(true, [
        { symbol: "PSZ_ONK_9", source_citation: "§7 ust. 8a", coefficient: 1.1 },
        { symbol: "PSZ_2D02", source_citation: "§7 ust.8", coefficient: 1.06, excludes: "PSZ_ONK_9" },
        { symbol: "PSZ_R", source_citation: "§7 ust.9", coefficient: 0.96 },
      ]);
      const worth = async () => (await page.boxes()).map(box => box[2]);
      for (const [name, width, height] of WIDTHS) {
        await size(width, height);
        await page.fill();
        assert.deepEqual(await worth(), ["wartość +406,70 pkt", "wartość +244,02 pkt", "wartość -162,68 pkt"], `each value carries one sign at ${width}`);
        await page.tick("PSZ_ONK_9", true);
        assert.deepEqual(await worth(), ["zastosowano", "nie łączy się z zaznaczonym modyfikatorem", "wartość -162,68 pkt"], `an excluded modifier names no value at ${width}`);
        await fits(`with an excluded modifier at ${width}`);
        await evaluate(`${page.input("PSZ_2D02")}.scrollIntoView({ block: "center" })`);
        await shot(`modifier-worth-${name}`);
        await page.tick("PSZ_2D02", true);
        assert.deepEqual([await page.lead(), await worth()], ["nieustalone", ["zastosowano", "zastosowano", "wartość nieustalona"]], `two excluded modifiers leave no total at ${width}`);
        await page.set("input[data-own]", "0,87");
        const basis = "z potwierdzonymi modyfikatorami, Twój współczynnik 0,87 niepoliczony";
        assert.deepEqual([await page.lead(), await evaluate("document.querySelector('.lead-basis').textContent")], ["nieustalone", basis], `without a total the own coefficient is named as not counted at ${width}`);
        assert.match(await page.copied(), /^Punkty: nieustalone, z potwierdzonymi modyfikatorami, współczynnik szpitala 0,87 niepoliczony$/m);
        await page.set("input[data-own]", "");
        await page.tick("PSZ_2D02", false);
        await page.tick("PSZ_ONK_9", false);
      }
      await page.done();
    },
    async "hospital coefficient"() {
      const points = total => ({ total_hundredths: total, base_hundredths: total, standard_hundredths: null, reason: "standard_value", measure: "hospitalization", explanation: "Standardowa wartość katalogowa." });
      const other = { catalog: "1a", group: "F73", title: "Inne operacje przepuklin", status: "valid", conditions: "met", catalog_row: 209, product_code: "5.51.01.0006073", base_points: points(300000), final_points: null, trace: [], roots: [], routing_trace: null, reasons: [], explanations: [] };
      const page = await modifierCase(true, [
        { symbol: "17.18", source_citation: "§ 17 ust. 17", coefficient: 1.17 },
        { symbol: "M6", source_citation: "§17 ust.4 pkt 1", coefficient: 1.2 },
        { symbol: "M_po_19", source_citation: "§19 ust.7", coefficient: 1.25 },
      ], [other]);
      const card = code => `document.querySelector('.verdict-group[data-group="${code}"]')`, own = code => `${card(code)}.querySelector('input[data-own]')`;
      const plain = text => text.replace(/\u00a0/g, " "), all = async selector => (await evaluate(`[...document.querySelectorAll(${jsLiteral(selector)})].map(node => node.textContent)`)).map(plain);
      const rows = async () => {
        const read = await evaluate("[['.lead-row', '.lead-points strong', '.lead-basis'], ['.verdict-group', '.verdict-points strong', '.verdict-points .group-help']].map(([part, number, basis]) => [...document.querySelectorAll(part)].map(row => [row.dataset.group, row.querySelector(number).textContent, row.querySelector(basis).textContent]))");
        const [summary, cards] = read.map(part => part.map(row => row.map(plain)));
        assert.deepEqual(cards, summary, "the card shows the same pair as the summary");
        return summary;
      };
      const offers = () => all(".own-offer > *"), ordering = async () => (await all("#group-answer > .group-help"))[0], bar = async () => (await all("#peek-text"))[0], skipped = () => evaluate("[...document.querySelectorAll('.lead-row')].filter(row => row.querySelector('.lead-skipped').checkVisibility()).map(row => row.dataset.group)");
      const type = async (code, text) => { await evaluate(`${own(code)}.focus(); ${own(code)}.select()`); await send("Input.insertText", { text }); };
      const rest = () => new Promise(resolve => setTimeout(resolve, 800));
      const errors = "[...document.querySelectorAll('.own-coefficient .field-error')].filter(node => node.checkVisibility({ visibilityProperty: true })).map(node => node.textContent)";
      const announced = async () => plain(await evaluate("document.querySelector('#own-said[aria-live=polite]')?.textContent"));
      const nothing = [["F72", "4 067 pkt", "bez modyfikatorów"], ["F73", "3 000 pkt", "punkty bazowe"]], spare = ["F73", "3 000 pkt", "punkty bazowe, bez Twojego współczynnika"];
      for (const [name, width, height] of WIDTHS) {
        await size(width, height);
        await page.fill();
        assert.deepEqual(await evaluate("[...document.querySelectorAll('.modifier')].map(label => label.querySelector('.modifier-needs')?.textContent ?? null)"), [
          null, "W poprzednim roku szpital wykonał co najmniej 90 pierwotnych całkowitych alloplastyk stawu biodrowego.",
          "Karta DiLO i rozpoznanie zasadnicze C70, C71, C75.1, C75.3, D32, D33.0-D33.4, D35.2 lub D35.4, a w poprzednim roku szpital wykonał co najmniej 150 takich zabiegów.",
        ], `only a modifier of the hospital's numbers names its condition at ${width}`);
        assert.deepEqual([await rows(), await offers(), await skipped(), await bar(), await evaluate(errors), await announced()], [nothing, [], [], "F72 · 4 067 pkt", [], ""], `an empty field changes nothing at ${width}`);
        assert.doesNotMatch(await evaluate("document.getElementById('group-result').textContent"), /Najwyższa/, "nothing claims the highest value");
        assert.deepEqual([(await all(".lead-note"))[0], await ordering()], ["2 grupy spełniają warunki. Wybór należy do świadczeniodawcy.", "Kolejność według punktów bez modyfikatorów."]);
        const asked = await evaluate("window.sent.length");
        await evaluate(`${own("F72")}.focus(); ${own("F72")}.scrollIntoView({ block: "center" }); window.top0 = ${own("F72")}.getBoundingClientRect().top`);
        const drift = [], heard = [];
        for (const letter of "0,87") { await key(letter); drift.push(await evaluate(`Math.abs(${own("F72")}.getBoundingClientRect().top - window.top0)`)); heard.push(await announced()); }
        assert.ok(drift.every(by => by <= 1), `the field stays where it is while its number is typed at ${width}: ${drift}`);
        assert.deepEqual(heard, ["", "", "", ""], "nothing is read out on a keystroke");
        assert.deepEqual([await rows(), await offers(), await bar(), await ordering(), await evaluate("window.sent.length")], [[["F72", "3 538,29 pkt", "4 067 pkt z katalogu × Twój współczynnik 0,87"], spare], ["Użyj 0,87 także dla F73"], "F72 · 3 538,29 pkt z Twoim współczynnikiem", "Kolejność według punktów bez modyfikatorów. Twój współczynnik jej nie zmienia.", asked], `the result carries the coefficient everywhere, and nothing is sent at ${width}`);
        await wait("document.getElementById('own-said').textContent");
        assert.equal(await announced(), "F72: 3 538,29 pkt, 4 067 pkt z katalogu × Twój współczynnik 0,87.", `one sentence once typing settles at ${width}`);
        assert.ok(await evaluate(`${own("F72")}.getBoundingClientRect().height >= 44 && document.querySelector('.own-offer button').getBoundingClientRect().height >= 44`), `room for a finger at ${width}`);
        assert.ok(await evaluate(`document.querySelector(".own-offer button").getBoundingClientRect().top - ${own("F72")}.closest(".field").querySelector(".field-hint").getBoundingClientRect().bottom <= 12`), `the offer stands right under the hint at ${width}`);
        assert.ok(await evaluate("(() => { const bar = document.getElementById('result-peek'); return !bar.checkVisibility() || bar.offsetHeight <= parseFloat(getComputedStyle(document.documentElement).scrollPaddingBottom); })()"), `the longer bar stays within the scroll padding at ${width}`);
        await fits(`with a hospital coefficient at ${width}`);
        await shot(`hospital-coefficient-${name}`);
        assert.deepEqual((await page.copied()).split("\n").filter(line => /pkt|warunki;/.test(line)), ["Punkty: 3 538,29 pkt, ze współczynnikiem szpitala 0,87 podanym przez użytkownika", "Punkty z katalogu: 4 067 pkt, bez modyfikatorów", "2 grupy spełniają warunki; wybór należy do świadczeniodawcy.", "Inne możliwe grupy: F73 Inne operacje przepuklin (3 000 pkt, bez współczynnika szpitala)"], `the copied result says whose coefficient it is at ${width}`);
        await type("F72", "1,");
        assert.deepEqual((await rows())[0], ["F72", "4 067 pkt", "4 067 pkt z katalogu × Twój współczynnik 1"], `a trailing comma keeps the number at ${width}`);
        await type("F72", "0,6");
        assert.deepEqual((await rows()).map(row => row.slice(0, 2)), [["F72", "2 440,20 pkt"], ["F73", "3 000 pkt"]], `a typed value never reorders the groups at ${width}`);
        await evaluate("document.querySelector('.own-offer button').click()");
        assert.deepEqual([await rows(), await offers(), await evaluate(`${own("F73")}.value`), await evaluate("document.activeElement.textContent")], [[["F72", "2 440,20 pkt", "4 067 pkt z katalogu × Twój współczynnik 0,6"], ["F73", "1 800 pkt", "3 000 pkt z katalogu × Twój współczynnik 0,6"]], ["Wpisano 0,6 także dla F73."], "0,6", "Wpisano 0,6 także dla F73."], `one press passes the value on and says so at ${width}`);
        await shot(`hospital-coefficient-both-${name}`);
        await type("F73", "0,7");
        assert.deepEqual(await offers(), ["Użyj 0,6 także dla F73", "Użyj 0,7 także dla F72"], `an edit in the other group takes "Wpisano" back at ${width}`);
        await type("F73", "0,6");
        await type("F72", "1,3");
        assert.deepEqual([(await rows())[1][1], await offers()], ["1 800 pkt", ["Użyj 1,3 także dla F73", "Użyj 0,6 także dla F72"]], `the value is copied, not linked, and a later edit is offered again at ${width}`);
        const number = "document.querySelector('.lead-row strong')";
        await evaluate(`${number}.scrollIntoView({ block: "center" })`);
        const [from, to, line] = await evaluate(`(() => { const box = ${number}.getBoundingClientRect(); return [box.left + 1, box.right - 1, box.top + box.height / 2]; })()`);
        for (const [type, at] of [["mousePressed", from], ["mouseMoved", to], ["mouseReleased", to]]) await send("Input.dispatchMouseEvent", { type, x: at, y: line, button: "left", buttons: type === "mouseReleased" ? 0 : 1, clickCount: 1 });
        assert.equal(plain(await evaluate("getSelection().toString()")), "5 287,10 pkt", `the first drag from the field selects the points at ${width}`);
        await evaluate("getSelection().removeAllRanges()");
        await page.tick("M6", true);
        assert.equal(await evaluate(`document.activeElement === ${page.input("M6")}`), true, `the answer to a tick gives the focus back to its box at ${width}`);
        assert.deepEqual([await evaluate(`${own("F72")}.value`), (await rows())[0]], ["1,3", ["F72", "6 100,50 pkt", "4 067 pkt z katalogu × 1,5 (M6 1,2 i Twój współczynnik 1,3)"]], `the coefficient joins a ticked modifier at ${width}`);
        const both = await page.copied();
        assert.match(both, /^Punkty: 6 100,50 pkt, z potwierdzonymi modyfikatorami i współczynnikiem szpitala 1,3 podanym przez użytkownika\nPunkty z katalogu: 4 067 pkt, bez modyfikatorów$/m);
        assert.match(both, /F73 Inne operacje przepuklin \(1 800 pkt, ze współczynnikiem szpitala 0,6 podanym przez użytkownika\)$/m);
        await type("F72", "3");
        const error = `document.getElementById(${own("F72")}.id + "-error")`;
        const shown = `${error}.checkVisibility({ visibilityProperty: true })`, invalid = `[${own("F72")}.getAttribute("aria-invalid"), ${own("F72")}.getAttribute("aria-describedby").includes(${error}.id)]`;
        const ticked = ["F72", "4 880,40 pkt", "z potwierdzonymi modyfikatorami, bez Twojego współczynnika"];
        assert.deepEqual([await evaluate(shown), await evaluate(invalid), (await rows())[0], await skipped()], [false, ["false", false], ticked, []], `no scolding while typing at ${width}`);
        const why = `document.querySelector('.verdict-group[data-group="F72"] .explain')`;
        await evaluate(`${why}.scrollIntoView({ block: "center" })`);
        const [x, y, open] = await evaluate(`(() => { const box = ${why}.querySelector('summary').getBoundingClientRect(); return [box.x + 20, box.y + box.height / 2, ${why}.open]; })()`);
        for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 });
        assert.equal(await evaluate(`${why}.open`), !open, `the first click after a refused value works at ${width}`);
        const refusal = "Wpisz liczbę od 0,5 do 2, najwyżej 4 cyfry po przecinku, np. 1,2.";
        const spoken = `Współczynnik Twojego szpitala dla grupy F72 (opcjonalnie): ${refusal}`;
        assert.deepEqual([await evaluate(shown), await evaluate(`${error}.textContent`), await evaluate(invalid), await skipped(), await offers()], [true, refusal, ["true", true], ["F72"], ["Użyj 0,6 także dla F72"]], `a value out of range is named, left out and not offered at ${width}`);
        await wait("document.getElementById('own-said').textContent");
        assert.equal(await announced(), spoken, `a refused value is announced at ${width}`);
        if (name === "desktop") {
          const pause = () => new Promise(resolve => setTimeout(resolve, 3000));
          await pause();
          await evaluate(`${own("F72")}.focus()`);
          await key("Tab");
          await wait("document.getElementById('own-said').textContent");
          await pause();
          assert.equal(await announced(), spoken, `an earlier announcement does not cut a later one short at ${width}`);
          await wait("!document.getElementById('own-said').textContent");
        }
        assert.match(await page.copied(), /^Punkty: 4 880,40 pkt, z potwierdzonymi modyfikatorami, bez współczynnika szpitala; bazowe 4 067 pkt$/m, `a refused value is not copied at ${width}`);
        await type("F72", "1,23456");
        assert.equal(await announced(), "", `typing again takes the announcement back at ${width}`);
        assert.deepEqual([await evaluate(shown), await evaluate(invalid), await skipped()], [false, ["false", false], []], `typing again takes the error back at ${width}`);
        await key("Enter");
        assert.deepEqual([await evaluate(shown), await evaluate(`${error}.textContent`), (await rows())[0]], [true, refusal, ticked], `too many decimals are explained on Enter at ${width}`);
        const hold = () => evaluate("window.gate = new Promise(release => { window.release = release; }); true");
        const release = async () => { await evaluate("window.release(); window.gate = undefined"); await wait(`${page.current} && !window.held.isConnected`); };
        await hold();
        await page.set("#age", "53");
        await type("F72", "3");
        await evaluate(`window.held = ${own("F72")}`);
        await release();
        await rest();
        assert.deepEqual([await evaluate(errors), await skipped(), await announced()], [[], [], ""], `a rebuilt field is not left while it is typed in at ${width}`);
        await key("Tab");
        assert.deepEqual(await evaluate(errors), [refusal], `a rebuilt field names a refused value when left at ${width}`);
        await wait("document.getElementById('own-said').textContent");
        assert.equal(await announced(), spoken, `a rebuilt field announces a refused value at ${width}`);
        await hold();
        await evaluate(`${page.input("M6")}.click()`);
        await type("F72", "1,");
        await evaluate(`window.held = ${own("F72")}`);
        await release();
        await key("3");
        assert.deepEqual(await evaluate(`[document.activeElement === ${own("F72")}, ${own("F72")}.value, ${page.input("M6")}.checked]`), [true, "1,3", false], `the answer to a tick does not take the focus from the own field at ${width}`);
        await evaluate(`document.activeElement.blur(); window.held = ${own("F72")}`);
        await page.set("#age", "54");
        await wait(`${page.current} && !window.held.isConnected`);
        assert.equal(await evaluate("document.activeElement === document.body"), true, `the box left alone is not focused by a later answer at ${width}`);
        await page.set("#age", "52");
        await type("F73", "1,25");
        await evaluate(`${own("F73")}.setSelectionRange(2, 3); window.held = ${own("F73")}`);
        await wait(`${page.current} && !window.held.isConnected`);
        assert.deepEqual(await evaluate(`[document.activeElement === ${own("F73")}, ${own("F73")}.value, ${own("F73")}.selectionStart, ${own("F73")}.selectionEnd]`), [true, "1,25", 2, 3], `a new answer does not interrupt typing at ${width}`);
        assert.deepEqual(await evaluate("[localStorage.length + sessionStorage.length, location.search + location.hash, JSON.stringify(window.sent).includes('1,')]"), [0, "", false], `the value stays on the page at ${width}`);
        await type("F72", "3");
        await key("Tab");
        await evaluate("document.getElementById('clear-case').click()");
        await rest();
        assert.equal(await announced(), "", `a cleared case announces nothing at ${width}`);
        for (const [selector, text] of [["#admitted", "12.12.2026"], ["#discharged", "14.12.2026"], ["#age", "51"], ["#wards input[role=combobox]", "4500"], ["#principal input", "K40.9"]]) await page.set(selector, text);
        await wait(page.current);
        assert.deepEqual([await evaluate(`${own("F72")}.value + ${own("F73")}.value`), await rows()], ["", nothing], `a cleared case forgets the value at ${width}`);
      }
      await page.done();
    },
    async "former modifier symbol"() {
      const page = await modifierCase(false);
      for (const [name, width, height] of WIDTHS) {
        await size(width, height);
        await page.fill();
        assert.equal((await page.boxes())[1][1], "Potwierdzam warunki: dopłata z § 17 ust. 6a", `the live bundle keeps its label at ${width}`);
        await page.tick("manual-17-6a", true);
        assert.deepEqual(await page.sent(), ["manual-17-6a"]);
        await evaluate("window.released = true");
        await page.set("#age", "52");
        await wait(`${page.current} && ${page.input("M17")}?.checked`);
        await page.tick("17.18", true);
        await page.tick("17.18", false);
        assert.deepEqual(await page.sent(), ["manual-17-6a"], `unticking another modifier keeps the former symbol at ${width}`);
        assert.equal(await page.lead(), "5 693,80 pkt");
        await page.tick("M17", false);
        assert.equal(await page.lead(), "4 067 pkt", `unticking M17 takes the surcharge away at ${width}`);
        assert.deepEqual(await page.sent(), []);
        assert.deepEqual((await page.boxes())[1], ["false", "Potwierdzam warunki: modyfikator M17 (§ 17 ust. 6a)", "wartość +1 626,80 pkt"]);
        assert.doesNotMatch(await page.copied(), /Zastosowano/, `the copied result drops M17 at ${width}`);
        await evaluate(`${page.input("M17")}.scrollIntoView({ block: "center" })`);
        await shot(`modifier-unticked-${name}`);
        await page.tick("M17", true);
        assert.deepEqual(await page.sent(), ["M17"]);
      }
      await page.done();
    },
    async "grouper sets"() {
      await send("Emulation.setFocusEmulationEnabled", { enabled: true });
      const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
        const real = window.fetch, json = value => new Response(JSON.stringify(value));
        window.copiedLinks = [];
        window.searchCalls = [];
        Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: async text => { window.copiedLinks.push(text); } } });
        const codes = {
          "icd10-pl": {
            "M16.0": { code: "M16.0", kind: "category", label: "Pierwotna koksartroza, obustronna", source_attributes: {} },
            "K40.9": { code: "K40.9", kind: "category", label: "Przepuklina pachwinowa", source_attributes: {} },
          },
          "icd9-pl": {
            "81.512": { code: "81.512", kind: "classification", label: "Endoprotezoplastyka całkowita biodra", source_attributes: { status: "A", data_od: "2020-01-01" } },
            "00.781": { code: "00.781", kind: "classification", label: "Powierzchnia stawowa metal-polietylen", source_attributes: { status: "A", data_od: "2020-01-01" } },
            "53.04": { code: "53.04", kind: "classification", label: "Operacja przepukliny z wszczepem", source_attributes: { status: "A", data_od: "2020-01-01" } },
            "53.00": { code: "53.00", kind: "classification", label: "Stara procedura", source_attributes: { status: "A", data_od: "2020-01-01", data_do: "2026-12-31" } },
          },
        };
        window.fetch = async (address, options) => {
          if (address === "/api/v1/releases") return json({ releases: [{ system: "icd10-pl", release_id: "r10", version: "1", count: 10 }, { system: "icd9-pl", release_id: "r9", version: "1", count: 10 }], grouping: { available: true } });
          if (address === "/api/v1/grouping/dictionaries") return json({
            specialties: { entries: [{ code: "4580", name: "Oddział chirurgii urazowo-ortopedycznej", section: "Oddziały szpitalne", derived: false }, { code: "4500", name: "Oddział chirurgii ogólnej", section: "Oddziały szpitalne", derived: false }] },
            discharge_modes: { entries: [] },
            wards: [{ slug: "ortopedia-i-traumatologia", name: "ortopedia i traumatologia", specialty: "4580" }, { slug: "chirurgia-ogolna", name: "chirurgia ogólna", specialty: "4500" }],
          });
          if (address === "/api/v1/grouping/fitting-codes") return json({ schema: "minos.fitting-codes.v2", codes: [], patients_source: null });
          if (address === "/api/v1/search") {
            const body = JSON.parse(options.body);
            window.searchCalls.push(body);
            const hit = (codes[body.system] || {})[String(body.query || "").toUpperCase()];
            return json({ results: hit ? [hit] : [] });
          }
          if (address === "/api/v1/group") {
            const body = JSON.parse(options.body);
            const declared = body.declared_modifiers || [];
            const modifiers = [{ symbol: "M6", source_citation: "§ 17", outcome: declared.includes("M6") ? "applied" : "possible", coefficient_millionths: 1100000, would_add_hundredths: 100000 }];
            const total = declared.includes("M6") ? 1100000 : 1000000;
            const value = hundredths => ({ total_hundredths: hundredths, base_hundredths: hundredths, standard_hundredths: null, reason: "standard_value", measure: "hospitalization", explanation: "Standardowa wartość." });
            const group = { catalog: "1a", group: "H13", title: "Endoprotezoplastyka pierwotna całkowita biodra", status: "valid", conditions: "met", catalog_row: 1, product_code: "5.51.01.0008013", base_points: value(1000000), final_points: { total_hundredths: total, notes: [], modifiers }, trace: [], roots: [], routing_trace: null, reasons: [], explanations: [] };
            return json({ schema: "minos.grouping.v1", schema_version: 1, status: "evaluated", tariff_status: "bound", service_date: body.service_date, groups: [group], ranking: [{ catalog: "1a", group: "H13" }], near_misses: [], missing_codes: [], missing_codes_total: 0, not_evaluated: [], limitations: [], preparation: { products: [], procedures: [], secondary_diagnoses: [], trace: [], ward_adjusted_days: 4 }, disclaimer: "Wynik referencyjny.", sources: { catalog_knowledge_as_of: "2027-01-01" }, dataset_id: "x", database_sha256: "x" });
          }
          return real(address, options);
        };
      })()` });
      const setField = (selector, text) => evaluate(`(() => { const field = document.querySelector(${jsLiteral(selector)}); field.value = ${jsLiteral(text)}; field.dispatchEvent(new Event("input", { bubbles: true })); field.dispatchEvent(new Event("change", { bubbles: true })); })()`);
      try {
        for (const [name, width, height] of [["desktop", 1280, 900], ["narrow", 320, 640]]) {
          await size(width, height);
          await open("/gruper");
          await evaluate("localStorage.clear()");
          await open("/gruper");
          await wait("!document.getElementById('group-fields').disabled && document.querySelectorAll('#ready-sets .set-chip').length === 5");
          await evaluate("window.searchCalls.length = 0; document.querySelector('#ready-sets .set-chip[data-set-id=\"proteza-biodra\"]').click()");
          await wait("document.querySelector('#principal input').value === 'M16.0' && document.getElementById('set-active-bar').hidden === false && document.querySelector('#principal .field-hint').textContent.includes('koksartroza')");
          assert.equal(await evaluate("window.searchCalls.length"), 3, `ready set verifies each distinct code once (not 2x) at ${width}`);
          assert.notEqual(await evaluate("getComputedStyle(document.getElementById('set-invalid-codes')).display"), "none", "live region stays mounted");
          assert.deepEqual(
            await evaluate("[document.querySelector('#wards input[role=combobox]').value, Array.from(document.querySelectorAll('#procedures input[role=combobox]')).map(i => i.value), localStorage.length]"),
            ["4580", ["81.512", "00.781"], 0],
            `ready set fills fields without touching storage at ${width}`,
          );
          assert.match(await evaluate("document.getElementById('set-active-text').textContent"), /Użyto zestawu: Proteza biodra\./);
          for (const [sel, val] of [["#admitted", "02.01.2027"], ["#discharged", "06.01.2027"], ["#age", "68"]]) await setField(sel, val);
          await wait("document.querySelector('.result-lead') && !document.querySelector('.grouper-result.is-stale')");
          await evaluate("document.querySelector('input[data-symbol=\"M6\"]').click()");
          await wait("document.querySelector('input[data-symbol=\"M6\"]').checked && !document.querySelector('.grouper-result.is-stale')");
          await setField("input[data-own='1a/H13']", "1,15");
          assert.match(await evaluate("document.getElementById('set-active-text').textContent"), /\(zmieniono\)/);
          await evaluate("document.getElementById('save-set-toggle').click()");
          await wait("!document.getElementById('save-set-panel').hidden");
          await setField("#set-name-input", "Biodro oddział");
          await evaluate("document.getElementById('save-set-confirm').click()");
          await wait("document.getElementById('save-set-panel').hidden && document.querySelectorAll('#own-sets .own-set-row').length === 1");
          const stored = await evaluate("JSON.parse(localStorage.getItem('minos.grouper.sets.v1'))");
          assert.equal(stored.sets[0].name, "Biodro oddział");
          assert.deepEqual(stored.sets[0].modifiers, ["M6"]);
          assert.deepEqual(stored.sets[0].own, { "1a/H13": "1,15" });
          assert.equal("admitted_on" in stored.sets[0], false);
          assert.equal("age" in stored.sets[0], false);
          assert.equal(await evaluate("document.documentElement.scrollWidth <= window.innerWidth"), true, `no horizontal overflow at ${width}`);
          await shot(`grouper-sets-${name}`);
          await evaluate("document.querySelector('#own-sets .own-set-rename-btn').click()");
          await wait("Boolean(document.querySelector('#own-sets .own-set-rename input'))");
          await setField("#own-sets .own-set-rename input", "Biodro M6");
          await evaluate("document.querySelector('#own-sets .own-set-rename input').focus()");
          await key("Enter");
          await wait("document.querySelector('#own-sets .own-set-apply')?.textContent === 'Biodro M6'");
          await evaluate("document.querySelector('#own-sets .own-set-actions button').click()");
          await wait("window.copiedLinks.length > 0");
          const sharedUrl = await evaluate("window.copiedLinks.at(-1)");
          assert.match(sharedUrl, /#zestaw=1/);
          assert.equal(sharedUrl.includes("1,15"), false, "hospital coefficient is never in shared link");
          assert.equal(sharedUrl.includes("02.01.2027"), false, "dates are never in shared link");
          await evaluate("document.querySelector('#own-sets .own-set-actions button:last-child').click()");
          await wait("document.getElementById('own-sets-wrap').hidden && localStorage.length === 0");
          await open("/gruper#zestaw=1&nazwa=Stary+kod&oddzial=4500&rz=K40.9&p=53.00,99.99");
          await wait("document.querySelector('#principal input')?.value === 'K40.9' && !document.getElementById('set-active-bar').hidden");
          for (const [sel, val] of [["#admitted", "02.01.2027"], ["#discharged", "04.01.2027"], ["#age", "55"]]) await setField(sel, val);
          await wait("document.getElementById('set-invalid-codes').textContent.includes('53.00')");
          const invalidNotice = await evaluate("document.getElementById('set-invalid-codes').textContent");
          assert.ok(invalidNotice.includes("53.00") && invalidNotice.includes("99.99"), `invalid codes named: ${invalidNotice}`);
          assert.deepEqual(
            await evaluate("Array.from(document.querySelectorAll('#procedures input[role=combobox]')).map(i => i.value)"),
            ["53.00", "99.99"],
            "invalid codes are kept in the form, not silently dropped",
          );
          assert.equal(await evaluate("localStorage.length"), 0, "opening a shared link writes no storage");
          if (name === "narrow") {
            await evaluate("document.getElementById('set-invalid-codes').scrollIntoView({ block: 'center' })");
            await shot("grouper-sets-invalid-narrow");
          }
          for (const [sel, val] of [["#admitted", "02.12.2026"], ["#discharged", "04.12.2026"]]) await setField(sel, val);
          await wait("document.querySelector('#procedures .field-hint').textContent === 'Stara procedura'");
          const afterValidDate = await evaluate("document.getElementById('set-invalid-codes').textContent");
          assert.equal(afterValidDate.includes("53.00"), false, "53.00 is no longer flagged once service date moves into its window");
          assert.equal(afterValidDate.includes("99.99"), true, "99.99 stays named");
          await evaluate("document.getElementById('save-shared-set').click()");
          await wait("!document.getElementById('save-set-panel').hidden");
          await evaluate("document.getElementById('save-set-confirm').click()");
          await wait("document.querySelectorAll('#own-sets .own-set-row').length === 1");
          await evaluate("document.querySelector('#own-sets .own-set-rename-btn').click()");
          await wait("Boolean(document.querySelector('#own-sets .own-set-rename input')) && document.querySelector('#own-sets .own-set-row').classList.contains('is-active')");
          await evaluate("document.getElementById('clear-case').click()");
          await wait("!document.querySelector('#own-sets .own-set-rename input') && document.getElementById('set-invalid-codes').textContent === ''");
          await evaluate("document.querySelector('#own-sets .own-set-apply').click()");
          await wait("document.getElementById('set-invalid-codes').textContent.includes('99.99')");
          await evaluate("document.querySelector('#own-sets .own-set-actions button:last-child').click()");
          await wait("document.getElementById('set-invalid-codes').textContent === '' && localStorage.length === 0");
        }
      } finally {
        await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
        await evaluate("localStorage.clear()");
      }
    },
  };

  for (const [name, check] of Object.entries(checks)) {
    if (only && !name.includes(only)) continue;
    await check();
    assert.deepEqual(errors, [], name);
    console.log(`Fewer steps: ${name} passed.`);
  }
} finally {
  if (socket) socket.close();
  await chrome.close();
}
