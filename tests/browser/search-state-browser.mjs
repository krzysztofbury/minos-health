/* Why: queries never leave this check; it reports check names, counts and widths only. */
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, readFile, writeFile, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { waitForDevToolsPort } from "./devtools-port.mjs";

const [, , executable, url, output, query = "kolonoskopia"] = process.argv;
const [, , , , , , second = "przepuklina pachwinowa", childCode = "45.23", bigCode = "87.031"] = process.argv;
assert.ok(executable && url && output, "Usage: node search-state-browser.mjs CHROMIUM URL OUTPUT [NAME [SECOND_NAME [CODE_WITH_CHILDREN [CODE_WITH_OVER_20_GROUPS]]]]");
assert.ok([query, second].every(text => text.length > 0 && text.length <= 120) && query !== second);
const analytics = await readFile(new URL("../../infra/ansible/files/plausible-init.js", import.meta.url), "utf8");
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
  const rawAnswerFor = text => evaluate(`fetch("/api/v1/search", { method: "POST", headers: { "Content-Type": "application/json" }, credentials: "omit", body: JSON.stringify({ system: "jgp", query: ${JSON.stringify(text)}, limit: 10 }) }).then(response => response.json())`);
  const shown = () => evaluate(String.raw`(() => {
    const section = document.querySelector("#results-jgp");
    const code = node => node.querySelector(".code-chip").textContent.trim();
    const notice = section.querySelector(".ward-notice");
    const toggle = section.querySelector(".ward-toggle");
    return {
      groups: [...section.querySelectorAll(":scope > .result-list .result")].map(code),
      procedureGroups: [...section.querySelectorAll(".procedure-group")].map(code),
      outsideBadges: [...section.querySelectorAll(".badge")].filter(node => node.textContent === "poza oddziałem").map(node => code(node.closest("a"))),
      notice: notice ? notice.textContent.replace(/\s+/g, " ").trim() : null,
      noticeAfterList: notice ? Boolean(section.querySelector(":scope > .result-list").compareDocumentPosition(notice) & Node.DOCUMENT_POSITION_FOLLOWING) : null,
      count: section.closest(".result-group").querySelector(".result-count").textContent,
      status: document.querySelector("#ward-status").textContent,
      toggle: toggle ? { text: toggle.textContent, height: Math.round(toggle.getBoundingClientRect().height), focused: document.activeElement === toggle } : null,
    };
  })()`);
  const allGroups = answer => [...answer.results, ...answer.procedures.results.flatMap(procedure => [...procedure.groups, ...procedure.billable_children.flatMap(child => child.groups ?? [])])];
  // Why: the card leads with the groups the best procedures reach and folds the secondary ones; a ward adds its groups from the procedure rows.
  const card = (answer, ward, all) => {
    const inside = group => !ward || group.wards.includes(ward);
    const shownHere = answer.results.filter(group => all || inside(group));
    const lead = shownHere.filter(group => !group.secondary).map(group => group.code);
    const trailing = shownHere.filter(group => group.secondary).map(group => group.code);
    const seen = new Set(answer.results.map(group => group.code));
    if (ward) for (const group of allGroups(answer).slice(answer.results.length)) if (!seen.has(group.code) && inside(group)) { seen.add(group.code); lead.push(group.code); }
    return lead.length ? [...lead, ...trailing] : trailing;
  };
  const answerFor = async text => {
    const answer = await rawAnswerFor(text);
    assert.ok(Array.isArray(answer.wards) && new Set(answer.wards).size === answer.wards.length, "the answer names each ward once");
    for (const group of allGroups(answer)) {
      assert.ok(Array.isArray(group.wards) && group.wards.every(position => Number.isInteger(position) && typeof answer.wards[position] === "string"), "every group names its wards by position in the answer's list");
      group.wards = group.wards.map(position => answer.wards[position]);
    }
    return answer;
  };
  const stored = () => evaluate(`localStorage.getItem(${JSON.stringify(WARD_KEY)})`);
  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable");
  await send("Network.setBlockedURLs", { urls: ["*plausible.io*"] });
  // Why: DOMContentLoaded follows the deferred page script, so this is the ward the page decided before any answer could paint.
  await send("Page.addScriptToEvaluateOnNewDocument", { source: 'document.addEventListener("DOMContentLoaded", () => { const select = document.querySelector("#ward-select"); window.__wardAtLoad = select ? [select.value, document.querySelector("#ward-clear").hidden] : null; window.__wardsBuilt = select ? [...select.options].map(option => option.value).filter(Boolean) : []; });' });

  await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await open();
  await ready();
  await evaluate("localStorage.clear(); true");
  const offered = (await evaluate('fetch("/api/v1/releases", { credentials: "omit" }).then(response => response.json())')).jgp_wards;
  const built = await evaluate("window.__wardsBuilt");
  assert.deepEqual(await evaluate('[...document.querySelectorAll("#ward-select option")].map(option => option.value).filter(Boolean)'), offered, "the picker offers exactly the wards the API says some catalog group falls in");
  const unoffered = built.find(slug => !offered.includes(slug));
  assert.ok(unoffered, "this bundle's catalog leaves at least one built ward without groups, so dropping it is exercised");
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

  let wardTop = null;
  for (const [name, width, height] of [["desktop", 1280, 900], ["wide-phone", 430, 900], ["phone", 360, 780]]) {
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
    assert.deepEqual(narrowed.groups, card(answer, ward, false), name + ": the ward keeps the answer's order and adds its groups from the procedure rows");
    assert.ok(narrowed.groups.some(code => !answer.results.some(group => group.code === code)), name + ": a ward group only a procedure row holds reaches the card");
    assert.match(narrowed.notice, new RegExp("^Oddział: .+\\. Ukryto " + away + " grup[ay]? spoza jego zakresu\\. Pokaż wszystkie$"), name + ": the notice counts every group it hid");
    assert.ok(narrowed.toggle && narrowed.toggle.height >= 44, name + ": show all is a 44 px tap target");
    assert.ok(narrowed.noticeAfterList, name + ": the ward notice follows the group list, so it adds no row above the first group");
    assert.ok(narrowed.count.endsWith(" · " + away + " " + (away === 1 ? "ukryta" : [2, 3, 4].includes(away % 10) && ![12, 13, 14].includes(away % 100) ? "ukryte" : "ukrytych")), name + ": the card's count line carries the hidden count");
    wardTop = await evaluate('Math.round(document.querySelector("#results-jgp .result").getBoundingClientRect().top + scrollY)');
    const controls = await evaluate('["#ward-select", "#ward-clear"].map(selector => Math.round(document.querySelector(selector).getBoundingClientRect().height))');
    assert.ok(controls.every(size => size >= 44), name + ": the ward controls are 44 px tap targets");
    assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth"), name + ": no horizontal overflow with a ward");
    const picker = await evaluate(`(() => {
      const select = document.querySelector("#ward-select"), style = getComputedStyle(select), canvas = document.createElement("canvas").getContext("2d");
      canvas.font = style.font;
      const room = select.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - 20;
      const widest = Math.max(...[...select.options].map(option => option.textContent).filter(text => text.endsWith(" dla dzieci")).map(text => canvas.measureText(text.slice(0, -" dzieci".length)).width));
      return { label: select.labels[0].textContent, labelShown: select.labels[0].getBoundingClientRect().width > 1, first: select.options[0].textContent, children: widest <= room };
    })()`);
    assert.deepEqual(picker, width <= 480 ? { label: "Mój oddział", labelShown: false, first: "Mój oddział: wszystkie", children: true } : { label: "Mój oddział", labelShown: true, first: "Wszystkie oddziały", children: true }, name + ": at 480 px and below the label gives the picker its width, the first option names the picker, and every children's ward shows its 'dla'");
    const image = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: true });
    await writeFile(path.join(output, "ward-" + name + ".png"), Buffer.from(image.data, "base64"));

    await evaluate('document.querySelector("#results-jgp .ward-toggle").focus(); true');
    await key("Enter", 13);
    await wait('document.querySelector("#results-jgp .ward-toggle").textContent === "Tylko mój oddział"');
    const all = await shown();
    assert.deepEqual(all.groups, card(answer, ward, true), name + ": show all brings back every group in the answer's order");
    assert.deepEqual([...new Set(all.outsideBadges)].sort(), [...new Set(groups.filter(group => !group.wards.includes(ward)).map(group => group.code))].sort(), name + ": every group outside the ward says so");
    assert.ok(all.toggle.focused, name + ": focus stays on the toggle");
    assert.match(all.notice, new RegExp("Pokazuję też " + away + " grup[ay]? spoza jego zakresu"), name + ": the notice says what is shown");
    assert.match(all.status, new RegExp("^Oddział .+: pokazuję też " + away + " grup[ay]? spoza jego zakresu\\.$"), name + ": showing all is announced politely");
    assert.ok(!all.count.includes("ukryt"), name + ": nothing is counted as hidden while every group shows");
    assert.equal(await evaluate("document.getAnimations().length"), 0, name + ": a keyboard toggle does not animate");
    await key("Enter", 13);
    await wait('document.querySelector("#results-jgp .ward-toggle").textContent === "Pokaż wszystkie"');
    assert.deepEqual((await shown()).groups, narrowed.groups, name + ": the toggle narrows again");
    assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth"), name + ": no horizontal overflow after show all");
  }

  await evaluate('document.querySelector("#ward-clear").click(); true');
  const cleared = await shown();
  assert.equal(await stored(), null, "clearing forgets the ward");
  assert.deepEqual([cleared.notice, cleared.groups], [null, card(answer, "", true)], "clearing shows every group without a notice");
  assert.equal(cleared.status, "Pokazuję grupy wszystkich oddziałów.", "clearing is announced politely");
  assert.equal(await evaluate('Math.round(document.querySelector("#results-jgp .result").getBoundingClientRect().top + scrollY)'), wardTop, "at 360 px the ward adds no row above the first group");
  assert.equal(await chooseWard(ward), ward);
  assert.match((await shown()).status, new RegExp("^Oddział .+: ukryto " + away + " grup[ay]?\\.$"), "choosing a ward over shown results is announced politely with its hidden count");
  assert.equal(await evaluate('document.querySelector("#ward-status").getAttribute("role")'), "status");
  await evaluate('document.querySelector("#ward-clear").click(); true');
  assert.deepEqual(await evaluate('[document.querySelector("#ward-select").value, document.activeElement.id, document.querySelector("#ward-clear").hidden]'), ["", "ward-select", true], "clearing returns focus to the picker and hides the clear button");

  for (const [label, record] of [["an unknown ward", { version: 1, ward: "constructor", expires_at_ms: Date.now() + 1000 }], ["an expired ward", { version: 1, ward, expires_at_ms: Date.now() - 1 }], ["a far expiry", { version: 1, ward, expires_at_ms: Date.now() + 2 * TTL_MS }], ["an extra field", { version: 1, ward, expires_at_ms: Date.now() + 1000, query }]]) {
    await evaluate(`localStorage.setItem(${JSON.stringify(WARD_KEY)}, ${JSON.stringify(JSON.stringify(record))}); true`);
    await open();
    await wait("Boolean(window.__wardAtLoad)");
    assert.deepEqual([(await evaluate("window.__wardAtLoad"))[0], await stored()], ["", null], label + " is dropped, not applied");
  }
  const kept = JSON.stringify({ version: 1, ward: unoffered, expires_at_ms: Date.now() + 60000 });
  await evaluate(`localStorage.setItem(${JSON.stringify(WARD_KEY)}, ${JSON.stringify(kept)}); true`);
  await open();
  await ready();
  await search();
  assert.deepEqual([await evaluate('[document.querySelector("#ward-select").value, document.querySelector("#ward-clear").hidden]'), (await shown()).notice, await stored()], [["", true], null, kept], "a remembered ward no group falls in is not applied, and stays stored for a later catalog");
  await evaluate("localStorage.clear(); true");

  const inWard = slug => group => group.wards.includes(slug);
  const preview = count => count <= 4 ? count : 3;
  const big = (await answerFor(bigCode)).procedures.results.find(procedure => procedure.code === bigCode);
  assert.ok(big && big.group_count > big.groups.length, "the code reaches more groups than the answer carries");
  const bigWard = offered.find(slug => big.groups.some(inWard(slug)) && !big.groups.every(inWard(slug)));
  assert.ok(bigWard, "some offered ward splits the groups in hand");
  await open(); await ready(); await search(bigCode);
  await chooseWard(bigWard);
  const bigRow = await evaluate(`(() => { const row = [...document.querySelectorAll("#results-jgp .procedure")].find(node => node.querySelector(".result .code-chip").textContent.trim() === ${JSON.stringify(bigCode)}); const fold = row.querySelector(".procedure-more"); return { summary: fold.querySelector("summary").textContent.trim(), all: fold.querySelector(".procedure-all").textContent.trim(), first: row.querySelectorAll(":scope > .procedure-groups:not(.procedure-more *) > li").length }; })()`);
  const inHand = big.groups.filter(inWard(bigWard)).length;
  const rest = inHand + big.group_count - big.groups.length - preview(inHand);
  assert.deepEqual(bigRow, { summary: "Pozostałe " + rest + " " + (rest === 1 ? "grupa" : [2, 3, 4].includes(rest % 10) && ![12, 13, 14].includes(rest % 100) ? "grupy" : "grup"), all: "Wszystkie " + big.group_count + " " + (big.group_count % 10 >= 2 && big.group_count % 10 <= 4 && (big.group_count % 100 < 12 || big.group_count % 100 > 14) ? "grupy" : "grup") + " na stronie procedury", first: preview(inHand) }, "groups past the answer's twenty count as the rest whatever their ward, behind the code page link");

  const family = (await answerFor(childCode)).procedures.results.find(procedure => procedure.code === childCode);
  const children = family.billable_children.filter(child => child.groups && child.groups.length);
  const childWard = offered.find(slug => children.some(child => !child.groups.some(inWard(slug))) && children.some(child => child.groups.some(inWard(slug))));
  assert.ok(childWard, "some offered ward leaves one listed child without groups and keeps another's");
  await open(); await ready(); await search(childCode);
  await chooseWard(childWard);
  const childRows = await evaluate(`[...document.querySelectorAll("#results-jgp .procedure-child")].map(link => { const item = link.closest("li"); const note = item.querySelector(":scope > .procedure-note"); return [link.querySelector(".code-chip").textContent.trim(), note ? note.textContent : null, item.querySelectorAll(".procedure-group").length > 0]; })`);
  assert.deepEqual(childRows, children.map(child => child.groups.some(inWard(childWard)) ? [child.code, null, true] : [child.code, "Żadna z grup tego kodu nie jest w zakresie oddziału.", false]), "a listed child whose groups are all outside the ward says so instead of a bare code");
  await evaluate("localStorage.clear(); true");

  const nothing = "zzqxvw";
  assert.equal(allGroups(await answerFor(nothing)).length, 0, "the unmatched name reaches no group");
  await open(); await ready(); await search(nothing);
  const silent = '[document.querySelector("#results-jgp .ward-notice"), document.querySelector("#ward-status").textContent]';
  await chooseWard(ward);
  assert.deepEqual(await evaluate(silent), [null, ""], "a ward chosen over an answer with no groups shows no notice and announces nothing");
  await evaluate('document.querySelector("#ward-clear").click(); true');
  assert.deepEqual(await evaluate(silent), [null, ""], "clearing a ward over an answer with no groups announces nothing");
  await evaluate("localStorage.clear(); true");


    await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await evaluate("localStorage.clear(); true");
  const fragment = () => evaluate("Object.fromEntries(new URLSearchParams(location.hash.slice(1)))");
  const depth = () => evaluate("history.length");
  const jgpCodes = () => evaluate('[...document.querySelectorAll("#results-jgp > .result-list .result .code-chip")].map(node => node.textContent.trim())');
  const checked = () => evaluate('[...document.querySelectorAll("input[name=system]:checked")].map(box => box.value)');
  const secondAnswer = await answerFor(second);
  await open();
  await ready();
  const start = await depth();
  await evaluate('document.querySelector("#query").focus()');
  for (const letter of query) await send("Input.insertText", { text: letter });
  await new Promise(resolve => setTimeout(resolve, 600));
  assert.deepEqual([await depth(), await evaluate("location.hash")], [start, ""], "typing adds no history entry and no fragment");
  await key("Enter", 13);
  await wait(settled);
  assert.deepEqual(await fragment(), { q: query, zrodla: "icd10,icd9,jgp" }, "a search writes its query and sources to the fragment");
  assert.equal(await depth(), start + 1, "a search adds one history entry");
  await key("Enter", 13);
  await wait(settled);
  assert.equal(await depth(), start + 1, "searching the same words again adds no entry");
  await evaluate('document.querySelector("input[value=icd10-pl]").click(); true');
  await wait(settled + ' && !document.querySelector("#results-icd10-pl")');
  assert.deepEqual([(await fragment()).zrodla, await depth()], ["icd9,jgp", start + 1], "a source change replaces the entry");
  await chooseWard(ward);
  assert.deepEqual([(await fragment()).oddzial, await depth()], [ward, start + 1], "a ward change replaces the entry");
  const firstCodes = await jgpCodes();
  assert.deepEqual(firstCodes, card(answer, ward, false), "the narrowed first search");
  await evaluate('document.querySelector("#query").focus(); document.querySelector("#query").select(); true');
  await send("Input.insertText", { text: second });
  await key("Enter", 13);
  await wait(settled + ` && document.querySelector("#query").value === ${JSON.stringify(second)}`);
  assert.deepEqual(await fragment(), { q: second, zrodla: "icd9,jgp", oddzial: ward }, "a new search keeps sources and ward in its fragment");
  assert.equal(await depth(), start + 2, "a new search adds one entry");
  await evaluate("history.back(); true");
  await wait(`document.querySelector("#query").value === ${JSON.stringify(query)} && ${settled}`);
  assert.deepEqual([await jgpCodes(), await checked(), await evaluate('document.querySelector("#ward-select").value')], [firstCodes, ["icd9-pl", "jgp"], ward], "back restores the first search with its sources and ward");
  await evaluate("history.forward(); true");
  await wait(`document.querySelector("#query").value === ${JSON.stringify(second)} && ${settled}`);
  assert.deepEqual(await jgpCodes(), card(secondAnswer, ward, false), "forward restores the second search");
  await evaluate("history.go(-2); true");
  await wait('location.hash === "" && document.querySelector("#results").hidden');
  assert.deepEqual([await evaluate('document.querySelector("#query").value'), await evaluate('document.querySelector("#start").hidden')], ["", false], "back past the first search returns to the empty page");
  const link = home + "#" + new URLSearchParams({ q: query, zrodla: "jgp", oddzial: ward }).toString();
  await evaluate("localStorage.clear(); true");
  await open(link);
  await wait(settled);
  assert.deepEqual([await evaluate('document.querySelector("#query").value'), await checked(), await evaluate('document.querySelector("#ward-select").value'), await jgpCodes()], [query, ["jgp"], ward, firstCodes], "a shared link reproduces the search, its sources and its ward");
  assert.deepEqual(await evaluate("Object.keys(localStorage)"), [], "opening a link changes nothing the browser remembers");
  assert.ok(await evaluate("document.querySelector('#results-jgp .ward-notice') !== null"), "a linked ward says what it hid");
  await evaluate(`localStorage.setItem(${JSON.stringify(WARD_KEY)}, JSON.stringify({ version: 1, ward: ${JSON.stringify(ward)}, expires_at_ms: Date.now() + 60000 })); true`);
  await open(home + "#" + new URLSearchParams({ q: query }).toString());
  await wait(settled);
  assert.deepEqual([await evaluate('document.querySelector("#ward-select").value'), await evaluate("document.querySelector('#results-jgp .ward-notice') === null"), JSON.parse(await stored()).ward], ["", true, ward], "a link without a ward shows every group and keeps the remembered ward");
  await open(home);
  await wait("Boolean(window.__wardAtLoad)");
  assert.equal((await evaluate("window.__wardAtLoad"))[0], ward, "without a link the remembered ward returns");
  await search(query);
  assert.equal((await fragment()).oddzial, ward, "a search under the remembered ward records it");
  await evaluate(`location.hash = ${JSON.stringify("#" + new URLSearchParams({ q: second }).toString())}; true`);
  await wait(`document.querySelector("#query").value === ${JSON.stringify(second)} && ${settled}`);
  const everyGroup = card(secondAnswer, "", true);
  assert.deepEqual([await evaluate('document.querySelector("#ward-select").value'), await jgpCodes()], ["", everyGroup], "an entry without a ward shows every group while a ward is remembered");
  await evaluate("history.back(); true");
  await wait(`document.querySelector("#query").value === ${JSON.stringify(query)} && ${settled}`);
  assert.deepEqual([await evaluate('document.querySelector("#ward-select").value'), await jgpCodes()], [ward, firstCodes], "back to an entry with the ward narrows again");
  await evaluate("history.forward(); true");
  await wait(`document.querySelector("#query").value === ${JSON.stringify(second)} && ${settled}`);
  assert.deepEqual([await evaluate('document.querySelector("#ward-select").value'), await jgpCodes(), JSON.parse(await stored()).ward], ["", everyGroup, ward], "forward to the entry without a ward shows every group again and keeps the remembered ward");
  for (const [label, hash] of [["inherited names", "#" + new URLSearchParams({ q: query, zrodla: "constructor,jgp", oddzial: "__proto__" }).toString()], ["an oversized fragment", "#q=" + "a".repeat(1100)], ["an empty query", "#q=&zrodla=jgp"], ["a blank query", "#q=%20%20&zrodla=jgp"]]) {
    await evaluate("localStorage.clear(); true");
    await open(home + hash);
    await ready();
    await new Promise(resolve => setTimeout(resolve, 300));
    const state = await evaluate('({ ward: document.querySelector("#ward-select").value, checked: [...document.querySelectorAll("input[name=system]:checked")].map(box => box.value), searched: !document.querySelector("#results").hidden })');
    assert.deepEqual([state.ward, state.checked], ["", ["icd10-pl", "icd9-pl", "jgp"]], label + " fall back to the defaults");
    if (label !== "inherited names") assert.deepEqual([state.searched, await evaluate('document.querySelector("#results-status").classList.contains("is-error")')], [false, false], label + " is not searched and shows the quiet home, not an error");
    else { await wait(settled); assert.equal(await evaluate('document.querySelector("#query").value'), query); }
  }
  await open(home + "#" + new URLSearchParams({ q: query }).toString());
  await wait(settled);
  const sent = await evaluate(analytics + String.raw`;
 window.plausible.o.transformRequest({ n: "pageview", u: location.href, d: "minoshealth.pl", r: document.referrer, p: {} })`);
  assert.deepEqual(sent, { n: "pageview", u: "https://minoshealth.pl/", d: "minoshealth.pl", r: null }, "analytics receives the page path without the fragment");
  const encoded = [query, second].flatMap(text => [text, encodeURIComponent(text), new URLSearchParams({ q: text }).toString().slice(2)]);
  const served = requests.filter(request => !request.url.startsWith("data:"));
  assert.ok(served.every(request => request.urlFragment === undefined || (request.method === "GET" && new URL(request.url).pathname === "/")), "only the page navigation itself carries a fragment, which browsers never send");
  assert.ok(served.every(request => !encoded.some(text => request.url.includes(text))), "no request URL carries the query");
  assert.ok(served.every(request => !Object.entries(request.headers || {}).some(([name, value]) => name.toLowerCase() === "referer" && (value.includes("#") || encoded.some(text => value.includes(text))))), "no referrer carries the fragment or the query");
  assert.ok(served.filter(request => request.postData && encoded.some(text => request.postData.includes(text))).every(request => request.url.endsWith("/api/v1/search")), "the query travels only in search POST bodies");

  const place = () => evaluate('({ y: Math.round(scrollY), open: [...document.querySelectorAll("#results details[open]")].map(node => node.id), fresh: window.__before !== true })');
  const near = async (y, message) => {
    let now = null;
    for (let attempt = 0; attempt < 60; attempt++) {
      now = await evaluate("Math.round(scrollY)");
      if (Math.abs(now - y) <= 2) return;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    assert.fail(`${message}: scrolled to ${now}, left at ${y}`);
  };
  await send("Emulation.setDeviceMetricsOverride", { width: 360, height: 740, deviceScaleFactor: 1, mobile: true });
  await open(home + "#" + new URLSearchParams({ q: second }).toString());
  await wait(settled);
  const folds = await evaluate('[...document.querySelectorAll("#results-jgp details.procedure-more")].map(node => node.id)');
  assert.ok(folds.length >= 2 && new Set(folds).size === folds.length && folds.every(Boolean), "every fold has its own id");
  await evaluate(`(() => { for (const id of ${JSON.stringify([folds[0], folds.at(-1)])}) document.getElementById(id).open = true; return true; })()`);
  await evaluate('document.querySelectorAll("#results-jgp .procedure-list a.result")[3].scrollIntoView({ block: "center" }); window.__before = true; true');
  await new Promise(resolve => setTimeout(resolve, 600));
  const left = await place();
  assert.ok(left.y > 740 && left.open.length === 2, "the place to come back to is below the first screen with two folds open");
  const clicked = await evaluate('(() => { const link = document.querySelectorAll("#results-jgp .procedure-list a.result")[3]; link.focus({ preventScroll: true }); link.click(); return link.getAttribute("href"); })()');
  await wait('location.pathname !== "/"');
  await evaluate("history.back(); true");
  await wait('location.pathname === "/" && ' + settled);
  await near(left.y, "back from a procedure page returns to the scroll");
  assert.deepEqual(await place(), { ...left, fresh: true }, "back from a procedure page renders the search again with its scroll and open folds");
  assert.equal(await evaluate('document.activeElement.getAttribute("href")'), clicked, "back from a procedure page returns focus to the link that opened it");
  await evaluate("window.scrollBy(0, 150); window.__before = true; true");
  await new Promise(resolve => setTimeout(resolve, 600));
  const moved = await place();
  await send("Page.reload", {});
  await wait('document.readyState === "complete" && ' + settled);
  await near(moved.y, "a reload returns to the scroll");
  assert.deepEqual(await place(), { ...moved, fresh: true }, "a reload keeps the scroll and open folds");
  await evaluate('document.querySelector("#query").focus(); document.querySelector("#query").select(); true');
  await send("Input.insertText", { text: query });
  const typing = await place();
  await key("Enter", 13);
  await wait(settled + ` && document.querySelector("#query").value === ${JSON.stringify(query)}`);
  await evaluate("history.back(); true");
  await wait(`document.querySelector("#query").value === ${JSON.stringify(second)} && ${settled}`);
  await near(typing.y, "back from a newer search returns to where the earlier one was left");
  assert.deepEqual((await place()).open, moved.open, "back from a newer search returns to the earlier one where it was left, folds open");
  await evaluate("window.scrollTo(0, 0); true");
  await new Promise(resolve => setTimeout(resolve, 600));
  const opened = await evaluate(`(() => {
    const id = ${JSON.stringify(folds)}.find(id => !document.getElementById(id).open && document.getElementById(id).getBoundingClientRect().top > 0);
    window.__scrolled = 0;
    addEventListener("scroll", () => { window.__scrolled += 1; });
    if (id) document.getElementById(id).querySelector("summary").click();
    return id || null;
  })()`);
  assert.ok(opened, "a closed fold waits below the top of the page");
  await new Promise(resolve => setTimeout(resolve, 400));
  assert.deepEqual(await evaluate(`({ scrolled: window.__scrolled, kept: history.state.place.open.includes(${JSON.stringify(opened)}) })`), { scrolled: 0, kept: true }, "opening a fold keeps the place at once, with no scroll to save it");
  await send("Page.reload", {});
  await wait('document.readyState === "complete" && ' + settled);
  let reopened = false;
  for (let attempt = 0; attempt < 60 && !reopened; attempt++) {
    reopened = (await place()).open.includes(opened);
    if (!reopened) await new Promise(resolve => setTimeout(resolve, 50));
  }
  assert.ok(reopened, "a reload keeps a fold opened without scrolling");
  const crowded = await evaluate(`(() => {
    const [first, last] = ${JSON.stringify([folds[0], folds.at(-1)])};
    history.replaceState({ place: { query: ${JSON.stringify(second)}, y: 0, open: [first, ...Array(100).fill("fold-none"), last], outside: false, raised: ["nope", "jgp", "jgp", "nope", "icd9-pl"] } }, "", location.href);
    return [first, last];
  })()`);
  await send("Page.reload", {});
  await wait('document.readyState === "complete" && ' + settled + ` && document.getElementById(${JSON.stringify(crowded[0])})?.open === true`);
  assert.equal(await evaluate(`document.getElementById(${JSON.stringify(crowded[1])}).open`), false, "a history entry opens at most 100 folds");
  await evaluate("window.scrollBy(0, 40); true");
  await new Promise(resolve => setTimeout(resolve, 600));
  assert.deepEqual(await evaluate("history.state.place.raised"), ["jgp"], "a history entry raises only known sources, each once, from its first four entries");
  await evaluate('(() => { const fold = document.querySelector("#results-jgp .result-fold details"); fold.open = true; window.scrollBy(0, fold.querySelector(".result-list").getBoundingClientRect().top - innerHeight / 2); return true; })()');
  await new Promise(resolve => setTimeout(resolve, 400));
  assert.deepEqual(await evaluate(`(() => {
    const list = document.querySelector("#results-jgp .result-fold .result-list"), card = list.closest(".result-group").getBoundingClientRect(), top = list.getBoundingClientRect().top + 2;
    return [card.left + 2, card.right - 2].map(x => list.contains(document.elementFromPoint(x, top)));
  })()`), [true, true], "the folded groups and their divider reach both edges of the card");
  await writeFile(path.join(output, "fold-edge.png"), Buffer.from((await send("Page.captureScreenshot", { format: "png" })).data, "base64"));
  await open();
  await ready();
  await search(second);
  await wait(settled);
  const onScreen = '(() => { const link = document.querySelectorAll("#results-jgp .procedure-list a.result")[3]; return { compact: document.querySelector(".search-hero").classList.contains("is-compact"), top: Math.round(link.getBoundingClientRect().top), y: Math.round(scrollY) }; })()';
  await evaluate('document.querySelectorAll("#results-jgp .procedure-list a.result")[3].scrollIntoView({ block: "center" }); true');
  await new Promise(resolve => setTimeout(resolve, 600));
  const leftTyped = await evaluate(onScreen);
  await evaluate('document.querySelectorAll("#results-jgp .procedure-list a.result")[3].click(); true');
  await wait('location.pathname !== "/"');
  await evaluate("history.back(); true");
  await wait('location.pathname === "/" && ' + settled);
  await near(leftTyped.y, "back to a typed search returns to the scroll");
  assert.deepEqual(await evaluate(onScreen), leftTyped, "back to a typed search keeps its full heading, so the results sit where they were left");

  await evaluate("localStorage.clear(); true");
  const layout = () => evaluate(String.raw`(() => {
    const box = selector => { const node = document.querySelector(selector); if (!node || !node.checkVisibility()) return null; const rect = node.getBoundingClientRect(); return { top: Math.round(rect.top + scrollY), bottom: Math.round(rect.bottom + scrollY), height: Math.round(rect.height) }; };
    const toggle = document.querySelector("#filters-toggle");
    return { query: box("#query"), title: box("#search-title").height > 1, toggle: box("#filters-toggle"), label: toggle.textContent, expanded: toggle.getAttribute("aria-expanded"), filters: box("#filters"), help: box("#search-help"), resultsHelp: box(".results-help"), points: box("#results-jgp .points"), overflow: document.documentElement.scrollWidth > innerWidth };
  })()`);
  for (const [name, width, height] of [["desktop", 1280, 900], ["phone", 360, 740]]) {
    await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 500 });
    await open();
    await ready();
    const before = await layout();
    await search(query);
    const typed = await layout();
    assert.equal(typed.query.top, before.query.top, name + ": a search typed on the page keeps the search box where it was");
    assert.ok(typed.title, name + ": a typed search keeps the heading");
    if (width < 500) {
      assert.deepEqual([typed.filters, typed.label, typed.expanded, typed.help, Boolean(typed.resultsHelp)], [null, "Źródła (3)", "false", null, true], name + ": with results the sources fold behind one button and the note moves below the results");
      assert.ok(typed.toggle.height >= 44, name + ": the sources button is a 44 px target");
      assert.ok(typed.points.bottom <= height, name + ": the first points of a typed search sit in the first screen");
      await evaluate('document.querySelector("#filters-toggle").click(); true');
      const opened = await layout();
      assert.deepEqual([opened.expanded, Boolean(opened.filters), opened.overflow], ["true", true, false], name + ": the sources button unfolds the sources in place");
      assert.equal(opened.query.top, typed.query.top, name + ": unfolding the sources leaves the search box in place");
    } else {
      assert.deepEqual([typed.toggle, Boolean(typed.filters), Boolean(typed.help), typed.resultsHelp], [null, true, true, null], name + ": wide screens keep the sources and the note in place");
    }
    await open(home + "#" + new URLSearchParams({ q: query }).toString());
    await wait(settled);
    const linked = await layout();
    assert.equal(linked.title, false, name + ": a page opened with a search gives the heading's space to the results");
    assert.ok(linked.points.bottom <= height, name + ": the first points of a linked search sit in the first screen");
  }

  assert.deepEqual(errors, []);
  const searches = requests.filter(request => request.url.endsWith("/api/v1/search"));
  assert.ok(searches.length && searches.every(request => request.method === "POST"));
  assert.ok(requests.every(request => !new URL(request.url).search), "query URL observed");
  assert.ok(searches.every(request => !("ward" in JSON.parse(request.postData || "{}"))), "the ward never leaves the browser");
  console.log("Search state browser passed: a ward picked by name narrows JGP groups in the browser, counts what it hid, shows all and back from the keyboard without motion, is remembered for 90 days and chosen before the first paint, painted points stay still, clears in place, refuses bad records, stays silent over an answer with no groups, 44 px targets, no overflow and a whole children's ward name at 430 and 360 px; the search lives in the URL fragment with one history entry per search, back and forward restore it, a shared link reproduces it without touching storage, hostile fragments fall back to defaults, and the query reaches no request URL, referrer or analytics, only search POST bodies; a search typed on the page leaves the box in place, a linked one gives the heading's space to the results, on a phone the sources fold behind one button with the note below the results, and Back from a procedure page, a reload or Back from a newer search return to the same scroll and open folds, and a fold opened without scrolling stays open after a reload.");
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
