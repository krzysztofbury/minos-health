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
