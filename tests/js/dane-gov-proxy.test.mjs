import assert from "node:assert/strict";
import { timingSafeEqual } from "node:crypto";
import test from "node:test";

import { createHandler } from "../../infra/cloudflare/dane-gov-proxy/worker.mjs";

const KEY = "k".repeat(43);
const ORIGIN = "https://dane-gov.worker.test";
const LISTING = "/1.4/datasets/2581/resources?per_page=20&sort=-data_date";
const REPORT = "/media/resources/20261214/raport_SZP_i_kardiologia_2026_10.xml";
const ENV = { PROXY_KEY: KEY, ALLOWED_COLOS: "WAW" };
const BODY = JSON.stringify({ data: [] });

function request(path = LISTING, { key = KEY, method = "GET", colo = "WAW" } = {}) {
  const headers = new Headers();
  if (key !== null) {
    headers.set("x-minos-proxy-key", key);
  }
  const built = new Request(ORIGIN + path, { method, headers });
  Object.defineProperty(built, "cf", { value: colo === null ? undefined : { colo } });
  return built;
}

function upstream(response) {
  const calls = [];
  const fetchUpstream = async (url, init) => {
    calls.push({ url, init });
    return typeof response === "function" ? response(init) : response.clone();
  };
  return { calls, handle: createHandler({ fetchUpstream, timingSafeEqual, timeoutMs: 50 }) };
}

const OK = new Response(BODY, {
  status: 200,
  headers: {
    "content-type": "application/vnd.api+json",
    "last-modified": "Tue, 10 Nov 2026 10:00:00 GMT",
    etag: '"abc"',
    "set-cookie": "session=1",
    server: "nginx",
    "x-upstream": "1",
  },
});

test("the listing passes through with only the selected headers", async () => {
  const { calls, handle } = upstream(OK);
  const response = await handle(request(), ENV);
  assert.equal(response.status, 200);
  assert.equal(await response.text(), BODY);
  assert.deepEqual(
    [...response.headers.keys()].sort(),
    ["cache-control", "content-type", "etag", "last-modified", "x-minos-colo"],
  );
  assert.equal(response.headers.get("x-minos-colo"), "WAW");
  assert.equal(response.headers.get("cache-control"), "no-store, no-transform");
  assert.equal(calls.length, 1);
  const [{ url, init }] = calls;
  assert.equal(url, "https://api.dane.gov.pl" + LISTING);
  assert.equal(init.redirect, "manual");
  assert.equal(init.headers["accept-encoding"], "identity");
  assert.equal(init.headers["user-agent"], "minos-health/0.0.1 dane-gov-watcher");
  assert.equal(JSON.stringify(init).includes(KEY), false);
  assert.equal("cookie" in init.headers, false);
});

for (const [name, key, env] of [
  ["missing key", null, ENV],
  ["wrong key", "x".repeat(43), ENV],
  ["wrong length", KEY + "x", ENV],
  ["unset secret", "", { ALLOWED_COLOS: "WAW" }],
  ["short secret", "short", { PROXY_KEY: "short", ALLOWED_COLOS: "WAW" }],
]) {
  test(`403 without an upstream call: ${name}`, async () => {
    const { calls, handle } = upstream(OK);
    const response = await handle(request(LISTING, { key }), env);
    assert.equal(response.status, 403);
    assert.equal(await response.text(), "");
    assert.equal(calls.length, 0);
  });
}

test("numbered listing pages within the cap pass through to the same page", async () => {
  for (const page of [1, 2, 20]) {
    const { calls, handle } = upstream(OK);
    const path = `${LISTING}&page=${page}`;
    const response = await handle(request(path), ENV);
    assert.equal(response.status, 200);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].url, "https://api.dane.gov.pl" + path);
  }
});

for (const [name, path, method] of [
  ["other path", "/1.4/datasets/2581", "GET"],
  ["other query", "/1.4/datasets/2581/resources?per_page=100&sort=-data_date", "GET"],
  ["extra query", LISTING + "&x=1", "GET"],
  ["page zero", LISTING + "&page=0", "GET"],
  ["page past cap", LISTING + "&page=21", "GET"],
  ["leading zero page", LISTING + "&page=02", "GET"],
  ["page with extra query", LISTING + "&page=2&x=1", "GET"],
  ["no query", "/1.4/datasets/2581/resources", "GET"],
  ["other method", LISTING, "POST"],
  ["report with a query", REPORT + "?x=1", "GET"],
  ["report by POST", REPORT, "POST"],
  ["report by HEAD", REPORT, "HEAD"],
  ["report of month 13", REPORT.replace("_10.xml", "_13.xml"), "GET"],
  ["report of month zero", REPORT.replace("_10.xml", "_0.xml"), "GET"],
  ["report with a longer name", REPORT + ".bak", "GET"],
  ["report under a prefix", "/x" + REPORT, "GET"],
  ["report in another folder", REPORT.replace("20261214", "2026121"), "GET"],
  ["other file", REPORT.replace("raport_SZP_i_kardiologia", "inny"), "GET"],
  ["encoded slash", REPORT.replace("/raport", "%2Fraport"), "GET"],
  ["report traversal", REPORT.replace("/raport", "/../raport"), "GET"],
  ["report path with a listing query", REPORT + "?per_page=20&sort=-data_date", "GET"],
  ["traversal", "/1.4/datasets/2581/resources/../../../x" + LISTING.slice(LISTING.indexOf("?")), "GET"],
]) {
  test(`404 without an upstream call: ${name}`, async () => {
    const { calls, handle } = upstream(OK);
    const response = await handle(request(path, { method }), ENV);
    assert.equal(response.status, 404);
    assert.equal(calls.length, 0);
  });
}

