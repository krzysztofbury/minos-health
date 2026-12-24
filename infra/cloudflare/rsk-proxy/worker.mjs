const UPSTREAM = "https://rsk3.ezdrowie.gov.pl";
const PATHS = [
  /^\/api\/rsk\/resource\/role\/UZYNLG$/,
  /^\/api\/rsk\/resource\/basic-info\/[0-9A-Z]{6}$/,
  /^\/api\/rsk\/file\/get\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/,
];
const KEY_HEADER = "x-minos-proxy-key";
const USER_AGENT = "minos-health/0.0.1 rsk-watcher";
const PASSED_HEADERS = ["content-type", "last-modified", "etag"];
// Why: shorter than the watcher's 20 s read timeout, so the watcher gets the 504.
const HEADERS_TIMEOUT_MS = 15_000;
const MIN_KEY_BYTES = 32;

function answer(status, headers = new Headers(), body = null) {
  headers.set("cache-control", "no-store, no-transform");
  return new Response(body, { status, headers });
}

function keyMatches(given, expected, timingSafeEqual) {
  const encoder = new TextEncoder();
  const left = encoder.encode(given);
  const right = encoder.encode(expected);
  // Why: an early return on another length would leak the length of the key.
  return left.byteLength === right.byteLength
    ? timingSafeEqual(left, right)
    : !timingSafeEqual(left, left);
}

export function createHandler({
  fetchUpstream = (url, init) => fetch(url, init),
  timingSafeEqual = (left, right) => crypto.subtle.timingSafeEqual(left, right),
  timeoutMs = HEADERS_TIMEOUT_MS,
} = {}) {
  return async function handle(request, env) {
    const expected = typeof env?.PROXY_KEY === "string" ? env.PROXY_KEY : "";
    const given = request.headers.get(KEY_HEADER) ?? "";
    if (
      new TextEncoder().encode(expected).byteLength < MIN_KEY_BYTES ||
      !keyMatches(given, expected, timingSafeEqual)
    ) {
      return answer(403);
    }
    const { pathname, search } = new URL(request.url);
    if (
      request.method !== "GET" ||
      search !== "" ||
      !PATHS.some((path) => path.test(pathname))
    ) {
      return answer(404);
    }
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    let upstream;
    try {
      upstream = await fetchUpstream(UPSTREAM + pathname, {
        method: "GET",
        headers: { "accept-encoding": "identity", "user-agent": USER_AGENT },
        redirect: "manual",
        cache: "no-store",
        signal: controller.signal,
      });
    } catch {
      return answer(504);
    } finally {
      clearTimeout(timer);
    }
    if (upstream.status !== 200) {
      await upstream.body?.cancel();
      return answer(upstream.status);
    }
    const headers = new Headers();
    for (const name of PASSED_HEADERS) {
      const value = upstream.headers.get(name);
      if (value !== null) {
        headers.set(name, value);
      }
    }
    // Why: the stream is handed over unread, so a 17.5 MB file is never held in memory.
    return answer(200, headers, upstream.body);
  };
}

export default { fetch: createHandler() };
