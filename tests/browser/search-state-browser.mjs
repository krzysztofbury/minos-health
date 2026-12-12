/* Why: queries never leave this check; it reports check names, counts and widths only. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, writeFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { waitForDevToolsPort } from "./devtools-port.mjs";

const [, , executable, url, output, query = "kolonoskopia"] = process.argv;
assert.ok(executable && url && output, "Usage: node search-state-browser.mjs CHROMIUM URL OUTPUT [NAME]");
assert.ok(query.length > 0 && query.length <= 120);
const origin = new URL(url);
assert.equal(origin.protocol, "http:", "This check is local-only");
assert.equal(origin.hostname, "minoshealth.pl");
const home = new URL("/", url).href;
const WARD_KEY = "minos.search.ward.v1";
const TTL_MS = 90 * 24 * 60 * 60 * 1000;
await mkdir(output, { recursive: true });
const profile = await mkdtemp(path.join(os.tmpdir(), "ss-"));
const browser = spawn(executable, ["--host-resolver-rules=MAP minoshealth.pl 127.0.0.1", "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-background-networking", "--disable-extensions", "--no-first-run", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "about:blank"], { stdio: ["ignore", "pipe", "pipe"] });
browser.stdout.resume(); browser.stderr.resume();
let socket;
try {
  const port = await waitForDevToolsPort(browser, profile);
  let target;
  for (let attempt = 0; attempt < 100 && !target; attempt++) {
    try { target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(item => item.type === "page"); } catch { if (browser.exitCode !== null) throw new Error("browser startup failed"); }
    if (!target) await new Promise(resolve => setTimeout(resolve, 50));
  }
  assert.ok(target, "browser target unavailable");
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener("open", resolve, { once: true }); socket.addEventListener("error", reject, { once: true }); });
  let id = 0, shape = null;
  const pending = new Map(), errors = [], requests = [];
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const value = ++id;
    const timer = setTimeout(() => { pending.delete(value); reject(new Error("browser protocol deadline")); }, 15000);
    pending.set(value, { resolve: result => { clearTimeout(timer); resolve(result); }, reject: error => { clearTimeout(timer); reject(error); } });
    socket.send(JSON.stringify({ id: value, method, params }));
  });
  socket.addEventListener("message", async ({ data }) => {
    const message = JSON.parse(data);
    if (message.id) {
      const callback = pending.get(message.id); pending.delete(message.id);
      if (callback) { if (message.error) callback.reject(new Error("browser protocol failed")); else callback.resolve(message.result); }
    } else if (message.method === "Runtime.exceptionThrown") errors.push("runtime exception");
    else if (message.method === "Network.requestWillBeSent") requests.push(message.params.request);
    else if (message.method === "Fetch.requestPaused") {
      const { requestId, request } = message.params;
      if (shape) await shape(JSON.parse(request.postData || "{}").system);
      await send("Fetch.continueRequest", { requestId });
    }
  });
  const evaluate = async expression => {
    const answer = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    assert.ok(!answer.exceptionDetails, "search state browser evaluation failed");
    return answer.result.value;
  };
  const wait = async expression => {
    for (let attempt = 0; attempt < 400; attempt++) {
      if (await evaluate(expression)) return;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    throw new Error("search state browser deadline");
  };
  const key = async (name, code) => {
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: name, code: name, windowsVirtualKeyCode: code, text: name === "Enter" ? "\r" : "" });
    await send("Input.dispatchKeyEvent", { type: "keyUp", key: name, code: name, windowsVirtualKeyCode: code });
  };
  const settled = '[...document.querySelectorAll(".result-group")].length > 0 && [...document.querySelectorAll(".result-group")].every(node => ["ready", "uncovered", "failed"].includes(node.dataset.searchState))';
  const open = async (address = home) => {
    await send("Page.navigate", { url: "about:blank" });
    await wait('location.href === "about:blank"');
    await send("Page.navigate", { url: address });
    await wait('document.readyState !== "loading" && Boolean(document.querySelector("#ward-select"))');
  };
  const ready = () => wait('document.querySelector("#query") && !document.querySelector("#query").disabled');
  const search = async (text = query) => {
    await ready();
    await evaluate('document.querySelector("#query").focus()');
    await send("Input.insertText", { text });
    await key("Enter", 13);
    await wait(settled);
    await evaluate("document.fonts.ready.then(() => true)");
  };
  const chooseWard = slug => evaluate(`(() => { const select = document.querySelector("#ward-select"); select.focus(); select.value = ${JSON.stringify(slug)}; select.dispatchEvent(new Event("change", { bubbles: true })); return select.value; })()`);
  const answerFor = text => evaluate(`fetch("/api/v1/search", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "omit", body: JSON.stringify({ system: "jgp", query: ${JSON.stringify(text)}, limit: 10 }) }).then(response => response.json())`);
  const shown = () => evaluate(String.raw`(() => {
    const section = document.querySelector("#results-jgp");
    const code = node => node.querySelector(".code-chip").textContent.trim();
    const notice = section.querySelector(".ward-notice");
    const toggle = section.querySelector(".ward-toggle");
    return {
      groups: [...section.querySelectorAll(":scope > .result-list > li > .result")].map(code),
      procedureGroups: [...section.querySelectorAll(".procedure-group")].map(code),
      outsideBadges: [...section.querySelectorAll(".badge")].filter(node => node.textContent === "poza oddziałem").map(node => code(node.closest("a"))),
      notice: notice ? notice.textContent.replace(/\s+/g, " ").trim() : null,
      toggle: toggle ? { text: toggle.textContent, height: Math.round(toggle.getBoundingClientRect().height), focused: document.activeElement === toggle } : null,
    };
  })()`);
  const allGroups = answer => [...answer.results, ...answer.procedures.results.flatMap(procedure => [...procedure.groups, ...procedure.billable_children.flatMap(child => child.groups ?? [])])];
  const stored = () => evaluate(`localStorage.getItem(${JSON.stringify(WARD_KEY)})`);
  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable");
  // Why: DOMContentLoaded follows the deferred page script, so this is the ward the page decided before any answer could paint.
  await send("Page.addScriptToEvaluateOnNewDocument", { source: 'document.addEventListener("DOMContentLoaded", () => { const select = document.querySelector("#ward-select"); window.__wardAtLoad = select ? [select.value, document.querySelector("#ward-clear").hidden] : null; });' });

  await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await open();
  await ready();
  await evaluate("localStorage.clear(); true");
  const answer = await answerFor(query);
  const groups = allGroups(answer);
  assert.ok(groups.every(group => Array.isArray(group.wards)), "every group in the answer names its wards");
  const options = await evaluate('[...document.querySelectorAll("#ward-select option")].map(option => option.value).filter(Boolean)');
  const listedGroups = answer.procedures.results.flatMap(procedure => procedure.groups);
  const mixed = list => slug => list.some(group => group.wards.includes(slug)) && list.some(group => !group.wards.includes(slug));
  // Why: a ward that splits both the group list and the procedures' groups makes every narrowing path visible.
  const ward = options.find(slug => mixed(answer.results)(slug) && mixed(listedGroups)(slug));
  assert.ok(ward, "the name must reach groups and procedure groups both inside and outside some ward");
  const away = new Set(groups.filter(group => !group.wards.includes(ward)).map(group => group.code)).size;

  assert.equal(await evaluate('document.querySelector("#ward-select").value'), "", "no ward is chosen by default");
  assert.equal(await chooseWard(ward), ward);
  const record = JSON.parse(await stored());
  assert.deepEqual(Object.keys(record).sort(), ["expires_at_ms", "version", "ward"], "the ward record holds only its version, ward and expiry");
  assert.equal(record.ward, ward);
  assert.ok(record.expires_at_ms > Date.now() + TTL_MS - 60000 && record.expires_at_ms <= Date.now() + TTL_MS, "the ward is remembered for 90 days");
  assert.deepEqual(await evaluate("Object.keys(localStorage)"), [WARD_KEY], "choosing a ward stores nothing else");

  for (const [name, width, height] of [["desktop", 1280, 900], ["phone", 360, 780]]) {
    await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 500 });
    await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/v1/search", requestStage: "Request" }] });
    shape = async system => { if (system === "icd10-pl") await new Promise(resolve => setTimeout(resolve, 500)); };
    await open();
    await wait("Boolean(window.__wardAtLoad)");
    assert.deepEqual(await evaluate("window.__wardAtLoad"), [ward, false], name + ": the remembered ward is chosen, with its clear button, when the page script has run");
    await ready();
    await evaluate('window.__tops = []; (function sample() { const figure = document.querySelector("#results-jgp .points"); window.__tops.push(figure ? Math.round(figure.getBoundingClientRect().top + scrollY) : null); requestAnimationFrame(sample); })(); true');
    await search();
    await new Promise(resolve => setTimeout(resolve, 300));
    await send("Fetch.disable");
    shape = null;
    const tops = (await evaluate("window.__tops")).filter(top => top !== null);
    assert.ok(tops.length >= 10, name + ": the first points paint before the slow section answers");
    assert.deepEqual([...new Set(tops)], [tops[0]], name + ": the narrowed points never move after they paint");
    const narrowed = await shown();
    const inside = code => groups.find(group => group.code === code).wards.includes(ward);
    assert.ok(narrowed.groups.length + narrowed.procedureGroups.length > 0, name + ": groups of the ward stay");
    assert.ok([...narrowed.groups, ...narrowed.procedureGroups].every(inside), name + ": only groups of the ward show");
    assert.deepEqual(narrowed.groups, answer.results.filter(group => group.wards.includes(ward)).map(group => group.code), name + ": the ward keeps the answer's order");
    assert.match(narrowed.notice, new RegExp("^Oddział: .+\\. Ukryto " + away + " grup[ay]? spoza jego zakresu\\. Pokaż wszystkie$"), name + ": the notice counts every group it hid");
    assert.ok(narrowed.toggle && narrowed.toggle.height >= 44, name + ": show all is a 44 px tap target");
    const controls = await evaluate('["#ward-select", "#ward-clear"].map(selector => Math.round(document.querySelector(selector).getBoundingClientRect().height))');
    assert.ok(controls.every(size => size >= 44), name + ": the ward controls are 44 px tap targets");
    assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth"), name + ": no horizontal overflow with a ward");
    const image = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
    await writeFile(path.join(output, "ward-" + name + ".png"), Buffer.from(image.data, "base64"));

    await evaluate('document.querySelector("#results-jgp .ward-toggle").focus(); true');
    await key("Enter", 13);
    await wait('document.querySelector("#results-jgp .ward-toggle").textContent === "Tylko mój oddział"');
    const all = await shown();
    assert.deepEqual(all.groups, answer.results.map(group => group.code), name + ": show all brings back every group in the answer's order");
    assert.deepEqual([...new Set(all.outsideBadges)].sort(), [...new Set(groups.filter(group => !group.wards.includes(ward)).map(group => group.code))].sort(), name + ": every group outside the ward says so");
    assert.ok(all.toggle.focused, name + ": focus stays on the toggle");
    assert.match(all.notice, new RegExp("Pokazuję też " + away + " grup[ay]? spoza jego zakresu"), name + ": the notice says what is shown");
    assert.equal(await evaluate("document.getAnimations().length"), 0, name + ": a keyboard toggle does not animate");
    await key("Enter", 13);
    await wait('document.querySelector("#results-jgp .ward-toggle").textContent === "Pokaż wszystkie"');
    assert.deepEqual((await shown()).groups, narrowed.groups, name + ": the toggle narrows again");
    assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth"), name + ": no horizontal overflow after show all");
  }

  await evaluate('document.querySelector("#ward-clear").click(); true');
  const cleared = await shown();
  assert.equal(await stored(), null, "clearing forgets the ward");
  assert.deepEqual([cleared.notice, cleared.groups], [null, answer.results.map(group => group.code)], "clearing shows every group without a notice");
  assert.deepEqual(await evaluate('[document.querySelector("#ward-select").value, document.activeElement.id, document.querySelector("#ward-clear").hidden]'), ["", "ward-select", true], "clearing returns focus to the picker and hides the clear button");

  for (const [label, record] of [["an unknown ward", { version: 1, ward: "constructor", expires_at_ms: Date.now() + 1000 }], ["an expired ward", { version: 1, ward, expires_at_ms: Date.now() - 1 }], ["a far expiry", { version: 1, ward, expires_at_ms: Date.now() + 2 * TTL_MS }], ["an extra field", { version: 1, ward, expires_at_ms: Date.now() + 1000, query }]]) {
    await evaluate(`localStorage.setItem(${JSON.stringify(WARD_KEY)}, ${JSON.stringify(JSON.stringify(record))}); true`);
    await open();
    await wait("Boolean(window.__wardAtLoad)");
    assert.deepEqual([(await evaluate("window.__wardAtLoad"))[0], await stored()], ["", null], label + " is dropped, not applied");
  }

  assert.deepEqual(errors, []);
  const searches = requests.filter(request => request.url.endsWith("/api/v1/search"));
  assert.ok(searches.length && searches.every(request => request.method === "POST"));
  assert.ok(requests.every(request => !new URL(request.url).search), "query URL observed");
  assert.ok(searches.every(request => !("ward" in JSON.parse(request.postData || "{}"))), "the ward never leaves the browser");
  console.log("Search state browser passed: a ward picked by name narrows JGP groups in the browser, counts what it hid, shows all and back from the keyboard without motion, is remembered for 90 days and chosen before the first paint, painted points stay still, clears in place, refuses bad records, 44 px targets and no overflow at 360 px, POST-only search.");
} finally {
  if (socket) socket.close();
  browser.kill("SIGTERM");
  await Promise.race([new Promise(resolve => { if (browser.exitCode !== null || browser.signalCode !== null) resolve(); else browser.once("exit", resolve); }), new Promise(resolve => setTimeout(resolve, 3000))]);
  if (browser.exitCode === null && browser.signalCode === null) {
    browser.kill("SIGKILL");
    await new Promise(resolve => browser.once("exit", resolve));
  }
  await rm(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 });
}
