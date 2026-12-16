import assert from "node:assert/strict";
import { readFile, rename, writeFile } from "node:fs/promises";
import path from "node:path";
import { waitForDevToolsPort } from "./devtools-port.mjs";
import { launchChrome } from "./launch-chrome.mjs";

const [, , chromium, origin, output, statusDirectory] = process.argv;
assert.ok(chromium && origin && output && statusDirectory);
const chrome = launchChrome(chromium, "source-citations-", [
  "--headless=new", "--no-sandbox", "--disable-background-networking",
  "--disable-component-update", "--disable-extensions", "--disable-gpu",
  "--no-first-run", "--remote-debugging-port=0",
  "--host-resolver-rules=MAP minoshealth.pl 127.0.0.1", "about:blank",
]);
const { browser, profile } = chrome;
browser.stdout.resume();
browser.stderr.resume();
let socket;
try {
  const port = await waitForDevToolsPort(browser, profile);
  let target;
  for (let attempt = 0; attempt < 100 && !target; attempt += 1) {
    target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(item => item.type === "page");
    if (!target) await new Promise(resolve => setTimeout(resolve, 50));
  }
  assert.ok(target);
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  let next = 1;
  const pending = new Map();
  const errors = [];
  const requests = [];
  let failBaw = false;
  function send(method, params = {}) {
    const id = next++;
    socket.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { pending.delete(id); reject(new Error(`CDP timeout: ${method}`)); }, 15000);
      pending.set(id, { resolve: value => { clearTimeout(timer); resolve(value); }, reject: error => { clearTimeout(timer); reject(error); } });
    });
  }
  socket.addEventListener("message", event => {
    const value = JSON.parse(event.data);
    if (value.id) {
      const handler = pending.get(value.id);
      if (handler) { pending.delete(value.id); value.error ? handler.reject(new Error(value.error.message)) : handler.resolve(value.result); }
    }
    if (value.method === "Runtime.exceptionThrown") errors.push(value.params.exceptionDetails.text);
    if (value.method === "Network.requestWillBeSent") requests.push(value.params.request.url);
    if (value.method === "Fetch.requestPaused") {
      const event = value.params;
      const operation = failBaw && event.request.url.endsWith("/api/v1/provenance/baw")
        ? send("Fetch.fulfillRequest", { requestId: event.requestId, responseCode: 503 })
        : send("Fetch.continueRequest", { requestId: event.requestId });
      operation.catch(error => errors.push(error.message));
    }
  });
  async function evaluate(expression) {
    const answer = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    assert.equal(answer.exceptionDetails, undefined);
    return answer.result.value;
  }
  async function wait(expression) {
    for (let attempt = 0; attempt < 150; attempt += 1) {
      if (await evaluate(expression)) return;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    throw new Error(`Page condition did not settle: ${expression}`);
  }
  async function navigate(route, width) {
    await send("Emulation.setDeviceMetricsOverride", { width, height: 1000, deviceScaleFactor: 1, mobile: width < 500 });
    await send("Page.navigate", { url: origin + route });
    await wait(`location.pathname === ${JSON.stringify(route)} && document.readyState === "complete" && Boolean(document.querySelector("main"))`);
    assert.equal(await evaluate("document.documentElement.scrollWidth <= innerWidth"), true, "horizontal overflow");
  }
  async function screenshot(name) {
    const image = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
    await writeFile(path.join(output, name), Buffer.from(image.data, "base64"));
  }
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Network.enable");
  await send("Emulation.setScriptExecutionDisabled", { value: true });
  await navigate("/zrodla", 1440);
  assert.ok(await evaluate('document.querySelectorAll("#source-fallback .source-card").length >= 3'));
  assert.equal(await evaluate('document.querySelector("#catalog-controls").hidden'), true);
  await screenshot("catalog-nojs-desktop.png");
  const flowChecks = [];
  for (const scheme of ["light", "dark"]) {
    for (const width of [390, 320]) {
      await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] });
      await navigate("/zrodla", width);
      assert.equal(await evaluate(`matchMedia("(prefers-color-scheme: ${scheme})").matches`), true);
      const flow = await evaluate(`(() => {
        const section = document.querySelector("#przeplyw");
        const stages = [...section.querySelectorAll(".flow-stage")];
        const nodes = [...section.querySelectorAll(".flow-node")];
        const card = id => section.querySelector('[data-publisher="' + id + '"]');
        const box = section.getBoundingClientRect();
        return {
          beforeCatalog: Boolean(section.compareDocumentPosition(document.querySelector("#catalog")) & Node.DOCUMENT_POSITION_FOLLOWING),
          stagesTopToBottom: stages.length === 3 && stages.every((stage, index) => index === 0 || stage.getBoundingClientRect().top >= stages[index - 1].getBoundingClientRect().bottom),
          oneColumn: nodes.every(node => Math.abs(node.getBoundingClientRect().left - nodes[0].getBoundingClientRect().left) < 1),
          inside: nodes.every(node => node.getBoundingClientRect().right <= innerWidth && node.scrollWidth <= node.clientWidth),
          failing: card("dane_gov").dataset.state + "|" + card("dane_gov").textContent,
          changed: card("baw").dataset.state,
          attemptFailed: card("rsk").dataset.state + "|" + card("rsk").textContent,
          ok: card("nfz_gov").dataset.state,
          height: Math.ceil(box.height), top: Math.floor(box.top + scrollY),
        };
      })()`);
      assert.equal(flow.beforeCatalog, true);
      assert.equal(flow.stagesTopToBottom, true, "flow stages are not stacked");
      assert.equal(flow.oneColumn, true, `flow is not one column at ${width}`);
      assert.equal(flow.inside, true, `flow node overflows at ${width}`);
      assert.match(flow.failing, /^failing\|.*Błąd.*Serwis odpowiada błędem HTTP 503 \(próba 3 z 3\)\. Obserwator NFZ nie kończy sprawdzeń od 14\.12\.2026 05:00/s);
      assert.equal(flow.changed, "changed");
      assert.match(flow.attemptFailed, /^failing\|.*Ostatnia próba nieudana.*Ostatnie udane sprawdzenie/s);
      assert.doesNotMatch(flow.attemptFailed, /Działa/);
      assert.equal(flow.ok, "ok");
      const image = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y: flow.top, width, height: flow.height, scale: 1 } });
      await writeFile(path.join(output, `flow-nojs-${width}-${scheme}.png`), Buffer.from(image.data, "base64"));
      flowChecks.push({ width, scheme });
    }
  }
  await send("Emulation.setEmulatedMedia", { features: [] });
  await navigate("/zrodla", 390);
  const detail = '[data-publisher="dane_gov"] details';
  assert.equal(await evaluate(`document.querySelector('${detail}').open`), false);
  assert.equal(await evaluate(`document.querySelector('${detail} a[data-catalog-source]').getAttribute("href")`), "/zrodla/nfz");
  async function key(name, code, keyCode, text) {
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: name, code, windowsVirtualKeyCode: keyCode, text });
    await send("Input.dispatchKeyEvent", { type: "keyUp", key: name, code, windowsVirtualKeyCode: keyCode });
  }
  await evaluate(`document.querySelector('${detail} > summary').focus()`);
  await key("Enter", "Enter", 13, "\r");
  await wait(`document.querySelector('${detail}').open`);
  assert.match(await evaluate(`document.querySelector('${detail}').textContent`), /Minos pobiera.*miesięczny raport JGP.*Oficjalny serwis.*Pokaż w katalogu wersji/s);
  await screenshot("flow-detail-nojs-390.png");
  await key(" ", "Space", 32, " ");
  await wait(`!document.querySelector('${detail}').open`);
  await send("Emulation.setTouchEmulationEnabled", { enabled: true });
  async function tap(selector) {
    const point = await evaluate(`(() => { const node = document.querySelector('${selector}'); node.scrollIntoView({ block: "center" }); const r = node.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2, height: r.height }; })()`);
    assert.ok(point.height >= 44, `${selector} is under 44 px`);
    await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: point.x, y: point.y }] });
    await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  }
  await tap(`${detail} > summary`);
  await wait(`document.querySelector('${detail}').open`);
  await tap(`${detail} > summary`);
  await wait(`!document.querySelector('${detail}').open`);
  await send("Emulation.setTouchEmulationEnabled", { enabled: false });
  await navigate("/zrodla", 320);
  await screenshot("catalog-nojs-320.png");
  await send("Emulation.setTouchEmulationEnabled", { enabled: true });
  const touch = await evaluate(`(() => { const link = document.querySelector('#source-fallback a[href="/zrodla/rsk/00CD10"]'); link.scrollIntoView({block:"center"}); const r = link.getBoundingClientRect(); return {x:r.x+r.width/2,y:r.y+r.height/2,height:r.height}; })()`);
  assert.ok(touch.height >= 44);
  await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: touch.x, y: touch.y }] });
  await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await wait('location.pathname === "/zrodla/rsk/00CD10" && document.readyState === "complete"');
  await navigate("/zrodla/rsk/00CD10", 390);
  const citation = await evaluate('Array.from(document.querySelectorAll("a")).find(a => a.textContent.includes("Stały adres")).pathname');
  assert.match(citation, /^\/zrodla\/rsk\/obserwacje\/[1-9][0-9]*-[0-9a-f]{64}\/00CD10$/);
  await navigate(citation, 390);
  assert.ok(await evaluate('document.body.textContent.includes("obserwacja historyczna")'));
  assert.equal(await evaluate('Boolean(document.querySelector("main img"))'), false, "source markup escaped");
  await screenshot("citation-nojs-390.png");
  await navigate("/zrodla/baw/43868", 1440);
  assert.ok(await evaluate(`Boolean(document.querySelector('a[href="/zrodla/baw/43943"]'))`));
  await send("Input.dispatchKeyEvent", { type: "keyDown", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 });
  assert.equal(await evaluate('document.activeElement.tagName'), "A");
  await evaluate('document.documentElement.style.fontSize = "200%"');
  assert.equal(await evaluate("document.documentElement.scrollWidth <= innerWidth"), true);
  await screenshot("baw-nojs-zoom.png");
  await send("Emulation.setScriptExecutionDisabled", { value: false });
  await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/v1/provenance/*" }] });
  failBaw = true;
  await navigate("/zrodla", 390);
  await wait('document.querySelector("#load-state").classList.contains("is-error")');
  assert.equal(await evaluate('document.querySelector("[data-fallback-source=baw]").hidden'), false);
  assert.ok(await evaluate('document.querySelectorAll("#catalog-results .source-card").length > 0'));
  assert.ok(await evaluate(`Boolean(document.querySelector('#catalog-results a[href="/zrodla/nfz"]'))`));
  await screenshot("catalog-provider-failure-390.png");
  await evaluate('document.querySelector("#source-search").value = "private-canary"; document.querySelector("#source-search").dispatchEvent(new Event("input", { bubbles: true }))');
  assert.equal(await evaluate('document.querySelector("[data-fallback-source=baw] [data-fallback-note]").hidden'), false);
  failBaw = false;
  await evaluate('document.querySelector("#retry-button").click()');
  await wait('document.querySelector("#load-state").classList.contains("is-ready")');
  assert.equal(await evaluate('Array.from(document.querySelectorAll("[data-fallback-source]")).every(node => node.hidden)'), true);
  await evaluate('document.querySelector("#source-search").value = "private-canary"; document.querySelector("#source-search").dispatchEvent(new Event("input", { bubbles: true }))');
  assert.equal(requests.some(url => url.includes("private-canary")), false);
  assert.deepEqual(errors, []);
  await send("Fetch.disable");
  await navigate("/zrodla", 390);
  await wait('document.querySelector("#load-state").classList.contains("is-ready")');
  await send("Emulation.setTouchEmulationEnabled", { enabled: true });
  const aotmit = '[data-publisher="aotmit"] details';
  await tap(`${aotmit} > summary`);
  await wait(`document.querySelector('${aotmit}').open`);
  await tap(`${aotmit} a[data-catalog-source]`);
  await wait('location.hash === "#katalog=1&source=nfz&publisher=aotmit&format=all&sort=relevance&page=1" && document.activeElement.id === "catalog-title"');
  assert.deepEqual(await evaluate(`({
    tab: document.querySelector('[data-source="nfz"]').getAttribute("aria-selected"),
    publisher: document.querySelector("#catalog-publisher").value,
    focus: document.activeElement.id,
    path: location.pathname,
  })`), { tab: "true", publisher: "aotmit", focus: "catalog-title", path: "/zrodla" });
  assert.ok(await evaluate('document.querySelectorAll("#catalog-results .source-card").length') >= 1);
  assert.equal(await evaluate('[...document.querySelectorAll("#catalog-results .source-card")].every(card => /AOTMiT/.test(card.textContent))'), true);
  await screenshot("flow-catalog-filter-390.png");
  await send("Emulation.setTouchEmulationEnabled", { enabled: false });

  const statusFile = path.join(statusDirectory, "sources.json");
  async function publishStatus(change) {
    const document = JSON.parse(await readFile(statusFile, "utf8"));
    change(document);
    document.generated_at = new Date().toISOString();
    const temporary = path.join(statusDirectory, `.sources.json-browser-${Date.now()}`);
    await writeFile(temporary, JSON.stringify(document), { mode: 0o444 });
    await rename(temporary, statusFile);
  }
  const statusRequests = () => requests.filter(url => url.endsWith("/api/v1/status/sources")).length;
  await navigate("/zrodla", 390);
  await evaluate("window.flowSamePage = true; document.querySelector('[data-publisher=\"dane_gov\"] details').open = true");
  assert.equal(await evaluate('document.querySelector("[data-publisher=dane_gov]").dataset.state'), "failing");
  const published = Date.now();
  await publishStatus(document => Object.assign(document.publishers.find(node => node.publisher_id === "dane_gov"), { result: "ok", failing_since: null, failed_runs: null, reason: null }));
  for (let attempt = 0; attempt < 140 && await evaluate('document.querySelector("[data-publisher=dane_gov]").dataset.state') !== "ok"; attempt += 1) await new Promise(resolve => setTimeout(resolve, 500));
  const visibleRefreshMs = Date.now() - published;
  assert.ok(visibleRefreshMs <= 60000, `visible refresh took ${visibleRefreshMs} ms`);
  assert.deepEqual(await evaluate('({ same: window.flowSamePage, open: document.querySelector("[data-publisher=dane_gov] details").open })'), { same: true, open: true });
  assert.match(await evaluate('document.querySelector("[role=status].visually-hidden").textContent'), /^Zaktualizowano stan źródeł\. Stan z /);
  await screenshot("flow-refreshed-390.png");

  const other = await send("Target.createTarget", { url: "about:blank" });
  await wait('document.visibilityState === "hidden"');
  const hiddenFrom = statusRequests();
  await publishStatus(document => Object.assign(document.publishers.find(node => node.publisher_id === "nfz_gov"), { result: "changed", last_change_at: new Date().toISOString() }));
  await new Promise(resolve => setTimeout(resolve, 65000));
  const hiddenPolls = statusRequests() - hiddenFrom;
  assert.equal(hiddenPolls, 0, "the hidden tab polled");
  assert.equal(await evaluate('document.querySelector("[data-publisher=nfz_gov]").dataset.state'), "ok");
  await send("Target.closeTarget", { targetId: other.targetId });
  await send("Page.bringToFront");
  await wait('document.visibilityState === "visible"');
  const shown = Date.now();
  for (let attempt = 0; attempt < 40 && await evaluate('document.querySelector("[data-publisher=nfz_gov]").dataset.state') !== "changed"; attempt += 1) await new Promise(resolve => setTimeout(resolve, 250));
  const shownRefreshMs = Date.now() - shown;
  assert.equal(await evaluate('document.querySelector("[data-publisher=nfz_gov]").dataset.state'), "changed");
  assert.equal(await evaluate("window.flowSamePage"), true);
  const receipt = { flow_refresh: { visible_refresh_ms: visibleRefreshMs, hidden_ms: 65000, hidden_polls: hiddenPolls, shown_refresh_ms: shownRefreshMs }, flow_detail: { keyboard: true, touch: true, no_js: true, catalog_filter: true }, no_js: true, flow: flowChecks, widths: [1440, 390, 320], keyboard: true, touch: true, text_zoom: "200%", provider_failure_retains_ssr: true, retry_recovers: true, no_query_in_requests: true, errors };
  await writeFile(path.join(output, "browser.json"), JSON.stringify(receipt, null, 2) + "\n");
  console.log(JSON.stringify(receipt));
} finally {
  if (socket) socket.close();
  await chrome.close();
}
