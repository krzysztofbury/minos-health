import assert from "node:assert/strict";
import { readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { waitForDevToolsPort } from "./devtools-port.mjs";
import { jsLiteral } from "./js-literal.mjs";
import { launchChrome } from "./launch-chrome.mjs";

const [, , executable, url, output, bodyFile, expected, product = "5.52.01.0001363", optionsJson = "{}"] = process.argv;
assert.ok(executable && url && output && bodyFile && expected);
const body = JSON.parse(await readFile(bodyFile, "utf8"));
const options = { principalName: "", principalPick: "", wardName: "", wardSlug: "", ...JSON.parse(optionsJson) };
const chrome = launchChrome(executable, "minos-grouping-browser-", ["--headless=new", "--no-sandbox", "--disable-gpu", "--disable-background-networking", "--disable-extensions", "--no-first-run", "--remote-debugging-port=0", ...(url.startsWith("http:") ? ["--host-resolver-rules=MAP minoshealth.pl 127.0.0.1"] : []), "about:blank"]);
const { browser, profile } = chrome;
browser.stdout.resume(); browser.stderr.resume();
let socket;
try {
  const port = await waitForDevToolsPort(browser, profile);
  let target;
  for (let i = 0; i < 100 && !target; i++) {
    target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(t => t.type === "page");
    if (!target) await new Promise(r => setTimeout(r, 50));
  }
  assert.ok(target);
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => { socket.addEventListener("open", resolve, { once: true }); socket.addEventListener("error", reject, { once: true }); });
  let id = 0, held = null, hold = false, busy = false, limited = null, failSearch = false, busySearch = false;
  const pending = new Map(), errors = [], requests = [], grouped = [];
  socket.addEventListener("message", ({ data }) => {
    const message = JSON.parse(data);
    if (message.id) { const cb = pending.get(message.id); pending.delete(message.id); if (message.error) cb.reject(new Error(message.error.message)); else cb.resolve(message.result); }
    else if (message.method === "Runtime.exceptionThrown") errors.push("runtime exception");
    else if (message.method === "Network.requestWillBeSent") {
      requests.push(message.params.request.url);
      if (new URL(message.params.request.url).pathname === "/api/v1/group") grouped.push({ id: message.params.requestId, method: message.params.request.method, body: message.params.request.postData || "", at: message.params.timestamp * 1000 });
    }
    else if (message.method === "Fetch.requestPaused" && new URL(message.params.request.url).pathname === "/api/v1/search" && busySearch) {
      void send("Fetch.fulfillRequest", { requestId: message.params.requestId, responseCode: 429, responseHeaders: [{ name: "Content-Type", value: "application/json" }, { name: "Retry-After", value: "1" }], body: Buffer.from(JSON.stringify({ error: { code: "busy" } })).toString("base64") });
    }
    else if (message.method === "Fetch.requestPaused" && new URL(message.params.request.url).pathname === "/api/v1/search") {
      void send(failSearch ? "Fetch.failRequest" : "Fetch.continueRequest", failSearch ? { requestId: message.params.requestId, errorReason: "Failed" } : { requestId: message.params.requestId });
    }
    else if (message.method === "Fetch.requestPaused") {
      if (busy) void send("Fetch.fulfillRequest", { requestId: message.params.requestId, responseCode: 429, responseHeaders: [{ name: "Content-Type", value: "application/json" }, { name: "Retry-After", value: "1" }], body: Buffer.from(JSON.stringify({ error: { code: "busy" } })).toString("base64") });
      else if (limited) { const headers = limited; limited = null; void refuse(message.params.requestId, headers); }
      else if (hold) { held = message.params.requestId; hold = false; }
      else void send("Fetch.continueRequest", { requestId: message.params.requestId });
    }
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => { const n = ++id; pending.set(n, { resolve, reject }); socket.send(JSON.stringify({ id: n, method, params })); });
  // Why: Cloudflare's own refusal is plain text without the API's code, and Retry-After counts down to the end of its block.
  const refuse = (requestId, retryAfter, responseCode = 429) => send("Fetch.fulfillRequest", { requestId, responseCode, responseHeaders: [{ name: "Content-Type", value: "text/plain; charset=UTF-8" }, ...retryAfter], body: Buffer.from("error code: 1015\n").toString("base64") });
  const evaluate = async expression => { const r = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true }); assert.ok(!r.exceptionDetails, JSON.stringify(r.exceptionDetails)); return r.result.value; };
  const wait = async expression => { for (let i = 0; i < 400; i++) { if (await evaluate(expression)) return; await new Promise(r => setTimeout(r, 50)); } throw new Error("Grouping browser timed out: " + expression); };
  const pause = ms => new Promise(r => setTimeout(r, ms));
  const shot = async (name, full = true) => { const image = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: full }); await writeFile(path.join(output, name + ".png"), Buffer.from(image.data, "base64")); };
  const q = jsLiteral;
  const set = async (selector, value) => evaluate(`(() => { const e=document.querySelector(${q(selector)}); e.focus(); e.value=${jsLiteral(value)}; e.dispatchEvent(new Event('input',{bubbles:true})); e.blur(); })()`);
  const click = async selector => evaluate(`document.querySelector(${q(selector)}).click()`);
  const key = async name => { const code = { ArrowDown: 40, Enter: 13, Escape: 27, Tab: 9 }[name]; await send("Input.dispatchKeyEvent", { type: "keyDown", key: name, windowsVirtualKeyCode: code }); await send("Input.dispatchKeyEvent", { type: "keyUp", key: name, windowsVirtualKeyCode: code }); };
  // Why: a clerk types one character at a time, which exercises the masks and the settle delay.
  const type = async (selector, text, gap = 0) => { await evaluate(`(() => { const e=document.querySelector(${q(selector)}); e.focus(); e.value=''; })()`); for (const ch of gap ? text : [text]) { await send("Input.insertText", { text: ch }); if (gap) await pause(gap); } };
  const blur = async () => evaluate("document.activeElement && document.activeElement.blur()");
  const pl = iso => iso.split("-").reverse().join(".");
  const settled = "document.querySelector('.result-lead') && !document.getElementById('group-result').classList.contains('is-stale')";
  const leadTop = "Math.round(document.querySelector('.lead-points strong').getBoundingClientRect().top + scrollY)";
  const opinionLink = "document.querySelector('.opinion-open').checkVisibility()";
  async function pick(selector, query, chip) {
    await type(selector + " input[role=combobox]", query);
    await wait(`document.querySelector(${q(selector + " [role=option]")}) !== null`);
    assert.equal(await evaluate(`document.querySelector(${q(selector + " input[role=combobox]")}).getAttribute('aria-expanded')`), "true");
    const chips = await evaluate(`Array.from(document.querySelectorAll(${q(selector + " [role=option] .code-chip")})).map(c => c.textContent)`);
    const at = chips.indexOf(chip);
    assert.ok(at >= 0, query + " offers " + chip + ": " + chips.join(","));
    for (let i = 0; i <= at; i++) await key("ArrowDown");
    assert.equal(await evaluate(`(() => { const input=document.querySelector(${q(selector + " input[role=combobox]")}); const o=document.getElementById(input.getAttribute('aria-activedescendant')); return o.getAttribute('aria-selected') + ' ' + o.querySelector('.code-chip').textContent; })()`), "true " + chip);
    await key("Enter");
    assert.equal(await evaluate(`document.querySelector(${q(selector + " input[role=combobox]")}).value`), chip);
    assert.equal(await evaluate(`document.querySelector(${q(selector + " input[role=combobox]")}).getAttribute('aria-expanded')`), "false");
  }
  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable");
  await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/v1/group", requestStage: "Response" }] });
  const e = body.encounter;
  const ward = e.stays[0].department, procedure = e.procedures[0];
  for (const [name, width, height] of [["desktop", 1280, 800], ["mobile", 360, 780]]) {
    await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 500 });
    await send("Page.navigate", { url: new URL("/gruper", url).href });
    await wait("document.readyState === 'complete' && document.querySelector('#group-fields') && !document.querySelector('#group-fields').disabled && document.fonts.status === 'loaded' && document.querySelector(\"#discharge-select option[value='9']\")");
    grouped.length = 0;
    assert.equal(await evaluate("document.querySelectorAll('[data-step], [data-goto], #step-next').length"), 0);
    for (const selector of ["#principal input[role=combobox]", "#procedures input[role=combobox]", "#admitted", "#discharged", "#age", "#wards input[role=combobox]", "#group-result"]) assert.ok(await evaluate(`document.querySelector(${q(selector)}).getClientRects().length > 0`), selector);
    assert.deepEqual(await evaluate("['hospitalization','service-mode','month-mode','product-report'].map(n => document.querySelector('input[name=' + n + ']:checked').value)"), ["hospitalization", "discharge", "discharge", "empty"]);
    assert.equal(await evaluate("document.getElementById('discharge-select').value"), "");
    assert.ok(await evaluate("Array.from(document.querySelectorAll('.needs-item')).map(b => b.textContent).join(',') === 'rozpoznanie zasadnicze,data przyjęcia,data wypisu,wiek,oddział'"));
    assert.equal(await evaluate("document.documentElement.scrollWidth > innerWidth"), false);
    await shot("grouping-empty-" + name, false);
    if (width >= 500) {
      await send("Emulation.setFocusEmulationEnabled", { enabled: true });
      const tipState = () => evaluate("(() => { const t = document.getElementById('tooltip'), a = document.activeElement; return { open: !t.hidden, expanded: document.querySelector('.stay-grid .tip').getAttribute('aria-expanded'), focused: Boolean(a && a.classList.contains('tip')) }; })()");
      await evaluate("document.querySelector('.stay-grid .tip').focus()");
      assert.deepEqual(await tipState(), { open: false, expanded: "false", focused: true }, "tabbing onto a ? opens nothing over the next field");
      await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, text: "\r" });
      await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
      assert.deepEqual(await tipState(), { open: true, expanded: "true", focused: true }, "Enter on a ? opens its explanation");
      await key("Escape");
      assert.deepEqual(await tipState(), { open: false, expanded: "false", focused: true }, "Escape closes the explanation and leaves focus on its ?");
      await blur();
      const [tx, ty] = await evaluate("(() => { const r = document.querySelector('.stay-grid .tip').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()");
      const reach = await evaluate(`(() => {
        const on = (x, y) => Boolean(document.elementFromPoint(x, y)?.closest(".tip")), span = (from, step) => { let d = 0; while (d < 40 && from(d + 1)) d += 1; return d; };
        const input = document.querySelector("#age").getBoundingClientRect();
        return { wide: span(d => on(${tx} - d, ${ty})) + span(d => on(${tx} + d, ${ty})) + 1, tall: span(d => on(${tx}, ${ty} - d)) + span(d => on(${tx}, ${ty} + d)) + 1, inputFree: document.elementFromPoint(${tx}, input.top + 1) === document.querySelector("#age") };
      })()`);
      assert.ok(reach.wide >= 44 && reach.tall >= 44 && reach.inputFree, "a ? answers taps across 44 px each way without taking the field's own taps: " + JSON.stringify(reach));
      const move = (x, y) => send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
      await move(tx, ty);
      assert.equal((await tipState()).open, true, "hovering a ? opens its explanation");
      const placed = await evaluate("(() => { const tip = document.querySelector('.stay-grid .tip').getBoundingClientRect(), box = document.getElementById('tooltip').getBoundingClientRect(), field = document.querySelector('#age').getBoundingClientRect(); return { above: box.bottom <= tip.top, clear: box.bottom <= field.top || box.top >= field.bottom, box: [box.left, box.top, box.right, box.bottom] }; })()");
      assert.deepEqual([placed.above, placed.clear], [true, true], "with room above, an open explanation sits above its ? and leaves the field uncovered: " + JSON.stringify(placed));
      assert.ok(await evaluate("(() => { const tip = document.querySelector('.stay-grid .tip'), r = tip.getBoundingClientRect(); return document.elementFromPoint(r.left + r.width / 2, r.top + 2)?.closest('.tip') === tip; })()"), "the band under an open explanation leaves the whole ? to its own taps");
      await shot("grouping-tip-" + name, false);
      const [gx, gy] = [placed.box[0] + 12, placed.box[3] - 4];
      for (let step = 1; step <= 16; step++) await move(tx + (gx - tx) * step / 16, ty + (gy - ty) * step / 16);
      await pause(300);
      assert.equal((await tipState()).open, true, "the pointer can move onto the explanation at an angle without closing it");
      await move(placed.box[0] + 12, placed.box[3] + 120);
      await pause(300);
      assert.equal((await tipState()).open, false, "leaving the ? and its explanation closes it");
      await move(tx, ty);
      assert.equal((await tipState()).open, true, "hovering the ? again reopens it");
      await key("Escape");
      assert.equal((await tipState()).open, false, "Escape closes a hovered explanation without moving the pointer");
      await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 2, y: 2 });
      await send("Emulation.setFocusEmulationEnabled", { enabled: false });
    }
    if (width < 500) {
      for (const tall of [780, 440]) {
        await send("Emulation.setDeviceMetricsOverride", { width, height: tall, deviceScaleFactor: 1, mobile: true });
        await evaluate("document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0)");
        const covered = [];
        let reached = 0;
        for (let i = 0; i < 45; i++) {
          await key("Tab");
          const under = await evaluate("(() => { const a = document.activeElement, bar = document.getElementById('result-peek'); if (!a || a === bar || !document.getElementById('group-form').contains(a)) return null; const f = a.getBoundingClientRect(), b = bar.getBoundingClientRect(); return f.bottom > b.top + 1 && f.top < b.bottom ? (a.id || a.className || a.tagName) : ''; })()");
          if (under !== null) reached++;
          if (under) covered.push(under);
        }
        assert.ok(reached > 10, "the Tab walk reaches the form: " + reached);
        assert.deepEqual(covered, [], "a focused control never sits under the result bar at 360x" + tall);
      }
      await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: true });
      await evaluate("document.activeElement && document.activeElement.blur(); window.scrollTo(0, 0)");
    }

    if (options.principalName && width < 500) {
      const placeLow = () => evaluate("(() => { const r = document.querySelector('#principal input[role=combobox]').getBoundingClientRect(); const y = Math.max(0, Math.round(scrollY + r.bottom - (innerHeight - 96))); window.scrollTo(0, y); return Math.round(scrollY); })()");
      const firstStart = await placeLow();
      const listBox = (field = "#principal") => evaluate("(() => { const list = document.querySelector('" + field + " [role=listbox]'), r = list.getBoundingClientRect(), peek = document.getElementById('result-peek').getBoundingClientRect(), head = document.querySelector('.site-header').getBoundingClientRect(); return { below: r.top >= document.querySelector('" + field + " input[role=combobox]').getBoundingClientRect().bottom, top: Math.round(r.top), bottom: Math.round(r.bottom), floor: Math.round(Math.min(innerHeight, peek.top)), ceiling: Math.round(head.bottom), y: Math.round(scrollY), scrolls: list.scrollHeight > list.clientHeight + 1 }; })()");
      await type("#principal input[role=combobox]", options.principalName);
      await wait("document.querySelector('#principal [role=option]') !== null");
      const first = await listBox();
      assert.ok(first.below && first.y > firstStart && first.top >= first.ceiling && first.bottom <= first.floor + 1, "the diagnosis field rises so its suggestions open below it on the phone screen, clear of the header and the result bar: " + JSON.stringify(first));
      await shot("grouping-suggestions-" + name, false);
      await key("Escape");
      const secondStart = await placeLow();
      await type("#principal input[role=combobox]", options.principalName.slice(0, -1));
      await wait("document.querySelector('#principal [role=option]') !== null");
      const again = await listBox();
      assert.equal(again.y, secondStart, "the field moves the page once, not on every new list");
      assert.ok(again.top >= again.ceiling && again.bottom <= again.floor + 1, "a list that cannot move opens where there is room: " + JSON.stringify(again));
      await shot("grouping-suggestions-above-" + name, false);
      await key("Escape");
      await blur();
      await send("Emulation.setDeviceMetricsOverride", { width, height: 740, deviceScaleFactor: 1, mobile: true });
      await evaluate("window.scrollTo(0, 0)");
      await type("#wards input[role=combobox]", "oddział");
      await wait("document.querySelector('#wards [role=option]') !== null");
      const wardList = await listBox("#wards");
      assert.ok(wardList.top >= wardList.ceiling && wardList.bottom <= wardList.floor + 1, "the ward list opens clear of the header and the result bar at 360x740: " + JSON.stringify(wardList));
      await shot("grouping-ward-suggestions-" + name, false);
      await key("Escape");
      await blur();
      for (const short of [420, 300]) {
        await send("Emulation.setDeviceMetricsOverride", { width, height: short, deviceScaleFactor: 1, mobile: true });
        await evaluate("window.scrollTo(0, 0)");
        await type("#principal input[role=combobox]", options.principalName);
        await wait("document.querySelector('#principal [role=option]') !== null");
        const cramped = await listBox();
        assert.ok(cramped.top >= cramped.ceiling - 1 && cramped.bottom <= cramped.floor + 1, "with little room either side the list shrinks clear of the header and the result bar at 360x" + short + ": " + JSON.stringify(cramped));
        await key("Escape");
        await blur();
      }
      await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: true });
      await evaluate("window.scrollTo(0, 0)");
    }
    if (options.principalName) {
      await pick("#principal", options.principalName, options.principalPick);
      assert.ok(await evaluate("document.querySelector('#principal .field-hint').textContent.length > 4"));
      await type("#principal input[role=combobox]", options.principalName);
      await wait("document.querySelector('#principal input').getAttribute('aria-expanded') === 'true'");
      await key("Escape");
      assert.equal(await evaluate("document.querySelector('#principal input').getAttribute('aria-expanded')"), "false");
      await key("ArrowDown");
      await wait("document.querySelector('#principal input').getAttribute('aria-expanded') === 'true'");
      await key("Escape");
      await blur();
      await evaluate("document.querySelector('#principal input').focus()");
      await wait("document.querySelector('#principal input').getAttribute('aria-expanded') === 'true' && document.querySelector('#principal [role=option]') !== null");
      await key("Escape");
      const searches = () => requests.filter(request => new URL(request).pathname === "/api/v1/search").length;
      for (const [selector, text, asks] of [["#procedures", "US", false], ["#procedures", "USG", true], ["#principal", "I1", true]]) {
        const before = searches();
        await type(selector + " input[role=combobox]", text);
        await pause(700);
        assert.equal(searches() > before, asks, "suggestions start at three letters or two code characters: " + text);
        await key("Escape");
      }
      await type("#procedures input[role=combobox]", "zzzqx");
      await pause(700);
      const quiet = searches();
      await send("Input.dispatchKeyEvent", { type: "keyDown", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 });
      for (let i = 0; i < 40; i++) await send("Input.dispatchKeyEvent", { type: "keyDown", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40, autoRepeat: true });
      await send("Input.dispatchKeyEvent", { type: "keyUp", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 });
      await pause(700);
      assert.ok(searches() - quiet <= 1, "a held ArrowDown after a query without suggestions asks at most once: " + (searches() - quiet));
      const holdDown = async () => {
        await send("Input.dispatchKeyEvent", { type: "keyDown", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 });
        for (let i = 0; i < 40; i++) await send("Input.dispatchKeyEvent", { type: "keyDown", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40, autoRepeat: true });
        await send("Input.dispatchKeyEvent", { type: "keyUp", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 });
      };
      await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/v1/group", requestStage: "Response" }, { urlPattern: "*/api/v1/search", requestStage: "Request" }] });
      failSearch = true;
      await type("#principal input[role=combobox]", options.principalName);
      await wait("document.querySelector('#principal .field-hint').textContent.includes('niedostępne')");
      failSearch = false;
      const failed = searches();
      await holdDown();
      await pause(100);
      assert.equal(searches(), failed, "after a failed lookup a held ArrowDown waits for the settle delay");
      await wait("document.querySelector('#principal [role=option]') !== null");
      await pause(400);
      assert.equal(searches() - failed, 1, "after a failed lookup a held ArrowDown asks exactly once");
      busySearch = true;
      const calm = searches();
      await type("#principal input[role=combobox]", options.principalName + " zz");
      await wait("document.querySelector('#principal .field-hint').textContent.includes('niedostępne')");
      await pause(1500);
      assert.equal(searches() - calm, 1, "a busy lookup gives up without a retry outside the settle delay");
      busySearch = false;
      await type("#principal input[role=combobox]", options.principalName);
      await wait("document.querySelector('#principal [role=option]') !== null");
      await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/v1/group", requestStage: "Response" }] });
      await key("Escape");
      const cached = searches();
      await key("ArrowDown");
      await wait("document.querySelector('#principal [role=option]') !== null");
      assert.equal(searches(), cached, "the same words on the same day reuse the answer");
      await key("Escape");
      await set("#discharged", pl(e.discharged_on));
      await evaluate("document.querySelector('#principal input').focus()");
      await wait("document.querySelector('#principal [role=option]') !== null");
      await pause(400);
      assert.equal(searches() - cached, 1, "a new service day asks again for the same words");
      await key("Escape");
      await set("#discharged", "");
      await blur();
      await shot("grouping-search-" + name, false);
    }
    await set("#principal input[role=combobox]", e.principal_diagnosis.code);
    await set("#procedures input[role=combobox]", procedure.code);
    if (procedure.performed_on) await set("#procedures input.date-pl", pl(procedure.performed_on));
    await type("#admitted", e.admitted_on.split("-").reverse().join(""), 10);
    assert.equal(await evaluate("document.getElementById('admitted').value"), pl(e.admitted_on));
    await type("#discharged", pl(e.discharged_on)); await blur();
    await type("#age", String(e.age_completed_years)); await blur();
    assert.equal(grouped.length, 0, "no request before the case is complete");
    if (options.wardName) await pick("#wards", options.wardName, ward);
    else await set("#wards input[role=combobox]", ward);
    await blur();
    await wait(`document.querySelector('.verdict-group[data-group="${expected}"]') && ${settled}`);
    assert.equal(grouped.length, 1);
    const inView = width < 500 ? "#result-peek" : ".result-lead";
    assert.ok(await evaluate(`(() => { const r = document.querySelector(${q(inView)}).getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight && r.height > 0; })()`), inView + " is in view after the last required fact");
    if (width < 500) assert.ok(await evaluate(`document.getElementById('peek-text').textContent.startsWith(${JSON.stringify(expected + " · ")})`));
    if (width < 500) {
      const entries = await evaluate("history.length");
      await evaluate("window.scrollTo(0, 0); document.getElementById('result-peek').focus()");
      await key("Enter");
      await wait("document.activeElement === document.getElementById('group-result')");
      const jumped = await evaluate("({ entries: history.length, hash: location.hash, top: Math.round(document.getElementById('group-result').getBoundingClientRect().top), header: Math.round(document.querySelector('.site-header').getBoundingClientRect().bottom), label: document.querySelector('#result-peek .peek-go').textContent.trim(), chevron: Boolean(document.querySelector('#result-peek .chevron')) })");
      assert.deepEqual([jumped.entries, jumped.hash], [entries, ""], "the result bar moves to the result without a history entry or a fragment");
      assert.ok(jumped.top >= jumped.header && jumped.top < 200, "the result lands just under the header: " + JSON.stringify(jumped));
      assert.deepEqual([jumped.label, jumped.chevron], ["Wynik ↓", false], "the bar points down to the result, not at a disclosure");
    }
    assert.equal(grouped[0].method, "POST");
    assert.deepEqual(JSON.parse(grouped[0].body).encounter.stays[0].department, ward);
    assert.equal(await evaluate("document.querySelector('.lead-group .group-code').textContent"), await evaluate("document.querySelector('.verdict-group.is-top').dataset.group"));
    assert.ok(await evaluate("/\\d\\spkt$/.test(document.querySelector('.lead-points strong').textContent)"));
    const firstAnswer = JSON.parse((await send("Network.getResponseBody", { requestId: grouped[0].id })).body);
    const leadGroup = firstAnswer.groups.find(group => group.catalog === firstAnswer.ranking[0].catalog && group.group === firstAnswer.ranking[0].group);
    const pkt = hundredths => String(Math.trunc(hundredths / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, "\u00a0") + (hundredths % 100 ? "," + String(hundredths % 100).padStart(2, "0") : "") + "\u00a0pkt";
    const leadBase = leadGroup.base_points, short = leadBase.reason === "short_stay_value" && Number.isInteger(leadBase.standard_hundredths) && leadBase.standard_hundredths !== leadBase.total_hundredths;
    const leadText = await evaluate("[document.querySelector('.lead-points strong').textContent, document.querySelector('.lead-basis').textContent]");
    assert.equal(leadText[0], pkt((leadGroup.final_points || leadBase).total_hundredths), "the lead points read like the search: spaced thousands, no empty fraction");
    const leadNotices = await evaluate("Array.from(document.querySelectorAll('.result-lead .group-notice')).map(node => node.textContent)");
    assert.deepEqual(leadNotices, [...(firstAnswer.tariff_status === "unbound" ? [firstAnswer.tariff_notice] : []), ...leadGroup.warnings.map(item => item.message)], "missing modifiers and an unlisted ward stand next to the points");
    assert.equal(firstAnswer.tariff_status === "unbound", /^Minos nie ma modyfikatorów dla dnia /.test(leadNotices[0] || ""), "only an answer without bound modifiers says so");
    assert.equal((await evaluate("document.getElementById('peek-text').textContent")).endsWith(", bazowe"), firstAnswer.tariff_status === "unbound");
    assert.equal(leadText[1].includes("krótki pobyt") && leadText[1].endsWith("pełna wartość " + pkt(leadBase.standard_hundredths ?? 0)), short, "a short stay names itself and the group's full value: " + leadText[1]);
    if (await evaluate("document.querySelectorAll('.verdict-group').length === 1")) assert.equal(await evaluate("document.querySelector('.verdict-group .group-code, .verdict-group .verdict-points')"), null, "a sole group is not repeated under the lead");
    assert.ok(await evaluate(`document.querySelector('.verdict-group[data-group="${expected}"] .explain').open`));
    assert.equal(await evaluate("location.pathname + location.search + location.hash"), "/gruper");
    assert.equal(await evaluate("localStorage.length + sessionStorage.length"), 0);
    assert.equal(await evaluate("document.documentElement.scrollWidth > innerWidth"), false);
    // Why: a hit area drawn around a small control counts toward its 44 px.
    const small = await evaluate(`Array.from(document.querySelectorAll('.grouper button, .grouper input:not([type=radio]):not([type=checkbox]), .grouper select, .grouper summary, .grouper .choice label, .grouper .modifier')).filter(n => n.getClientRects().length).filter(n => { const r = n.getBoundingClientRect(), after = getComputedStyle(n, '::after'); const grow = after.content !== 'none' && after.position === 'absolute' ? -parseFloat(after.top) - parseFloat(after.bottom) : 0; return r.height + Math.max(0, grow) < 43.5; }).map(n => n.className || n.tagName)`);
    assert.deepEqual(small, []);
    await evaluate("window.scrollTo(0,0)");
    await shot("grouping-result-" + name);

    await evaluate("document.getElementById('age').focus()");
    const before = await evaluate(leadTop);
    await evaluate("window.__shift = 0; new PerformanceObserver(list => { for (const entry of list.getEntries()) if (!entry.hadRecentInput) window.__shift += entry.value; }).observe({ type: 'layout-shift' })");
    await type("#age", String(e.age_completed_years + 100), 60);
    assert.equal(await evaluate("document.getElementById('group-result').classList.contains('is-stale')"), true);
    assert.equal(await evaluate(leadTop), before);
    await wait(`${settled} && document.querySelector('.verdict-group, .lead-none') !== null`);
    await pause(300);
    assert.equal(grouped.length, 2, "one request for a settled edit");
    assert.equal(JSON.parse(grouped[1].body).encounter.age_completed_years, e.age_completed_years + 100);
    assert.equal(await evaluate(leadTop), before);
    assert.equal(await evaluate("window.__shift"), 0);

    hold = true;
    await type("#age", String(e.age_completed_years + 1)); await blur();
    for (let i = 0; i < 200 && !held; i++) await pause(50);
    assert.ok(held);
    const first = held; held = null;
    await type("#age", String(e.age_completed_years)); await blur();
    await pause(2900);
    assert.equal(grouped.length, 3, "a second request waits for the one in flight, past settle and spacing");
    hold = true;
    await send("Fetch.continueRequest", { requestId: first }).catch(() => {});
    for (let i = 0; i < 200 && !held; i++) await pause(50);
    assert.ok(held, "the waiting request starts once the first answer is in");
    assert.equal(grouped.length, 4);
    assert.equal(JSON.parse(grouped[3].body).encounter.age_completed_years, e.age_completed_years);
    await pause(300);
    assert.equal(await evaluate("document.getElementById('group-result').classList.contains('is-stale')"), true, "the answer for the old age is not painted");
    await send("Fetch.continueRequest", { requestId: held }).catch(() => {}); held = null;
    await wait(`${settled} && document.querySelector('.verdict-group[data-group="${expected}"]') !== null`);
    assert.equal(grouped.length, 4);

    await pause(2400);
    await type("#age", String(e.age_completed_years + 2));
    await pause(300);
    assert.equal(grouped.length, 4, "typing settles before a request");
    await pause(600);
    assert.equal(grouped.length, 5, "a settled edit asks once");
    await type("#age", String(e.age_completed_years));
    await wait(`${settled} && document.querySelector('.verdict-group[data-group="${expected}"]') !== null`);

    if (await evaluate(`!!document.querySelector('.verdict-group[data-group="${expected}"] .modifier input')`)) {
      await click(`.verdict-group[data-group="${expected}"] .modifier input`);
      await wait(`(() => { const box = document.querySelector('.verdict-group[data-group="${expected}"] .modifier input'); return box && box.checked && ${settled}; })()`);
      assert.ok(await evaluate("document.activeElement && !!document.activeElement.dataset.symbol"));
      assert.deepEqual(JSON.parse(grouped[grouped.length - 1].body).declared_modifiers.length, 1);
      await shot("grouping-modifier-" + name, false);
      await click(`.verdict-group[data-group="${expected}"] .modifier input`);
      await wait(`(() => { const box = document.querySelector('.verdict-group[data-group="${expected}"] .modifier input'); return box && !box.checked && ${settled}; })()`);
    }

    const count = grouped.length;
    await click("#add-ward");
    assert.equal(await evaluate("document.querySelector('#wards .ward-row input.date-pl').value"), pl(e.admitted_on));
    assert.ok(await evaluate("document.getElementById('group-status').textContent.includes('oddział 2')"));
    await click("#wards .ward-row:nth-child(2) .fact-head .link-button");
    await wait(settled);
    assert.equal(grouped.length, count);

    await evaluate("document.getElementById('more-facts').open = true");
    await click("input[name=product-report][value=present]");
    await wait("document.querySelectorAll('#products .fact-row').length === 1 && !document.getElementById('product-list').hidden");
    await set("#products .fact-row input", product);
    await set("#products .fact-row .date-pl", pl(e.admitted_on));
    await evaluate(`(() => { const e=document.querySelectorAll('#products .fact-row .date-pl')[1]; e.value=${jsLiteral(pl(e.admitted_on))}; e.dispatchEvent(new Event('input',{bubbles:true})); })()`);
    await wait(`(document.querySelector('.product-effects') || {textContent: ''}).textContent.includes(${JSON.stringify(product)}) && ${settled}`);
    await shot("grouping-products-" + name);
    // Why: a missing product could exclude procedures, so an incomplete report is refused before any request.
    const sent = grouped.length;
    await click("input[name=product-report][value=unknown]");
    await wait("document.getElementById('result-head').textContent.includes('Raport produktów jest niepełny')");
    assert.equal(await evaluate("document.querySelectorAll('.verdict-group').length"), 0);
    assert.equal(grouped.length, sent);
    assert.equal(await evaluate(opinionLink), false, "an incomplete report shows no opinion link");
    await click("#result-head .result-actions .button:not(.button-quiet)");
    await wait(`${settled} && document.querySelector('.verdict-group[data-group="${expected}"]') !== null`);
    assert.equal(await evaluate("document.querySelector('input[name=product-report]:checked').value"), "empty");

    if (name === "desktop") {
      // Why: one IP can be a whole ward that shares the edge's limit of 30 requests in 10 s, so a busy answer must not bring a hidden retry.
      busy = true;
      const first = grouped.length;
      let sawBusy = false, linkWhileBusy = false;
      const focused = [];
      for (let i = 0; i < 17; i++) {
        await set("#age", String(e.age_completed_years + 2 + (i % 2)));
        const retried = await evaluate("(() => { const again = document.querySelector('#result-head .result-error .button'); if (!again) return null; again.click(); return document.activeElement === document.getElementById('result-head'); })()");
        if (retried !== null) focused.push(retried);
        await pause(700);
        sawBusy = sawBusy || await evaluate("document.getElementById('group-status').textContent.includes('zajęty') && !document.getElementById('result-head').textContent.includes('zajęty')");
        linkWhileBusy = linkWhileBusy || await evaluate(`document.querySelector('#result-head .result-error') !== null && ${opinionLink}`);
      }
      busy = false;
      const times = grouped.slice(first).map(request => request.at);
      assert.ok(times.length >= 5, "busy answers keep the page asking: " + times.length);
      const gaps = times.slice(1).map((at, i) => at - times[i]);
      assert.ok(Math.min(...gaps) >= 2100, "requests stay spaced under 429: " + gaps.map(Math.round).join(","));
      assert.ok(times.every(start => times.filter(at => at >= start && at < start + 10000).length <= 5), "at most 5 requests in any 10 s, so four people send 20 of the edge's 30");
      assert.ok(sawBusy, "the page says the grouper is busy, once");
      assert.equal(linkWhileBusy, false, "an error shows no opinion link");
      assert.ok(focused.length && focused.every(Boolean), "a retry leaves focus on the result head");
      await set("#age", String(e.age_completed_years));
      await wait(`${settled} && document.querySelector('.verdict-group[data-group="${expected}"]') !== null`);

      const said = () => evaluate("document.getElementById('group-status').textContent");
      const answered = () => wait(`${settled} && document.querySelector('.verdict-group[data-group="${expected}"]') !== null`);
      const bar = () => evaluate("[document.getElementById('peek-text').textContent, document.getElementById('result-peek').classList.contains('is-stale')]");
      for (const [header, seconds] of [[[{ name: "Retry-After", value: "5" }], 5], [[{ name: "Retry-After", value: "12" }], 12], [[], 10]]) {
        limited = header;
        await set("#age", String(e.age_completed_years + 1));
        await wait("document.querySelector('#result-head .result-error .button') !== null");
        const refused = grouped.length, since = Date.now();
        assert.equal(await said(), `Z tej sieci przyszło zbyt wiele zapytań naraz. Poczekaj ${seconds}\u00a0s i spróbuj ponownie.`, "a person refused by the edge learns why and how long to wait");
        assert.equal(await evaluate(opinionLink), false, "a refusal shows no opinion link");
        await shot("grouping-limited-" + seconds, false);
        await click("#result-head .result-error .button");
        assert.equal(await evaluate("document.activeElement === document.getElementById('result-head')"), true);
        assert.ok((await said()).includes("Wynik pojawi się sam"), "a click during the block says the page is waiting: " + await said());
        assert.deepEqual(await bar(), ["Czekam...", false]);
        await shot("grouping-waiting-" + seconds, false);
        while (Date.now() < since + seconds * 1000 - 1200) { await set("#age", String(e.age_completed_years + (grouped.length + Date.now()) % 2)); await pause(400); }
        assert.equal(grouped.length, refused, "neither a click nor an edit sends anything during the block");
        await set("#age", String(e.age_completed_years));
        await answered();
        assert.equal(grouped.length, refused + 1, "one request follows the block without another click");
        assert.ok(grouped[refused].at - grouped[refused - 1].at >= seconds * 1000, "the request waits for the whole block");
      }

      hold = true;
      await set("#age", String(e.age_completed_years + 1));
      for (let i = 0; i < 200 && !held; i++) await pause(50);
      assert.ok(held);
      let overtaken = held; held = null;
      const asked = grouped.length, old = (await bar())[0];
      assert.ok(old.startsWith(expected + " · "), "the bar holds the old points before the refusal: " + old);
      await set("#age", String(e.age_completed_years + 2));
      await refuse(overtaken, [{ name: "Retry-After", value: "5" }]);
      await wait("document.getElementById('group-status').textContent.includes('Wynik pojawi się sam')");
      assert.equal(await evaluate("document.getElementById('group-result').classList.contains('is-stale') && document.querySelector('.result-lead') !== null"), true, "a refusal of an overtaken request keeps the old answer, marked stale");
      assert.deepEqual(await bar(), ["Czekam...", false], "the phone bar says that the page waits, not the old points");
      await set("#age", "");
      assert.deepEqual(await bar(), [old, true], "the bar promises no result while the case is incomplete");
      await set("#age", String(e.age_completed_years + 2));
      assert.deepEqual(await bar(), ["Czekam...", false]);
      await pause(3500);
      assert.equal(grouped.length, asked, "a refusal of an overtaken request holds the next one too");
      await set("#age", String(e.age_completed_years));
      await wait("!document.getElementById('group-status').textContent.includes('Wynik pojawi się sam')");
      assert.deepEqual(await bar(), [old, false], "unchanged facts give the bar its points back");
      await answered();

      hold = true;
      await set("#age", String(e.age_completed_years + 1));
      for (let i = 0; i < 200 && !held; i++) await pause(50);
      assert.ok(held);
      overtaken = held; held = null;
      await set("#age", String(e.age_completed_years + 2));
      await refuse(overtaken, [{ name: "Retry-After", value: "1" }]);
      await wait("document.getElementById('group-status').textContent.includes('Wynik pojawi się sam')");
      hold = true;
      for (let i = 0; i < 200 && !held; i++) await pause(50);
      assert.ok(held);
      assert.deepEqual(await bar(), [old, true], "once the case is sent the bar stops saying that it waits");
      await send("Fetch.continueRequest", { requestId: held }); held = null;
      await wait(settled);

      const holdAge = async added => {
        hold = true;
        await set("#age", String(e.age_completed_years + added));
        for (let i = 0; i < 200 && !held; i++) await pause(50);
        assert.ok(held);
        const requestId = held; held = null;
        return requestId;
      };
      const reply = (requestId, data) => send("Fetch.fulfillRequest", { requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }], body: Buffer.from(JSON.stringify(data)).toString("base64") });
      await reply(await holdAge(1), { ...firstAnswer, groups: [], ranking: [], near_misses: [] });
      await wait("document.querySelector('.lead-none') !== null");
      overtaken = await holdAge(2);
      await set("#age", String(e.age_completed_years + 3));
      await refuse(overtaken, [{ name: "Retry-After", value: "1" }]);
      await wait("document.getElementById('group-status').textContent.includes('Wynik pojawi się sam')");
      await set("#age", String(e.age_completed_years + 1));
      assert.deepEqual(await bar(), ["Brak grupy", false], "a result without a group gets its bar text back too");

      await reply(await holdAge(2), { schema: firstAnswer.schema, status: "not_evaluated" });
      await wait("document.querySelector('#result-head .group-notice') !== null");
      await set("#age", String(e.age_completed_years + 3));
      await set("#age", String(e.age_completed_years + 2));
      assert.deepEqual(await bar(), ["Brak oceny", false], "a case without an assessment does not show earlier points");
      await set("#age", String(e.age_completed_years));
      await answered();

      hold = true;
      await set("#age", String(e.age_completed_years + 1));
      for (let i = 0; i < 200 && !held; i++) await pause(50);
      assert.ok(held);
      overtaken = held; held = null;
      await set("#age", "");
      await refuse(overtaken, [{ name: "Retry-After", value: "1" }]);
      await pause(300);
      assert.ok((await said()).startsWith("Wynik nieaktualny"), "a refusal promises no result while the case is incomplete: " + await said());

      hold = true;
      await set("#age", String(e.age_completed_years + 1));
      for (let i = 0; i < 200 && !held; i++) await pause(50);
      assert.ok(held);
      await refuse(held, [], 504); held = null;
      await wait("document.querySelector('#result-head .result-error .button') !== null");
      assert.ok((await said()).startsWith("Nie udało się ocenić przypadku"), "only a 429 blames the network: " + await said());
      await set("#age", String(e.age_completed_years));
      await answered();
    }

    const typed = "JSON.stringify([location.href, document.getElementById('group-answer').textContent, Array.from(document.querySelectorAll('#group-form input, #group-form select')).map(control => [control.value, control.checked])])";
    const entered = await evaluate(typed), asked = grouped.length;
    await click(".opinion-open");
    await wait("document.getElementById('opinion').open && document.activeElement === document.querySelector('#opinion > summary')");
    await pause(700);
    assert.equal(await evaluate(typed), entered, "opening the opinion box keeps the entered case");
    assert.equal(grouped.length, asked, "opening the opinion box asks the grouper nothing");
    await shot("grouping-opinion-" + name, false);

    await click("#clear-case");
    await wait("document.querySelector('.needs-item') !== null");
    assert.equal(await evaluate(opinionLink), false);
    assert.equal(await evaluate("document.querySelector('#principal input').value + document.getElementById('admitted').value"), "");
    assert.equal(await evaluate("document.querySelectorAll('.verdict-group').length"), 0);
  }

  if (options.wardSlug) {
    const loaded = "document.readyState === 'complete' && document.querySelector('#group-fields') && !document.querySelector('#group-fields').disabled && document.querySelector(\"#discharge-select option[value='9']\") && document.querySelector('#wards input[role=combobox]')";
    for (const stored of [{ version: 1, ward: "constructor", expires_at_ms: "Date.now() + 60000" }, { version: 1, ward: options.wardSlug, expires_at_ms: "Date.now() + 400 * 86400000" }, { version: 1, ward: options.wardSlug, expires_at_ms: "Date.now() + 60000", pad: 300 }]) {
      await evaluate(`localStorage.setItem('minos.search.ward.v1', JSON.stringify({ version: 1, ward: ${JSON.stringify(stored.ward)}, expires_at_ms: ${stored.expires_at_ms} }) + " ".repeat(${stored.pad || 0}))`);
      await send("Page.navigate", { url: new URL("/gruper", url).href });
      await wait(loaded);
      await pause(200);
      assert.equal(await evaluate("document.querySelector('#wards input[role=combobox]').value"), "", "a stored ward the home search would refuse is ignored: " + stored.ward);
    }
    await evaluate(`localStorage.setItem('minos.search.ward.v1', JSON.stringify({ version: 1, ward: ${JSON.stringify(options.wardSlug)}, expires_at_ms: Date.now() + 60000 }))`);
    await send("Page.navigate", { url: new URL("/gruper", url).href });
    await wait(`document.querySelector('#wards input[role=combobox]') && document.querySelector('#wards input[role=combobox]').value === ${JSON.stringify(ward)}`);
    assert.ok(await evaluate("document.querySelector('#wards .field-hint').textContent.includes('Twój oddział')"));
    const note = () => evaluate("(() => { const n = document.querySelector('#wards .ward-age-note'); return n && !n.hidden && n.checkVisibility() ? n.textContent : ''; })()");
    const children = await evaluate(`fetch("/api/v1/grouping/dictionaries").then(r => r.json()).then(d => { const next = String(Number(${JSON.stringify(ward)}) + 1).padStart(4, "0"); return d.specialties.entries.some(s => s.code === next && s.derived) ? next : null; })`);
    assert.equal(await note(), "", "no age, no ward note");
    assert.deepEqual(await evaluate("(() => { const n = document.querySelector('#wards .ward-age-note'), input = document.querySelector('#wards input[role=combobox]'); return { kept: !n.hidden && n.getAttribute('aria-live') === 'polite', described: (input.getAttribute('aria-describedby') || '').split(' ').includes(n.id) && n.id !== '', gap: Math.round(n.getBoundingClientRect().top - document.querySelector('#wards .field-hint').getBoundingClientRect().bottom) }; })()"), { kept: true, described: true, gap: 0 }, "the empty age note stays in the tree as a live region that describes the ward field and takes no room");
    await set("#age", "10");
    if (children) assert.ok((await note()).includes(children), "a remembered adult ward on a child names the children's code: " + await note());
    await evaluate("document.querySelector('#wards .ward-row').scrollIntoView({ block: 'center' })");
    await shot("grouping-ward-note", false);
    await set("#age", "51");
    assert.equal(await note(), "", "an adult on an adult ward needs no note");
    if (children) {
      await set("#wards input[role=combobox]", children);
      assert.ok((await note()).includes("dla dzieci") && (await note()).includes(ward), "a children's ward on an adult names the adult code: " + await note());
      await set("#age", "17");
      assert.equal(await note(), "", "a child on a children's ward needs no note");
    }
    assert.equal(await evaluate("localStorage.length"), 1);
    await evaluate("localStorage.clear()");
  }
  assert.deepEqual(errors, []);
  assert.deepEqual(requests.filter(r => new URL(r).protocol !== "data:" && (new URL(r).origin !== new URL(url).origin || new URL(r).search)), []);
  console.log("Grouping browser passed: one screen with defaults, name and everyday ward search by keyboard, result without a click, one request per settled edit, still points, stale answers refused, a refused address waits, second ward, modifiers, products, incomplete report, clear, remembered ward and privacy.");
} finally {
  if (socket) socket.close();
  await chrome.close();
}
