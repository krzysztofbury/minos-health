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
    if (known) parts.push("JGP: sprawdzone do " + known[3] + "." + known[2] + "." + known[1]);
    return parts.join(", ");
  }

  function showVersions(answer) {
    if (!answer || !Array.isArray(answer.releases)) return;
    var line = document.getElementById("data-versions");
    var text = versionLine(answer);
    if (line && text) line.textContent = "Dane: " + text;
    var found = versions(answer);
    document.querySelectorAll("[data-version]").forEach(function (slot) {
      var version = found.get(slot.dataset.version);
      if (version) slot.textContent = slot.dataset.version === "icd11-pl" ? " (" + version + ")" : ", wersja " + version;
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

  var WARD_KEY = "minos.search.ward.v1", WARD_TTL_MS = 90 * 24 * 60 * 60 * 1000;
  // Why: the home search owns this record and clears a bad one; other pages only read it, so a bad one reads as none.
  window.MinosRememberedWard = function () {
    try {
      var raw = window.localStorage.getItem(WARD_KEY), now = Date.now();
      if (!raw || raw.length > 256) return "";
      var stored = JSON.parse(raw);
      if (!stored || typeof stored !== "object" || Array.isArray(stored) || Object.keys(stored).sort().join(",") !== "expires_at_ms,version,ward") return "";
      if (stored.version !== 1 || typeof stored.ward !== "string") return "";
      if (!Number.isSafeInteger(stored.expires_at_ms) || stored.expires_at_ms <= now || stored.expires_at_ms > now + WARD_TTL_MS) return "";
      return stored.ward;
    } catch (error) { return ""; }
  };

  // Why: the query travels in the fragment, which never reaches the server or its logs.
  function homeSearch(text) {
    var query = String(text).replace(/\s+/g, " ").trim();
    return query ? "/#" + new URLSearchParams({ q: query }).toString() : "/";
  }
  window.MinosHomeSearch = homeSearch;
  document.querySelectorAll("form[data-home-search]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      window.location.assign(homeSearch(form.elements.q.value));
    });
    Array.prototype.forEach.call(form.elements, function (control) { control.disabled = false; });
  });

  document.querySelectorAll(".site-nav .nav-group").forEach(function (group) {
    var link = group.querySelector("a");
    function reopen() { group.classList.remove("is-closed"); }
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || !group.matches(":hover, :focus-within")) return;
      group.classList.add("is-closed");
      if (group.contains(document.activeElement)) link.focus();
    });
    group.addEventListener("pointerleave", reopen);
    group.addEventListener("focusout", function (event) { if (!group.contains(event.relatedTarget)) reopen(); });
  });

  var find = document.getElementById("header-find");
  var toggle = document.getElementById("find-toggle");
  var menu = document.querySelector(".menu");
  function showFind(open) {
    find.classList.toggle("is-open", open);
    toggle.setAttribute("aria-expanded", String(open));
    if (open && menu) menu.open = false;
  }
  if (find) {
    toggle.hidden = false;
    toggle.addEventListener("click", function () {
      var open = toggle.getAttribute("aria-expanded") !== "true";
      showFind(open);
      if (open) find.elements.q.focus();
    });
    var parts = [find, toggle];
    var inside = function (node) { return parts.some(function (part) { return part.contains(node); }); };
    parts.forEach(function (part) {
      part.addEventListener("keydown", function (event) {
        if (event.key !== "Escape" || !toggle.checkVisibility()) return;
        showFind(false);
        toggle.focus();
      });
      // Why: no next element means the window lost focus or a bare spot was pressed; the press below settles that one.
      part.addEventListener("focusout", function (event) { if (event.relatedTarget && !inside(event.relatedTarget)) showFind(false); });
    });
    document.addEventListener("pointerdown", function (event) { if (!inside(event.target)) showFind(false); });
    if (menu) menu.addEventListener("toggle", function () { if (menu.open) showFind(false); });
  }

  document.addEventListener("keydown", function (event) {
    if (event.key !== "/" || event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.target.closest && event.target.closest("input, textarea, select, dialog, [role=dialog]")) return;
    var field = ["query", "not-found-query", "header-query"].map(function (id) { return document.getElementById(id); }).filter(Boolean)[0];
    if (!field) return;
    event.preventDefault();
    if (field.form === find) showFind(true);
    field.focus();
    field.select();
  });
})();