test("a location outside the allowlist answers 503 at once", async () => {
  for (const colo of ["HEL", "FRA", null, "waw"]) {
    const { calls, handle } = upstream(OK);
    const response = await handle(request(LISTING, { colo }), ENV);
    assert.equal(response.status, 503);
    assert.equal(calls.length, 0);
  }
  const { handle } = upstream(OK);
  const response = await handle(request(LISTING, { colo: "HEL" }), {
    ...ENV,
    ALLOWED_COLOS: "WAW, HEL",
  });
  assert.equal(response.status, 200);
});

test("an upstream timeout or network error answers 504", async () => {
  const hang = (init) =>
    new Promise((_, reject) => {
      init.signal.addEventListener("abort", () => reject(new Error("aborted")));
    });
  for (const behaviour of [hang, () => Promise.reject(new TypeError("network"))]) {
    const { handle } = upstream(behaviour);
    const response = await handle(request(), ENV);
    assert.equal(response.status, 504);
    assert.equal(response.headers.get("x-minos-colo"), "WAW");
  }
});

test("upstream refusals and redirects pass through without their headers", async () => {
  for (const status of [301, 403, 404, 500, 503]) {
    const { handle } = upstream(
      new Response(status === 301 ? null : "no", {
        status,
        headers: { location: "https://elsewhere.test/", "set-cookie": "a=1" },
      }),
    );
    const response = await handle(request(), ENV);
    assert.equal(response.status, status);
    assert.equal(response.headers.get("location"), null);
    assert.equal(response.headers.get("set-cookie"), null);
  }
});

test("an oversized upstream body is not relayed", async () => {
  const { handle } = upstream(new Response("x".repeat(1024 * 1024 + 1)));
  const response = await handle(request(), ENV);
  assert.equal(response.status, 502);
});

test("a report is streamed from its exact address before it is complete", async () => {
  let finish;
  const body = new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode("<first/>"));
      finish = () => {
        controller.enqueue(new TextEncoder().encode("<last/>"));
        controller.close();
      };
    },
  });
  const { calls, handle } = upstream(
    () =>
      new Response(body, {
        headers: { "content-type": "text/xml", etag: '"r"', "set-cookie": "a=1", "content-disposition": "attachment" },
      }),
  );
  const response = await handle(request(REPORT), ENV);
  assert.equal(response.status, 200);
  assert.deepEqual(
    [...response.headers.keys()].sort(),
    ["cache-control", "content-type", "etag", "x-minos-colo"],
  );
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://api.dane.gov.pl" + REPORT);
  assert.equal(calls[0].init.redirect, "manual");
  assert.equal(calls[0].init.headers.accept, "text/xml");
  assert.equal(JSON.stringify(calls[0].init).includes(KEY), false);
  finish();
  assert.equal(await response.text(), "<first/><last/>");
});

test("a report that takes longer than the header timeout is not cut off", async () => {
  const { handle } = upstream((init) => {
    const body = new ReadableStream({
      async start(controller) {
        init.signal.addEventListener("abort", () => controller.error(new Error("aborted")));
        await new Promise((resolve) => setTimeout(resolve, 120));
        controller.enqueue(new TextEncoder().encode("<late/>"));
        controller.close();
      },
    });
    return new Response(body);
  });
  const response = await handle(request(REPORT), ENV);
  assert.equal(await response.text(), "<late/>");
});

test("a report needs the key and an allowed location", async () => {
  for (const [options, status] of [[{ key: null }, 403], [{ colo: "FRA" }, 503]]) {
    const { calls, handle } = upstream(OK);
    const response = await handle(request(REPORT, options), ENV);
    assert.equal(response.status, status);
    assert.equal(calls.length, 0);
  }
});

test("a refused or oversized report is dropped without reading it", async () => {
  const limit = 128 * 1024 * 1024;
  for (const [status, length, expected] of [
    [302, "2", 302],
    [404, "2", 404],
    [503, "2", 503],
    [200, String(limit + 1), 502],
  ]) {
    let cancelled = false;
    const body = new ReadableStream({ cancel() { cancelled = true; } });
    const { handle } = upstream(
      () => new Response(body, { status, headers: { "content-length": length, location: "https://elsewhere.test/" } }),
    );
    const response = await handle(request(REPORT), ENV);
    assert.equal(response.status, expected);
    assert.equal(response.headers.get("location"), null);
    assert.equal(await response.text(), "");
    assert.equal(cancelled, true);
  }
  const { handle } = upstream(() => new Response("x", { headers: { "content-length": String(limit) } }));
  assert.equal((await handle(request(REPORT), ENV)).status, 200);
});

test("a report upstream that never answers is 504", async () => {
  const { handle } = upstream(
    (init) => new Promise((_, reject) => init.signal.addEventListener("abort", () => reject(new Error("aborted")))),
  );
  assert.equal((await handle(request(REPORT), ENV)).status, 504);
});
