(function () {
  "use strict";
  var SYSTEMS = [["icd10-pl", "ICD-10"], ["icd9-pl", "ICD-9"], ["icd11-pl", "ICD-11"]];

  // Why: the API lists the release in force today first for each system.
  function versions(answer) {
    var found = new Map();
    answer.releases.forEach(function (release) {
      if (!found.has(release.system) && release.source_version) found.set(release.system, String(release.source_version));
    });
    return found;
  }

  function versionLine(answer) {
    var found = versions(answer);
    var parts = SYSTEMS.filter(function (item) { return found.has(item[0]); }).map(function (item) { return item[1] + "\u00a0" + found.get(item[0]); });
    var known = /^(\d{4})-(\d{2})-(\d{2})$/.exec((answer.grouping && answer.grouping.characteristics_knowledge_as_of) || "");
    if (known) parts.push("JGP według zarządzeń NFZ sprawdzonych do " + known[3] + "." + known[2] + "." + known[1]);
    return parts.join(", ");
  }

  function showVersions(answer) {
    if (!answer || !Array.isArray(answer.releases)) return;
    var line = document.getElementById("data-versions");
    var text = versionLine(answer);
    if (line && text) line.textContent = "Wersje danych: " + text;
    var found = versions(answer);
    document.querySelectorAll("[data-version]").forEach(function (slot) {
      if (found.has(slot.dataset.version)) slot.textContent = ", wersja " + found.get(slot.dataset.version);
    });
  }
  window.MinosShowVersions = showVersions;

  var line = document.getElementById("data-versions");
  if (line && line.hasAttribute("data-load")) {
    window.fetch("/api/v1/releases", { cache: "no-store", credentials: "omit" })
      .then(function (response) { if (!response.ok) throw new Error("releases"); return response.json(); })
      .then(showVersions)
      .catch(function () { /* Why: the line already links the sources page and names no version. */ });
  }
})();
