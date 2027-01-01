/* Why: the tracker ignores automated browsers unless __plausible is set; its real requests are recorded here and never leave the browser. */
export const recordAnalytics = `(() => {
  window.__plausible = true;
  window.analyticsSent = [];
  const send = window.fetch;
  window.fetch = function (address, request) {
    if (!String(address).startsWith("https://plausible.io/")) return send.apply(this, arguments);
    window.analyticsSent.push(JSON.parse(request.body));
    return Promise.resolve(new Response(null, { status: 202 }));
  };
})()`;
