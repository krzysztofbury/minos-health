/* Shared page helpers: bounded recovery for idempotent lookups, Polish count agreement and points. Queries stay in POST bodies. */
(function () {
  "use strict";
  function pause(milliseconds, signal) {
    return new Promise(function (resolve, reject) {
      if (signal.aborted) { reject(new DOMException("Aborted", "AbortError")); return; }
      var timer = window.setTimeout(function () { signal.removeEventListener("abort", abort); resolve(); }, milliseconds);
      function abort() { window.clearTimeout(timer); reject(new DOMException("Aborted", "AbortError")); }
      signal.addEventListener("abort", abort, { once: true });
    });
  }
  // Why: every page that counts loads this script first, so 1 grupa, 22 grupy, 25 grup follow one rule.
  window.MinosPlural = function (count, one, few, many) {
    var tens = count % 100;
    var units = count % 10;
    if (count === 1) return one;
    if (units >= 2 && units <= 4 && (tens < 12 || tens > 14)) return few;
    return many;
  };
  // Why: two letters match too much to help and cost a request per keystroke, while a code is already specific from its second character (I1, 45).
  window.MinosSuggestable = function (query) {
    var text = String(query).trim();
    return text.length >= (/^[A-Za-z]?\d/.test(text) ? 2 : 3);
  };
  // Why: a weak match from one source must not lead a strong one from another, so suggestions rank by how the words matched: exact, title start, word form, then the rest, with expansions last.
  var STRENGTH = { exact_code: 0, exact_description: 0, prefix_tokens: 1, morphology_tokens: 2, folded_tokens: 2, expanded_tokens: 4, related_tokens: 4 };
  window.MinosSuggestionStrength = function (hit) {
    var kind = Object.prototype.hasOwnProperty.call(STRENGTH, hit.match_type) ? STRENGTH[hit.match_type] : 3;
    var matched = hit.match && typeof hit.match.text === "string" ? hit.match.text.trim().toLowerCase() : "";
    var inclusion = kind < 3 && matched !== "" && matched !== String(hit.label || "").trim().toLowerCase();
    return kind * 2 + (inclusion ? 1 : 0);
  };
  window.MinosRankSuggestions = function (lists) {
    var ranked = [];
    lists.forEach(function (hits, source) {
      hits.forEach(function (hit, position) { ranked.push({ hit: hit, key: [window.MinosSuggestionStrength(hit), source, position] }); });
    });
    ranked.sort(function (left, right) {
      for (var at = 0; at < 3; at += 1) if (left.key[at] !== right.key[at]) return left.key[at] - right.key[at];
      return 0;
    });
    return ranked.map(function (item) { return item.hit; });
  };
  // Why: points arrive as exact hundredths, so every page formats them one way without dividing floats: 3 340 pkt, 3 431,50 pkt.
  window.MinosPoints = function (hundredths) {
    if (!Number.isSafeInteger(hundredths)) return null;
    var size = Math.abs(hundredths);
    var whole = String(Math.trunc(size / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, "\u00a0");
    var fraction = size % 100;
    return (hundredths < 0 ? "-" : "") + whole + (fraction ? "," + String(fraction).padStart(2, "0") : "") + "\u00a0pkt";
  };
  window.MinosRequest = function (url, options, state) {
    options = options || {};
    state = state || {};
    var parent = options.signal;
    var controller = new AbortController();
    var timedOut = false;
    function abort() { controller.abort(); }
    if (parent) {
      if (parent.aborted) controller.abort();
      else parent.addEventListener("abort", abort, { once: true });
    }
    var timer = window.setTimeout(function () { timedOut = true; controller.abort(); }, 12000);
    function attempt(number) {
      return fetch(url, Object.assign({ cache: "no-store", credentials: "omit" }, options, { signal: controller.signal }))
        .then(function (response) {
          return response.json().catch(function () { return {}; }).then(function (body) {
            if (response.ok) return body;
            var code = body && body.error && body.error.code;
            var busy = response.status === 429 || (response.status === 503 && !code);
            var retryAfter = response.headers.get("Retry-After");
            var seconds = retryAfter === null ? 1 : Number(retryAfter);
            if (!Number.isFinite(seconds)) seconds = (Date.parse(retryAfter) - Date.now()) / 1000;
            if (!Number.isFinite(seconds) || seconds < 0) seconds = 1;
            if (busy && seconds <= 3 && number === 0 && state.retry !== false) {
              if (state.onRetry) state.onRetry();
              return pause(Math.max(0.1, seconds) * 1000, controller.signal).then(function () { return attempt(1); });
            }
            var error = new Error("lookup failed");
            error.code = code || (busy ? "busy" : response.status === 504 ? "query_timeout" : response.status === 408 ? "request_timeout" : response.status >= 500 ? "unavailable" : "invalid_request");
            error.limited = response.status === 429 && !code;
            error.retryAfter = retryAfter === null ? null : seconds;
            throw error;
          });
        });
    }
    return attempt(0).catch(function (error) {
      if (timedOut) { var timeout = new Error("lookup timed out"); timeout.code = "query_timeout"; throw timeout; }
      throw error;
    }).finally(function () {
      window.clearTimeout(timer);
      if (parent) parent.removeEventListener("abort", abort);
    });
  };
})();
