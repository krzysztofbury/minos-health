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
    if (value.method === "Runtime.exceptionThrown") { const detail = value.params.exceptionDetails; errors.push(`${detail.exception?.description ?? detail.text} at ${detail.url}:${detail.lineNumber}:${detail.columnNumber}`); }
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
  const GRAPH = `(() => {
    const section = document.querySelector("#przeplyw");
    const svg = [...section.querySelectorAll(".graph-edges")].find(item => item.getClientRects().length > 0);
    const rects = Object.fromEntries([...section.querySelectorAll(".graph-node")].map(node => [node.dataset.node, node.getBoundingClientRect()]));
    const away = (point, rect) => Math.hypot(Math.max(rect.left - point.x, 0, point.x - rect.right), Math.max(rect.top - point.y, 0, point.y - rect.bottom));
    const matrix = svg.getScreenCTM();
    const misses = [];
    for (const edge of svg.querySelectorAll(".edge")) {
      const line = edge.querySelector(".edge-base");
      const start = line.getPointAtLength(0).matrixTransform(matrix);
      const end = line.getPointAtLength(line.getTotalLength()).matrixTransform(matrix);
      const gaps = [away(start, rects[edge.dataset.from]), away(end, rects[edge.dataset.to])];
      if (gaps.some(gap => gap > 2)) misses.push(edge.dataset.from + ">" + edge.dataset.to + " " + gaps.map(gap => gap.toFixed(1)).join("/"));
    }
    const boxes = Object.values(rects);
    const overlaps = boxes.some((one, i) => boxes.some((two, j) => i < j && one.left < two.right - 1 && two.left < one.right - 1 && one.top < two.bottom - 1 && two.top < one.bottom - 1));
    const nodes = [...section.querySelectorAll(".graph-node")];
    const spread = values => Math.max(...values) - Math.min(...values);
    const sameSize = kind => { const rects = nodes.filter(node => node.dataset.kind === kind).map(node => node.getBoundingClientRect()); return spread(rects.map(rect => rect.width)) <= 1 && spread(rects.map(rect => rect.height)) <= 1; };
    const outputs = nodes.filter(node => node.dataset.kind === "output").map(node => node.getBoundingClientRect());
    const panel = section.querySelector(".flow-panel");
    const panelRect = panel.open ? panel.getBoundingClientRect() : null;
    return {
      layout: svg.dataset.layout, misses, overlaps, count: nodes.length,
      inside: boxes.every(rect => rect.width > 0 && rect.left >= 0 && rect.right <= innerWidth) && nodes.every(node => [...node.querySelectorAll(".node-name, .node-status")].every(part => part.scrollWidth <= part.clientWidth + 1 && part.scrollHeight <= part.clientHeight + 1 && part.getBoundingClientRect().bottom <= node.getBoundingClientRect().bottom)),
      sameSize: ["publisher", "watcher", "output"].every(sameSize),
      outputsClear: !panelRect || panel.matches(":modal") || outputs.every(rect => rect.right <= panelRect.left),
    };
  })()`;
  async function graphCheck(label, layout) {
    const graph = await evaluate(GRAPH);
    assert.equal(graph.layout, layout, `${label} layout`);
    assert.equal(graph.count, 14, `${label} nodes`);
    assert.deepEqual(graph.misses, [], `${label} edges miss their nodes`);
    assert.equal(graph.overlaps, false, `${label} nodes overlap`);
    assert.equal(graph.inside, true, `${label} node overflows`);
    assert.equal(graph.sameSize, true, `${label} nodes of one kind differ in size`);
    assert.equal(graph.outputsClear, true, `${label} panel covers the outputs`);
    return { label, layout };
  }
  const flowChecks = [];
  for (const scheme of ["light", "dark"]) {
    for (const width of [390, 320]) {
      await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] });
      await navigate("/zrodla", width);
      assert.equal(await evaluate(`matchMedia("(prefers-color-scheme: ${scheme})").matches`), true);
      const flow = await evaluate(`(() => {
        const section = document.querySelector("#przeplyw");
        const card = id => section.querySelector('article[data-publisher="' + id + '"]');
        const node = id => section.querySelector('.graph-node[data-node="' + id + '"]');
        const box = section.querySelector(".graph-card").getBoundingClientRect();
        return {
          afterCatalog: Boolean(section.compareDocumentPosition(document.querySelector("#catalog")) & Node.DOCUMENT_POSITION_PRECEDING),
          state: document.querySelector("#stan-zrodel").textContent,
          catalogTop: Math.floor(document.querySelector("#catalog").getBoundingClientRect().top + scrollY),
          detailsShown: section.querySelector(".flow-details").getClientRects().length > 0,
          failing: card("dane_gov").dataset.state + "|" + card("dane_gov").textContent,
          failingNode: node("publisher:dane_gov").dataset.state + "|" + node("publisher:dane_gov").textContent,
          changed: card("baw").dataset.state,
          attemptFailed: card("rsk").dataset.state + "|" + card("rsk").textContent,
          ok: card("nfz_gov").dataset.state,
          brokenEdge: section.querySelector('.graph-edges[data-layout="phone"] [data-from="watcher:rsk"]').dataset.state,
          height: Math.ceil(box.height), top: Math.floor(box.top + scrollY),
        };
      })()`);
      assert.equal(flow.afterCatalog, true);
      assert.match(flow.state, /Błąd lub nieudana próba: .*dane\.gov\.pl, zbiór 2581/, "a failing source is named above the catalog");
      assert.ok(flow.catalogTop < 700, `the catalog starts in the first screen: ${flow.catalogTop}`);
      assert.equal(flow.detailsShown, true, "without JavaScript the details list is not shown");
      assert.match(flow.failing, /^failing\|.*Błąd.*Serwis odpowiada błędem HTTP 503 \(próba 3 z 3\)\. Obserwator NFZ nie kończy sprawdzeń od 14\.12\.2026 05:00/s);
      assert.match(flow.failingNode, /^failing\|.*dane\.gov\.pl, zbiór 2581.*Błąd$/s);
      assert.equal(flow.changed, "changed");
      assert.match(flow.attemptFailed, /^failing\|.*Ostatnia próba nieudana.*Ostatnie udane sprawdzenie/s);
      assert.doesNotMatch(flow.attemptFailed, /Działa/);
      assert.equal(flow.ok, "ok");
      assert.equal(flow.brokenEdge, "broken");
      flowChecks.push(await graphCheck(`nojs-${width}-${scheme}`, "phone"));
      const image = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true, clip: { x: 0, y: flow.top, width, height: flow.height, scale: 1 } });
      await writeFile(path.join(output, `flow-nojs-${width}-${scheme}.png`), Buffer.from(image.data, "base64"));
    }
  }
  await send("Emulation.setEmulatedMedia", { features: [] });
  for (const [width, layout] of [[1440, "wide"], [1004, "wide"], [768, "tablet"]]) {
    await navigate("/zrodla", width);
    flowChecks.push(await graphCheck(`nojs-${width}`, layout));
    await screenshot(`flow-nojs-${width}.png`);
  }
  await navigate("/zrodla", 390);
  async function key(name, code, keyCode, text) {
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: name, code, windowsVirtualKeyCode: keyCode, text });
    await send("Input.dispatchKeyEvent", { type: "keyUp", key: name, code, windowsVirtualKeyCode: keyCode });
  }
  async function tap(selector) {
    const point = await evaluate(`(() => { const node = document.querySelector('${selector}'); node.scrollIntoView({ block: "center" }); const r = node.getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2, height: r.height }; })()`);
    assert.ok(point.height >= 44, `${selector} is under 44 px`);
    await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: point.x, y: point.y }] });
    await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    return point;
  }
  await evaluate(`document.querySelector('.graph-node[data-node="publisher:dane_gov"]').focus()`);
  await key("Enter", "Enter", 13, "\r");
  await wait('location.hash === "#flow-publisher-dane_gov"');
  assert.match(await evaluate('document.querySelector(":target").textContent'), /Minos pobiera.*miesięczny raport JGP.*Oficjalny serwis.*Pokaż w katalogu wersji/s);
  assert.equal(await evaluate('document.querySelector(":target a[data-catalog-source]").getAttribute("href")'), "/zrodla/nfz");
  await screenshot("flow-detail-nojs-390.png");
  await send("Emulation.setTouchEmulationEnabled", { enabled: true });
  await tap('.graph-node[data-node="watcher:nfz"]');
  await wait('location.hash === "#flow-watcher-nfz"');
  await tap('#flow-watcher-nfz .flow-chip[data-goto="publisher:aotmit"]');
  await wait('location.hash === "#flow-publisher-aotmit"');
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
  const panel = 'document.querySelector("#flow-panel")';
  await send("Emulation.setTouchEmulationEnabled", { enabled: true });
  await tap('.graph-node[data-node="publisher:aotmit"]');
  await wait(`${panel}.open && ${panel}.matches(":modal") && document.activeElement.id === "flow-panel-title"`);
  await new Promise(resolve => setTimeout(resolve, 400));
  assert.deepEqual(await evaluate(`({
    title: document.querySelector("#flow-panel-title").textContent,
    text: ${panel}.textContent,
    expanded: document.querySelector('.graph-node[data-node="publisher:aotmit"]').getAttribute("aria-expanded"),
    lit: document.querySelector('.graph-node[data-node="watcher:nfz"]').classList.contains("on"),
    dimmed: Number(getComputedStyle(document.querySelector('.graph-node[data-node="publisher:rsk"]')).opacity) < 0.5,
    list: document.querySelector(".flow-details").getClientRects().length,
  })`).then(value => ({ ...value, text: /Minos pobiera.*obwieszczenia taryfowe.*Pokaż w katalogu wersji.*Przekazuje dane do.*Obserwator NFZ/s.test(value.text) })),
  { title: "BIP AOTMiT", text: true, expanded: "true", lit: true, dimmed: true, list: 0 });
  await screenshot("flow-sheet-390.png");
  await key("Escape", "Escape", 27);
  await wait(`!${panel}.open && document.activeElement.dataset.node === "publisher:aotmit"`);
  const grabbed = await tap('.graph-node[data-node="publisher:sejm_eli"]');
  await wait(`${panel}.open`);
  await new Promise(resolve => setTimeout(resolve, 600));
  const grip = await evaluate(`(() => { const r = ${panel}.querySelector(".sheet-grab").getBoundingClientRect(); return { x: r.x + r.width / 2, y: r.y + r.height / 2 }; })()`);
  await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: grip.x, y: grip.y }] });
  for (let step = 1; step <= 6; step += 1) await send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: grip.x, y: grip.y + step * 40 }] });
  await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await wait(`!${panel}.open && document.activeElement.dataset.node === "publisher:sejm_eli"`);
  assert.ok(grabbed.height >= 44);
  await navigate("/zrodla", 390);
  await wait('document.querySelector("#load-state").classList.contains("is-ready")');
  await tap('.graph-node[data-node="publisher:aotmit"]');
  await wait(`${panel}.open`);
  await new Promise(resolve => setTimeout(resolve, 600));
  await tap('#flow-panel a[data-catalog-source]');
  await wait('location.hash === "#katalog=1&source=nfz&publisher=aotmit&format=all&sort=relevance&page=1" && document.activeElement.id === "catalog-title"');
  assert.equal(await evaluate(`${panel}.open`), false);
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

  await navigate("/zrodla", 1280);
  flowChecks.push(await graphCheck("js-1280", "wide"));
  await evaluate(`document.querySelector('.graph-node[data-node="watcher:nfz"]').focus()`);
  await key("Enter", "Enter", 13, "\r");
  await wait(`${panel}.open && !${panel}.matches(":modal") && document.activeElement.id === "flow-panel-title"`);
  flowChecks.push(await graphCheck("js-1280-panel", "wide"));
  await screenshot("flow-panel-1280.png");
  await key("Escape", "Escape", 27);
  await wait(`!${panel}.open && document.activeElement.dataset.node === "watcher:nfz"`);
  await key("ArrowRight", "ArrowRight", 39);
  assert.equal(await evaluate("document.activeElement.dataset.node"), "data_update");
  await navigate("/zrodla", 1100);
  await evaluate(`document.querySelector('.graph-node[data-node="output:grouper"]').click()`);
  await wait(`${panel}.open`);
  flowChecks.push(await graphCheck("js-1100-panel", "tablet"));
  const SELECTION = `({
    open: ${panel}.open,
    modal: ${panel}.matches(":modal"),
    expanded: document.querySelector('.graph-node[data-node="output:grouper"]').getAttribute("aria-expanded"),
    tracing: document.querySelector("#przeplyw .graph").classList.contains("is-tracing"),
    title: document.querySelector("#flow-panel-title").textContent,
  })`;
  const grouperTitle = await evaluate('document.querySelector("#flow-panel-title").textContent');
  for (const [width, modal] of [[800, true], [1100, false], [800, true]]) {
    await send("Emulation.setDeviceMetricsOverride", { width, height: 1000, deviceScaleFactor: 1, mobile: false });
    await wait(`${panel}.matches(":modal") === ${modal}`);
    await new Promise(resolve => setTimeout(resolve, 200));
    assert.deepEqual(await evaluate(SELECTION), { open: true, modal, expanded: "true", tracing: true, title: grouperTitle }, `selection lost after resizing to ${width}`);
  }
  await navigate("/zrodla", 820);
  await evaluate(`document.querySelector('.graph-node[data-node="watcher:rsk"]').click()`);
  await wait(`${panel}.open && ${panel}.matches(":modal")`);
  flowChecks.push(await graphCheck("js-820-sheet", "tablet"));
  await screenshot("flow-sheet-820.png");

  const motion = {};
  for (const preference of ["reduce", "no-preference"]) {
    await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: preference }] });
    await navigate("/zrodla", 1280);
    await evaluate('document.querySelector("#przeplyw").scrollIntoView()');
    await new Promise(resolve => setTimeout(resolve, 500));
    motion[preference] = await evaluate(`({
      pulse: document.getAnimations().filter(item => !(item instanceof CSSAnimation)).length,
      flow: getComputedStyle(document.querySelector('.graph-edges[data-layout="wide"] .edge[data-state="ok"] .edge-flow')).animationName,
      control: !document.querySelector(".graph-motion").hidden,
    })`);
  }
  assert.deepEqual(motion.reduce, { pulse: 0, flow: "none", control: false });
  assert.ok(motion["no-preference"].pulse > 0, "the last-run pulse did not play");
  assert.equal(motion["no-preference"].flow, "flow-dots");
  assert.equal(motion["no-preference"].control, true);
  await evaluate('document.querySelector(".graph-motion").click()');
  assert.deepEqual(await evaluate(`({
    label: document.querySelector(".graph-motion").textContent,
    state: getComputedStyle(document.querySelector('.graph-edges[data-layout="wide"] .edge[data-state="ok"] .edge-flow')).animationPlayState,
  })`), { label: "Wznów animację", state: "paused" });
  await send("Emulation.setEmulatedMedia", { features: [] });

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
  await evaluate("window.flowSamePage = true; document.querySelector('.graph-node[data-node=\"publisher:dane_gov\"]').click()");
  await wait(`${panel}.open && ${panel}.dataset.state === "failing"`);
  assert.equal(await evaluate('document.querySelector("[data-publisher=dane_gov]").dataset.state'), "failing");
  const trouble = () => evaluate('document.querySelector("#stan-zrodel").textContent.includes("dane.gov.pl")');
  assert.equal(await trouble(), true);
  const published = Date.now();
  await publishStatus(document => Object.assign(document.publishers.find(node => node.publisher_id === "dane_gov"), { result: "ok", failing_since: null, failed_runs: null, reason: null }));
  for (let attempt = 0; attempt < 140 && await evaluate('document.querySelector("[data-publisher=dane_gov]").dataset.state') !== "ok"; attempt += 1) await new Promise(resolve => setTimeout(resolve, 500));
  const visibleRefreshMs = Date.now() - published;
  assert.ok(visibleRefreshMs <= 60000, `visible refresh took ${visibleRefreshMs} ms`);
  assert.equal(await trouble(), false, "the state above the catalog follows the refresh");
  assert.deepEqual(await evaluate(`({ same: window.flowSamePage, open: ${panel}.open, state: ${panel}.dataset.state, title: document.querySelector("#flow-panel-title").textContent, focus: document.activeElement.id })`),
    { same: true, open: true, state: "ok", title: "dane.gov.pl, zbiór 2581", focus: "flow-panel-title" });
  await key("Escape", "Escape", 27);
  await wait(`!${panel}.open`);
  assert.match(await evaluate('document.querySelector("[role=status].visually-hidden").textContent'), /^Zaktualizowano stan źródeł\. Stan z /);
  await screenshot("flow-refreshed-390.png");

  const other = await send("Target.createTarget", { url: "about:blank" });
  await wait('document.visibilityState === "hidden"');
  const hiddenFrom = statusRequests();
  await publishStatus(document => Object.assign(document.publishers.find(node => node.publisher_id === "nfz_gov"), { result: "changed", last_change_at: new Date().toISOString() }));
  await new Promise(resolve => setTimeout(resolve, 65000));
  const hiddenPolls = statusRequests() - hiddenFrom;
  assert.equal(await evaluate('document.querySelector(".graph-card").classList.contains("is-paused")'), true, "motion kept running in a hidden tab");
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
  assert.deepEqual(errors, []);
  const receipt = { flow_refresh: { visible_refresh_ms: visibleRefreshMs, hidden_ms: 65000, hidden_polls: hiddenPolls, shown_refresh_ms: shownRefreshMs }, flow_detail: { keyboard: true, touch: true, swipe_close: true, escape_returns_focus: true, no_js: true, catalog_filter: true }, motion, no_js: true, flow: flowChecks, widths: [1440, 1280, 1100, 1004, 820, 768, 390, 320], keyboard: true, touch: true, text_zoom: "200%", provider_failure_retains_ssr: true, retry_recovers: true, no_query_in_requests: true, errors };
  await writeFile(path.join(output, "browser.json"), JSON.stringify(receipt, null, 2) + "\n");
  console.log(JSON.stringify(receipt));
} finally {
  if (socket) socket.close();
  await chrome.close();
}
