/* JGP catalog pages (#26) are complete without this script. It adds date
   navigation (forms are off, so no query strings) and a local filter whose
   text never leaves the browser: no requests, no URL, no storage. It reads the
   ward remembered by the home search and writes nothing. */
(function () {
  "use strict";

  function fold(text) {
    // Case and Polish diacritics are ignored: "zlamanie" finds "złamanie".
    return text
      .toLocaleLowerCase("pl")
      .normalize("NFD")
      .replace(/[̀-ͯ]/g, "")
      .replace(/ł/g, "l");
  }

  var DATE = /^20\d{2}-\d{2}-\d{2}$/;
  // Dates are typed and picked as DD.MM.RRRR whatever the browser language
  // (datepicker.js); URLs keep ISO.
  var DATES = window.MinosDates;
  if (DATES) DATES.attach({ mask: true });
  function isoOf(input) { return DATES ? DATES.iso(input.value) : input.dataset.iso || ""; }

  function bindScopes(picker) {
    var filter = document.getElementById("jgp-scope-filter");
    var found = document.getElementById("jgp-scope-status");
    var list = picker.querySelector("ul");
    var items = Array.prototype.slice.call(list.querySelectorAll("li[data-wards]"));
    var names = items.map(function (item) { return fold(item.textContent); });
    function narrow() {
      var query = fold(filter.value.trim());
      var shown = items.filter(function (item, index) {
        item.hidden = names[index].indexOf(query) < 0;
        return !item.hidden;
      });
      found.textContent = !query ? "" : shown.length ? "Pasuje: " + shown.length + " z " + items.length + " zakresów" : "Brak zakresu o takiej nazwie.";
      return shown;
    }
    // Why: site.js, which reads the remembered ward, may run after this script.
    document.addEventListener("DOMContentLoaded", function () {
      var ward = window.MinosRememberedWard && window.MinosRememberedWard();
      var own = ward ? items.filter(function (item) { return item.dataset.wards.split(" ").indexOf(ward) >= 0; }) : [];
      own.forEach(function (item) {
        var badge = document.createElement("span");
        badge.className = "badge badge-muted";
        badge.textContent = "Twój oddział";
        item.querySelector("a").append(" ", badge);
      });
      list.prepend.apply(list, own);
    });
    filter.parentElement.hidden = false;
    filter.addEventListener("input", narrow);
    filter.addEventListener("keydown", function (event) {
      if (event.key !== "Enter" || event.isComposing) return;
      event.preventDefault();
      var shown = filter.value.trim() ? narrow() : [];
      if (shown.length === 1) shown[0].querySelector("a").click();
    });
    picker.addEventListener("toggle", function () {
      if (!picker.open) filter.value = "";
      narrow();
      var button = picker.querySelector("summary");
      if (picker.open) list.parentElement.classList.toggle("is-end", button.offsetLeft + button.offsetWidth > list.parentElement.offsetWidth);
      // Why: on a touch screen the keyboard would cover the list just opened.
      if (picker.open && window.matchMedia("(hover: hover) and (pointer: fine)").matches) filter.focus();
    });
    // Why: the open picker covers the tree.
    document.addEventListener("keydown", function (event) {
      if (event.key !== "Escape" || !picker.open) return;
      picker.open = false;
      picker.querySelector("summary").focus();
    });
  }

  var comparison = document.querySelector(".compare-controls");
  if (comparison) {
    var before = document.getElementById("compare-before");
    var after = document.getElementById("compare-after");
    var beforeRelease = document.getElementById("compare-before-release");
    var afterRelease = document.getElementById("compare-after-release");
    var scope = document.getElementById("compare-scope");
    var group = document.getElementById("compare-group");
    var button = document.getElementById("compare-go");
    var compare = function () {
      var beforeDay = isoOf(before), afterDay = isoOf(after);
      if (!DATE.test(beforeDay) || !DATE.test(afterDay)) return;
      // Each value is one path segment of a same-origin URL; encoding keeps a
      // value from adding segments, a query or a fragment.
      var segments = [comparison.dataset.dataset, beforeDay, beforeRelease.value, afterDay, afterRelease.value, scope.value, group.value];
      window.location.assign("/jgp/porownaj/" + segments.map(encodeURIComponent).join("/"));
    };
    button.hidden = false;
    button.addEventListener("click", compare);
    scope.addEventListener("change", compare);
    group.addEventListener("change", compare);
    comparison.addEventListener("keydown", function (event) {
      if (event.key === "Enter") { event.preventDefault(); compare(); }
    });
  }

  var dateInput = document.getElementById("jgp-date");
  if (dateInput instanceof HTMLInputElement) {
    var current = dateInput.dataset.iso || "";
    // Typing navigates on Enter or blur once the date is complete; a calendar
    // choice at once. Days before the earliest covered one stay put.
    var go = function () {
      var day = isoOf(dateInput);
      if (!DATE.test(day) || day === current || (dateInput.dataset.min && day < dateInput.dataset.min)) return;
      window.location.assign((dateInput.dataset.prefix || "/jgp/") + day + (dateInput.dataset.suffix || ""));
    };
    dateInput.addEventListener("keydown", function (event) { if (event.key === "Enter") go(); });
    dateInput.addEventListener("blur", go);
    dateInput.addEventListener("minos:picked", go);
  }

  var toggle = document.querySelector(".answer-toggle");
  if (toggle instanceof HTMLButtonElement) {
    var groups = Array.prototype.slice.call(document.querySelectorAll(".answer-group"));
    var allOpen = function () { return groups.every(function (group) { return group.open; }); };
    var label = function () {
      var open = allOpen();
      toggle.textContent = open ? "Zwiń wszystkie" : "Rozwiń wszystkie";
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    };
    toggle.hidden = false;
    toggle.addEventListener("click", function () {
      var open = !allOpen();
      groups.forEach(function (group) { group.open = open; });
      if (open) document.querySelectorAll(".answer-section").forEach(function (section) { section.open = true; });
      label();
    });
    groups.forEach(function (group) { group.addEventListener("toggle", label); });
    label();
  }

  var box = document.querySelector(".jgp-filter");
  var input = document.getElementById("jgp-filter");
  var status = document.querySelector(".jgp-filter-status");
  var scopes = document.querySelector(".jgp-scopes");
  if (scopes instanceof HTMLDetailsElement) bindScopes(scopes);

  if (!(box instanceof HTMLElement) || !(input instanceof HTMLInputElement)) return;
  var rows = Array.prototype.slice.call(document.querySelectorAll(".jgp-list li[data-search]"));
  var chapters = Array.prototype.slice.call(document.querySelectorAll(".jgp-chapter"));
  var parts = Array.prototype.slice.call(document.querySelectorAll(".jgp-catalog-part"));
  var branches = parts.map(function (part) { return part.querySelector("details"); });

  var hint = status ? status.textContent : "";
  var keys = rows.map(function (row) { return fold(row.getAttribute("data-search") || ""); });
  var opened = null;
  var catalogsOpened = null;
  if (rows.length === 0) return; // nothing to filter; the status says so
  box.hidden = false;

  input.addEventListener("input", function () {
    var query = fold(input.value.trim());
    var shown = 0;
    if (query && opened === null) {
      opened = chapters.map(function (chapter) { return chapter.open; });
      catalogsOpened = branches.map(function (branch) { return branch.open; });
    }
    rows.forEach(function (row, index) {
      var match = !query || keys[index].indexOf(query) !== -1;
      row.hidden = !match;
      if (match) shown += 1;
    });
    chapters.forEach(function (chapter, index) {
      var visible = chapter.querySelector(".jgp-list li[data-search]:not([hidden])") !== null;
      chapter.hidden = !visible;
      if (query) chapter.open = visible;
      else if (opened !== null) chapter.open = opened[index];
    });
    if (!query) opened = null;
    parts.forEach(function (part, index) {
      part.hidden = part.querySelector(".jgp-chapter:not([hidden])") === null;
      // A catalog the user collapsed must not hide matches while filtering.
      if (query) branches[index].open = true;
      else if (catalogsOpened !== null) branches[index].open = catalogsOpened[index];
    });
    if (!query) catalogsOpened = null;
    if (status) status.textContent = query ? "Pasuje: " + shown + " z " + rows.length + " grup" : hint;
  });
})();
