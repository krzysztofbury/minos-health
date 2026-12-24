window.plausible = window.plausible || function () {
  (window.plausible.q = window.plausible.q || []).push(arguments);
};
window.plausible.init = window.plausible.init || function (options) {
  window.plausible.o = options || {};
};

var plausibleSite = "https://minoshealth.pl";
var plausibleErrorPaths = ["/404", "/unavailable"];
var plausibleRoutes = [
  /^(\/(?:|gruper|slowniki|slowniki\/icd-(?:9|10|11)|jgp|zrodla|dla-agentow|polityka-prywatnosci|regulamin))$/,
  /^(\/slowniki\/icd-(?:9|10|11)\/[A-Z0-9][A-Z0-9.-]{0,15})(?:\/jgp\/\d{4}-\d{2}-\d{2}(?:\/1ae?\/\d{1,2})?)?$/,
  /^(\/jgp)(?:\/\d{4}-\d{2}-\d{2})?(\/[A-Z]{1,4}\d{2,3}[A-Z]{0,3})?$/,
  /^(\/jgp)\/\d{4}-\d{2}-\d{2}(\/zakres|\/listy)\/[a-z0-9/]+$/,
  /^(\/jgp\/porownaj)\/[A-Za-z0-9/-]+$/,
  /^(\/zrodla\/(?:rsk|baw|nfz))(?:\/obserwacje\/\d+-[0-9a-f]{64})?(\/(?:[0-9A-Z]{6}|\d{1,16}))?(?:\/strona\/\d{1,3})?$/,
];
var plausibleEvents = [
  "Opinia: otwarcie",
  "Opinia: rola kodowanie",
  "Opinia: rola lekarz",
  "Opinia: rola rozliczenia",
  "Opinia: rola programowanie",
  "Opinia: rola inna",
  "Opinia: e-mail",
];

function plausibleOptedOut() {
  return window.navigator.doNotTrack === "1" || window.navigator.globalPrivacyControl === true;
}

function plausibleSection(path) {
  return path === null ? null : "/" + path.split("/")[1];
}

function plausiblePath() {
  var canonical = document.querySelector('link[rel="canonical"]');
  if (!canonical) return null;
  var served = new URL(canonical.href).pathname;
  if (plausibleErrorPaths.indexOf(served) !== -1) return served;
  if (served !== window.location.pathname) return "/404";
  for (var index = 0; index < plausibleRoutes.length; index += 1) {
    var match = plausibleRoutes[index].exec(served);
    if (match) return match[1] + (match[2] || "");
  }
  return null;
}

function plausibleReferrer(referrer) {
  try {
    var source = new URL(referrer);
    var external = /^https?:$/.test(source.protocol) && source.origin !== plausibleSite;
    return external ? source.origin + "/" : null;
  } catch (error) {
    return null;
  }
}

window.plausible.init({
  autoCapturePageviews: true,
  captureOnLocalhost: false,
  fileDownloads: false,
  formSubmissions: false,
  hashBasedRouting: false,
  logging: false,
  outboundLinks: false,
  transformRequest: function (payload) {
    var pageview = payload.n === "pageview";
    if (!pageview && (plausibleEvents.indexOf(payload.n) === -1 || plausibleOptedOut())) {
      return null;
    }
    var path = pageview ? plausiblePath() : plausibleSection(plausiblePath());
    if (path === null) {
      return null;
    }

    payload.u = plausibleSite + path;
    payload.r = pageview ? plausibleReferrer(payload.r) : null;
    delete payload.p;
    delete payload.$;
    return payload;
  },
});
