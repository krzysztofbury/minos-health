import assert from "node:assert/strict";
import { writeFile } from "node:fs/promises";
import path from "node:path";
import { waitForDevToolsPort } from "./devtools-port.mjs";
import { launchChrome } from "./launch-chrome.mjs";
import { stylesheetsApplied } from "./stylesheets-applied.mjs";

const [, , executable, url, output] = process.argv;
assert.ok(executable && url && output);
const origin = new URL(url).origin;
const args = ["--headless=new", "--no-sandbox", "--disable-gpu", "--disable-background-networking", "--disable-extensions", "--no-first-run", "--remote-debugging-port=0", "about:blank"];
if (new URL(url).protocol === "http:") args.unshift("--host-resolver-rules=MAP minoshealth.pl 127.0.0.1", `--unsafely-treat-insecure-origin-as-secure=${origin}`);
const chrome = launchChrome(executable, "minos-opinion-browser-", args);
const { browser, profile } = chrome;
browser.stdout.resume(); browser.stderr.resume();
const PAGES = ["/", "/gruper", "/slowniki", "/slowniki/icd-10", "/slowniki/icd-9", "/jgp", "/zrodla", "/dla-agentow", "/polityka-prywatnosci", "/regulamin", "/nie-ma-takiej-strony"];
const TRACKER = "*plausible.io*";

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
  const pending = new Map(), loading = new Set(), errors = [];
  socket.addEventListener("message", ({ data }) => {
    const message = JSON.parse(data);
    if (message.id) {
      const callback = pending.get(message.id); pending.delete(message.id);
      if (message.error) callback.reject(new Error(message.error.message)); else callback.resolve(message.result);
    } else if (message.method === "Network.requestWillBeSent") loading.add(message.params.requestId);
    // Why: a page does not read the body of a refused request, so that request never reports that it finished.
    else if (message.method === "Network.responseReceived" && message.params.response.status >= 400) loading.delete(message.params.requestId);
    else if (message.method === "Network.loadingFinished" || message.method === "Network.loadingFailed") loading.delete(message.params.requestId);
    else if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.exception?.description);
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => { const value = ++id; pending.set(value, { resolve, reject }); socket.send(JSON.stringify({ id: value, method, params })); });
  const evaluate = async expression => {
    const result = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    assert.ok(!result.exceptionDetails, expression);
    return result.result.value;
  };
  const call = async (page, ...values) => {
    const { result: { objectId } } = await send("Runtime.evaluate", { expression: "globalThis" });
    const result = await send("Runtime.callFunctionOn", { objectId, functionDeclaration: String(page), arguments: values.map(value => ({ value })), returnByValue: true });
    assert.ok(!result.exceptionDetails, values.join(" "));
    return result.result.value;
  };
  const wait = async expression => {
    for (let i = 0; i < 200; i++) { if (await evaluate(expression)) return; await new Promise(resolve => setTimeout(resolve, 50)); }
    throw new Error("opinion browser condition timed out: " + expression);
  };
  const open = async route => {
    await send("Page.navigate", { url: "about:blank" });
    await wait("location.href === 'about:blank'");
    await send("Page.navigate", { url: origin + route });
    await wait(`location.pathname === '${route}' && document.readyState === 'complete' && document.fonts.status === 'loaded' && ${stylesheetsApplied}`);
    // Why: a dictionary fetches its tree after the load event, and the longer page moves the box from under a click.
    for (let quiet = 0, tries = 0; quiet < 3 && tries < 200; tries++) { await new Promise(resolve => setTimeout(resolve, 50)); quiet = loading.size ? 0 : quiet + 1; }
    assert.equal(loading.size, 0, `${route} finishes loading`);
  };
  const size = (width, height) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 500 });
  const press = async (selector, down = 0.5) => {
    const at = await call(function (wanted, share) { const box = document.querySelector(wanted).getBoundingClientRect(); return { x: box.x + box.width / 2, y: box.y + box.height * share }; }, selector, down);
    for (const type of ["mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, ...at, button: "left", clickCount: 1 });
  };
  const click = async selector => {
    await call(function (wanted) { document.querySelector(wanted).scrollIntoView({ block: "center" }); }, selector);
    await press(selector);
  };
  const settled = () => evaluate("new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))).then(() => Promise.allSettled(document.getElementById('opinion').getAnimations({ subtree: true }).map(animation => animation.finished))).then(() => true)");
  const key = async (name, code, text) => {
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: name, code: name === " " ? "Space" : name, windowsVirtualKeyCode: code, ...(text ? { text } : {}) });
    await send("Input.dispatchKeyEvent", { type: "keyUp", key: name, code: name === " " ? "Space" : name, windowsVirtualKeyCode: code });
  };
  const shot = async name => {
    const image = await send("Page.captureScreenshot", { format: "png" });
    await writeFile(path.join(output, `opinion-${name}.png`), Buffer.from(image.data, "base64"));
  };
  const visible = selector => call(function (wanted) { return document.querySelector(wanted).checkVisibility(); }, selector);
  const focused = () => evaluate("document.activeElement.textContent.trim()");
  const events = () => evaluate(`(window.plausible.q || []).map(call => window.plausible.o.transformRequest({ n: call[0], u: location.href, d: "minoshealth.pl", r: document.referrer || null, ...(call[1]?.interactive === false ? { i: false } : {}) })).filter(Boolean).map(sent => sent.n + " " + new URL(sent.u).pathname + (sent.i === false ? "" : " counts against bounces"))`);
  const isOpen = () => evaluate("document.getElementById('opinion').open");

  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable");
  await send("Network.setBlockedURLs", { urls: [TRACKER] });
  await send("Browser.grantPermissions", { origin, permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"] });

  for (const [name, width, height] of [["desktop", 1440, 1000], ["phone", 390, 844], ["narrow", 320, 640]]) {
    await size(width, height);
    for (const route of PAGES) {
      await open(route);
      assert.equal(await isOpen(), false, route);
      assert.deepEqual(await events(), [], route);
      assert.ok(await visible("#opinion > summary > .chevron"), `${route} shows the disclosure arrow`);
      await click("#opinion > summary");
      await wait("document.getElementById('opinion').open");
      assert.ok(await visible("#opinion-roles button"), route);
      assert.equal(await evaluate("document.documentElement.scrollWidth > innerWidth"), false, `${route} at ${width}`);
      await settled();
      const small = await evaluate("Array.from(document.querySelectorAll('#opinion summary, #opinion button, #opinion a')).filter(node => node.getBoundingClientRect().height < 44).map(node => node.textContent)");
      assert.deepEqual(small, [], `${route} at ${width}`);
    }

    await open("/slowniki/icd-10");
    await evaluate("document.querySelector('#opinion > summary').focus()");
    await key("Enter", 13, "\r");
    await wait("document.getElementById('opinion').open && (window.plausible.q || []).length === 1");
    for (const label of ["Kodowanie", "Lekarz / lekarka"]) {
      await key("Tab", 9);
      assert.equal(await focused(), label);
    }
    await key(" ", 32, " ");
    await wait("document.querySelector('#opinion-roles [role=status]').textContent === 'Dziękujemy.'");
    assert.equal(await focused(), "Lekarz / lekarka");
    await click("#opinion-roles button:last-child");
    assert.deepEqual(await evaluate("Array.from(document.querySelectorAll('#opinion-roles [aria-pressed=true]')).map(node => node.textContent)"), ["Lekarz / lekarka"]);
    await click("#opinion > summary");
    await wait("!document.getElementById('opinion').open");
    await click("#opinion > summary");
    await wait("document.getElementById('opinion').open");
    await evaluate("navigator.clipboard.writeText = () => { delete navigator.clipboard.writeText; return Promise.reject(new Error('denied')); }");
    await click("#opinion-copy");
    await wait("document.getElementById('opinion-copied').textContent === 'Zaznacz adres'");
    await click("#opinion-copy");
    await wait("document.getElementById('opinion-copied').textContent === 'Skopiowano'");
    await evaluate("document.querySelector('#opinion a').addEventListener('click', event => event.preventDefault())");
    await click("#opinion a"); await click("#opinion a");
    await wait("(window.plausible.q || []).length >= 3");
    assert.deepEqual(await events(), ["Opinia: otwarcie /slowniki", "Opinia: rola lekarz /slowniki", "Opinia: e-mail /slowniki"]);
    await evaluate("document.getElementById('opinion').scrollIntoView()");
    await shot(name);

    await open("/");
    assert.equal(await visible(".opinion-open"), false);
    await evaluate("(() => { const input = document.getElementById('query'); input.value = 'badania moczu'; document.getElementById('search-form').requestSubmit(); })()");
    await wait("document.querySelector('.opinion-open').checkVisibility()");
    await wait("location.hash !== ''");
    await wait("new Promise(resolve => { const top = () => document.querySelector('.opinion-open').getBoundingClientRect().top + scrollY, was = top(); setTimeout(() => resolve(top() === was), 400); })");
    const before = await evaluate("location.href");
    await evaluate("document.querySelector('.opinion-open').scrollIntoView({ block: 'center' })");
    await shot(name + "-results");
    await click(".opinion-open");
    await wait("document.getElementById('opinion').open");
    assert.equal(await focused(), "Czego brakuje w Minos Health?");
    assert.ok(await evaluate("(() => { const box = document.querySelector('#opinion > summary').getBoundingClientRect(); return box.top >= 0 && box.bottom <= innerHeight; })()"));
    assert.equal(await evaluate("location.href"), before);
    assert.ok(await visible("#results"));
    await wait("(window.plausible.q || []).length === 1");
    assert.deepEqual(await events(), ["Opinia: otwarcie /"]);
    await click(".opinion-open");
    await settled();
    assert.ok(await evaluate("(() => { const box = document.getElementById('opinion').getBoundingClientRect(), header = document.querySelector('.site-header').getBoundingClientRect().bottom; return box.top >= header && (box.bottom <= innerHeight || box.top < header + 40); })()"), "the link shows a box that is already open");
  }

  for (const [width, height] of [[1280, 800], [390, 760], [360, 640], [320, 640]]) {
    const where = `at ${width}x${height}`;
    await size(width, height);
    await open("/slowniki/icd-10");
    await evaluate("scrollTo(0, document.documentElement.scrollHeight)");
    await press("#opinion > summary");
    await wait("document.getElementById('opinion').open");
    await settled();
    const shown = await evaluate("({ header: document.querySelector('.site-header').getBoundingClientRect().bottom, line: document.querySelector('#opinion > summary').getBoundingClientRect().top, email: document.querySelector('#opinion a').getBoundingClientRect().bottom, height: innerHeight })");
    assert.ok(shown.line >= shown.header && shown.email <= shown.height, `opening from the footer shows the e-mail button ${where}: ${JSON.stringify(shown)}`);
    if (width === 1280 || width === 390) await shot(`footer-open-${width}`);

    const place = () => evaluate("({ nav: document.querySelector('.footer-nav').getBoundingClientRect().top + scrollY, page: document.documentElement.scrollHeight, copy: document.getElementById('opinion-copy').getBoundingClientRect().width })");
    const button = "document.getElementById('opinion-copy').textContent";
    const still = await place();
    await evaluate("navigator.clipboard.writeText = () => { delete navigator.clipboard.writeText; return Promise.reject(new Error('denied')); }");
    for (const text of ["Zaznacz adres", "Skopiowano"]) {
      await click("#opinion-copy");
      await wait(`document.getElementById('opinion-copied').textContent === '${text}'`);
      await settled();
      assert.equal(await evaluate(button), text, `the button itself says it ${where}`);
      assert.deepEqual(await place(), still, `"${text}" moves nothing ${where}`);
      if (width === 390) await shot(`copy-${text === "Skopiowano" ? "done" : "refused"}`);
    }
    await wait(`${button} === 'Kopiuj adres' && document.getElementById('opinion-copied').textContent === ''`);
    await settled();
    assert.deepEqual(await place(), still, where);
  }

  for (const width of [1280, 390]) {
    await size(width, 640);
    await open("/nie-ma-takiej-strony");
    await evaluate("document.getElementById('opinion').open = true");
    await settled();
    await size(width, await evaluate("document.documentElement.scrollHeight") - 40);
    await evaluate("document.getElementById('opinion').open = false");
    await settled();
    await evaluate("scrollTo(0, 0)");
    await press("#opinion > summary");
    await wait("document.getElementById('opinion').open");
    await settled();
    assert.ok(await evaluate("document.documentElement.scrollHeight > innerHeight && document.getElementById('opinion').getBoundingClientRect().bottom <= innerHeight"));
    assert.equal(await evaluate("scrollY"), 0, `a box in full view stays where it is at ${width}`);

    await size(width, 640);
    await open("/slowniki/icd-10");
    await evaluate("document.getElementById('opinion').open = true");
    await settled();
    await evaluate("scrollBy(0, document.querySelector('#opinion > summary').getBoundingClientRect().bottom - innerHeight - 10)");
    const was = await evaluate("scrollY");
    await press("#opinion > summary", 0.3);
    await wait("!document.getElementById('opinion').open");
    await settled();
    assert.equal(await evaluate("scrollY"), was, `closing the box does not move the page at ${width}`);
  }

  await size(390, 844);
  await send("Emulation.setEmulatedMedia", { features: [{ name: "forced-colors", value: "active" }] });
  await open("/slowniki/icd-10");
  await click("#opinion > summary");
  await wait("document.getElementById('opinion').open");
  await settled();
  await click("#opinion-roles button");
  await wait("document.querySelector('#opinion-roles button').getAttribute('aria-pressed') === 'true'");
  assert.deepEqual(await evaluate("Array.from(document.querySelectorAll('#opinion-roles button')).map(node => getComputedStyle(node).outlineStyle)"), ["solid", "none", "none", "none", "none"], "forced colors mark the chosen role");
  await shot("forced-colors");
  await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: "dark" }] });
  await open("/slowniki/icd-10");
  await click("#opinion > summary");
  await evaluate("document.getElementById('opinion').scrollIntoView()");
  await shot("phone-dark");
  await size(1440, 1000);
  await evaluate("document.getElementById('opinion').scrollIntoView()");
  await shot("desktop-dark");
  await send("Emulation.setEmulatedMedia", { features: [] });
  await size(390, 844);

  for (const [signal, value] of [["doNotTrack", "'1'"], ["globalPrivacyControl", "true"]]) {
    const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", { source: `Object.defineProperty(Navigator.prototype, "${signal}", { get: () => ${value}, configurable: true });` });
    await open("/");
    await click("#opinion > summary");
    await wait("document.getElementById('opinion').open");
    assert.equal(await visible("#opinion-roles"), false, signal);
    assert.ok(await visible("#opinion a"), signal);
    await wait("(window.plausible.q || []).length === 1");
    assert.deepEqual(await events(), [], signal);
    await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
  }

  await send("Network.setBlockedURLs", { urls: [TRACKER, "*plausible-init.js*"] });
  await open("/");
  await click("#opinion > summary");
  await wait("document.getElementById('opinion').open");
  assert.equal(await evaluate("typeof window.plausible"), "undefined");
  assert.equal(await visible("#opinion-roles"), false);
  assert.ok(await visible("#opinion a") && await visible("#opinion-copy"));
  await evaluate("document.querySelector('#opinion a').addEventListener('click', event => event.preventDefault())");
  await click("#opinion a");
  await evaluate("new Promise(resolve => setTimeout(resolve, 100))");
  assert.deepEqual(errors, [], "the box works without the analytics script");
  await send("Network.setBlockedURLs", { urls: [TRACKER] });

  await send("Emulation.setScriptExecutionDisabled", { value: true });
  await open("/slowniki/icd-10");
  await click("#opinion > summary");
  await wait("document.getElementById('opinion').open");
  assert.ok(await visible("#opinion a") && await visible("#opinion-address"));
  for (const selector of ["#opinion-roles", "#opinion-copy"]) assert.equal(await visible(selector), false, selector);
  await evaluate("document.getElementById('opinion').scrollIntoView()");
  await shot("phone-no-js");

  assert.deepEqual(errors, []);
  console.log("Opinion browser acceptance passed: every page family, three widths, keyboard, box shown on opening, still footer while copying, forced colors, one non-interactive count per event, refused copy, search state kept, opt-out signals, blocked analytics and no JavaScript.");
} finally {
  if (socket) socket.close();
  await chrome.close();
}
