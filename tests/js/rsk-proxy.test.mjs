import assert from "node:assert/strict";
import { timingSafeEqual } from "node:crypto";
import test from "node:test";

import { createHandler } from "../../infra/cloudflare/rsk-proxy/worker.mjs";

const KEY = "k".repeat(43);
const ORIGIN = "https://rsk.worker.test";
const CATALOG = "/api/rsk/resource/role/UZYNLG";
const INFO = "/api/rsk/resource/basic-info/00CD10";
const FILE = "/api/rsk/file/get/bf7b563c-2823-41db-a41d-94f7f5ac8418";
const ENV = { PROXY_KEY: KEY };

function request(path = CATALOG, { key = KEY, method = "GET" } = {}) {
  const headers = new Headers({ cookie: "caller=1", range: "bytes=0-1" });
  if (key !== null) {
    headers.set("x-minos-proxy-key", key);
  }
  return new Request(ORIGIN + path, { method, headers });
}

function worker(behaviour) {
  const calls = [];
  const fetchUpstream = async (url, init) => {
    calls.push({ url, init });
    return behaviour(init);
  };
  return { calls, handle: createHandler({ fetchUpstream, timingSafeEqual, timeoutMs: 30 }) };
}

const json = () =>
  new Response("[]", {
    headers: {
      "content-type": "application/json",
      "last-modified": "Tue, 10 Nov 2026 10:00:00 GMT",
      etag: '"abc"',
      "set-cookie": "session=1",
      "cf-placement": "local-WAW",
      server: "BigIP",
    },
  });

test("each RSK read passes through with only the selected headers", async () => {
  for (const path of [CATALOG, INFO, FILE]) {
    const { calls, handle } = worker(json);
    const response = await handle(request(path), ENV);
    assert.equal(response.status, 200);
    assert.equal(await response.text(), "[]");
    assert.deepEqual(
      [...response.headers.keys()].sort(),
      ["cache-control", "content-type", "etag", "last-modified"],
    );
    assert.equal(response.headers.get("cache-control"), "no-store, no-transform");
    assert.equal(calls.length, 1);
    const [{ url, init }] = calls;
    assert.equal(url, "https://rsk3.ezdrowie.gov.pl" + path);
    assert.equal(init.method, "GET");
    assert.equal(init.redirect, "manual");
    assert.equal(init.cache, "no-store");
    assert.deepEqual(init.headers, {
      "accept-encoding": "identity",
      "user-agent": "minos-health/0.0.1 rsk-watcher",
    });
  }
});

for (const [name, key, env] of [
  ["missing key", null, ENV],
  ["wrong key", "x".repeat(43), ENV],
  ["wrong length", KEY + "x", ENV],
  ["unset secret", "", {}],
  ["short secret", "s".repeat(31), { PROXY_KEY: "s".repeat(31) }],
]) {
  test(`403 without an upstream call: ${name}`, async () => {
    for (const path of [CATALOG, "/elsewhere"]) {
      const { calls, handle } = worker(json);
      const response = await handle(request(path, { key }), env);
      assert.equal(response.status, 403);
      assert.equal(await response.text(), "");
      assert.equal(calls.length, 0);
    }
  });
}

for (const [name, path, method] of [
  ["root", "/", "GET"],
  ["other role", "/api/rsk/resource/role/OTHER", "GET"],
  ["longer role", CATALOG + "X", "GET"],
  ["prefixed path", "/x" + CATALOG, "GET"],
  ["query", CATALOG + "?x=1", "GET"],
  ["lowercase resource", "/api/rsk/resource/basic-info/00cd10", "GET"],
  ["long resource", INFO + "0", "GET"],
  ["encoded resource", "/api/rsk/resource/basic-info/00CD1%30", "GET"],
  ["encoded newline", INFO + "%0A", "GET"],
  ["below a resource", INFO + "/x", "GET"],
  ["file without a UUID", "/api/rsk/file/get/", "GET"],
  ["file with a broken UUID", FILE.slice(0, -1), "GET"],
  ["file with a longer UUID", FILE + "0", "GET"],
  ["below a file", FILE + "/x", "GET"],
  ["prefixed resource", "/x" + INFO, "GET"],
  ["prefixed file", "/x" + FILE, "GET"],
  ["traversal", FILE + "/../../../admin", "GET"],
  ["other host in the path", "//example.org" + CATALOG, "GET"],
  ["other method", CATALOG, "POST"],
  ["head", CATALOG, "HEAD"],
]) {
  test(`404 without an upstream call: ${name}`, async () => {
    const { calls, handle } = worker(json);
    const response = await handle(request(path, { method }), ENV);
    assert.equal(response.status, 404);
    assert.equal(calls.length, 0);
  });
}

test("a file is relayed while it still arrives, after the header timeout too", async () => {
  let source;
  const { calls, handle } = worker(
    () => new Response(new ReadableStream({ start: (stream) => (source = stream) })),
  );
  const response = await handle(request(FILE), ENV);
  const reader = response.body.getReader();
  source.enqueue(new Uint8Array([1]));
  assert.deepEqual((await reader.read()).value, new Uint8Array([1]));
  await new Promise((resolve) => setTimeout(resolve, 60));
  assert.equal(calls[0].init.signal.aborted, false);
  source.enqueue(new Uint8Array([2]));
  source.close();
  assert.deepEqual((await reader.read()).value, new Uint8Array([2]));
  assert.equal((await reader.read()).done, true);
});

test("an HTML page without a type stays recognisable to the watcher", async () => {
  const page = new TextEncoder().encode("<!DOCTYPE html><title>404</title>");
  const { handle } = worker(() => new Response(page, { headers: { server: "BigIP" } }));
  const response = await handle(request(), ENV);
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("content-type"), null);
  assert.match(await response.text(), /^<!DOCTYPE html>/);
});

test("an upstream timeout or network error answers 504", async () => {
  const hang = (init) =>
    new Promise((_, reject) => {
      init.signal.addEventListener("abort", () => reject(new Error("aborted")));
    });
  for (const behaviour of [hang, () => Promise.reject(new TypeError("network"))]) {
    const { handle } = worker(behaviour);
    assert.equal((await handle(request(), ENV)).status, 504);
  }
});

test("any other status passes through without its body and headers", async () => {
  for (const status of [204, 206, 301, 304, 403, 404, 500, 503]) {
    const bodiless = status === 204 || status === 304;
    const { handle } = worker(
      () =>
        new Response(bodiless ? null : "no", {
          status,
          headers: { location: "https://elsewhere.test/", "content-type": "text/plain" },
        }),
    );
    const response = await handle(request(), ENV);
    assert.equal(response.status, status);
    assert.equal(await response.text(), "");
    assert.deepEqual([...response.headers.keys()], ["cache-control"]);
  }
});
