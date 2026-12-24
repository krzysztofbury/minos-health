(function () {
  "use strict";
  // Why: an intercepted WebView request does not carry its body, so POST lookups travel over the message channel.
  var channel = window.minosEngine, network = window.fetch, waiting = new Map(), last = 0;
  if (!channel || window.top !== window) return;
  channel.onmessage = function (event) {
    var answer = JSON.parse(event.data), done = waiting.get(answer.id);
    waiting.delete(answer.id);
    if (done) done(new Response(answer.body, { status: answer.status, headers: { "Content-Type": "application/json" } }));
  };
  window.fetch = function (resource, options) {
    if (!options || options.method !== "POST" || typeof resource !== "string") return network.call(window, resource, options);
    return new Promise(function (resolve, reject) {
      var id = last += 1, signal = options.signal;
      function abort() { waiting.delete(id); reject(new DOMException("Aborted", "AbortError")); }
      if (signal && signal.aborted) { abort(); return; }
      if (signal) signal.addEventListener("abort", abort, { once: true });
      waiting.set(id, function (response) { if (signal) signal.removeEventListener("abort", abort); resolve(response); });
      channel.postMessage(JSON.stringify({ id: id, path: resource, body: String(options.body) }));
    });
  };
  function restyle() {
    var style = document.createElement("style");
    style.textContent = "__STYLE__";
    document.documentElement.append(style);
  }
  if (document.documentElement) restyle();
  else new MutationObserver(function (changes, observer) { if (document.documentElement) { observer.disconnect(); restyle(); } }).observe(document, { childList: true });
})();
