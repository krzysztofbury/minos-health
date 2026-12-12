/* Why: queries and URLs never leave this check; it reports check names and widths only. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, writeFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { waitForDevToolsPort } from "./devtools-port.mjs";

const [, , executable, url, output, query = "kolonoskopia", foldName = "resekcja", tailName = "przepuklina pachwinowa"] = process.argv;
assert.ok(executable && url && output);
assert.ok([query, foldName, tailName].every(text => text.length > 0 && text.length <= 120));
const origin = new URL(url);
assert.equal(origin.protocol, "http:", "This check is local-only");
assert.equal(origin.hostname, "minoshealth.pl");
await mkdir(output, { recursive: true });
const profile = await mkdtemp(path.join(os.tmpdir(), "np-"));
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
  let id = 0, poison = false, answered = null, shape = null;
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
      const body = await send("Fetch.getResponseBody", { requestId });
      const answer = JSON.parse(body.base64Encoded ? Buffer.from(body.body, "base64").toString("utf8") : body.body);
      const system = JSON.parse(request.postData || "{}").system;
      if (poison && system === "icd10-pl") {
        answer.spelling = { query: "ignored", corrections: [
          { typed: "kolonoskopia", used: "kolonoskopiami", source: "spelling", review_status: null, typed_kept: false },
          { typed: "kolonoskopia", used: "jelito grube", source: "glossary", review_status: "proposed", typed_kept: true },
        ] };
      }
      if (poison && system === "jgp") {
        answer.spelling = { query: '<img src="/x" id="injected">', corrections: [
          { typed: "kolonoskopia", used: "kolonoskopią", source: "spelling", review_status: null, typed_kept: false },
          { typed: "kolonoskopia", used: "endoskopia jelita", source: "glossary", review_status: "proposed", typed_kept: true },
          { typed: "kolonoskopia", used: '<img src="/x" id="injected">', source: "glossary", review_status: "proposed", typed_kept: true },
          { typed: "kolonoskopia", used: "okrężnica wziernikowanie", source: "word_formation", review_status: "proposed", typed_kept: false },
        ] };
        answer.results[0].hospitalization_hundredths = 180550;
        answer.results[1].hospitalization_hundredths = 180505;
      }
      const after = shape && JSON.parse(request.postData || "{}").limit === 10 ? await shape(system, answer) : null;
      await send("Fetch.fulfillRequest", { requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }], body: Buffer.from(JSON.stringify(answer)).toString("base64") });
      if (after) after();
    }
  });
  const evaluate = async expression => {
    const answer = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    assert.ok(!answer.exceptionDetails, "name points browser evaluation failed");
    return answer.result.value;
  };
  const wait = async expression => {
    for (let attempt = 0; attempt < 400; attempt++) {
      if (await evaluate(expression)) return;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    throw new Error("name points browser deadline");
  };
  const key = async (name, code) => {
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: name, code: name, windowsVirtualKeyCode: code, text: name === "Enter" ? "\r" : "" });
    await send("Input.dispatchKeyEvent", { type: "keyUp", key: name, code: name, windowsVirtualKeyCode: code });
  };
  const search = async (text = query) => {
    await send("Page.navigate", { url: "about:blank" });
    await wait('location.href === "about:blank"');
    await send("Page.navigate", { url: new URL("/", url).href });
    await wait('document.querySelector("#query") && !document.querySelector("#query").disabled');
    await evaluate('document.querySelector("#query").focus()');
    await send("Input.insertText", { text });
    await key("Enter", 13);
    await wait('document.querySelector("#results-jgp") && ["ready", "failed", "uncovered"].includes(document.querySelector("#results-jgp").closest(".result-group").dataset.searchState)');
    await wait('[...document.querySelectorAll(".result-group")].every(node => node.dataset.searchState !== "pending")');
    assert.equal(await evaluate('document.querySelector("#results-jgp").closest(".result-group").dataset.searchState'), "ready");
    await evaluate("document.fonts.ready.then(() => true)");
  };
  const seconds = text => text.split(",").map(value => parseFloat(value));
  const display = hundredths => {
    const whole = String(Math.trunc(hundredths / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, "\xa0");
    const fraction = hundredths % 100;
    return whole + (fraction ? "," + String(fraction).padStart(2, "0") : "") + "\xa0pkt";
  };
  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable");
  const ringWhole = async (label, within) => {
    await key("Tab", 9);
    const ring = await evaluate(`(async () => {
      const link = document.activeElement;
      if (!link.matches(${JSON.stringify(within)} + " :is(.procedure-group, .procedure-child)")) return null;
      link.scrollIntoView({ block: "center" });
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      const box = link.getBoundingClientRect();
      return { clip: { x: box.left + scrollX - 5, y: box.top + scrollY - 5, width: box.width + 10, height: box.height + 10, scale: 1 }, color: getComputedStyle(link).outlineColor };
    })()`);
    assert.ok(ring, `${label}: Tab reaches the unfolded rows`);
    const strip = await send("Page.captureScreenshot", { format: "png", clip: ring.clip });
    const edges = await evaluate(`(async () => {
      const image = new Image();
      image.src = "data:image/png;base64,${strip.data}";
      await image.decode();
      const canvas = new OffscreenCanvas(image.width, image.height), context = canvas.getContext("2d");
      context.drawImage(image, 0, 0);
      const [red, green, blue] = ${JSON.stringify(ring.color)}.match(/\\d+/g).map(Number);
      const ringAt = (x, y) => { const pixel = context.getImageData(x, y, 1, 1).data; return Math.abs(pixel[0] - red) + Math.abs(pixel[1] - green) + Math.abs(pixel[2] - blue) < 60; };
      const middleX = Math.floor(image.width / 2), middleY = Math.floor(image.height / 2);
      return [ringAt(1, middleY), ringAt(image.width - 2, middleY), ringAt(middleX, 1), ringAt(middleX, image.height - 2)];
    })()`);
    assert.deepEqual(edges, [true, true, true, true], `${label}: the focus ring of an unfolded row is drawn whole`);
  };
  for (const [name, width, height] of [["desktop", 1280, 900], ["phone", 360, 780]]) {
    await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 500 });
    await search();
    const expected = answered = await evaluate(`fetch("/api/v1/search", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "omit", body: JSON.stringify({ system: "jgp", query: ${JSON.stringify(query)}, limit: 10 }) }).then(response => response.json())`);
    const shown = await evaluate(`(() => {
      const section = document.querySelector("#results-jgp");
      const text = node => node.textContent.replace(/\\s+/g, " ").trim();
      return {
        groups: [...section.querySelectorAll(":scope > .result-list > li > .result")].map(row => ({ code: text(row.querySelector(".code-chip")), points: row.querySelector(".points") ? row.querySelector(".points").textContent : null, catalog: [...row.querySelectorAll(".badge")].filter(badge => badge.title.startsWith("Katalog grup")).map(badge => text(badge)) })),
        procedures: [...section.querySelectorAll(".procedure")].map(row => ({ code: text(row.querySelector(".result .code-chip")), unlisted: row.classList.contains("is-unlisted"), chip: getComputedStyle(row.querySelector(".result .code-chip")).color, children: [...row.querySelectorAll(".procedure-child")].map(link => link.getAttribute("href")), visibleChildren: [...row.querySelectorAll(".procedure-child")].filter(link => link.checkVisibility()).length, groups: [...row.querySelectorAll(".procedure-group")].map(group => ({ code: text(group.querySelector(".code-chip")), points: group.querySelector(".points").textContent, child: Boolean(group.querySelector(".badge")) })) })),
        status: text(document.querySelector("#results-status")),
        notices: [text(document.querySelector("#results-status"))].filter(line => line.startsWith("Pokazuję")),
        cardNotices: [...section.querySelectorAll(":scope > .result-notes .search-notice")].map(text),
        lead: document.querySelector(".result-group").getAttribute("aria-labelledby"),
        sizes: [[".procedure-group", ".points", ".procedure-group-name"], [":scope > .result-list > li > .result", ".points", ".result-label"]].map(([row, figure, name]) => { const node = section.querySelector(row); return node && node.querySelector(figure) ? [figure, name].map(part => parseFloat(getComputedStyle(node.querySelector(part)).fontSize)) : null; }),
        sectionSpelling: [...document.querySelectorAll(".result-group .search-notice")].some(node => node.textContent.includes("Pokazuję")),
      };
    })()`);
    assert.deepEqual(shown.groups.map(group => group.code), expected.results.map(group => group.code), `${name}: group order`);
    assert.deepEqual(shown.groups.map(group => group.catalog), expected.results.map(group => ["katalog " + group.catalog]), `${name}: each group names its catalog in words, explained on hover and to a screen reader`);
    expected.results.forEach((group, index) => { if (Number.isSafeInteger(group.hospitalization_hundredths)) assert.equal(shown.groups[index].points, display(group.hospitalization_hundredths)); });
    const procedures = [...expected.procedures.results.filter(procedure => procedure.billable), ...expected.procedures.results.filter(procedure => !procedure.billable)];
    assert.equal(shown.lead, "group-jgp", `${name}: groups and points lead the page for a name`);
    shown.sizes.forEach(size => assert.ok(size && size[0] > size[1], `${name}: points read larger than the group name`));
    assert.ok(procedures.some(procedure => procedure.groups.length), `${name}: the name reaches a listed procedure`);
    assert.deepEqual(shown.procedures.map(row => row.code), procedures.map(procedure => procedure.code), `${name}: listed procedures first, each kind in the API order`);
    procedures.forEach((procedure, index) => {
      const row = shown.procedures[index];
      assert.deepEqual(row.groups.map(group => group.code), procedure.groups.map(group => group.code), `${name}: groups of a procedure keep the API order`);
      procedure.groups.forEach((group, position) => { if (Number.isSafeInteger(group.hospitalization_hundredths)) assert.equal(row.groups[position].points, display(group.hospitalization_hundredths)); });
      assert.equal(row.unlisted, !procedure.billable, `${name}: only a code on no list is greyed`);
      assert.equal(row.visibleChildren, procedure.billable_children.length > 4 ? 3 : procedure.billable_children.length, `${name}: a greyed code shows at most three children before its fold`);
      assert.deepEqual(row.children, procedure.billable_children.map(child => `/slowniki/icd-9/${encodeURIComponent(child.code)}/jgp/${expected.service_date}`), `${name}: a code on no list links its listed children`);
      const firstChild = row.groups.findIndex(group => group.child);
      assert.ok(firstChild < 0 || row.groups.slice(firstChild).every(group => group.child), `${name}: adult groups come before under-18 ones`);
    });
    const unlisted = shown.procedures.filter(row => row.unlisted), listedRows = shown.procedures.filter(row => !row.unlisted);
    if (unlisted.length && listedRows.length) assert.notEqual(unlisted[0].chip, listedRows[0].chip, `${name}: an unlisted code looks greyed`);
    const fixes = (expected.spelling?.corrections ?? []).filter(item => item.source === "spelling" && !item.typed_kept && item.typed !== item.used && query.toLowerCase().split(/\s+/).includes(item.typed));
    assert.equal(shown.sectionSpelling, false, `${name}: spelling is said once, above the sections`);
    if (fixes.length) assert.match(shown.notices[0] ?? "", /^Pokazuję wyniki dla: /, `${name}: a changed word leads the notices`);
    fixes.forEach(item => assert.ok(!shown.notices[0].toLowerCase().split(/\s+/).includes(item.typed), `${name}: the corrected line drops the typed word`));
    assert.ok([...shown.notices, ...shown.cardNotices].every(text => !text.includes(" / ") && !/słownik|przegląd|rozwinięci/i.test(text)), `${name}: notices read as plain Polish`);
    assert.ok(!shown.status.includes("Szukam też"), `${name}: related words sit in their own card, not above the results`);
    assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth"), `${name}: no horizontal overflow`);
    const targets = await evaluate('[...document.querySelectorAll("#results-jgp :is(.procedure-group, .procedure-child, .procedure-all, .procedure-more > summary)")].filter(node => node.checkVisibility()).map(node => [node.className || node.localName, Math.round(node.getBoundingClientRect().height)])');
    assert.ok(targets.some(([kind]) => kind === "procedure-child") || !procedures.some(procedure => procedure.billable_children.length), `${name}: listed children are shown`);
    if (width < 500) assert.deepEqual(targets.filter(([, size]) => size < 44), [], `${name}: every procedure link is a 44 px tap target`);
    const image = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
    await writeFile(path.join(output, `name-points-${name}.png`), Buffer.from(image.data, "base64"));

    const fold = await evaluate(`(() => {
      const details = document.querySelector("#results-jgp .procedure-more");
      if (!details) return null;
      const summary = details.querySelector("summary");
      summary.scrollIntoView({ block: "center" });
      summary.focus();
      return { open: details.open, rows: details.querySelectorAll(":is(.procedure-group, .procedure-child)").length, hidden: [...details.querySelectorAll(":is(.procedure-group, .procedure-child)")].every(row => !row.checkVisibility()), top: summary.getBoundingClientRect().top, href: location.href };
    })()`);
    const mustFold = procedures.some(procedure => procedure.groups.length > 4 || procedure.group_count > procedure.groups.length || procedure.billable_children.length > 4 || procedure.billable_child_count > procedure.billable_children.length);
    assert.equal(Boolean(fold), mustFold, `${name}: a procedure with more than four groups folds the rest`);
    if (!fold) continue;
    assert.equal(fold.open, false);
    assert.ok(fold.rows > 0 && fold.hidden, `${name}: folded rows start hidden`);
    await key("Enter", 13);
    await wait('document.querySelector("#results-jgp .procedure-more").open');
    const opened = await evaluate(`(() => {
      const details = document.querySelector("#results-jgp .procedure-more");
      return { visible: [...details.querySelectorAll(":is(.procedure-group, .procedure-child)")].every(row => row.checkVisibility()), top: details.querySelector("summary").getBoundingClientRect().top, href: location.href, motion: getComputedStyle(details, "::details-content").transitionDuration };
    })()`);
    assert.ok(seconds(opened.motion).every(value => value === 0), `${name}: a keyboard toggle does not animate`);
    assert.ok(opened.visible, `${name}: unfolded groups are visible`);
    assert.equal(opened.href, fold.href, `${name}: unfolding never navigates`);
    assert.ok(Math.abs(opened.top - fold.top) < 1, `${name}: the summary stays where it was`);
    await ringWhole(name, "#results-jgp .procedure-more");
    await evaluate("document.activeElement.blur(); true");
    const motion = '(() => { const style = getComputedStyle(document.querySelector("#results-jgp .procedure-more"), "::details-content"); return [style.transitionProperty, style.transitionDuration, style.transitionTimingFunction]; })()';
    const unfold = await evaluate(motion);
    const blockSize = unfold[0].split(",").map(value => value.trim()).indexOf("block-size");
    assert.ok(blockSize >= 0 && seconds(unfold[1])[blockSize] > 0 && seconds(unfold[1])[blockSize] <= 0.25, `${name}: a pointer unfold takes at most 250 ms`);
    assert.match(unfold[2].split(/,(?![^(]*\))/)[blockSize], /cubic-bezier\(0\.23, 1, 0\.32, 1\)|ease-out/, `${name}: the unfold eases out`);
    await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
    assert.ok(seconds((await evaluate(motion))[1]).every(value => value === 0), `${name}: reduced motion unfolds instantly`);
    await send("Emulation.setEmulatedMedia", { features: [] });
    assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth"), `${name}: no overflow when unfolded`);
  }

  await search(foldName);
  const folding = await evaluate(`fetch("/api/v1/search", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "omit", body: JSON.stringify({ system: "jgp", query: ${JSON.stringify(foldName)}, limit: 10 }) }).then(response => response.json())`);
  const family = folding.procedures.results.find(procedure => !procedure.billable && (procedure.billable_children.length > 4 || procedure.billable_child_count > procedure.billable_children.length));
  assert.ok(family, "the fold name must reach a code on no list with more than four listed children");
  const childFold = await evaluate(`(() => {
    const row = [...document.querySelectorAll("#results-jgp .procedure.is-unlisted")].find(node => node.querySelector(".result .code-chip").textContent.trim() === ${JSON.stringify(family.code)});
    const summary = row && row.querySelector(".procedure-more > summary");
    if (!summary) return null;
    row.dataset.checked = "fold";
    summary.scrollIntoView({ block: "center" });
    summary.focus();
    return { visible: [...row.querySelectorAll(".procedure-child")].filter(link => link.checkVisibility()).length };
  })()`);
  assert.deepEqual(childFold, { visible: 3 }, "a code on no list shows three children and folds the rest");
  await key("Enter", 13);
  await wait('document.querySelector("[data-checked=fold] .procedure-more").open');
  assert.equal(await evaluate('[...document.querySelectorAll("[data-checked=fold] .procedure-child")].filter(link => link.checkVisibility()).length'), family.billable_children.length, "unfolded children are all visible");
  await ringWhole("child fold", "[data-checked=fold] .procedure-more");

  await search(tailName);
  const tailAnswer = await evaluate(`fetch("/api/v1/search", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "omit", body: JSON.stringify({ system: "jgp", query: ${JSON.stringify(tailName)}, limit: 10 }) }).then(response => response.json())`);
  const leading = tailAnswer.results.filter(group => group.secondary === false).map(group => group.code);
  const trailing = tailAnswer.results.filter(group => group.secondary === true).map(group => group.code);
  assert.ok(leading.length && trailing.length, "the tail name must reach groups through its best procedures and others only through stray words");
  assert.deepEqual(tailAnswer.results.map(group => group.code), [...leading, ...trailing], "secondary groups follow every other group in the answer");
  const tail = await evaluate(`(() => {
    const fold = document.querySelector("#results-jgp > .result-list > li.result-fold > .procedure-more");
    const summary = fold && fold.querySelector("summary");
    return {
      lead: [...document.querySelectorAll("#results-jgp > .result-list > li > .result .code-chip")].map(node => node.textContent.trim()),
      folded: fold ? [...fold.querySelectorAll(".result .code-chip")].map(node => node.textContent.trim()) : null,
      open: fold ? fold.open : null,
      hidden: fold ? [...fold.querySelectorAll(".result")].every(row => !row.checkVisibility()) : null,
      summary: summary ? summary.textContent : null,
      height: summary ? Math.round(summary.getBoundingClientRect().height) : 0,
    };
  })()`);
  assert.deepEqual(tail.lead, leading, "the card leads with the groups the best procedures reach, in the API's order");
  assert.deepEqual(tail.folded, trailing, "groups only stray words reach fold behind them, in the API's order");
  assert.deepEqual([tail.open, tail.hidden], [false, true], "the secondary groups start folded");
  assert.match(tail.summary, new RegExp("^Słabiej dopasowane: " + trailing.length + " grup[ay]?$"), "the fold counts the groups it holds");
  assert.ok(tail.height >= 44, "the fold's summary is a 44 px target");

  const suggested = async text => {
    await send("Page.navigate", { url: new URL("/", url).href });
    await wait('document.querySelector("#query") && !document.querySelector("#query").disabled');
    await evaluate('document.querySelector("#query").focus()');
    await send("Input.insertText", { text });
    await wait('document.querySelectorAll("#suggestions .suggestion").length > 0');
    return evaluate('[...document.querySelectorAll("#suggestions .suggestion")].map(node => ({ code: node.querySelector(".code-chip").textContent, label: node.querySelector(".suggestion-label").textContent, system: node.querySelector(".suggestion-system").textContent }))');
  };
  const expansions = await evaluate(`fetch("/api/v1/releases").then(response => response.json()).then(body => fetch("/api/v1/search", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "omit", body: JSON.stringify({ system: "icd10-pl", release_id: body.releases.find(release => release.system === "icd10-pl").release_id, query: ${JSON.stringify(query)}, limit: 4 }) })).then(response => response.json()).then(answer => answer.results.filter(hit => hit.match_type === "expanded_tokens").map(hit => hit.code))`);
  const byName = await suggested(query);
  assert.equal(byName[0].label.toLowerCase(), query.toLowerCase(), "the exact title leads the suggestions");
  const firstExpansion = byName.findIndex(item => item.system === "ICD-10" && expansions.includes(item.code));
  assert.ok(expansions.length && firstExpansion > 0, "the name's ICD-10 answer holds related-word hits, and none leads");
  assert.ok(byName.slice(firstExpansion).every(item => item.system === "ICD-10" && expansions.includes(item.code)), "related-word hits follow every direct match");
  assert.match((await suggested("USG"))[0].label, /^USG\b/, "a title starting with the typed word leads a match inside another wording");
  const byCode = await suggested("I1");
  const systems = byCode.map(item => item.system);
  assert.equal(byCode[0].code, "I10", "the first code under I1 leads");
  assert.ok(systems.lastIndexOf("ICD-10") < systems.findIndex(system => system !== "ICD-10") || !systems.some(system => system !== "ICD-10"), "equally strong codes keep their dictionary together");
  await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  const wideAlike = await suggested("jednostronna przepuklina pachwinowa");
  const wide = await evaluate(`[...document.querySelectorAll("#suggestions .suggestion-label")].map(label => ({ lines: Math.round(label.getBoundingClientRect().height / parseFloat(getComputedStyle(label).lineHeight)), cut: label.scrollHeight > label.clientHeight + 1 }))`);
  assert.ok(wide.some(label => label.lines === 2) && wide.every(label => label.lines <= 2), "wide suggestions take up to two lines of a name: " + JSON.stringify(wide));
  assert.ok(wideAlike.every((item, index) => !item.code.startsWith("K40") || !wide[index].cut), "names that start alike show whole and read apart on a wide screen: " + JSON.stringify(wide));
  await suggested("operacja");
  const long = await evaluate(`[...document.querySelectorAll("#suggestions .suggestion-label")].map(label => ({ lines: Math.round(label.getBoundingClientRect().height / parseFloat(getComputedStyle(label).lineHeight)), cut: label.scrollHeight > label.clientHeight + 1 }))`);
  assert.ok(long.some(label => label.cut) && long.every(label => label.lines <= 2), "a name too long for two lines stops at two on a wide screen: " + JSON.stringify(long));
  await send("Emulation.setDeviceMetricsOverride", { width: 360, height: 780, deviceScaleFactor: 1, mobile: true });
  const alike = await suggested("jednostronna przepuklina pachwinowa");
  const phone = await evaluate(`[...document.querySelectorAll("#suggestions .suggestion")].map(node => {
    const box = selector => node.querySelector(selector).getBoundingClientRect(), chip = box(".code-chip"), label = node.querySelector(".suggestion-label"), text = label.getBoundingClientRect(), tag = box(".suggestion-system"), style = getComputedStyle(node);
    return { cut: label.scrollHeight > label.clientHeight + 1, full: text.width >= node.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - 1, tagOnCodeLine: tag.top < chip.bottom && tag.bottom > chip.top, below: text.top >= chip.bottom };
  })`);
  assert.ok(phone.length > 1 && phone.every(item => !item.cut && item.full && item.tagOnCodeLine && item.below), "at 360 px a suggestion's source tag shares the code line and its label takes the whole width, uncut: " + JSON.stringify(phone));
  assert.equal(new Set(alike.map(item => item.label)).size, alike.length, "suggestions that start alike stay told apart at 360 px");
  await writeFile(path.join(output, "name-points-suggestions-phone.png"), Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));
  assert.equal(await evaluate("document.documentElement.scrollWidth > innerWidth"), false, "whole suggestion labels add no overflow at 360 px");

  const typed = answered.procedures.results.find(procedure => !procedure.billable && procedure.billable_children.length) ?? answered.procedures.results[0];
  await search(typed.code);
  const typedAnswer = await evaluate(`fetch("/api/v1/search", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "omit", body: JSON.stringify({ system: "jgp", query: ${JSON.stringify(typed.code)}, limit: 10 }) }).then(response => response.json())`);
  const coded = await evaluate(`(() => ({
    lead: document.querySelector(".result-group").getAttribute("aria-labelledby"),
    empties: [...document.querySelectorAll(".result-group")].map(section => section.dataset.resultCount === "0" && !section.querySelector(".procedure-block:not([hidden])")),
    count: document.querySelector("#group-jgp").closest(".result-toggle").querySelector(".result-count").textContent,
    empty: Boolean(document.querySelector("#results-jgp > .result-list .group-message")) && document.querySelector("#results-jgp > .result-list").checkVisibility(),
    rows: [...document.querySelectorAll("#results-jgp .procedure")].map(row => ({ code: row.querySelector(".result .code-chip").textContent.trim(), unlisted: row.classList.contains("is-unlisted"), children: row.querySelectorAll(".procedure-child").length })),
    childGroups: [...document.querySelectorAll("#results-jgp .procedure-children > li")].map(entry => [...entry.querySelectorAll(":scope > .procedure-groups .procedure-group")].map(link => [link.querySelector(".code-chip").textContent.trim(), link.querySelector(".points").textContent])),
  }))()`);
  assert.equal(coded.lead, "group-jgp", "a typed procedure code leads with groups and points");
  assert.ok(coded.empties.some(Boolean) && coded.empties.every((empty, index) => !empty || coded.empties.slice(index).every(Boolean)), "for a typed code, empty sections follow the answers");
  assert.deepEqual(coded.rows, [{ code: typed.code, unlisted: !typed.billable, children: typed.billable_children.length }], "a typed procedure code shows its own row");
  assert.deepEqual([coded.count, coded.empty], ["", false], "the procedure row answers a typed code without an empty group list above it");
  const typedRow = typedAnswer.procedures.results[0];
  if (!typedRow.billable) {
    assert.deepEqual(coded.childGroups.slice(0, 3), typedRow.billable_children.slice(0, 3).map(child => child.groups.slice(0, child.groups.length > 4 ? 3 : child.groups.length).map(group => [group.code, display(group.hospitalization_hundredths)])), "a typed code on no list shows its children's groups and points");
    assert.ok(coded.childGroups.flat().length > 0, "a typed code reaches points");
  }
  const groupCode = answered.results.map(group => group.code).find(code => /^[A-Z]{2}/.test(code));
  assert.ok(groupCode, "the name must reach a group whose code no dictionary uses (two leading letters)");
  const settledOrder = async change => {
    shape = change;
    await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/v1/search", requestStage: "Response" }] });
    await search(groupCode);
    await send("Fetch.disable");
    shape = null;
    return evaluate('[...document.querySelectorAll(".result-group")].map(node => [node.getAttribute("aria-labelledby").replace("group-", ""), node.dataset.searchState, node.dataset.resultCount])');
  };
  const arrive = order => {
    const gates = new Map(order.map(system => { let open; const opened = new Promise(resolve => { open = resolve; }); return [system, { opened, open }]; }));
    return async system => {
      const index = order.indexOf(system);
      if (index > 0) await gates.get(order[index - 1]).opened;
      return () => wait(`["ready", "uncovered", "failed"].includes(document.querySelector("#results-${system}")?.closest(".result-group")?.dataset.searchState)`).catch(() => null).then(() => gates.get(system).open());
    };
  };
  const orders = [[0, 1, 2], [0, 2, 1], [1, 0, 2], [1, 2, 0], [2, 0, 1], [2, 1, 0]].map(order => order.map(index => ["icd10-pl", "icd9-pl", "jgp"][index]));
  const finals = [];
  for (const order of orders) finals.push(await settledOrder(arrive(order)));
  assert.deepEqual(finals[0].filter(([, , count]) => count === "0").map(([system]) => system).sort(), ["icd10-pl", "icd9-pl"], "the typed group code leaves two dictionaries empty");
  assert.deepEqual(finals.map(sections => sections.map(([system]) => system).join(" ")), orders.map(() => "jgp icd10-pl icd9-pl"), "every arrival order settles to the same order, answers before empty sections");
  const uncovered = await settledOrder(async (system, answer) => { if (system === "icd10-pl") Object.assign(answer, { status: "not_covered", results: [] }); return null; });
  assert.deepEqual(uncovered.map(([system, state]) => [system, state]), [["jgp", "ready"], ["icd10-pl", "uncovered"], ["icd9-pl", "ready"]], "a section not covered on the day, with no results, counts as empty");
  const nothing = await settledOrder(async (system, answer) => { answer.results = []; if (answer.procedures) answer.procedures.results = []; return null; });
  assert.deepEqual(nothing.map(([system, , count]) => [system, count]), [["icd10-pl", "0"], ["icd9-pl", "0"], ["jgp", "0"]], "with every section empty the planned order stays");
  await search(groupCode);
  const settled = await evaluate('[...document.querySelectorAll(".result-group")].map(node => [node.getAttribute("aria-labelledby"), node.dataset.resultCount === "0" && !node.querySelector(".procedure-block:not([hidden])")])');
  assert.equal(settled[0][0], "group-jgp", "a typed group code answered only by JGP moves the empty dictionaries below it");
  assert.ok(settled.every(([, empty], index) => !empty || settled.slice(index).every(([, rest]) => rest)), "empty sections settle after the answers");
  await search(typed.code);
  const codeImage = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
  await writeFile(path.join(output, "name-points-code.png"), Buffer.from(codeImage.data, "base64"));

  await send("Emulation.setDeviceMetricsOverride", { width: 360, height: 780, deviceScaleFactor: 1, mobile: true });
  const painted = async (text, change) => {
    shape = change;
    await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/v1/search", requestStage: "Response" }] });
    await send("Page.navigate", { url: "about:blank" });
    await wait('location.href === "about:blank"');
    await send("Page.navigate", { url: new URL("/", url).href });
    await wait('document.querySelector("#query") && !document.querySelector("#query").disabled');
    await evaluate('window.__tops = []; (function sample() { const figure = document.querySelector("#results-jgp .points"); window.__tops.push(figure ? Math.round(figure.getBoundingClientRect().top + scrollY) : null); requestAnimationFrame(sample); })(); true');
    await evaluate('document.querySelector("#query").focus()');
    await send("Input.insertText", { text });
    await key("Enter", 13);
    await wait('document.querySelectorAll(".result-group").length && [...document.querySelectorAll(".result-group")].every(node => node.dataset.searchState !== "pending")');
    await new Promise(resolve => setTimeout(resolve, 300));
    await send("Fetch.disable");
    shape = null;
    return evaluate("window.__tops.filter(top => top !== null)");
  };
  const late = async system => { if (system === "icd10-pl") await new Promise(resolve => setTimeout(resolve, 500)); return null; };
  const calm = await painted(query, late);
  assert.ok(calm.length >= 10, "the first points paint before the slow section answers");
  assert.deepEqual([...new Set(calm)], [calm[0]], "the first points never move after they paint, with one section 500 ms late");
  const corrected = await painted("przepuklna pachwinowa", async (system, answer) => { if (system !== "icd10-pl") answer.spelling = null; return late(system); });
  assert.match(await evaluate('document.querySelector("#results-status").textContent'), /^Pokazuję wyniki dla: przepuklina pachwinowa/, "the slow section's correction is shown");
  assert.ok(corrected.length >= 10, "the first points paint before the correction arrives");
  assert.deepEqual([...new Set(corrected)], [corrected[0]], "a correction from a slow section does not move the painted points");

  poison = true;
  await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/v1/search", requestStage: "Response" }] });
  await search("kolonoskopia");
  await send("Fetch.disable");
  assert.equal(await evaluate('Boolean(document.querySelector("#injected, #results-status img, #results-status b, .search-notice img, .search-notice b"))'), false, "spelling markup must not render");
  assert.deepEqual(await evaluate('[document.querySelector("#results-status").textContent, document.querySelector("#results-status strong")?.textContent]'), ["Pokazuję wyniki dla: kolonoskopią.", "kolonoskopią"], "the closest correction leads once");
  assert.deepEqual(await evaluate('["icd10-pl", "jgp"].map(system => document.querySelector("#results-" + system + " > .result-notes > .search-notice")?.textContent ?? null)'), [
    "Szukam też pod pokrewnymi hasłami: jelito grube. Te hasła nie są jeszcze sprawdzone przez lekarza.",
    'Szukam też pod pokrewnymi hasłami: endoskopia jelita, <img src="/x" id="injected">, okrężnica, wziernikowanie. Te hasła nie są jeszcze sprawdzone przez lekarza.',
  ], "each card names only the related words its own answer used, as text");
  assert.deepEqual(await evaluate('[...document.querySelectorAll("#results-jgp > .result-list > li > .result .points")].slice(0, 2).map(node => node.textContent)'), ["1\xa0805,50\xa0pkt", "1\xa0805,05\xa0pkt"], "fractional points keep two digits");

  assert.deepEqual(errors, []);
  const searches = requests.filter(request => request.url.endsWith("/api/v1/search"));
  assert.ok(searches.length && searches.every(request => request.method === "POST"));
  assert.ok(requests.every(request => !new URL(request.url).search), "query URL observed");
  console.log("Name points browser passed: desktop/phone, JGP first for a name, secondary groups folded behind the groups the best procedures reach, suggestions ranked by match strength across sources, groups and procedures with points in the API's order (listed procedures first), points larger than names, at most three children before a fold that opens in place, adult before under-18, a typed procedure code with its own row and its children's points and empty sections settled last for every arrival order, codes on no list greyed with links to their listed children, in-place keyboard unfold without motion and a whole focus ring, pointer unfold within 250 ms, reduced motion, 44 px tap targets, text-only spelling, POST-only search, no overflow.");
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
