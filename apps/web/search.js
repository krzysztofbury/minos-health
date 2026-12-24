/* Home search: grouped results and suggestions while typing.
   Queries reach the server only in POST bodies; the page keeps the query in the URL fragment and its history entry, never in localStorage or analytics. */
(function () {
  "use strict";

  var SYSTEMS = {
    "icd10-pl": { name: "ICD-10", group: "Rozpoznania (ICD-10)", empty: "Brak wyników w ICD-10.", path: "/slowniki/icd-10" },
    "icd9-pl": { name: "ICD-9", group: "Procedury (ICD-9)", empty: "Brak wyników w ICD-9.", path: "/slowniki/icd-9" },
    "jgp": { name: "JGP", group: "JGP grupy", empty: "Brak pasujących grup JGP.", path: "/jgp" },
    "icd11-pl": { name: "ICD-11", group: "ICD-11 (wersja przedostateczna, nie do rozliczeń NFZ)", empty: "Brak wyników w ICD-11.", path: "/slowniki/icd-11" }
  };
  var ORDER = ["icd10-pl", "icd9-pl", "jgp", "icd11-pl"];
  // ICD-11 PL is pre-released and not in force, so it is searched only on request.
  var DEFAULT_SYSTEMS = ["icd10-pl", "icd9-pl", "jgp"];
  var FIRST_PAGE = 10;
  var MAX_RESULTS = 20;
  var SUGGEST_LIMIT = 4;
  var SUGGEST_DELAY_MS = 220;
  var PLACE_DELAY_MS = 300, MAX_PLACE_FOLDS = 100;
  var HANDOFF_KEY = "minos.dictionary.query";
  var FILTER_KEY = "minos.search.filters.v1";
  var WARD_KEY = "minos.search.ward.v1";
  var FILTER_TTL_MS = 90 * 24 * 60 * 60 * 1000;
  // Why: a shared link names sources by short words; a Map never answers inherited keys such as "constructor".
  var FRAGMENT_SYSTEMS = new Map([["icd10", "icd10-pl"], ["icd9", "icd9-pl"], ["jgp", "jgp"], ["icd11", "icd11-pl"]]);
  var MAX_FRAGMENT = 1024;
  // Why: a fold that reveals a single group is not worth its click.
  var GROUP_PREVIEW = 3;
  var CODE_QUERY = /^(?=.*[0-9])[a-z0-9]+(?:[.-][a-z0-9]+)*\.?$/;

  var form = document.getElementById("search-form");
  var input = document.getElementById("query");
  var submit = document.getElementById("search-submit");
  var list = document.getElementById("suggestions");
  var help = document.getElementById("search-help");
  var results = document.getElementById("results");
  var statusLine = document.getElementById("results-status");
  var groups = document.getElementById("result-groups");
  var spellings = new Map();
  var searchedQuery = "";
  var searchedCode = false;
  var correctedQuery = "";
  var statusNote = { text: "", important: false };
  var nothingFound = false;
  var start = document.getElementById("start");
  var hero = document.querySelector(".search-hero");
  var boxes = Array.prototype.slice.call(form.querySelectorAll('input[name="system"]'));
  var preferenceInfo = document.getElementById("filter-preferences");
  var preferenceStatus = document.getElementById("filter-preferences-status");
  var resetFilters = document.getElementById("reset-filters");
  var filtersToggle = document.getElementById("filters-toggle");
  var filtersCount = document.getElementById("filters-count");
  var wardSelect = document.getElementById("ward-select");
  var wardClear = document.getElementById("ward-clear");
  var wardStatus = document.getElementById("ward-status");
  var narrowWard = window.matchMedia("(max-width: 30rem)");
  var wardNames = new Map(Array.prototype.slice.call(wardSelect.options).filter(function (option) { return option.value; }).map(function (option) { return [option.value, option.textContent]; }));
  // Keep user intent separate from availability; a missing release is temporary.
  var preferredSystems = DEFAULT_SYSTEMS.slice();
  // Why: a shared link shows its own sources and ward without changing what this browser remembers.
  var viewSystems = null;
  var pendingFragment = null;
  var storedWard = "";
  var viewWard = "";
  var showOutside = false;
  var raised = new Set();
  var restoring = null;
  var placeTimer = 0;
  var jgpGroup = null;

  var releases = {};
  var suggestTimer = 0;
  var suggestController = null;
  var searchController = null;
  var options = [];
  var active = -1;

  function preferenceFailure(message) {
    preferenceStatus.textContent = message;
  }

  function removePreference() {
    try {
      window.localStorage.removeItem(FILTER_KEY);
      preferenceStatus.textContent = "";
      return true;
    } catch (error) {
      preferenceFailure("Nie udało się usunąć zapamiętanych filtrów. Możesz usunąć dane tej strony w ustawieniach przeglądarki.");
      return false;
    }
  }

  function validPreference(value, now_ms) {
    if (!value || typeof value !== "object" || Array.isArray(value)) return false;
    if (Object.keys(value).sort().join(",") !== "expires_at_ms,systems,version") return false;
    if (value.version !== 1 || !Array.isArray(value.systems) || value.systems.length > ORDER.length) return false;
    var previous = -1;
    if (!value.systems.every(function (system) {
      var position = ORDER.indexOf(system);
      if (position <= previous) return false;
      previous = position;
      return true;
    })) return false;
    return Number.isSafeInteger(value.expires_at_ms) && value.expires_at_ms > now_ms && value.expires_at_ms <= now_ms + FILTER_TTL_MS;
  }

  function restorePreference() {
    var raw;
    try {
      raw = window.localStorage.getItem(FILTER_KEY);
    } catch (error) {
      preferenceFailure("Nie udało się odczytać zapamiętanych filtrów. Włączamy domyślne źródła.");
      return;
    }
    if (raw === null) return;
    if (raw.length <= 256) {
      try {
        var value = JSON.parse(raw);
        if (validPreference(value, Date.now())) {
          preferredSystems = value.systems.slice();
          return;
        }
      } catch (error) { /* Malformed data is not a preference. */ }
    }
    removePreference();
  }

  function savePreference() {
    var value = { version: 1, systems: preferredSystems.slice(), expires_at_ms: Date.now() + FILTER_TTL_MS };
    if (!validPreference(value, Date.now())) return;
    try {
      window.localStorage.setItem(FILTER_KEY, JSON.stringify(value));
      preferenceStatus.textContent = "";
    } catch (error) {
      preferenceFailure("Nie udało się zapamiętać filtrów. Twój wybór działa do opuszczenia tej strony.");
    }
  }

  function applyPreference() {
    var systems = viewSystems || preferredSystems;
    boxes.forEach(function (box) {
      box.disabled = !releases[box.value];
      box.checked = !box.disabled && systems.indexOf(box.value) >= 0;
    });
    syncReset();
  }

  function validWard(value, now_ms) {
    if (!value || typeof value !== "object" || Array.isArray(value)) return false;
    if (Object.keys(value).sort().join(",") !== "expires_at_ms,version,ward") return false;
    if (value.version !== 1 || typeof value.ward !== "string" || !wardNames.has(value.ward)) return false;
    return Number.isSafeInteger(value.expires_at_ms) && value.expires_at_ms > now_ms && value.expires_at_ms <= now_ms + FILTER_TTL_MS;
  }

  function removeWard() {
    try {
      window.localStorage.removeItem(WARD_KEY);
      return true;
    } catch (error) {
      preferenceFailure("Nie udało się usunąć zapamiętanego oddziału. Możesz usunąć dane tej strony w ustawieniach przeglądarki.");
      return false;
    }
  }

  function restoreWard() {
    var raw;
    try {
      raw = window.localStorage.getItem(WARD_KEY);
    } catch (error) {
      preferenceFailure("Nie udało się odczytać zapamiętanego oddziału. Pokazuję grupy wszystkich oddziałów.");
      return;
    }
    if (raw === null) return;
    if (raw.length <= 256) {
      try {
        var value = JSON.parse(raw);
        if (validWard(value, Date.now())) {
          storedWard = value.ward;
          return;
        }
      } catch (error) { /* Why: malformed data is not a preference. */ }
    }
    removeWard();
  }

  function saveWard(ward) {
    storedWard = ward;
    if (!ward) {
      if (removeWard()) preferenceStatus.textContent = "";
      return;
    }
    var value = { version: 1, ward: ward, expires_at_ms: Date.now() + FILTER_TTL_MS };
    if (!validWard(value, Date.now())) return;
    try {
      window.localStorage.setItem(WARD_KEY, JSON.stringify(value));
      preferenceStatus.textContent = "";
    } catch (error) {
      preferenceFailure("Nie udało się zapamiętać oddziału. Twój wybór działa do opuszczenia tej strony.");
    }
  }

  // Why: at 480 px and below the visible label gives its width to the picker, so the first option names the picker instead.
  function nameAllWards() {
    wardSelect.options[0].textContent = narrowWard.matches ? "Mój oddział: wszystkie" : "Wszystkie oddziały";
  }

  // Why: a ward no catalog group falls in would only hide every group; a remembered one left out stays stored for a later catalog.
  function offerWards(offered) {
    Array.prototype.slice.call(wardSelect.options).forEach(function (option) {
      if (!option.value || offered.indexOf(option.value) >= 0) return;
      option.remove();
      wardNames.delete(option.value);
    });
    if (!wardNames.has(storedWard)) storedWard = "";
    if (!wardNames.has(viewWard)) viewWard = "";
    if (pendingFragment && !wardNames.has(pendingFragment.ward)) pendingFragment.ward = "";
    syncWard();
  }

  // Why: the clear button shares the picker's row, so showing it narrows the picker and never moves what lies below.
  function syncWard() {
    wardSelect.value = viewWard;
    wardSelect.classList.toggle("is-set", Boolean(viewWard));
    wardClear.hidden = !viewWard;
  }


  function syncReset() {
    filtersCount.textContent = String(boxes.filter(function (box) { return box.checked && !box.disabled; }).length);
    resetFilters.hidden = boxes.every(function (box) {
      return box.disabled || box.checked === (DEFAULT_SYSTEMS.indexOf(box.value) >= 0);
    });
  }

  function filtersChanged() {
    window.clearTimeout(suggestTimer);
    if (suggestController) suggestController.abort();
    closeSuggestions();
    if (!results.hidden && normalize(input.value)) runSearch("replace");
  }

  narrowWard.addEventListener("change", nameAllWards);
  nameAllWards();
  restorePreference();
  restoreWard();
  pendingFragment = readFragment();
  viewSystems = pendingFragment && pendingFragment.systems;
  viewWard = pendingFragment ? pendingFragment.ward : storedWard;
  if (pendingFragment) input.value = pendingFragment.query;
  var leftPlace = pendingFragment ? placeFor(normalize(pendingFragment.query)) : null;
  hero.classList.toggle("is-compact", leftPlace ? leftPlace.compact : Boolean(pendingFragment));
  syncWard();

  // Visible dates read DD.MM.RRRR; requests and links keep ISO.
  function plDate(value) {
    var match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || "");
    return match ? match[3] + "." + match[2] + "." + match[1] : value;
  }

  function element(name, className, text) {
    var node = document.createElement(name);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function points(hundredths) {
    return hundredths >= 0 ? window.MinosPoints(hundredths) || "" : "";
  }


  var plural = window.MinosPlural;

  function normalize(text) {
    return text.replace(/\s+/g, " ").trim();
  }

  function validate(text) {
    if (!text) return "Wpisz kod albo kilka słów opisu.";
    if (text.length > 120) return "Wpisz najwyżej 120 znaków.";
    if (text.split(" ").length > 16) return "Wpisz najwyżej 16 słów.";
    if (/[\u0000-\u001f\u007f]/.test(text)) return "Usuń znaki sterujące z zapytania.";
    return "";
  }

  function selectedSystems() {
    return boxes.filter(function (box) { return box.checked && releases[box.value]; })
      .map(function (box) { return box.value; });
  }

  function dictionaryHref(system, code) {
    // Each code has a stable, citable page; the dictionary tree is one click away.
    return SYSTEMS[system].path + (code ? "/" + encodeURIComponent(code) : "");
  }

  function failureMessage(code) {
    if (code === "query_timeout" || code === "request_timeout") return "Wyszukiwanie trwało zbyt długo. To nie oznacza braku dopasowań. Możesz spróbować ponownie.";
    if (code === "limit_exceeded") return "Zapytanie przekroczyło bezpieczny limit przetwarzania. Wpisz dokładniejszy opis albo kod.";
    if (code === "busy") return "Wyszukiwarka jest teraz zajęta. Spróbuj ponownie za chwilę.";
    if (code === "invalid_request") return "Tego zapytania nie da się wyszukać. Zmień frazę.";
    return "Słownik jest chwilowo niedostępny. Spróbuj ponownie za chwilę.";
  }

  function lookup(system, query, limit, signal, state) {
    var release = releases[system];
    return window.MinosRequest("/api/v1/search", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ system: system, release_id: system === "jgp" ? undefined : release.release_id, query: query, limit: limit }),
      cache: "no-store",
      credentials: "omit",
      signal: signal
    }, state).then(function (body) {
      if (Array.isArray(body.results)) return system === "jgp" ? namedWards(body) : body;
      throw new Error("invalid lookup response");
    });
  }

  /* Suggestions while typing (WAI-ARIA combobox with listbox popup). */
  function closeSuggestions() {
    list.hidden = true;
    list.replaceChildren();
    options = [];
    active = -1;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }

  function highlight(index) {
    options.forEach(function (option, position) {
      option.node.setAttribute("aria-selected", position === index ? "true" : "false");
    });
    active = index;
    if (index >= 0) {
      input.setAttribute("aria-activedescendant", options[index].node.id);
      options[index].node.scrollIntoView({ block: "nearest" });
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  }

  function openOption(option) {
    window.location.assign(option.href || dictionaryHref(option.system, option.code));
  }

  function showSuggestions(items) {
    list.replaceChildren();
    options = [];
    items.forEach(function (item, index) {
      var node = element("li", "suggestion");
      node.id = "suggestion-" + index;
      node.setAttribute("role", "option");
      node.setAttribute("aria-selected", "false");
      node.append(
        element("span", "code-chip", item.code),
        element("span", "suggestion-label", normalize(item.label)),
        element("span", "suggestion-system", SYSTEMS[item.system].name)
      );
      node.addEventListener("mousedown", function (event) { event.preventDefault(); });
      node.addEventListener("click", function () { openOption(item); });
      options.push({ node: node, system: item.system, code: item.code, href: item.href });
      list.append(node);
    });
    active = -1;
    list.hidden = items.length === 0;
    input.setAttribute("aria-expanded", items.length ? "true" : "false");
  }

  function suggest() {
    var query = normalize(input.value);
    if (suggestController) suggestController.abort();
    if (!window.MinosSuggestable(query) || validate(query)) { closeSuggestions(); return; }
    var systems = selectedSystems();
    if (!systems.length) { closeSuggestions(); return; }
    suggestController = new AbortController();
    var signal = suggestController.signal;
    Promise.all(systems.map(function (system) {
      return lookup(system, query, SUGGEST_LIMIT, signal, { retry: false })
        .then(function (answer) { return answer.results.filter(function (hit) { return hit.code; }).map(function (hit) { return { system: system, code: hit.code, label: hit.label, match_type: hit.match_type, match: hit.match, href: system === "jgp" ? hit.href : undefined }; }); })
        .catch(function () { return []; });
    })).then(function (perSystem) {
      if (signal.aborted || normalize(input.value) !== query) return;
      showSuggestions(window.MinosRankSuggestions(perSystem).slice(0, 8));
    });
  }

  function badgeFor(hit, system) {
    var status = hit.source_attributes && hit.source_attributes.status;
    if (system === "icd9-pl" && status && status !== "A") return element("span", "badge badge-warn", "Status " + status + " w CZS" + (hit.match_type === "folded_tokens" ? "; bez polskich znaków" : ""));
    if (hit.match_type === "morphology_tokens") return element("span", "badge badge-muted", "inna forma słowa");
    if (hit.match_type === "folded_tokens") return element("span", "badge badge-muted", "bez polskich znaków");
    if (hit.match_type === "synonym_tokens") return element("span", "badge badge-muted", "synonim: " + hit.synonym_source_wording);
    if (hit.match_type === "related_tokens") return element("span", "badge badge-muted", "powiązana procedura: " + hit.synonym_source_wording);
    if (hit.match_type === "substring") return element("span", "badge badge-muted", "fragment słowa");
    return null;
  }

  function underAge() {
    var badge = element("span", "badge badge-muted", "poniżej 18 r.ż.");
    badge.title = "Grupa z warunkiem wieku pacjenta poniżej 18 lat";
    return badge;
  }

  function wordDistance(left, right) {
    var previous = [];
    for (var column = 0; column <= right.length; column += 1) previous.push(column);
    for (var row = 1; row <= left.length; row += 1) {
      var current = [row];
      for (var at = 1; at <= right.length; at += 1) {
        current.push(Math.min(previous[at] + 1, current[at - 1] + 1, previous[at - 1] + (left[row - 1] === right[at - 1] ? 0 : 1)));
      }
      previous = current;
    }
    return previous[right.length];
  }

  function wordPattern(word) {
    return new RegExp("(^|[^\\p{L}\\p{N}])" + word.replace(/[.*+?^(){}|[\]\\$]/g, "\\$&") + "(?=$|[^\\p{L}\\p{N}])", "giu");
  }

  // Why: only a changed typed word leads the page, and server text is never markup.
  function showSpelling() {
    var fixes = new Map();
    ORDER.forEach(function (system) {
      var spelling = spellings.get(system);
      var corrections = spelling && Array.isArray(spelling.corrections) ? spelling.corrections : [];
      corrections.forEach(function (item) {
        if (!usable(item) || item.source !== "spelling" || item.typed_kept) return;
        var best = fixes.get(item.typed);
        if (best === undefined || wordDistance(item.typed, item.used) < wordDistance(item.typed, best)) fixes.set(item.typed, item.used);
      });
    });
    var corrected = searchedQuery;
    fixes.forEach(function (used, typed) {
      corrected = corrected.replace(wordPattern(typed), function (match, before) { return before + used; });
    });
    correctedQuery = corrected !== searchedQuery ? corrected : "";
    renderStatus();
  }

  // Why: the correction shares the status line, whose height is reserved, so a late answer never pushes painted cards down.
  function renderStatus() {
    statusLine.replaceChildren();
    if (correctedQuery) statusLine.append("Pokazuję wyniki dla: ", element("strong", "", correctedQuery), ".");
    if (statusNote.text && (!correctedQuery || statusNote.important)) statusLine.append((correctedQuery ? " " : "") + statusNote.text);
    statusLine.classList.toggle("is-empty", nothingFound);
    if (nothingFound) statusLine.append(...nextSteps());
  }

  function nextSteps() {
    var links = Array.from(groups.children).map(function (section) {
      var system = section.dataset.system;
      var link = element("a", "", system === "jgp" ? "katalog JGP" : "słownik " + SYSTEMS[system].name);
      link.href = SYSTEMS[system].path;
      return link;
    });
    return links.reduce(function (nodes, link, index) { return nodes.concat(index ? ", " : " Sprawdź pisownię albo otwórz: ", link); }, []).concat(".");
  }

  function usable(item) {
    return item && typeof item.typed === "string" && typeof item.used === "string" && item.typed && item.used && item.typed !== item.used;
  }

  // Why: each card names only the related words its own answer used, so no late answer moves another card.
  function relatedNotice(spelling) {
    var terms = [];
    var unreviewed = false;
    var corrections = spelling && Array.isArray(spelling.corrections) ? spelling.corrections : [];
    corrections.forEach(function (item) {
      if (!usable(item)) return;
      var placed = item.source === "spelling" && !item.typed_kept && wordPattern(item.typed).test(searchedQuery);
      if (placed) return;
      var words = item.source === "word_formation" ? item.used.split(/\s+/) : [item.used];
      words.forEach(function (word) { if (word && terms.indexOf(word) < 0) terms.push(word); });
      if (item.source !== "spelling" && item.review_status !== "reviewed") unreviewed = true;
    });
    if (!terms.length) return null;
    return element("p", "search-notice is-quiet", "Szukam też pod pokrewnymi hasłami: " + terms.join(", ") + "." + (unreviewed ? " Te hasła nie są jeszcze sprawdzone przez lekarza." : ""));
  }

  // Why: a group without a ward list (an older API) is never hidden, so the filter cannot drop what it cannot place.
  function outside(group) {
    return Boolean(viewWard) && Array.isArray(group.wards) && group.wards.indexOf(viewWard) < 0;
  }

  function hidden(group) {
    return !showOutside && outside(group);
  }

  function outsideBadge() {
    var badge = element("span", "badge badge-muted", "poza oddziałem");
    badge.title = "Katalog nie wymienia tej grupy w zakresie świadczeń oddziału: " + wardNames.get(viewWard);
    return badge;
  }

  function answerGroups(answer) {
    var found = [];
    answer.results.forEach(function (group) { found.push(group); });
    var listed = answer.procedures && Array.isArray(answer.procedures.results) ? answer.procedures.results : [];
    listed.forEach(function (procedure) {
      (Array.isArray(procedure.groups) ? procedure.groups : []).forEach(function (group) { found.push(group); });
      (Array.isArray(procedure.billable_children) ? procedure.billable_children : []).forEach(function (child) {
        (Array.isArray(child.groups) ? child.groups : []).forEach(function (group) { found.push(group); });
      });
    });
    return found;
  }

  // Why: groups name their wards by position in the answer's own list; a group whose list does not resolve loses it, so it is never hidden.
  function namedWards(answer) {
    var names = Array.isArray(answer.wards) ? answer.wards : [];
    answerGroups(answer).forEach(function (group) {
      if (!Array.isArray(group.wards)) return;
      var slugs = group.wards.map(function (position) { return Number.isSafeInteger(position) ? names[position] : undefined; });
      if (slugs.every(function (slug) { return typeof slug === "string"; })) group.wards = slugs;
      else delete group.wards;
    });
    return answer;
  }

  // Why: the ward narrows what the answer already holds, so the filter costs no request and the count names every group it hid.
  function awayCodes(answer) {
    var away = new Set();
    answerGroups(answer).forEach(function (group) { if (outside(group)) away.add(group.code); });
    return away;
  }

  function wardNotice(answer) {
    if (!viewWard || !answerGroups(answer).length) return null;
    var away = awayCodes(answer);
    var line = element("p", "search-notice ward-notice");
    line.append("Oddział: ", element("strong", "", wardNames.get(viewWard)), ". ");
    if (!away.size) {
      line.append("Wszystkie grupy są w jego zakresie.");
      return line;
    }
    var count = away.size;
    var groupsWord = plural(count, "grupę", "grupy", "grup");
    line.append(showOutside ? "Pokazuję też " + count + " " + groupsWord + " spoza jego zakresu, oznaczone „poza oddziałem”. " : "Ukryto " + count + " " + groupsWord + " spoza jego zakresu. ");
    var toggle = element("button", "button button-quiet ward-toggle", showOutside ? "Tylko mój oddział" : "Pokaż wszystkie");
    toggle.type = "button";
    toggle.addEventListener("click", function () {
      showOutside = !showOutside;
      rerenderJgp();
      announceWard();
      savePlace();
    });
    line.append(toggle);
    return line;
  }

  // Why: the fragment never leaves the browser, so a shared link carries the search without a URL query the server would see.
  function readFragment() {
    var raw = window.location.hash.slice(1);
    if (!raw || raw.length > MAX_FRAGMENT) return null;
    var params = new URLSearchParams(raw);
    var query = params.get("q");
    if (query === null || !normalize(query)) return null;
    var systems = null;
    var listed = params.get("zrodla");
    if (listed !== null) {
      var picked = listed.split(",").map(function (name) { return FRAGMENT_SYSTEMS.get(name); });
      if (picked.every(Boolean)) systems = ORDER.filter(function (system) { return picked.indexOf(system) >= 0; });
    }
    var ward = params.get("oddzial");
    return { query: query, systems: systems, ward: ward && wardNames.has(ward) ? ward : "" };
  }

  function fragmentFor(query, systems, ward) {
    var names = [];
    FRAGMENT_SYSTEMS.forEach(function (system, name) { if (systems.indexOf(system) >= 0) names.push(name); });
    var params = new URLSearchParams();
    params.set("q", query);
    params.set("zrodla", names.join(","));
    if (ward) params.set("oddzial", ward);
    return "#" + params.toString();
  }

  // Why: one history entry per searched query; a changed filter or ward replaces it, so Back steps through searches, not settings.
  function recordSearch(query, systems, mode) {
    if (mode === "none") return;
    var next = fragmentFor(query, systems, viewWard);
    if (next === window.location.hash) return;
    var current = readFragment();
    var url = window.location.pathname + next;
    if (mode === "push" && !(current && normalize(current.query) === query)) window.history.pushState(null, "", url);
    else window.history.replaceState(null, "", url);
  }

  function showFragment(state) {
    viewSystems = state && state.systems;
    viewWard = state ? state.ward : storedWard;
    syncWard();
    if (input.disabled && !state) { pendingFragment = null; return; }
    if (input.disabled) { input.value = state.query; pendingFragment = state; return; }
    applyPreference();
    if (state) {
      input.value = state.query;
      runSearch("none");
      return;
    }
    if (searchController) searchController.abort();
    closeSuggestions();
    input.value = "";
    groups.replaceChildren();
    results.hidden = true;
    start.hidden = false;
    hero.classList.remove("is-compact");
    form.classList.remove("has-results");
    jgpGroup = null;
  }

  // Why: a ward change keeps the shown search in the address, so a copied link still reproduces what is on screen.
  function wardChanged() {
    if (groups.childElementCount && searchedQuery) recordSearch(searchedQuery, selectedSystems(), "replace");
  }

  // Why: a ward change rewrites the JGP card away from the picker's focus, so a polite status says what changed.
  function announceWard() {
    if (!jgpGroup || !jgpGroup.answer || !jgpGroup.section.isConnected) return;
    if (!answerGroups(jgpGroup.answer).length) {
      wardStatus.textContent = "";
      return;
    }
    var count = awayCodes(jgpGroup.answer).size;
    var groupsWord = plural(count, "grupę", "grupy", "grup");
    if (!viewWard) wardStatus.textContent = "Pokazuję grupy wszystkich oddziałów.";
    else if (!count) wardStatus.textContent = "Oddział " + wardNames.get(viewWard) + ": wszystkie grupy są w jego zakresie.";
    else if (showOutside) wardStatus.textContent = "Oddział " + wardNames.get(viewWard) + ": pokazuję też " + count + " " + groupsWord + " spoza jego zakresu.";
    else wardStatus.textContent = "Oddział " + wardNames.get(viewWard) + ": ukryto " + count + " " + groupsWord + ".";
  }

  function rerenderJgp() {
    if (!jgpGroup || !jgpGroup.answer || !jgpGroup.section.isConnected) return;
    var focused = document.activeElement && document.activeElement.classList.contains("ward-toggle");
    fillGroup(jgpGroup, "jgp", searchedQuery, jgpGroup.answer, jgpGroup.limit);
    var toggle = jgpGroup.ward.querySelector(".ward-toggle");
    if (focused && toggle) toggle.focus();
  }

  function groupLine(group) {
    var item = element("li");
    var link = element("a", "procedure-group");
    link.href = group.href;
    link.append(element("span", "code-chip", group.code), element("span", "procedure-group-name", normalize(group.label || "")));
    var value = points(group.hospitalization_hundredths);
    link.append(value ? element("span", "points", value) : element("span", "points is-missing", "bez punktów"));
    if (group.under_18) link.append(underAge());
    if (outside(group)) link.append(outsideBadge());
    item.append(link);
    return item;
  }

  // Why: a native disclosure unfolds in place and stays findable while closed.
  function restFold(label, others, allText, href, key) {
    var more = element("details", "procedure-more");
    more.id = "fold-" + key;
    more.addEventListener("toggle", savePlace);
    var summary = element("summary");
    var chevron = element("span", "chevron");
    chevron.setAttribute("aria-hidden", "true");
    summary.append(chevron, element("span", "", label));
    more.append(summary);
    if (others.childElementCount) more.append(others);
    if (allText) {
      var all = element("a", "procedure-all", allText);
      all.href = href;
      more.append(all);
    }
    return more;
  }

  function preview(count) {
    return count <= GROUP_PREVIEW + 1 ? count : GROUP_PREVIEW;
  }

  // Why: groups past the answer's cap are not in hand, so they count as the rest whatever their ward and the code page lists them.
  function groupNodes(answered, total, code, href, key) {
    var listed = answered.filter(function (group) { return !hidden(group); });
    var beyond = Math.max(0, total - answered.length);
    var shown = preview(listed.length);
    var nodes = [];
    if (shown) {
      var first = element("ul", "procedure-groups");
      first.setAttribute("aria-label", "Grupy JGP procedury " + code);
      listed.slice(0, shown).forEach(function (group) { first.append(groupLine(group)); });
      nodes.push(first);
    }
    if (shown < listed.length || beyond > 0) {
      var rest = listed.length + beyond - shown;
      var others = element("ul", "procedure-groups");
      others.setAttribute("aria-label", "Pozostałe grupy JGP procedury " + code);
      listed.slice(shown).forEach(function (group) { others.append(groupLine(group)); });
      nodes.push(restFold("Pozostałe " + rest + " " + plural(rest, "grupa", "grupy", "grup"), others, beyond > 0 ? "Wszystkie " + total + " " + plural(total, "grupa", "grupy", "grup") + " na stronie procedury" : "", href, "groups-" + key));
    }
    return nodes;
  }

  function childLine(child, serviceDate, parent) {
    var entry = element("li");
    var target = element("a", "procedure-child");
    target.href = dictionaryHref("icd9-pl", child.code) + "/jgp/" + encodeURIComponent(serviceDate);
    target.append(element("span", "code-chip", child.code), element("span", "procedure-group-name", normalize(child.label || "")));
    entry.append(target);
    if (Array.isArray(child.groups) && child.groups.length) {
      var total = Number.isSafeInteger(child.group_count) ? child.group_count : child.groups.length;
      var nodes = groupNodes(child.groups, total, child.code, target.href, parent + "-" + child.code);
      if (!nodes.length) entry.append(element("p", "procedure-note", "Żadna z grup tego kodu nie jest w zakresie oddziału."));
      nodes.forEach(function (node) { entry.append(node); });
    }
    return entry;
  }

  // Why: a code on no list is greyed and leads to the listed codes below it in one step.
  function unlistedRow(item, procedure, serviceDate, href) {
    item.classList.add("is-unlisted");
    var children = Array.isArray(procedure.billable_children) ? procedure.billable_children : [];
    var count = Number.isSafeInteger(procedure.billable_child_count) ? procedure.billable_child_count : children.length;
    if (!children.length) {
      item.append(element("p", "procedure-note", "Brak na listach procedur grup JGP na " + plDate(serviceDate) + "."));
      return item;
    }
    var typed = procedure.match_type === "exact_code" && children.some(function (child) { return Array.isArray(child.groups) && child.groups.length; });
    item.append(element("p", "procedure-note", typed ? "Kod " + procedure.code + " nie ma własnych grup. Grupy kodów szczegółowych:" : "Tego kodu nie ma na listach procedur grup JGP na " + plDate(serviceDate) + ". Na listach są kody szczegółowe:"));
    var shown = preview(children.length);
    var below = element("ul", "procedure-groups procedure-children");
    below.setAttribute("aria-label", "Kody szczegółowe procedury " + procedure.code);
    children.slice(0, shown).forEach(function (child) { below.append(childLine(child, serviceDate, procedure.code)); });
    item.append(below);
    if (shown < children.length || count > children.length) {
      var rest = count - shown;
      var others = element("ul", "procedure-groups procedure-children");
      others.setAttribute("aria-label", "Pozostałe kody szczegółowe procedury " + procedure.code);
      children.slice(shown).forEach(function (child) { others.append(childLine(child, serviceDate, procedure.code)); });
      item.append(restFold("Pozostałe " + rest + " " + plural(rest, "kod szczegółowy", "kody szczegółowe", "kodów szczegółowych"), others, count > children.length ? "Wszystkie kody szczegółowe (" + count + ") na stronie procedury" : "", href, "children-" + procedure.code));
    }
    return item;
  }

  function procedureRow(procedure, serviceDate) {
    var item = element("li", "procedure");
    var link = element("a", "result");
    link.href = dictionaryHref("icd9-pl", procedure.code) + "/jgp/" + encodeURIComponent(serviceDate);
    link.append(element("span", "code-chip", procedure.code), element("span", "result-label", normalize(procedure.label || "")));
    item.append(link);
    var listed = Array.isArray(procedure.groups) ? procedure.groups : [];
    var total = Number.isSafeInteger(procedure.group_count) ? procedure.group_count : listed.length;
    if (!listed.length) return unlistedRow(item, procedure, serviceDate, link.href);
    var nodes = groupNodes(listed, total, procedure.code, link.href, procedure.code);
    if (!nodes.length) return null;
    nodes.forEach(function (node) { item.append(node); });
    return item;
  }

  function renderProcedures(answer, node) {
    var found = answer.procedures;
    node.replaceChildren();
    if (!found || found.status !== "ok" || !Array.isArray(found.results) || !found.results.length) {
      node.hidden = true;
      return;
    }
    var heading = element("h3", "procedure-title", "Procedury (ICD-9) i ich grupy JGP");
    heading.id = "procedures-jgp";
    var listNode = element("ul", "result-list procedure-list");
    listNode.setAttribute("aria-labelledby", heading.id);
    var hasGroups = function (procedure) { return Array.isArray(procedure.groups) && procedure.groups.length > 0; };
    found.results.filter(hasGroups).concat(found.results.filter(function (procedure) { return !hasGroups(procedure); }))
      .forEach(function (procedure) {
        var row = procedureRow(procedure, answer.service_date);
        if (row) listNode.append(row);
      });
    node.append(heading, listNode.childElementCount ? listNode : element("p", "group-message", "Żadna z tych procedur nie ma grup w zakresie oddziału."));
    node.hidden = false;
  }

  // Why: the card leads with the groups the best procedures reach; groups only stray words reach fold behind them, and a ward also takes its groups from the procedure rows the answer holds.
  function cardGroups(answer) {
    var lead = [];
    var tail = [];
    answer.results.forEach(function (hit) { if (!hidden(hit)) (hit.secondary === true ? tail : lead).push(hit); });
    if (viewWard) {
      var seen = new Set(answer.results.map(function (hit) { return hit.code; }));
      answerGroups(answer).slice(answer.results.length).forEach(function (group) {
        if (seen.has(group.code) || outside(group)) return;
        seen.add(group.code);
        lead.push(group);
      });
    }
    return lead.length ? { lead: lead, tail: tail } : { lead: tail, tail: [] };
  }

  function renderHits(system, answer, listNode) {
    listNode.replaceChildren();
    var card = system === "jgp" ? cardGroups(answer) : { lead: answer.results, tail: [] };
    if (!card.lead.length) listNode.append(element("li", "group-message", "Żadna z tych grup nie jest w zakresie oddziału."));
    card.lead.forEach(function (hit) { listNode.append(hitItem(system, hit)); });
    if (card.tail.length) {
      var others = element("ul", "result-list");
      others.setAttribute("aria-label", "Grupy dopasowane słabiej");
      card.tail.forEach(function (hit) { others.append(hitItem(system, hit)); });
      var fold = element("li", "result-fold");
      fold.append(restFold("Słabiej dopasowane: " + card.tail.length + " " + plural(card.tail.length, "grupa", "grupy", "grup"), others, "", "", system + "-tail"));
      listNode.append(fold);
    }
  }

  function hitItem(system, hit) {
    var item = element("li");
    var link = element("a", "result");
    link.href = system === "jgp" ? hit.href : dictionaryHref(system, hit.code) + (hit.jgp_membership && hit.jgp_membership.service_date ? "/jgp/" + encodeURIComponent(hit.jgp_membership.service_date) : "");
    link.append(element("span", "code-chip", hit.code || "-"), element("span", "result-label", normalize(hit.label || "")));
    var matched = normalize((hit.match && hit.match.text) || "");
    if (matched && matched.toLowerCase() !== normalize(hit.label || "").toLowerCase()) {
      link.append(element("span", "result-why", "Pasuje do: „" + matched + "”"));
    }
    var badge = badgeFor(hit, system);
    var meta = element("span", "result-meta");
    if (system === "jgp") {
      if (points(hit.hospitalization_hundredths)) meta.append(element("span", "points", points(hit.hospitalization_hundredths)));
      if (hit.under_18) meta.append(underAge());
      if (outside(hit)) meta.append(outsideBadge());
      var catalog = element("span", "badge badge-muted", "katalog " + hit.catalog);
      catalog.title = "Katalog grup z załącznika nr " + hit.catalog + " do zarządzenia Prezesa NFZ";
      meta.append(catalog, element("span", "", hit.act_number));
    }
    if (hit.jgp_membership && hit.jgp_membership.group_count) {
      var membership = element("span", "badge badge-muted", "występuje w " + hit.jgp_membership.group_count + " " + plural(hit.jgp_membership.group_count, "grupie", "grupach", "grupach") + " JGP");
      membership.title = "Obecność na jawnych listach załącznika 9 na " + plDate(hit.jgp_membership.service_date) + "; nie oznacza kwalifikacji ani typowego leczenia";
      meta.append(membership);
    }
    if (badge) {
      meta.append(badge);
    }
    if (meta.childNodes.length) link.append(meta);
    item.append(link);
    return item;
  }

  function groupSection(system) {
    var section = element("section", "result-group");
    section.setAttribute("aria-labelledby", "group-" + system);
    var heading = element("h2", "result-group-head");
    var toggle = element("button", "result-toggle");
    toggle.type = "button";
    toggle.setAttribute("aria-expanded", "true");
    toggle.setAttribute("aria-controls", "results-" + system);
    var title = element("span", "result-title", SYSTEMS[system].group);
    title.id = "group-" + system;
    var count = element("span", "result-count", "Szukam…");
    var chevron = element("span", "chevron");
    chevron.setAttribute("aria-hidden", "true");
    toggle.append(title, count, chevron);
    heading.append(toggle);
    var notes = element("div", "result-notes");
    notes.hidden = true;
    var body = element("ul", "result-list");
    var ward = element("div", "result-ward");
    ward.hidden = true;
    var extra = element("div", "procedure-block");
    extra.hidden = true;
    var foot = element("div", "result-group-foot");
    foot.hidden = true;
    var content = element("div");
    content.id = "results-" + system;
    content.append(notes, body, ward, extra, foot);
    // Sections fold from their headers, so a long list never hides the next one.
    function show(open) {
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      content.hidden = !open;
    }
    toggle.addEventListener("click", function () { show(toggle.getAttribute("aria-expanded") !== "true"); });
    section.append(heading, content);
    return { section: section, title: title, count: count, notes: notes, body: body, ward: ward, extra: extra, foot: foot, show: show };
  }

  function handOff(system, query) {
    try { window.sessionStorage.setItem(HANDOFF_KEY, JSON.stringify({ system: system, query: query })); } catch (error) { /* The dictionary still opens. */ }
    window.location.assign(SYSTEMS[system].path);
  }

  function fillNotes(group, system, answer) {
    group.notes.replaceChildren();
    var related = relatedNotice(answer.spelling);
    if (related) group.notes.append(related);
    if (system === "jgp" && answer.groups_withheld === "likely_non_hospital") {
      group.notes.append(element("p", "search-notice", "Ta nazwa wygląda na konsultację, badanie obrazowe lub laboratoryjne, które zwykle nie otwierają grupy szpitalnej, więc nie podpowiadamy grup z procedur."));
    }
    if (system === "jgp" && answer.name_ranking === "limit_reached") {
      group.notes.append(element("p", "search-notice", "Dopasowanie nazwy przekroczyło limit czasu. Pokazujemy tylko grupy, których nazwa zawiera wszystkie wpisane słowa."));
    }
    group.notes.hidden = group.notes.childElementCount === 0;
  }

  function fillGroup(group, system, query, answer, limit) {
    var shown = answer.results.length;
    group.answer = answer;
    group.limit = limit;
    var card = system === "jgp" ? cardGroups(answer) : null;
    var visible = card ? card.lead.length + card.tail.length : shown;
    var away = system === "jgp" && !showOutside ? awayCodes(answer).size : 0;
    var hiddenText = away ? away + " " + plural(away, "ukryta", "ukryte", "ukrytych") : "";
    group.body.hidden = false;
    group.foot.replaceChildren();
    fillNotes(group, system, answer);
    var notice = system === "jgp" ? wardNotice(answer) : null;
    group.ward.replaceChildren();
    if (notice) group.ward.append(notice);
    group.ward.hidden = !notice;
    if (group.section.isConnected) {
      spellings.set(system, answer.spelling);
      showSpelling();
    }
    if (system === "jgp") renderProcedures(answer, group.extra);
    if (system === "jgp") {
      group.title.textContent = SYSTEMS[system].group + " - stan na " + plDate(answer.service_date);
      var advanced = element("a", "button button-quiet", "Otwórz katalog JGP");
      advanced.href = "/jgp/" + encodeURIComponent(answer.service_date);
      group.foot.append(advanced);
      if (answer.points_label) group.foot.append(element("p", "group-message", "Punkty: " + answer.points_label + "."));
      if (answer.ruleset && answer.ruleset.service_date_after_knowledge) {
        group.foot.append(element("p", "group-message", "Dane JGP uwzględniają zarządzenia NFZ sprawdzone do " + plDate(answer.ruleset.knowledge_as_of) + "; późniejsze mogą je zmienić."));
      }
    }
    if (shown === 0 && !group.extra.hidden) {
      // Why: when procedure rows answer the query, an empty group list would only contradict them.
      group.count.textContent = hiddenText;
      group.body.replaceChildren();
      group.body.hidden = true;
      group.foot.hidden = group.foot.childElementCount === 0;
      return;
    }
    if (shown === 0) {
      group.count.textContent = "0 wyników";
      group.body.replaceChildren(element("li", "group-message", answer.status === "not_covered" ? "Brak katalogu JGP obejmującego ten dzień." : SYSTEMS[system].empty));
      if (Array.isArray(answer.suggestions) && answer.suggestions.length) {
        group.foot.append(element("span", "did-you-mean", "Czy chodziło o:"));
        answer.suggestions.slice(0, 3).forEach(function (suggestion) {
          var text = typeof suggestion === "string" ? suggestion : suggestion && suggestion.text;
          if (!text) return;
          var button = element("button", "button button-quiet", text);
          button.type = "button";
          button.addEventListener("click", function () { input.value = text; runSearch("push"); });
          group.foot.append(button);
        });
        group.foot.hidden = group.foot.childElementCount <= 1;
      } else {
        group.foot.hidden = group.foot.childElementCount === 0;
      }
      return;
    }
    renderHits(system, answer, group.body);
    var datedMembership = answer.results.find(function (hit) { return hit.jgp_membership && hit.jgp_membership.group_count; });
    if (datedMembership) group.foot.append(element("p", "group-message", "Obecność na listach załącznika 9 na " + plDate(datedMembership.jgp_membership.service_date) + ". Nie oznacza typowego leczenia ani kwalifikacji hospitalizacji."));
    // Why: the hidden count rides on the card's count line, so the ward adds no row above the first group.
    group.count.textContent = (answer.truncated
      ? visible + " " + plural(visible, "najlepsze dopasowanie", "najlepsze dopasowania", "najlepszych dopasowań")
      : visible + " " + plural(visible, "wynik", "wyniki", "wyników")) + (hiddenText ? " · " + hiddenText : "");
    if (answer.truncated && limit < MAX_RESULTS) {
      var more = element("button", "button button-quiet", "Pokaż więcej");
      more.type = "button";
      more.addEventListener("click", function () {
        more.disabled = true;
        lookup(system, query, MAX_RESULTS).then(function (next) {
          raised.add(system);
          fillGroup(group, system, query, next, MAX_RESULTS);
          savePlace();
        }).catch(function (error) {
          more.disabled = false;
          var previous = group.foot.querySelector(".is-error");
          if (previous) previous.remove();
          group.foot.prepend(element("p", "group-message is-error", failureMessage(error.code)));
          group.show(true);
        });
      });
      group.foot.append(more);
    }
    if (answer.truncated && system !== "jgp") {
      var open = element("button", "button button-quiet", "Szukaj w pełnym słowniku " + SYSTEMS[system].name);
      open.type = "button";
      open.addEventListener("click", function () { handOff(system, query); });
      group.foot.append(open);
    }
    group.foot.hidden = group.foot.childElementCount === 0;
  }

  function failGroup(group, system, query, code) {
    group.count.textContent = "";
    // An error and its retry must not stay inside a section folded meanwhile.
    group.show(true);
    group.body.hidden = false;
    group.body.replaceChildren(element("li", "group-message is-error", failureMessage(code)));
    group.notes.replaceChildren();
    group.notes.hidden = true;
    group.ward.replaceChildren();
    group.ward.hidden = true;
    group.extra.replaceChildren();
    group.extra.hidden = true;
    group.foot.replaceChildren();
    var retry = element("button", "button button-quiet", "Spróbuj ponownie");
    retry.type = "button";
    retry.addEventListener("click", function () { loadGroup(group, system, query).catch(function () { /* Replaced search. */ }); });
    group.foot.append(retry);
    group.foot.hidden = false;
  }

  function loadGroup(group, system, query) {
    var limit = raised.has(system) ? MAX_RESULTS : FIRST_PAGE;
    group.count.textContent = "Szukam…";
    group.answer = null;
    var signal = searchController ? searchController.signal : undefined;
    group.section.setAttribute("aria-busy", "true");
    group.section.dataset.system = system;
    group.section.dataset.searchState = "pending";
    group.body.hidden = false;
    group.body.replaceChildren();
    group.notes.replaceChildren();
    group.notes.hidden = true;
    group.ward.replaceChildren();
    group.ward.hidden = true;
    group.extra.replaceChildren();
    group.extra.hidden = true;
    group.foot.hidden = true;
    var waiting = window.setTimeout(function () {
      if (!signal || !signal.aborted) group.count.textContent = "Wciąż szukam. Przygotowanie wyników trwa dłużej niż zwykle…";
    }, 500);
    return lookup(system, query, limit, signal, { onRetry: function () {
      window.clearTimeout(waiting);
      if (!signal || !signal.aborted) group.count.textContent = "Serwis jest zajęty. Ponawiam za chwilę…";
    } }).then(function (answer) {
      if (signal && signal.aborted) throw new DOMException("Aborted", "AbortError");
      fillGroup(group, system, query, answer, limit);
      group.section.dataset.searchState = answer.status === "not_covered" ? "uncovered" : "ready";
      group.section.dataset.resultCount = String(answer.results.length);
      return answer.results.length;
    }).catch(function (error) {
      if (error.name === "AbortError") throw error;
      failGroup(group, system, query, error.code);
      group.section.dataset.searchState = "failed";
      return null;
    }).finally(function () {
      window.clearTimeout(waiting);
      group.section.setAttribute("aria-busy", "false");
      if (!signal || !signal.aborted) summarizeResults();
    });
  }

  // Why: groups and points lead for a name and a digit-led code; no ICD-10 code starts with a digit but ICD-11 codes (1A00) can, so ICD-11 keeps its selected place before ICD-10.
  function sectionOrder(query, systems) {
    var code = CODE_QUERY.test(query.toLowerCase());
    var digits = code && /^[0-9]/.test(query);
    var lead = !code ? ["jgp"] : digits ? ["jgp", "icd9-pl"] : [];
    var last = digits ? ["icd10-pl"] : [];
    function picked(system) { return systems.indexOf(system) >= 0; }
    return lead.filter(picked)
      .concat(systems.filter(function (system) { return lead.indexOf(system) < 0 && last.indexOf(system) < 0; }))
      .concat(last.filter(picked));
  }

  function emptySection(section) {
    var finished = section.dataset.searchState === "ready" || section.dataset.searchState === "uncovered";
    return finished && section.dataset.resultCount === "0" && !section.querySelector(".procedure-block:not([hidden])");
  }

  // Why: an empty card is dropped only when it holds no notice and no "Czy chodziło o".
  function silentSection(section) {
    return emptySection(section) && !section.querySelector(".result-notes:not([hidden]), .did-you-mean");
  }

  // Why: for a typed code empty sections follow the answers, moved once when the last section settles so arrival order never decides.
  function settleOrder(sections) {
    if (!searchedCode) return;
    var lastFilled = -1;
    sections.forEach(function (section, index) { if (!emptySection(section)) lastFilled = index; });
    if (lastFilled < 0) return;
    var anchor = sections[lastFilled + 1] || null;
    sections.slice(0, lastFilled).filter(emptySection).forEach(function (section) { groups.insertBefore(section, anchor); });
  }

  function summarizeResults() {
    var sections = Array.from(groups.children);
    if (sections.some(function (section) { return section.dataset.searchState === "pending"; })) return;
    settleOrder(sections);
    var failures = sections.filter(function (section) { return section.dataset.searchState === "failed"; }).length;
    if (failures) {
      statusNote = { text: failures === sections.length ? "Nie udało się zakończyć wyszukiwania. Powody i przyciski ponowienia znajdziesz poniżej." : "Część słowników nie odpowiedziała. Dostępne wyniki i opcje ponowienia znajdziesz poniżej.", important: true };
    } else if (sections.some(function (section) { return section.dataset.searchState === "uncovered"; })) {
      statusNote = { text: "Nie wszystkie katalogi obejmują wybrany dzień. Szczegóły znajdziesz poniżej.", important: true };
    } else {
      nothingFound = sections.every(emptySection);
      if (nothingFound) sections.filter(silentSection).forEach(function (section) { section.hidden = true; });
      statusNote = nothingFound ? { text: "Nic nie znaleziono dla „" + searchedQuery + "”.", important: true } : { text: "Kliknij pozycję, aby zobaczyć jej opis i miejsce w słowniku.", important: false };
    }
    renderStatus();
    var place = restoring;
    // Why: a late web font changes line heights, so the scroll returns once fonts have settled.
    if (place) document.fonts.ready.then(function () { if (restoring === place) applyPlace(place); });
  }

  // Why: Back and reload render the search again after a fetch, so the scroll and open folds ride in the history entry and return once it settles.
  function savePlace() {
    if (restoring || results.hidden || !searchedQuery || !groups.childElementCount) return;
    var open = Array.from(groups.querySelectorAll("details[open][id]")).map(function (node) { return node.id; });
    var focused = document.activeElement, focus = focused && focused.tagName === "A" && groups.contains(focused) ? focused.getAttribute("href") : null;
    window.history.replaceState({ place: { query: searchedQuery, y: Math.round(window.scrollY), open: open, outside: showOutside, raised: Array.from(raised), focus: focus, compact: hero.classList.contains("is-compact") } }, "", window.location.href);
  }

  function placeFor(query) {
    var state = window.history.state;
    var place = state && typeof state === "object" ? state.place : null;
    if (!place || typeof place !== "object" || place.query !== query || !Number.isFinite(place.y) || !Array.isArray(place.open) || !Array.isArray(place.raised)) return null;
    return {
      y: Math.max(0, place.y),
      open: place.open.slice(0, MAX_PLACE_FOLDS).filter(function (id) { return typeof id === "string"; }),
      outside: place.outside === true,
      raised: place.raised.slice(0, ORDER.length).filter(function (system) { return ORDER.indexOf(system) >= 0; }),
      focus: typeof place.focus === "string" ? place.focus : null,
      compact: place.compact !== false,
    };
  }

  function applyPlace(place) {
    restoring = null;
    results.classList.add("is-restoring");
    place.open.forEach(function (id) {
      var node = document.getElementById(id);
      if (node && node.tagName === "DETAILS" && groups.contains(node)) node.open = true;
    });
    window.scrollTo(0, place.y);
    var link = place.focus === null ? null : Array.from(groups.querySelectorAll("a[href]")).filter(function (node) { return node.getAttribute("href") === place.focus; })[0];
    if (link) link.focus({ preventScroll: true });
    window.requestAnimationFrame(function () { results.classList.remove("is-restoring"); });
  }

  function dropPlace() { restoring = null; }

  function runSearch(mode) {
    window.clearTimeout(suggestTimer);
    if (suggestController) suggestController.abort();
    closeSuggestions();
    var query = normalize(input.value);
    var problem = validate(query);
    var systems = selectedSystems();
    if (mode === "push") savePlace();
    var place = mode === "none" ? placeFor(query) : null;
    if (searchController) searchController.abort();
    results.hidden = false;
    form.classList.add("has-results");
    statusLine.classList.remove("is-error");
    spellings = new Map();
    searchedQuery = query;
    showOutside = place ? place.outside : false;
    raised = new Set(place ? place.raised : []);
    restoring = place;
    jgpGroup = null;
    nothingFound = false;
    statusNote = { text: "", important: false };
    showSpelling();
    if (problem || !systems.length) {
      groups.replaceChildren();
      statusNote = { text: problem || "Zaznacz co najmniej jeden słownik.", important: true };
      renderStatus();
      statusLine.classList.add("is-error");
      input.focus();
      return;
    }
    recordSearch(query, systems, mode);
    searchController = new AbortController();
    start.hidden = true;
    groups.replaceChildren();
    searchedCode = CODE_QUERY.test(query.toLowerCase());
    systems = sectionOrder(query, systems);
    statusNote = { text: "Szukam w: " + systems.map(function (system) { return SYSTEMS[system].name; }).join(", ") + ".", important: false };
    renderStatus();
    Promise.all(systems.map(function (system) {
      var group = groupSection(system);
      if (system === "jgp") jgpGroup = group;
      groups.append(group.section);
      return loadGroup(group, system, query);
    })).catch(function () { /* A newer search replaced this one. */ });
  }

  function setUnavailable(message) {
    help.textContent = message;
    help.classList.add("is-unavailable");
    input.disabled = true;
    submit.disabled = true;
  }

  input.addEventListener("input", function () {
    if (suggestController) suggestController.abort();
    window.clearTimeout(suggestTimer);
    suggestTimer = window.setTimeout(suggest, SUGGEST_DELAY_MS);
  });
  input.addEventListener("keydown", function (event) {
    if (event.key === "ArrowDown" && options.length) {
      event.preventDefault();
      highlight((active + 1) % options.length);
    } else if (event.key === "ArrowUp" && options.length) {
      event.preventDefault();
      highlight(active <= 0 ? options.length - 1 : active - 1);
    } else if (event.key === "Escape") {
      event.preventDefault();
      closeSuggestions();
    } else if (event.key === "Enter" && active >= 0 && options[active]) {
      event.preventDefault();
      openOption(options[active]);
    }
  });
  input.addEventListener("blur", function () { window.setTimeout(closeSuggestions, 120); });
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    window.clearTimeout(suggestTimer);
    if (suggestController) suggestController.abort();
    runSearch("push");
  });
  boxes.forEach(function (box) {
    box.addEventListener("change", function () {
      if (box.disabled) return;
      viewSystems = null;
      preferredSystems = ORDER.filter(function (system) {
        var candidate = boxes.find(function (item) { return item.value === system; });
        return candidate && (candidate.disabled ? preferredSystems.indexOf(system) >= 0 : candidate.checked);
      });
      savePreference();
      syncReset();
      filtersChanged();
    });
  });
  wardSelect.addEventListener("change", function () {
    viewWard = wardNames.has(wardSelect.value) ? wardSelect.value : "";
    showOutside = false;
    saveWard(viewWard);
    syncWard();
    rerenderJgp();
    announceWard();
    wardChanged();
  });
  wardClear.addEventListener("click", function () {
    viewWard = "";
    showOutside = false;
    saveWard("");
    syncWard();
    wardSelect.focus();
    rerenderJgp();
    announceWard();
    wardChanged();
  });
  window.addEventListener("popstate", function () { showFragment(readFragment()); });
  window.addEventListener("pagehide", savePlace);
  // Why: a reload ignores a history write made while the page hides, so the place is also kept once scrolling rests.
  window.addEventListener("scroll", function () {
    window.clearTimeout(placeTimer);
    placeTimer = window.setTimeout(savePlace, PLACE_DELAY_MS);
  }, { passive: true });
  ["wheel", "touchstart", "keydown"].forEach(function (name) { window.addEventListener(name, dropPlace, { passive: true }); });
  window.history.scrollRestoration = "manual";
  filtersToggle.addEventListener("click", function () {
    filtersToggle.setAttribute("aria-expanded", filtersToggle.getAttribute("aria-expanded") === "true" ? "false" : "true");
  });
  resetFilters.addEventListener("click", function () {
    var focused = document.activeElement === resetFilters;
    viewSystems = null;
    preferredSystems = DEFAULT_SYSTEMS.slice();
    applyPreference();
    // The button hides itself; keep keyboard focus on the restored filters.
    var first = boxes.find(function (box) { return !box.disabled; });
    if (focused && first) first.focus();
    var removed = removePreference();
    filtersChanged();
    if (removed) preferenceStatus.textContent = "Przywrócono domyślne filtry i usunięto zapamiętany wybór.";
  });
  document.addEventListener("keydown", function (event) {
    var tag = document.activeElement && document.activeElement.tagName;
    if (event.key === "/" && tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") {
      event.preventDefault();
      input.focus();
    }
  });

  // A first submit must not race the exact release pins required by the API.
  input.disabled = true;
  submit.disabled = true;
  window.MinosRequest("/api/v1/releases")
    .then(function (answer) {
      if (!answer || !Array.isArray(answer.releases)) throw new Error("invalid releases");
      window.MinosShowVersions(answer);
      // The API lists the release in force today first; the grouper takes it too (#235).
      answer.releases.forEach(function (release) {
        if (SYSTEMS[release.system] && !releases[release.system]) releases[release.system] = release;
      });
      if (answer.jgp_search) releases.jgp = { system: "jgp" };
      if (answer.jgp_search && Array.isArray(answer.jgp_wards) && answer.jgp_wards.length) offerWards(answer.jgp_wards);
      applyPreference();
      preferenceInfo.hidden = false;
      resetFilters.disabled = false;
      if (!ORDER.some(function (system) { return releases[system]; })) {
        setUnavailable("Brak słowników dostępnych do wyszukania.");
        return;
      }
      input.disabled = false;
      submit.disabled = false;
      var state = pendingFragment;
      pendingFragment = null;
      if (state) runSearch("none");
    })
    .catch(function () {
      setUnavailable("Nie udało się połączyć z wyszukiwarką. Odśwież stronę za chwilę.");
    });
})();
