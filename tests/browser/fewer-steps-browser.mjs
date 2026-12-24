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
const args = ["--headless=new", "--no-sandbox", "--disable-gpu", "--disable-background-networking", "--disable-extensions", "--no-first-run", "--remote-debugging-port=0", "about:blank"];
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
    assert.ok(!result.exceptionDetails, expression);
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
  const size = (width, height) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 500 });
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
        assert.equal(await evaluate(`${status}.textContent`), `Nic nie znaleziono dla „${asked}”. Sprawdź pisownię albo otwórz: katalog JGP, słownik ICD-10, słownik ICD-9.`);
        assert.deepEqual(await evaluate(`[...${status}.querySelectorAll('a')].map(link => link.getAttribute('href'))`), ["/jgp", "/slowniki/icd-10", "/slowniki/icd-9"]);
        assert.deepEqual(await evaluate("[...document.querySelectorAll('.result-group')].map(card => card.checkVisibility())"), [false, false, false], "no empty card stays");
        await fits(`with a long empty query at ${width}`);
        await shot(`empty-${name}`);
        await evaluate("window.answer = { 'icd9-pl': { suggestions: ['kolonoskopia'] } }; true");
        await search("kolonskopia");
        assert.deepEqual(await evaluate("[...document.querySelectorAll('.result-group')].filter(card => card.checkVisibility()).map(card => card.dataset.system)"), ["icd9-pl"], "a suggestion stays in sight");
        await evaluate("window.answer = { 'icd10-pl': { results: [{ code: 'J18', label: 'Zapalenie płuc', match_type: 'exact_code' }] } }; true");
        await search("j18");
        assert.deepEqual(await evaluate("[...document.querySelectorAll('.result-group')].map(card => card.checkVisibility())"), [true, true, true], "one answer keeps every searched source in sight");
        assert.ok(!(await evaluate(`${status}.textContent`)).includes("Nic nie znaleziono"));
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
        assert.deepEqual(await wards("chir", "54"), ["4540", "4500", "4530", "4501", "4541"], "the remembered ward leads");
        assert.ok(await evaluate("document.querySelector('#wards [role=option]').textContent.includes('Twój oddział')"));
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
