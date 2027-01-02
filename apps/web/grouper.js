/* One-screen stateless encounter builder; explicit own sets stay in browser storage and shared links in the # fragment, never patient dates/age or analytics. */
(function () {
  "use strict";
  var CODE = /^(?=.*\d)[A-Z0-9][A-Z0-9.\-]{0,15}$/, PRODUCT = /^\d\.\d{2}\.\d{2}\.\d{7}$/;
  var LIST_MIN_PX = 132, LIST_ROW_PX = 44, LIST_GAP_PX = 8, TIP_GAP_PX = 8, TIP_GRACE_MS = 150;
  var FEW_CODES = 10, MATCHES_SHOWN = 8, BROWSED_CODES = 100, OTHERS_SHOWN = 3, MAX_KNOWN = 50, NEEDED = { ward: "oddział", date: "datę" };
  // Why: Cloudflare counts a whole hospital behind one address together, so a person sends at most 5 cases in 10 s, and a refused page sends nothing until the block of 10 s ends.
  var SETTLE_MS = 500, SPACING_MS = 2200, BLOCK_S = 10, COPIED_MS = 3000, SAID_MS = 5000;
  var form = document.getElementById("group-form"), fields = document.getElementById("group-fields");
  var result = document.getElementById("group-result"), head = document.getElementById("result-head");
  var siteHeader = document.querySelector(".site-header");
  var peekBox = document.getElementById("result-peek"), peekText = document.getElementById("peek-text");
  var answer = document.getElementById("group-answer"), status = document.getElementById("group-status");
  var releases = {}, nextId = 0, touched = new WeakSet();
  var wards = [], secondary = [], procedures = [], products = [], principal = null, declared = [];
  var shownKey = null, wantedKey = null, dueAt = 0, timer = 0, inflight = false, lastStart = -Infinity, blockedUntil = -Infinity, sequence = 0, painted = "needs", focusSymbol = "", addedCode = "", addedNeeds = [];
  var MARK = { met: "✓", not_met: "✗", undetermined: "?" };
  var SPOKEN = { met: "spełniony: ", not_met: "niespełniony: ", undetermined: "nierozstrzygnięty: " };
  var CMP = { lt: "<", le: "≤", gt: ">", ge: "≥" };
  var KINDS = { diagnosis_presence: 1, procedure_presence: 1, procedure_count: 1, patient_age: 1, episode_duration: 1, discharge_mode: 1, all: 1, any: 1 };
  var FACT = { completed_years: "wiek", duration_days: "czas pobytu", discharge_mode: "tryb wypisu" };
  var MODES = { hospitalization: "hospitalizacja", planned: "hospitalizacja planowa", one_day: "leczenie jednego dnia" };
  var hospital = window.MinosHospital, sets = window.MinosSets, ownCoefficients = {}, ownTimer = 0, ownHeard = "";
  var ownSets = [], activeSet = null, renamingId = "", pendingSharedSet = null, setFeedbackTimer = 0, lastSetFeedback = "";
  var verifyGen = 0, verifiedKey = "", verifyTimer = 0, verifyControllers = [], codeCache = new Map();
  var PRODUCT_CLASS = { W: "wyłączony z grupowania (katalog 1w): pominięto procedury z jego okresu", Wpartial: "wyłączony z grupowania (katalog 1w), bez obu dat: procedury z możliwego okresu są nierozstrzygnięte", neutral: "nie wpływa na grupowanie", unknown: "nie ustalono w odczytanych katalogach aktu: wpływ nierozstrzygnięty" };

  function el(tag, text, cls) { var node = document.createElement(tag); if (text !== undefined && text !== null) node.textContent = text; if (cls) node.className = cls; return node; }
  // Why: writing the same text again would drop what the user has selected in it.
  function put(node, text) { if (node.textContent !== text) node.textContent = text; }
  function byId(id) { return document.getElementById(id); }
  function value(id) { return byId(id).value.trim(); }
  function radio(name) { var checked = form.querySelector("input[name='" + name + "']:checked"); return checked ? checked.value : ""; }
  var plural = window.MinosPlural;
  function points(n) { return window.MinosPoints(n) || "nieustalone"; }
  var SHORT_STAY = { same_day_discharge: "wypis w dniu przyjęcia", one_day_stay: "1 dzień", two_day_stay: "2 dni" };
  function declaredText(group) { return group.final_points ? (applied(group).length ? "z potwierdzonymi modyfikatorami" : "bez modyfikatorów") : "punkty bazowe"; }
  // Why: a short stay pays less than the group's full value, so the points say which value they are and name the full one.
  function stayText(group, text) {
    var base = group.base_points;
    if (base.reason !== "short_stay_value" || !Number.isSafeInteger(base.standard_hundredths) || base.standard_hundredths === base.total_hundredths) return text;
    return "krótki pobyt (" + (SHORT_STAY[base.measure] || "skrócony") + "), " + text + "; pełna wartość " + points(base.standard_hundredths);
  }
  function button(parent, text, cls, callback) { var node = el("button", text, cls); node.type = "button"; node.addEventListener("click", callback); parent.append(node); return node; }
  function chip(text, cls) { return el("span", text, "code-chip" + (cls ? " " + cls : "")); }

  // Why: password managers read a search field in a form as a login and cover it with their icon.
  function notLogin(input) { ["data-1p-ignore", "data-bwignore"].forEach(function (name) { input.setAttribute(name, ""); }); input.setAttribute("data-lpignore", "true"); input.setAttribute("data-form-type", "other"); }

  /* Dates are typed as DD.MM.RRRR whatever the browser language; the API receives ISO (datepicker.js). */
  var DATES = window.MinosDates, iso = DATES.iso, isoMonth = DATES.isoMonth, pl = DATES.pl, plMonth = DATES.plMonth, mask = DATES.mask;
  /* One field anatomy everywhere: a label row (label, optional marker, ? tip) above
     the control, then a hint and an error line, so controls in a row start at the same height. */
  function field(parent, title, options) {
    options = options || {};
    var wrap = el("div", undefined, "field"), top = el("div", undefined, "field-label"), label = el("label", title), id = "field-" + (++nextId);
    if (options.optional) { label.append(" "); label.append(el("span", "(opcjonalnie)", "optional")); }
    top.append(label); if (options.tip) top.append(tipButton(options.tip, title));
    var control = el("div", undefined, "control" + (options.control ? " " + options.control : ""));
    var error = el("p", undefined, "field-error"); error.id = id + "-error"; error.hidden = true;
    label.htmlFor = id; wrap.append(top, control, error); parent.append(wrap);
    return { wrap: wrap, label: label, control: control, id: id, error: error };
  }
  function tipButton(text, about) { var b = el("button", "?", "tip"); b.type = "button"; b.dataset.tip = text; b.setAttribute("aria-label", "Wyjaśnienie: " + about); b.setAttribute("aria-expanded", "false"); return b; }
  function calendarButton(kind, label) {
    var NS = "http://www.w3.org/2000/svg", b = el("button", undefined, "picker-button"), svg = document.createElementNS(NS, "svg"), rect = document.createElementNS(NS, "rect"), path = document.createElementNS(NS, "path");
    b.type = "button"; b.dataset.picker = kind; b.title = "Kalendarz (klawisz ↓)"; b.setAttribute("aria-label", label);
    svg.setAttribute("viewBox", "0 0 20 20"); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("focusable", "false");
    [["x", "2.5"], ["y", "4"], ["width", "15"], ["height", "13.5"], ["rx", "2"]].forEach(function (a) { rect.setAttribute(a[0], a[1]); });
    path.setAttribute("d", "M2.5 8h15M6.5 2v4M13.5 2v4");
    [rect, path].forEach(function (shape) { shape.setAttribute("fill", "none"); shape.setAttribute("stroke", "currentColor"); shape.setAttribute("stroke-width", "1.6"); shape.setAttribute("stroke-linecap", "round"); });
    svg.append(rect, path); b.append(svg); return b;
  }
  function dateField(parent, title, optional) {
    var f = field(parent, title, { optional: optional, control: "control-picker" }), input = el("input");
    input.type = "text"; input.className = "date-pl"; input.inputMode = "numeric"; input.maxLength = 10; input.placeholder = "DD.MM.RRRR"; input.autocomplete = "off"; input.required = !optional; input.id = f.id;
    f.control.append(input, calendarButton("date", title + ": wybierz z kalendarza")); return input;
  }

  var tooltip = byId("tooltip"), tipOwner = null, tipPinned = false, tipTimer = 0;
  function showTip(owner, pinned) {
    if (tipOwner && tipOwner !== owner) hideTip(true);
    tipOwner = owner; tipPinned = tipPinned || !!pinned; tooltip.textContent = owner.dataset.tip; tooltip.hidden = false;
    owner.setAttribute("aria-describedby", "tooltip"); owner.setAttribute("aria-expanded", "true");
    var r = owner.getBoundingClientRect(), width = Math.min(320, document.documentElement.clientWidth - 32);
    tooltip.style.width = width + "px";
    tooltip.style.left = Math.max(16, Math.min(r.left + r.width / 2 - width / 2, document.documentElement.clientWidth - width - 16)) + window.scrollX + "px";
    var ceiling = siteHeader ? Math.max(0, siteHeader.getBoundingClientRect().bottom) : 0, above = r.top - TIP_GAP_PX - tooltip.offsetHeight >= ceiling;
    tooltip.classList.toggle("is-above", above);
    tooltip.style.top = (above ? r.top - TIP_GAP_PX - tooltip.offsetHeight : r.bottom + TIP_GAP_PX) + window.scrollY + "px";
  }
  function hideTip(force) {
    if (!tipOwner || (tipPinned && !force)) return;
    clearTimeout(tipTimer);
    tipOwner.removeAttribute("aria-describedby"); tipOwner.setAttribute("aria-expanded", "false"); tipOwner = null; tipPinned = false; tooltip.hidden = true;
  }
  document.addEventListener("click", function (event) {
    var tip = event.target.closest && event.target.closest(".tip");
    if (tip) { if (tipOwner === tip && tipPinned) hideTip(true); else showTip(tip, true); return; }
    if (!event.target.closest || !event.target.closest(".tooltip")) hideTip(true);
  });
  document.addEventListener("mouseover", function (event) {
    var over = event.target.closest && event.target.closest(".tip, .tooltip");
    if (over) clearTimeout(tipTimer);
    if (over && over.classList.contains("tip") && !tipPinned) showTip(over, false);
  });
  document.addEventListener("mouseout", function (event) {
    var from = event.target.closest && event.target.closest(".tip, .tooltip"), to = event.relatedTarget;
    if (from && !(to && to.closest && (to.closest(".tooltip") || to.closest(".tip") === tipOwner))) { clearTimeout(tipTimer); tipTimer = setTimeout(function () { hideTip(false); }, TIP_GRACE_MS); }
  });
  document.addEventListener("keydown", function (event) { if (event.key === "Escape" && tipOwner) hideTip(true); });
  document.addEventListener("focusout", function (event) { if (event.target.classList && event.target.classList.contains("tip")) hideTip(true); });

  var calendar = DATES.attach({ beforeOpen: function () { hideTip(true); }, fallback: function () { return iso(value("discharged")) || iso(value("admitted")); } });

  function serviceDate() { return radio("service-mode") === "discharge" ? iso(value("discharged")) : iso(value("service-date")); }
  function reportingMonth() { var d = iso(value("discharged")); return radio("month-mode") === "discharge" ? (d ? d.slice(0, 7) : "") : isoMonth(value("reporting-month")); }
  function dischargeMode() { var s = byId("discharge-select").value; return s === "other" ? value("discharge-mode") : s; }
  function syncChoices() {
    var d = iso(value("discharged"));
    byId("service-discharge-label").textContent = d ? "Dzień wypisu (" + pl(d) + ")" : "Dzień wypisu";
    byId("month-discharge-label").textContent = d ? "Miesiąc wypisu (" + plMonth(d) + ")" : "Miesiąc wypisu";
    byId("service-date").parentElement.hidden = radio("service-mode") !== "other";
    byId("reporting-month").parentElement.hidden = radio("month-mode") !== "other";
    byId("discharge-other").hidden = byId("discharge-select").value !== "other";
    var chosen = byId("discharge-select").selectedOptions[0], full = chosen && chosen.dataset.full;
    byId("discharge-full").hidden = !full; byId("discharge-full").textContent = full ? chosen.value + ": " + full : "";
    byId("product-list").hidden = radio("product-report") !== "present";
    var admitted = iso(value("admitted")), days = admitted && d && d >= admitted ? Math.round((Date.parse(d) - Date.parse(admitted)) / 86400000) : null;
    byId("stay-length").textContent = days === null ? "" : "Pobyt: " + days + " " + plural(days, "dzień", "dni", "dni") + (days === 0 ? " (przyjęcie i wypis tego samego dnia)" : "");
    var report = { empty: "raport bez produktów", present: "raport z produktami", unknown: "raport niepełny" }[radio("product-report")];
    var mode = dischargeMode() ? "tryb wypisu " + dischargeMode() : "bez trybu wypisu";
    var dates = radio("service-mode") === "discharge" && radio("month-mode") === "discharge" ? "świadczenie i sprawozdanie z daty wypisu" : "świadczenie " + (pl(serviceDate()) || "?") + ", sprawozdanie " + (plMonth(reportingMonth()) || "?");
    byId("more-summary").textContent = [MODES[radio("hospitalization")], mode, dates, report].join(", ");
    var many = wards.length > 1;
    wards.forEach(function (ward, i) { ward.title.textContent = many ? "Oddział " + (i + 1) : ""; ward.dates.hidden = !many; ward.remove.hidden = !many; ward.search.label.textContent = many ? "Specjalność oddziału " + (i + 1) : "Oddział"; });
    [principal].concat(secondary, procedures).forEach(function (item) { if (item && item.where) item.where.wrap.hidden = !many; });
    procedures.forEach(function (item) { item.remove.hidden = procedures.length === 1; });
  }

  function problems() {
    var found = [];
    function add(input, name, message, empty) { found.push({ input: input, name: name, message: message, empty: !!empty }); }
    var admitted = iso(value("admitted")), discharged = iso(value("discharged"));
    function inEpisode(date) { return !admitted || !discharged || (date >= admitted && date <= discharged); }
    function date(input, name, required, message) {
      var text = input.value.trim(), parsed = iso(text);
      if (!text) { if (required) add(input, name, "", true); return ""; }
      if (!parsed) { add(input, name, message || "Podaj datę jako DD.MM.RRRR."); return ""; }
      if (!inEpisode(parsed)) add(input, name, "Data musi mieścić się między przyjęciem a wypisem.");
      return parsed;
    }
    function codeRow(item, name, required, example) {
      var text = item.search.input.value.trim();
      if (!text) { if (required) add(item.search.input, name, "", true); return; }
      if (!CODE.test(code(item))) add(item.search.input, name, "Wybierz podpowiedź albo wpisz dokładny kod, np. " + example + ".");
    }
    codeRow(principal, "rozpoznanie zasadnicze", true, "K40.9");
    procedures.forEach(function (item, i) {
      codeRow(item, "procedura " + (i + 1), false, "53.03");
      if (item.search.input.value.trim()) date(item.date, "data procedury " + (i + 1), false);
    });
    secondary.forEach(function (item, i) { codeRow(item, "rozpoznanie współistniejące " + (i + 1), false, "E11.9"); });
    var admittedText = value("admitted"), dischargedText = value("discharged");
    if (!admittedText) add(byId("admitted"), "data przyjęcia", "", true); else if (!admitted) add(byId("admitted"), "data przyjęcia", "Podaj datę przyjęcia jako DD.MM.RRRR.");
    if (!dischargedText) add(byId("discharged"), "data wypisu", "", true); else if (!discharged) add(byId("discharged"), "data wypisu", "Podaj datę wypisu jako DD.MM.RRRR.");
    else if (admitted && discharged < admitted) add(byId("discharged"), "data wypisu", "Wypis nie może być wcześniejszy niż przyjęcie.");
    if (!value("age")) add(byId("age"), "wiek", "", true); else if (!/^\d{1,3}$/.test(value("age")) || Number(value("age")) > 200) add(byId("age"), "wiek", "Podaj wiek w ukończonych latach (0-200).");
    wards.forEach(function (ward, i) {
      var name = wards.length > 1 ? "oddział " + (i + 1) : "oddział", department = ward.search.input.value.trim();
      if (!department) add(ward.search.input, name, "", true);
      else if (!/^[0-9]{4}$/.test(department)) add(ward.search.input, name, "Wybierz oddział z podpowiedzi albo wpisz 4-cyfrowy kod specjalności.");
      if (wards.length > 1) {
        var start = date(ward.start, name + ": przyjęcie", true), end = date(ward.end, name + ": wypis", true);
        if (start && end && end < start) add(ward.end, name + ": wypis", "Wypis z oddziału nie może być wcześniejszy niż przyjęcie.");
      }
    });
    if (byId("discharge-select").value === "other" && !(/^\d{1,2}$/.test(value("discharge-mode")) && Number(value("discharge-mode")) >= 1)) add(byId("discharge-mode"), "kod trybu wypisu", value("discharge-mode") ? "Kod trybu wypisu to liczba od 1 do 99." : "", !value("discharge-mode"));
    if (radio("service-mode") === "other") date(byId("service-date"), "dzień świadczenia", true);
    if (radio("month-mode") === "other" && !isoMonth(value("reporting-month"))) add(byId("reporting-month"), "miesiąc sprawozdawczy", value("reporting-month") ? "Podaj miesiąc jako MM.RRRR." : "", !value("reporting-month"));
    if (radio("product-report") === "present") {
      if (!products.length) add(byId("add-product"), "produkty z raportu", "", true);
      products.forEach(function (item, i) {
        var name = "produkt " + (i + 1), text = item.code.value.trim();
        if (!text) add(item.code, name, "", true); else if (!PRODUCT.test(text)) add(item.code, name, "Wpisz kod produktu rozliczeniowego, np. 5.52.01.0001363.");
        var start = date(item.start, name + ": początek", false), end = date(item.end, name + ": koniec", false);
        if (start && end && end < start) add(item.end, name + ": koniec", "Koniec nie może być wcześniejszy niż początek.");
      });
    }
    return found;
  }
  // Why: an error before the user leaves or changes a field scolds them for typing.
  function showErrors(found) {
    form.querySelectorAll(".field-error").forEach(function (error) {
      if (error.closest(".grouper-sets")) return;
      var input = byId(error.id.slice(0, -"-error".length));
      var problem = input && found.filter(function (item) { return item.input === input && item.message && touched.has(input); })[0];
      error.hidden = !problem; error.textContent = problem ? problem.message : "";
      if (!input) return;
      input.setAttribute("aria-invalid", problem ? "true" : "false");
      var ids = (input.getAttribute("aria-describedby") || "").split(/\s+/).filter(function (id) { return id && id !== error.id; });
      if (problem) ids.push(error.id);
      if (ids.length) input.setAttribute("aria-describedby", ids.join(" ")); else input.removeAttribute("aria-describedby");
    });
  }

  // Why: with one ward the stay is the whole hospitalization, so its dates and every attribution follow from it.
  function wardOptions() {
    [principal].concat(secondary, procedures).forEach(function (item) {
      if (!item || !item.where) return;
      var select = item.where.select, old = select.value;
      select.replaceChildren(new Option("Nie określono", ""));
      if (item.diagnosis) select.append(new Option("Cała hospitalizacja", "episode"));
      wards.forEach(function (ward, index) { select.append(new Option("Oddział " + (index + 1) + (ward.search.state.label ? " (" + ward.search.state.label + ")" : ward.search.input.value ? " (" + ward.search.input.value.trim() + ")" : ""), ward.id)); });
      select.value = old; if (select.selectedIndex < 0) select.value = item.diagnosis ? "episode" : "";
    });
  }
  function addWard() {
    if (wards.length >= 100) return null;
    var row = el("div", undefined, "fact-row ward-row"), top = el("div", undefined, "fact-head"), title = el("h3");
    top.append(title); row.append(top);
    var search = combobox(row, "Oddział", Object.assign(wardSearch(), { after: wardOptions }));
    var dates = el("div", undefined, "field-grid fact-details"); row.append(dates);
    var start = dateField(dates, "Przyjęcie na oddział"), end = dateField(dates, "Wypis z oddziału");
    var note = el("p", undefined, "field-hint ward-age-note"); note.id = search.input.id + "-note"; note.setAttribute("aria-live", "polite"); search.hint.after(note);
    var swap = button(note.parentElement, "", "button button-quiet ward-swap", function () { swapWard(ward, swap.value); }); swap.hidden = true; note.after(swap);
    search.input.setAttribute("aria-describedby", search.input.getAttribute("aria-describedby") + " " + note.id);
    var ward = { id: "ward" + (++nextId), row: row, title: title, search: search, start: start, end: end, dates: dates, note: note, swap: swap };
    ward.remove = button(top, "Usuń", "link-button", function () {
      if (wards.length === 1) return;
      search.close(); wards.splice(wards.indexOf(ward), 1); row.remove(); wardOptions(); refresh(0);
    });
    search.input.addEventListener("input", wardOptions);
    wards.push(ward); byId("wards").append(row);
    return ward;
  }
  function addCode(kind) {
    var diagnosis = kind !== "procedure", array = kind === "secondary" ? secondary : procedures;
    if ((kind === "secondary" && array.length >= 100) || (kind === "procedure" && array.length >= 1000)) return null;
    var row = el("div", undefined, "fact-row code-row"), top = el("div", undefined, "fact-head");
    row.append(top);
    var label = kind === "principal" ? "Rozpoznanie zasadnicze (ICD-10)" : diagnosis ? "Rozpoznanie współistniejące (ICD-10)" : "Procedura (ICD-9)";
    var search = combobox(row, label, icdSearch(diagnosis ? "icd10-pl" : "icd9-pl", diagnosis ? "np. przepuklina albo K40.9" : "np. operacja przepukliny albo 53.03", kind));
    var item = { row: row, search: search, diagnosis: diagnosis, date: null, where: null };
    var details = el("div", undefined, "field-grid fact-details"); row.append(details);
    if (!diagnosis) item.date = dateField(details, "Data wykonania", true);
    var where = field(details, diagnosis ? "Poziom zgłoszenia" : "Oddział wykonania", { tip: diagnosis ? "Cała hospitalizacja: rozpoznanie zgłoszone na poziomie hospitalizacji. Oddział: rozpoznanie przypisane do pobytu na oddziale. Nie określono, gdy dokumentacja tego nie podaje." : "Oddział, na którym wykonano procedurę. Nie określono, gdy dokumentacja tego nie podaje." });
    var select = el("select"); select.id = where.id; where.control.append(select); item.where = { wrap: where.wrap, select: select };
    if (!details.children.length) details.remove();
    if (kind === "principal") principal = item;
    else {
      array.push(item);
      item.remove = button(top, "Usuń", "link-button", function () { search.close(); array.splice(array.indexOf(item), 1); row.remove(); renumber(array, kind); refresh(0); (kind === "procedure" ? procedures[procedures.length - 1].search.input : byId("add-secondary")).focus(); });
      renumber(array, kind);
    }
    byId(kind === "procedure" ? "procedures" : kind).append(row); wardOptions();
    if (diagnosis) select.value = "episode";
    return item;
  }
  function renumber(array, kind) {
    array.forEach(function (item, i) { item.search.label.textContent = kind === "procedure" ? (array.length > 1 ? "Procedura " + (i + 1) + " (ICD-9)" : "Procedura (ICD-9)") : "Rozpoznanie współistniejące " + (i + 1) + " (ICD-10)"; });
  }
  /* Products keep every occurrence; a missing date stays unknown, never assumed. */
  function addProduct() {
    if (products.length >= 1000) return null;
    var row = el("div", undefined, "fact-row"), top = el("div", undefined, "fact-head"), title = el("h3");
    top.append(title); row.append(top);
    var grid = el("div", undefined, "field-grid field-grid-3 fact-details"); row.append(grid);
    var f = field(grid, "Kod produktu", { tip: "Kod produktu rozliczeniowego z raportu, np. 5.52.01.0001363. Rodzaj produktu ustalamy według katalogów aktu obowiązującego w dniu świadczenia." });
    var input = el("input"); input.type = "text"; input.id = f.id; input.inputMode = "decimal"; input.maxLength = 15; input.placeholder = "5.00.00.0000000"; input.autocomplete = "off"; input.spellcheck = false; notLogin(input); f.control.append(input);
    var item = { row: row, title: title, code: input, start: dateField(grid, "Początek", true), end: dateField(grid, "Koniec", true) };
    button(top, "Usuń", "link-button", function () { products.splice(products.indexOf(item), 1); row.remove(); renumberProducts(); refresh(0); byId("add-product").focus(); });
    products.push(item); renumberProducts(); byId("products").append(row);
    return item;
  }
  function renumberProducts() { products.forEach(function (item, i) { item.title.textContent = "Produkt " + (i + 1); }); }

  function combobox(parent, title, settings) {
    var f = field(parent, title, { tip: settings.tip, control: "search-box" }), input = el("input"), list = el("ul", undefined, "suggestions");
    var hint = el("p", settings.idle, "field-hint"); hint.id = f.id + "-hint"; hint.setAttribute("aria-live", "polite");
    var id = "list-" + (++nextId), active = -1, options = [], request = null, delay = 0, generation = 0, state = { label: "" }, moved = false, headed = false;
    input.type = "text"; input.maxLength = 120; input.spellcheck = false; input.autocomplete = "off"; input.setAttribute("autocorrect", "off"); input.setAttribute("autocapitalize", "none"); input.id = f.id; input.placeholder = settings.placeholder || ""; notLogin(input);
    input.setAttribute("role", "combobox"); input.setAttribute("aria-autocomplete", "list"); input.setAttribute("aria-expanded", "false"); input.setAttribute("aria-controls", id); input.setAttribute("aria-describedby", hint.id);
    list.id = id; list.setAttribute("role", "listbox"); list.setAttribute("aria-label", title); list.hidden = true;
    // Why: leaving the field closes the list, so neither Tab, which Chrome stops at a scrolling list, nor a press on its heading or scrollbar may take the focus there.
    list.tabIndex = -1; list.addEventListener("mousedown", function (event) { event.preventDefault(); });
    f.control.append(input, list); f.wrap.insertBefore(hint, f.error);
    function close() { generation++; clearTimeout(delay); if (request) request.abort(); request = null; list.hidden = true; list.replaceChildren(); options = []; active = -1; input.setAttribute("aria-expanded", "false"); input.removeAttribute("aria-activedescendant"); }
    function choose(hit) { var picked = settings.pick(hit); input.value = picked.value; state.label = picked.label; hint.textContent = picked.hint || picked.label; close(); touched.add(input); if (settings.after) settings.after(); refresh(0); }
    function show(hits, note, heading) {
      options = hits; list.replaceChildren();
      // Why: a listbox holds only options, so the heading is for the eye and the hint says it aloud; a longer hint on the screen would move the page under a click.
      if (heading && hits.length) { var caption = el("li", heading, "suggestions-note"); caption.setAttribute("role", "presentation"); caption.setAttribute("aria-hidden", "true"); list.append(caption); }
      hits.forEach(function (hit, index) { var item = el("li", undefined, "suggestion"); item.id = id + "-" + index; item.setAttribute("role", "option"); item.setAttribute("aria-selected", "false"); settings.render(hit).forEach(function (node) { item.append(node); }); item.addEventListener("pointerdown", function (event) { event.preventDefault(); }); item.addEventListener("click", function () { choose(hit); }); list.append(item); });
      var foot = settings.foot ? settings.foot(hits) : "";
      if (foot) { var source = el("li", foot, "suggestions-note"); source.setAttribute("role", "presentation"); source.setAttribute("aria-hidden", "true"); list.append(source); }
      list.hidden = !hits.length; list.scrollTop = 0; input.setAttribute("aria-expanded", String(!!hits.length));
      fit();
      // Why: leaving an empty code field puts its idle text back, so a longer line under an open list would wrap on a phone and move the next control under a press.
      var keys = "Enter zaznacza, drugi Enter wybiera.", still = !!heading && settings.still;
      if (!state.label) hint.textContent = (note ? note + " " : "") + (!hits.length ? heading || settings.empty : still ? settings.idle : keys);
      headed = !!heading;
      var spoken = hits.length ? [heading, foot, still ? keys : ""].filter(Boolean).join(" ") : "", earlier = hint.querySelector(".visually-hidden");
      if (earlier) earlier.remove();
      if (spoken) hint.prepend(el("span", spoken + " ", "visually-hidden"));
    }
    // Why: on a phone a list opened low on the screen falls below the fold and the keyboard, so the field rises to the top once; after that the list takes the larger room, below or above.
    function fit() {
      list.classList.remove("is-above"); list.style.removeProperty("max-height");
      if (list.hidden) return;
      var floor = 0, ceiling = 0;
      function measure() {
        var view = window.visualViewport;
        floor = view ? view.offsetTop + view.height : window.innerHeight; ceiling = view ? view.offsetTop : 0;
        if (peekBox && form.contains(input) && peekBox.checkVisibility()) floor = Math.min(floor, peekBox.getBoundingClientRect().top);
        if (siteHeader) ceiling = Math.max(ceiling, siteHeader.getBoundingClientRect().bottom);
      }
      measure();
      if (list.getBoundingClientRect().bottom > floor && !moved) { moved = true; f.wrap.scrollIntoView({ block: "start", behavior: "instant" }); measure(); }
      var need = list.offsetHeight, top = list.getBoundingClientRect().top, below = Math.floor(floor - top - LIST_GAP_PX), above = Math.floor(input.getBoundingClientRect().top - ceiling - 2 * LIST_GAP_PX);
      if (need <= below) return;
      if (below < LIST_MIN_PX && above > below) { list.classList.add("is-above"); if (need > above) list.style.setProperty("max-height", above + "px"); return; }
      list.style.setProperty("max-height", Math.max(below, LIST_ROW_PX) + "px");
    }
    function set(entry) { state.label = entry ? entry.label : ""; input.value = entry ? entry.value : ""; hint.textContent = entry ? entry.hint || entry.label : settings.idle; }
    var last = { key: "", hits: [], note: "", failed: false };
    // Why: the same words can answer differently on another service day or release, so a kept answer is reused only for the same words in the same scope.
    function keyFor(query) { return query + "\n" + (settings.scope ? settings.scope() : ""); }
    function run(query, wait) {
      var version = generation;
      delay = setTimeout(function () {
        var key = keyFor(query);
        request = settings.lookup(query, function (hits, note) { if (generation === version && input.isConnected) { last = { key: key, hits: hits, note: note, failed: false }; show(hits, note); } }, function () { if (generation === version) { last = { key: key, hits: [], note: "", failed: true }; hint.textContent = settings.failed; } });
      }, wait);
    }
    function reopen() {
      var query = input.value.trim();
      if (!list.hidden) return;
      if (!query && settings.browse) { var version = generation; settings.browse(function (hits, note, heading) { if (generation === version && list.hidden && input.isConnected) show(hits, note, heading); }); return; }
      if (!window.MinosSuggestable(query)) return;
      clearTimeout(delay); if (request) request.abort(); request = null;
      // Why: a held key or repeated focus must not become a request burst, so a known answer is reused, empty ones too, and a retry waits for the settle delay.
      if (last.key === keyFor(query) && !last.failed) show(last.hits, last.note); else run(query, settings.delay);
    }
    input.addEventListener("input", function () {
      close(); if (settings.prepare) settings.prepare(); state.label = ""; hint.textContent = settings.idle;
      var query = input.value.trim();
      if (!query) { reopen(); return; }
      var exact = settings.exact ? settings.exact(query) : null;
      if (exact) { state.label = exact.label; hint.textContent = exact.hint; }
      if (window.MinosSuggestable(query)) run(query, settings.delay);
    });
    // Why: a field left with unresolved text still asks for a suggestion, so coming back to it offers them again.
    input.addEventListener("focus", function () { if (!state.label) reopen(); });
    input.addEventListener("click", function () { if (!state.label) reopen(); });
    input.addEventListener("keydown", function (event) {
      if (event.key === "Escape") { if (options.length) event.preventDefault(); close(); return; }
      if (event.key === "ArrowDown" && !options.length && !event.isComposing) { event.preventDefault(); if (!event.repeat) reopen(); return; }
      if (!options.length || event.isComposing) return;
      // Why: a wrong ward or code costs more than one key, so Enter only picks what is already highlighted, and a held key never picks.
      if (event.key === "Enter") {
        event.preventDefault();
        if (event.repeat) return;
        if (active >= 0) choose(options[active]); else mark(0);
      }
      if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); mark(event.key === "ArrowDown" ? active + 1 : Math.max(active, 0) - 1); }
    });
    function mark(index) {
      active = (index + options.length) % options.length;
      var rows = list.querySelectorAll("[role=option]");
      rows.forEach(function (node, i) { node.setAttribute("aria-selected", String(i === active)); });
      input.setAttribute("aria-activedescendant", rows[active].id); rows[active].scrollIntoView({ block: "nearest" });
    }
    input.addEventListener("blur", function () { close(); if (headed && !input.value.trim()) hint.textContent = settings.idle; headed = false; });
    if (window.visualViewport) {
      input.addEventListener("focus", function () { window.visualViewport.addEventListener("resize", fit); });
      input.addEventListener("blur", function () { window.visualViewport.removeEventListener("resize", fit); });
    }
    return { input: input, close: close, state: state, hint: hint, label: f.label, set: set };
  }
  // Why: a category whose subcodes are also offered is not the code a report carries, so the list shows the subcodes in its place.
  function reportable(hits) {
    var codes = hits.map(function (hit) { return hit.code || ""; });
    return hits.filter(function (hit) { return hit.kind !== "range" && hit.code && !codes.some(function (other) { return other !== hit.code && other.indexOf(hit.code) === 0; }); });
  }
  // Why: a fit is a mark and an order, never a choice, since only the documentation says which code is right.
  var fitting = {};
  function entered(items) { return items.map(code).filter(function (value, at, all) { return CODE.test(value) && all.indexOf(value) === at; }); }
  function fittingFor(kind, again) {
    var known = kind === "principal" ? entered(procedures).slice(0, MAX_KNOWN) : kind === "procedure" ? entered([principal]) : [];
    if (!known.length) return null;
    var body = {}, day = serviceDate(), kept = fitting[kind];
    if (day) body.service_date = day;
    if (kind === "principal") body.procedures = known; else body.principal_diagnosis = known[0];
    body = JSON.stringify(body);
    if (kept && kept.key === body && !(kept.failed && again)) return kept;
    kept = fitting[kind] = { key: body, known: known, codes: [], counts: null, failed: false, ready: null };
    kept.ready = window.MinosRequest("/api/v1/grouping/fitting-codes", { method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store", credentials: "omit", body: body }, { retry: false }).then(function (data) {
      kept.counts = data.patients_source;
      data.codes.forEach(function (entry, at) {
        var hit = { code: entry.code, label: entry.title || "", matches: entry.matches, specific: entry.specific, patients: entry.patients || 0, place: at, folded: " " + fold(entry.code + " " + (entry.title || "")).replace(/[^a-z0-9.]+/g, " ") };
        kept.codes.push(hit);
      });
    }).catch(function () { kept.failed = true; });
    return kept;
  }
  function fitText(fits, hit) {
    var all = fits.known.length;
    return all === 1 ? "pasuje do " + fits.known[0] : "pasuje do " + hit.matches + " z " + all + " procedur";
  }
  // Why: a frequent code need not fit any group and a fitting one may have no count, so a row names each of the two only when it is true.
  function offered(fits, hit, label, plain) {
    var fit = hit.matches && !plain ? fitText(fits, hit) : "", row = { code: hit.code, label: label, fits: fit, patients: "", counts: fits.counts };
    if (hit.patients) row.patients = hit.patients.toLocaleString("pl-PL", { useGrouping: "always" }) + " pacjentów" + (fits.known.length > 1 ? " z\u00a0jedną z procedur" : fit ? "" : " z\u00a0" + fits.known[0]);
    return row;
  }
  function month(value) { return value.slice(5) + "." + value.slice(0, 4); }
  function period(counts) { return "od " + month(counts.period_from) + " do " + month(counts.period_to); }
  // Why: fitting codes lead, yet a search must still reach the code from the documentation when no group links it, so other matches keep room.
  function fittingFirst(fits, query, hits) {
    var words = fold(query).replace(/[^a-z0-9.]+/g, " ").trim(), found = new Map(hits.map(function (hit) { return [hit.code, hit.label]; }));
    var parts = words.split(" ").filter(Boolean);
    var own = fits.codes.filter(function (hit) { return found.has(hit.code) || (hit.label && parts.length && parts.every(function (word) { return hit.folded.indexOf(" " + word) >= 0; })); });
    function leads(hit) { return words && (hit.folded.indexOf(" " + words) === 0 || hit.folded.indexOf(" " + fold(hit.code) + " " + words) === 0) ? 0 : 1; }
    own.sort(function (a, b) { return leads(a) - leads(b) || a.place - b.place; });
    var others = reportable(hits).filter(function (hit) { return !own.some(function (other) { return other.code.indexOf(hit.code) === 0; }); });
    own = own.slice(0, MATCHES_SHOWN - Math.min(OTHERS_SHOWN, others.length)).map(function (hit) { return offered(fits, hit, hit.label || found.get(hit.code)); });
    return own.concat(others).slice(0, MATCHES_SHOWN);
  }
  function icdSearch(system, placeholder, kind) {
    return {
      scope: function () { var release = releases[system], fits = fittingFor(kind); return (serviceDate() || "") + "|" + (release ? release.release_id : "") + "|" + (fits ? fits.key + fits.codes.length : ""); },
      prepare: function () { fittingFor(kind); },
      browse: function (show) {
        var fits = fittingFor(kind, true);
        if (fits) fits.ready.then(function () {
          if (fitting[kind] !== fits || fits.failed) return;
          var used = entered([principal].concat(secondary, procedures)), one = fits.known.length === 1;
          var offerable = fits.codes.filter(function (hit) { return hit.label && (hit.patients || hit.specific); });
          var hits = offerable.filter(function (hit) { return used.indexOf(hit.code) < 0; }).slice(0, MATCHES_SHOWN), counted = hits.some(function (hit) { return hit.patients; });
          if (offerable.length && !hits.length) return;
          // Why: leaving the field puts the idle text back, so a line that wrapped would move the next control under a press.
          var said = !hits.length ? "Brak podpowiedzi. Wpisz kod."
            : counted ? (kind === "procedure" ? "Zabiegi najczęściej" : "Najczęściej") + " razem z " + (one ? fits.known[0] : "podanymi procedurami") + " (dane NFZ). Wpisz kod z dokumentacji."
            : (one ? "Pasują do " + fits.known[0] : "Pasują do podanych procedur") + " według warunków grup NFZ. To nie zalecenie: wpisz kod z dokumentacji.";
          show(hits.map(function (hit) { return offered(fits, hit, hit.label, one && !counted); }), "", said);
        });
      },
      placeholder: placeholder, idle: "Wpisz nazwę lub kod.", still: true, empty: "Brak podpowiedzi. Możesz wpisać dokładny kod z dokumentacji.", failed: "Podpowiedzi są chwilowo niedostępne. Możesz wpisać dokładny kod.", delay: 220,
      lookup: function (query, done, fail) {
        var release = releases[system], day = serviceDate(), controller = new AbortController();
        if (!release) return null;
        var body = day ? { system: system, service_date: day, query: query, limit: 10 } : { system: system, release_id: release.release_id, query: query, limit: 10 };
        window.MinosRequest("/api/v1/search", { method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store", credentials: "omit", signal: controller.signal, body: JSON.stringify(body) }, { retry: false }).then(function (data) {
          var corrections = data.spelling && Array.isArray(data.spelling.corrections) ? data.spelling.corrections.filter(function (c) { return c.source === "spelling" && !c.typed_kept; }) : [];
          var hits = data.results || [], fits = fittingFor(kind);
          done(fits && fits.codes.length ? fittingFirst(fits, query, hits) : reportable(hits).slice(0, MATCHES_SHOWN), corrections.length ? "Pokazuję podpowiedzi dla: " + corrections.map(function (c) { return c.used; }).join(", ") + "." : "");
        }).catch(function () {
          var fits = controller.signal.aborted ? null : fittingFor(kind), own = fits ? fittingFirst(fits, query, []) : [];
          if (own.length) done(own); else fail();
        });
        return controller;
      },
      foot: function (hits) {
        var counted = hits.filter(function (hit) { return hit.patients; })[0];
        return counted ? "Dane NFZ " + period(counted.counts) + ", szpitale i poradnie razem. Częsty kod nie musi być właściwy. Pacjent leczony w dwóch miejscach liczy się dwa razy." : "";
      },
      render: function (hit) {
        var text = el("span", hit.label, "suggestion-label");
        if (hit.patients) {
          var meta = el("span", hit.patients, "suggestion-meta suggestion-counted"); text.append(meta);
          if (hit.fits) meta.append(" ", el("span", hit.fits, "suggestion-fits"));
        } else if (hit.fits) text.append(el("span", hit.fits, "suggestion-meta suggestion-fits"));
        return [chip(hit.code), text];
      },
      pick: function (hit) { return { value: hit.code, label: hit.label }; }
    };
  }
  var specialties = [], specialtyByCode = new Map(), everyday = [], everydayBySlug = new Map();
  function fold(text) { return text.toLowerCase().normalize("NFD").replace(/[\u{300}-\u{36f}]/gu, "").replace(/ł/g, "l"); }
  function specialtyName(entry) { return entry.name + (entry.derived ? ", dla dzieci" : ""); }
  function everydayOf(codeValue) { return (everyday.filter(function (w) { return w.code === codeValue; })[0] || {}).everyday; }
  function wardPick(entry) {
    var official = specialtyByCode.get(entry.code), name = official ? specialtyName(official) : "";
    if (entry.everyday) return { value: entry.code, label: entry.everyday, hint: entry.everyday + (name ? ": " + name : "") };
    return { value: entry.code, label: name, hint: name + (official && official.derived ? " (kod wyprowadzony z § 9 ust. 4)" : "") };
  }
  // Why: staff name the ward they work on, but the grouper needs its specialty code, so the search offers both.
  function wardSearch() {
    return {
      tip: "Specjalność komórki organizacyjnej (część VIII kodu resortowego), ta sama co w sprawozdaniu świadczenia. Szukaj nazwą oddziału, np. interna, albo wpisz 4 cyfry. Kod decyduje o wyłączeniu pobytu z grupowania.",
      scope: function () { return value("age"); },
      placeholder: "np. chirurgia ogólna, interna albo 4500", idle: "Szukaj nazwą oddziału albo wpisz kod.", empty: "Brak takiego oddziału. Wpisz 4-cyfrowy kod specjalności z dokumentacji.", failed: "", delay: 60,
      lookup: function (query, done) {
        var q = fold(query), digits = /^\d+$/.test(q), seen = {}, hits = [], age = caseAge(), own = rememberedWard();
        function take(entry, rank) {
          if (seen[entry.code]) return;
          seen[entry.code] = true;
          entry = Object.assign({}, entry, { own: !!own && own.code === entry.code });
          hits.push({ entry: entry, clash: ageClash(specialtyByCode.get(entry.code), age) ? 1 : 0, rank: entry.own ? -3 : rank });
        }
        if (digits) specialties.forEach(function (entry) { if (entry.code.indexOf(q) === 0) take({ code: entry.code, everyday: everydayOf(entry.code) }, entry.rank); });
        else {
          everyday.forEach(function (ward) { if (ward.folded.indexOf(q) === 0) take(ward, -2); });
          everyday.forEach(function (ward) { if (ward.folded.indexOf(q) > 0 || ward.official.indexOf(q) >= 0) take(ward, -1); });
          specialties.forEach(function (entry) { if (entry.folded.indexOf(q) >= 0) take({ code: entry.code }, entry.rank); });
        }
        // Why: a ward that contradicts the entered age goes last, the remembered one too, but every match stays in reach of a longer query.
        hits.sort(function (a, b) { return a.clash - b.clash || a.rank - b.rank || a.entry.code.localeCompare(b.entry.code); });
        done(hits.slice(0, 8).map(function (hit) { return hit.entry; })); return null;
      },
      render: function (entry) {
        var official = specialtyByCode.get(entry.code), text = el("span", undefined, "suggestion-label");
        if (entry.everyday) text.append(el("span", entry.everyday, "suggestion-strong"), el("span", official ? specialtyName(official) : "", "suggestion-meta"));
        else text.append(el("span", official ? official.name : entry.code), el("span", official && official.derived ? "dla dzieci, § 9 ust. 4" : official ? official.section : "", "suggestion-meta"));
        if (entry.own) text.append(el("span", "Twój oddział", "suggestion-meta"));
        return [chip(entry.code), text];
      },
      pick: wardPick,
      exact: function (query) {
        if (!/^\d{4}$/.test(query)) return null;
        return specialtyByCode.has(query) ? wardPick({ code: query, everyday: everydayOf(query) }) : { label: "", hint: specialties.length ? "Kod spoza załącznika nr 2; zostanie przekazany bez zmian." : "Kod zostanie przekazany bez zmian." };
      }
    };
  }
  // Why: the ward chosen on the home search is the likeliest ward of a stay, so it is the default; the grouper only reads it and writes nothing.
  function rememberedWard() { return everydayBySlug.get(window.MinosRememberedWard()) || null; }
  function childrens(entry) { return entry.derived || /dzieci|dziecię|pediatr|noworod|neonatolog/i.test(entry.name); }
  function caseAge() { return /^\d{1,3}$/.test(value("age")) ? Number(value("age")) : null; }
  function ageClash(entry, age) {
    if (!entry || age === null) return null;
    var kids = childrens(entry), other = specialtyByCode.get(String(Number(entry.code) + (kids ? -1 : 1)).padStart(4, "0"));
    if (kids && age >= 18) return { kids: true, other: entry.derived && other && !other.derived ? other : null };
    return !kids && age < 18 && other && other.derived ? { kids: false, other: other } : null;
  }
  function swapWard(ward, codeValue) {
    var picked = wardPick({ code: codeValue, everyday: everydayOf(codeValue) }), keyboard = ward.swap.matches(":focus-visible");
    ward.search.set({ value: picked.value, label: picked.label, hint: picked.hint }); touched.add(ward.search.input); wardOptions();
    if (keyboard) ward.search.input.focus();
    refresh(0);
  }
  // Why: the ward remembered from the home search follows a case silently, so a children's ward on an adult, or an adult ward with a children's code on a child, is named beside it.
  function wardAgeNotes() {
    var age = caseAge();
    wards.forEach(function (ward) {
      var clash = ageClash(specialtyByCode.get(ward.search.input.value.trim()), age), other = clash && clash.other, text = "";
      if (clash && clash.kids) text = "Pacjent ma 18 lat lub więcej, a to oddział dla dzieci." + (other ? " Dla dorosłych: " + other.code + " (" + other.name + ")." : " Sprawdź oddział.");
      else if (clash) text = "Pacjent ma mniej niż 18 lat, a to oddział dla dorosłych. Dla dzieci: " + other.code + " (" + specialtyName(other) + ").";
      if (ward.note.textContent !== text) ward.note.textContent = text;
      ward.swap.hidden = !other; ward.swap.value = other ? other.code : ""; ward.swap.textContent = other ? "Zmień na " + other.code : "";
    });
  }
  function defaultWard() {
    var first = wards[0], ward = rememberedWard();
    if (!first || wards.length > 1 || first.search.input.value || !ward) return;
    var picked = wardPick(ward); first.search.set({ value: picked.value, label: picked.label, hint: picked.hint + " (Twój oddział)" }); wardOptions();
  }
  /* Official names for specialties and discharge modes; older bundles keep the interim choices.
     Annex 4 names of up to 204 characters overflow a select, so the list shows a
     short label that fits a 320 px phone and the full official text appears under
     it once chosen. Labels name the rule without narrowing it: a coder must not pick
     a code from a label alone. A short label applies only while the official name
     still starts as reviewed. */
  var DISCHARGE_SHORT = {
    1: ["zakończenie procesu terapeutycznego", "zakończenie leczenia"],
    2: ["skierowanie do dalszego leczenia w lecznictwie ambulatoryjnym", "leczenie ambulatoryjne"],
    3: ["skierowanie do dalszego leczenia w innym szpitalu", "leczenie w innym szpitalu"],
    4: ["skierowanie do dalszego leczenia w innym niż szpital zakładzie", "inny zakład stacjonarny"],
    6: ["wypisanie na własne żądanie", "na własne żądanie"],
    7: ["osoba leczona samowolnie opuściła podmiot leczniczy", "samowolne opuszczenie"],
    8: ["wypisanie na podstawie art. 29 ust. 1 pkt 3 ustawy", "art. 29 ust. 1 pkt 3"],
    10: ["osoba leczona, przyjęta w trybie oznaczonym kodem", "samowolne (przyj. 9/10)"],
    11: ["wypisanie na podstawie art. 47 ustawy", "art. 47 ustawy z 2013 r."]
  };
  function dischargeOptions(modes) {
    var select = byId("discharge-select"), old = select.value;
    select.replaceChildren(new Option("Nie podano", ""));
    if (modes) modes.forEach(function (mode) {
      var short = DISCHARGE_SHORT[mode.code], option = new Option(mode.code + ": " + mode.name, String(mode.code));
      if (short && mode.name.indexOf(short[0]) === 0) { option.text = mode.code + ": " + short[1]; option.dataset.full = mode.name; option.title = mode.name; }
      select.append(option);
    });
    else { select.append(new Option("9: zgon pacjenta", "9")); select.append(new Option("Inny kod", "other")); }
    select.value = old; if (select.selectedIndex < 0) select.value = "";
  }
  function loadDictionaries() {
    window.MinosRequest("/api/v1/grouping/dictionaries", { cache: "default", credentials: "omit" }).then(function (data) {
      specialties = data.specialties.entries.map(function (entry, index) {
        return { code: entry.code, name: entry.name, section: entry.section, derived: entry.derived, position: index, folded: fold(entry.code + " " + entry.name), rank: (entry.section.indexOf("Oddziały szpitalne") === 0 ? 0 : 2) + (entry.derived ? 1 : 0) };
      });
      specialties.forEach(function (entry) { specialtyByCode.set(entry.code, entry); });
      everyday = (Array.isArray(data.wards) ? data.wards : []).filter(function (ward) { return specialtyByCode.has(ward.specialty); }).map(function (ward) {
        return { code: ward.specialty, everyday: ward.name, slug: ward.slug, folded: fold(ward.name), official: specialtyByCode.get(ward.specialty).folded };
      });
      everyday.forEach(function (ward) { everydayBySlug.set(ward.slug, ward); });
      dischargeOptions(data.discharge_modes.entries); defaultWard(); hydrateWardLabels(); applyPendingShared(); refresh(0);
    }).catch(function () { dischargeOptions(null); applyPendingShared(); refresh(0); });
  }

  function code(item) { return item ? item.search.input.value.trim().toUpperCase() : ""; }
  function filled(item) { return !!item.search.input.value.trim(); }
  function codeFact(item) {
    var fact = { code: code(item) }, where = wards.length > 1 ? item.where.select.value : item.diagnosis ? "episode" : wards[0].id;
    if (where === "episode" && item.diagnosis) fact.hospitalization_level = true;
    else if (where && where !== "episode") fact.stay_id = where;
    if (item.date && iso(item.date.value)) fact.performed_on = iso(item.date.value);
    return fact;
  }
  function payload() {
    var admitted = iso(value("admitted")), discharged = iso(value("discharged")), many = wards.length > 1;
    var data = { admitted_on: admitted, discharged_on: discharged, age_completed_years: Number(value("age")), hospitalization_type: radio("hospitalization"),
      principal_diagnosis: codeFact(principal), secondary_diagnoses: secondary.filter(filled).map(codeFact), procedures: procedures.filter(filled).map(codeFact),
      stays: wards.map(function (w) { return { identifier: w.id, department: w.search.input.value.trim(), admitted_on: many ? iso(w.start.value) : admitted, discharged_on: many ? iso(w.end.value) : discharged }; }),
      product_reporting: radio("product-report") === "unknown" ? "unknown" : "complete",
      settlement_products: radio("product-report") === "present" ? products.map(function (item) {
        var fact = { code: item.code.value.trim() };
        if (iso(item.start.value)) fact.started_on = iso(item.start.value);
        if (iso(item.end.value)) fact.ended_on = iso(item.end.value);
        return fact;
      }) : [] };
    if (dischargeMode()) data.discharge_mode = Number(dischargeMode());
    return { schema_version: 1, encounter: data, service_date: serviceDate(), reporting_month: reportingMonth() + "-01", declared_modifiers: declared.slice() };
  }

  function needsText(found) {
    var names = found.filter(function (item) { return item.empty || !touched.has(item.input) || !item.message; }).map(function (item) { return item.name; });
    if (!names.length) return "Wynik nieaktualny: popraw pola oznaczone błędem.";
    return "Wynik nieaktualny: uzupełnij " + names[0] + (names.length > 1 ? " i " + (names.length - 1) + " " + plural(names.length - 1, "inne pole", "inne pola", "innych pól") : "") + ".";
  }
  function setStale(on) {
    var said = head.querySelector(".result-copy [role=status]"); if (said) said.textContent = "";
    result.classList.toggle("is-stale", on); paintBar(on); head.setAttribute("aria-busy", String(on)); answer.setAttribute("aria-busy", String(on));
  }
  function paintBar(stale) {
    peekBox.classList.toggle("is-stale", stale);
    if (painted === "result" || painted === "none") peek(resultPeek);
  }
  function say(text) { if (status.textContent !== text) status.textContent = text; }
  function peek(text) { if (peekText.textContent !== text) peekText.textContent = text; }
  // Why: the bar grows with its text, and a fixed padding for the longest one would move the page under every field.
  new ResizeObserver(function () { document.documentElement.style.setProperty("--result-peek-height", peekBox.offsetHeight + "px"); }).observe(peekBox);
  // Why: the bar is a jump within the page, so it moves focus to the result without a history entry or a fragment in the address.
  peekBox.addEventListener("click", function (event) {
    event.preventDefault();
    result.scrollIntoView({ block: "start" });
    result.focus({ preventScroll: true });
  });
  function paintNeeds(found) {
    painted = "needs"; shownKey = null; setStale(false); answer.replaceChildren();
    var box = el("div", undefined, "result-needs"), wrong = found.filter(function (item) { return item.message && touched.has(item.input); });
    var missing = found.filter(function (item) { return wrong.indexOf(item) < 0; });
    if (missing.length) {
      box.append(el("p", "Do wyniku potrzeba:", "needs-title"));
      var list = el("ul", undefined, "needs-list");
      missing.forEach(function (item) { var entry = el("li"); button(entry, item.name, "needs-item", function () { reveal(item.input); }); list.append(entry); });
      box.append(list);
    }
    if (wrong.length) {
      box.append(el("p", "Popraw:", "needs-title"));
      var errors = el("ul", undefined, "needs-errors");
      wrong.forEach(function (item) { var entry = el("li"); button(entry, item.name + ": " + item.message, "link-button", function () { reveal(item.input); }); errors.append(entry); });
      box.append(errors);
    }
    head.replaceChildren(box); status.textContent = "";
    peek(missing.length ? "Brakuje " + missing.length + " " + plural(missing.length, "pola", "pól", "pól") : "Popraw błędy w polach");
  }
  function reveal(input) { var more = byId("more-facts"); if (more.contains(input)) more.open = true; input.focus(); }
  function refresh(delay) {
    syncChoices(); wardAgeNotes(); syncSetActive(); scheduleVerifySetCodes(delay === "again" ? 0 : delay);
    var found = problems();
    showErrors(found);
    clearTimeout(timer); timer = 0;
    if (found.length) {
      sequence++; wantedKey = null;
      if (painted === "result" || painted === "none") { setStale(true); say(needsText(found)); }
      else paintNeeds(found);
      return;
    }
    if (radio("product-report") === "unknown") { sequence++; wantedKey = null; paintReport(); return; }
    var key = JSON.stringify(payload());
    if (key === shownKey && delay !== "again") { sequence++; wantedKey = null; setStale(false); say(finalStatus); return; }
    if (key !== wantedKey) { sequence++; wantedKey = key; }
    if (blockedUntil > performance.now()) paintWaiting();
    else if (painted === "result" || painted === "none") { setStale(true); say("Przeliczam wynik po zmianie..."); }
    dueAt = performance.now() + (delay === "again" ? 0 : delay);
    timer = setTimeout(send, Math.max(0, dueAt - performance.now()));
  }
  function paintWaiting() {
    if (painted === "result" || painted === "none") { setStale(true); peekBox.classList.remove("is-stale"); }
    else { painted = "pending"; answer.replaceChildren(); head.replaceChildren(el("p", "Czekam na koniec przerwy...", "result-pending")); }
    peek("Czekam...");
    say("Zbyt wiele zapytań z tej sieci naraz. Wynik pojawi się sam po krótkiej przerwie.");
  }
  function send() {
    timer = 0;
    if (!wantedKey || inflight) return;
    var wait = Math.max(dueAt, lastStart + SPACING_MS, blockedUntil) - performance.now();
    if (wait > 0) { timer = setTimeout(send, wait); return; }
    var key = wantedKey, version = sequence;
    inflight = true; lastStart = performance.now();
    if (painted !== "result" && painted !== "none") { painted = "pending"; setStale(false); answer.replaceChildren(); head.replaceChildren(el("p", "Sprawdzam warunki grup...", "result-pending")); peek("Sprawdzam..."); }
    else paintBar(true);
    say(painted === "pending" ? "" : "Przeliczam wynik po zmianie...");
    window.MinosRequest("/api/v1/group", { method: "POST", headers: { "Content-Type": "application/json" }, body: key, cache: "no-store", credentials: "omit" }, { retry: false }).then(function (data) {
      // Why: an answer that arrives for facts no longer on screen would show a result for another case.
      if (version !== sequence) return;
      if (data.schema !== "minos.grouping.v1") throw new Error("schema");
      wantedKey = null; shownKey = key; render(data);
    }).catch(function (error) {
      var block = error.limited ? Math.ceil(error.retryAfter === null ? BLOCK_S : error.retryAfter) : 0;
      if (block) blockedUntil = performance.now() + block * 1000;
      if (version !== sequence) { if (block && wantedKey) paintWaiting(); return; }
      wantedKey = null; shownKey = null; painted = "error"; setStale(false); answer.replaceChildren();
      var message = error.code === "invalid_request" ? "Serwer nie przyjął danych przypadku. Sprawdź daty, oddziały i kody." : block ? "Z tej sieci przyszło zbyt wiele zapytań naraz. Poczekaj " + block + "\u00a0s i spróbuj ponownie." : error.code === "busy" ? "Gruper jest chwilowo zajęty. Spróbuj ponownie za kilka sekund." : "Nie udało się ocenić przypadku w limicie czasu. To nie oznacza braku grupy.";
      var box = el("div", undefined, "result-error");
      button(box, "Spróbuj ponownie", "button", function () { head.focus(); refresh("again"); });
      head.replaceChildren(box); say(message); peek(block ? "Zbyt wiele zapytań" : error.code === "busy" ? "Gruper zajęty" : "Brak wyniku");
    }).finally(function () { inflight = false; if (wantedKey) send(); });
  }
  function paintReport() {
    painted = "report"; shownKey = null; setStale(false); answer.replaceChildren();
    var box = el("div", undefined, "result-error");
    box.append(el("p", "Raport produktów jest niepełny, więc kwalifikacja nie została oceniona: brakujący produkt mógłby wyłączyć procedury. Podaj wszystkie produkty z raportu albo wybierz raport bez produktów.", "group-notice"));
    var ways = el("div", undefined, "result-actions");
    button(ways, "Raport bez produktów", "button", function () { chooseReport("empty"); });
    button(ways, "Podaj produkty", "button button-quiet", function () { byId("more-facts").open = true; chooseReport("present"); });
    box.append(ways); head.replaceChildren(box); status.textContent = "Brak oceny dla niepełnego raportu produktów."; peek("Raport niepełny");
  }
  function chooseReport(choice) {
    var input = form.querySelector("input[name=product-report][value=" + choice + "]");
    input.checked = true; input.dispatchEvent(new Event("change", { bubbles: true }));
    if (choice === "present" && products.length) products[0].code.focus();
  }

  // Why: the source calls one list "Lista Ogólna", and "z listy Lista Ogólna" says the word twice.
  function listName(label) { return label === "Lista Ogólna" ? "ogólnej" : label; }
  function lists(event) {
    var s = event.selector; if (!s) return "";
    // Why: naming only some of the lists of a condition would claim the codes of the others.
    if ((s.list_labels || []).indexOf("") >= 0) return "z listy źródłowej";
    var labels = (s.list_labels || []).map(listName);
    if (labels.length) return (labels.length > 1 ? "z list " : "z listy ") + labels.join(", ");
    if (s.explicit_codes && s.explicit_codes.length) return "spośród kodów " + s.explicit_codes.slice(0, 6).join(", ") + (s.explicit_codes.length > 6 ? " i innych" : "");
    if (s.families && s.families.length) return "z rodzin " + s.families.join(", ");
    return "z listy źródłowej";
  }
  function describe(event) {
    var p = event.parameters || {};
    switch (event.kind) {
      case "diagnosis_presence": return (p.role === "principal" ? "Rozpoznanie zasadnicze " : p.role === "secondary" ? "Rozpoznanie współistniejące " : "Rozpoznanie ") + lists(event);
      case "procedure_presence": return "Procedura " + lists(event);
      case "procedure_count": return "Liczba procedur " + lists(event) + " " + (CMP[p.comparison] || "") + " " + p.required_count;
      case "patient_age": return p.unit === "completed_years" ? "Wiek " + CMP[p.comparison] + " " + p.threshold + " r.ż." : "Wiek w nieobsługiwanej jednostce";
      case "episode_duration": return "Czas pobytu " + (p.bounds || []).map(function (b) { return CMP[b.comparison] + " " + b.days + " " + plural(b.days, "dzień", "dni", "dni"); }).join(" i ");
      case "discharge_mode": return "Tryb wypisu " + (p.allowed_reported_codes || []).join(" lub ");
      case "all": return "Wszystkie poniższe warunki";
      case "any": return "Co najmniej jeden z poniższych warunków";
      default: return "Warunek bez obsługiwanej interpretacji";
    }
  }
  function observed(event) {
    if (event.matched_codes && event.matched_codes.length) return "w przypadku: " + event.matched_codes.join(", ");
    var o = event.observed || {}, key = Object.keys(o)[0];
    if (key) return o[key] === null ? "w przypadku: brak danych" : "w przypadku: " + o[key] + (key === "completed_years" ? " " + plural(o[key], "rok", "lata", "lat") : key === "duration_days" ? " " + plural(o[key], "dzień", "dni", "dni") : "");
    if (!KINDS[event.kind]) return "";
    if (event.verdict === "not_met" && (event.kind === "diagnosis_presence" || event.kind === "procedure_presence")) return "brak w przypadku";
    return event.verdict === "met" || event.kind === "all" || event.kind === "any" ? "" : event.explanation;
  }
  function ruleTree(group) {
    var events = {}; group.trace.forEach(function (event) { events[event.node] = event; });
    function item(id, depth) {
      var event = events[id]; if (!event || depth > 16) return null;
      var li = el("li", undefined, "rule rule-" + event.verdict), line = el("div", undefined, "rule-line");
      var mark = el("span", MARK[event.verdict] || "?", "rule-mark"); mark.setAttribute("aria-hidden", "true");
      line.append(mark, el("span", SPOKEN[event.verdict] || "", "visually-hidden"), el("span", describe(event), "rule-text"));
      var detail = observed(event); if (detail) line.append(el("span", detail, "rule-detail"));
      li.append(line);
      var children = (event.parameters || {}).children || [];
      if (children.length) { var nested = el("ul"); children.forEach(function (child) { var x = item(child, depth + 1); if (x) nested.append(x); }); li.append(nested); }
      return li;
    }
    var tree = el("ul", undefined, "rule-tree");
    var roots = group.roots.length ? group.roots : group.trace.map(function (event) { return event.node; });
    if (group.roots.length > 1) {
      var either = el("li", undefined, "rule rule-" + (group.conditions || "undetermined")), line = el("div", undefined, "rule-line"), nested = el("ul");
      line.append(el("span", MARK[group.conditions] || "?", "rule-mark"), el("span", "Jedna z alternatyw w źródle", "rule-text")); either.append(line);
      roots.forEach(function (root) { var x = item(root, 1); if (x) nested.append(x); }); either.append(nested); tree.append(either);
    } else roots.forEach(function (root) { var x = item(root, 0); if (x) tree.append(x); });
    return tree;
  }
  function routingNote(group) { return group.routing_trace && group.routing_trace.reason !== "routing_not_restricted" ? "Ścieżka grupowania: " + (group.explanations[group.explanations.length - 1] || "") : ""; }
  function explain(parent, group, open) {
    var box = el("details", undefined, "explain"); box.open = !!open;
    box.append(el("summary", group.status === "valid" ? "Dlaczego ta grupa?" : "Pokaż warunki"));
    if (group.trace.length) box.append(ruleTree(group)); else box.append(el("p", "Brak warunków do oceny w źródle.", "group-help"));
    if (routingNote(group)) box.append(el("p", routingNote(group), "group-help"));
    var base = group.base_points;
    box.append(el("p", "Punkty bazowe: " + points(base.total_hundredths) + ". " + base.explanation + (group.catalog_row ? " Katalog " + group.catalog + ", wiersz " + group.catalog_row + "." : ""), "group-help"));
    parent.append(box);
  }
  var FORMER_SYMBOLS = { M17: "manual-17-6a" };
  /* Legal supplements carry an internal symbol; coders know them by paragraph. */
  function modifierName(m) {
    var citation = m.source_citation || "", section = /section\s+(\d+)\((\w+)\)/.exec(citation);
    if (m.symbol.indexOf("manual-") === 0 && section) return "dopłata z § " + section[1] + " ust. " + section[2];
    var paragraph = m.symbol === "M17" && /§\s*(\d+)\s+ust\.?\s+(\w+)/.exec(citation);
    return "modyfikator " + m.symbol + (paragraph ? " (§\u00a0" + paragraph[1] + " ust.\u00a0" + paragraph[2] + ")" : "");
  }
  function modifierWorth(m, final) {
    if (Number.isSafeInteger(m.would_add_hundredths)) return "wartość " + (m.would_add_hundredths < 0 ? "" : "+") + points(m.would_add_hundredths);
    return final.total_hundredths === null ? "wartość nieustalona" : "nie łączy się z zaznaczonym modyfikatorem";
  }
  function ownKey(group) { return group.catalog + "/" + group.group; }
  function ownCoefficient(group) { return hospital.coefficient(ownCoefficients[ownKey(group)] || ""); }
  function ownWrong(group) { return !!(ownCoefficients[ownKey(group)] || "").trim() && ownCoefficient(group) === null; }
  // Why: the summary, the card, the phone bar and the copied text read the same counted value, so no place shows a number of its own.
  function counted(group, valid) {
    var own = ownCoefficient(group), some = valid.some(function (other) { return ownCoefficient(other) !== null; });
    if (own === null) return { own: null, bare: some, total: worth(group), basis: stayText(group, declaredText(group) + (some ? ", bez Twojego współczynnika" : "")) };
    var total = hospital.total(group, own), value = hospital.written(own), ticked = applied(group);
    if (total === null) return { own: value, total: total, basis: stayText(group, declaredText(group) + ", Twój współczynnik " + value + " niepoliczony") };
    var times = ticked.length ? hospital.written(hospital.factor(group, own)) + " (" + ticked.map(function (m) { return modifierName(m).replace(/^modyfikator /, "") + " " + hospital.written(m.coefficient_millionths); }).join(", ") + " i Twój współczynnik " + value + ")" : "Twój współczynnik " + value;
    return { own: value, total: total, basis: stayText(group, points(group.base_points.total_hundredths) + " z katalogu × " + times) };
  }
  // Why: one polite live region that is always on the page, filled a moment after the field is left so it does not talk over what takes the focus.
  function ownSay(text) {
    var region = byId("own-said"); clearTimeout(ownTimer); region.textContent = ""; ownHeard = "";
    if (text) ownTimer = setTimeout(function () {
      region.textContent = text;
      ownTimer = setTimeout(function () { region.textContent = ""; ownHeard = ""; }, SAID_MS);
    }, SETTLE_MS);
  }
  function sayResult(group, valid) {
    var now = counted(group, valid); if (now.own === null) { ownSay(""); return; }
    ownSay(group.group + ": " + points(now.total) + ", " + now.basis + "."); ownHeard = ownKey(group);
  }
  function ownField(parent, group, valid, typing, repaint) {
    var key = ownKey(group), f = field(parent, "Współczynnik Twojego szpitala dla grupy " + group.group, { optional: true }), input = el("input"), offer = el("div", undefined, "own-offer"), below = el("div", undefined, "own-below"), passed = "";
    var listed = group.final_points && group.final_points.modifiers.some(function (m) { return m.outcome === "possible" || m.outcome === "applied"; });
    var hint = el("p", "Liczba od 0,5 do 2, np. 1,2. Nie wysyłamy jej na serwer ani w linku; zapisuje się tylko w tej przeglądarce, jeśli zapiszesz własny zestaw." + (listed ? " Nie wpisuj współczynnika zaznaczonego wyżej, bo policzy się dwa razy." : ""), "field-hint");
    f.wrap.classList.add("own-coefficient"); hint.id = f.id + "-hint"; f.wrap.insertBefore(hint, f.error);
    input.type = "text"; input.id = f.id; input.inputMode = "decimal"; input.maxLength = 8; input.autocomplete = "off"; input.placeholder = "np. 1,2"; notLogin(input); input.dataset.own = key;
    f.error.hidden = false; f.error.textContent = "Wpisz liczbę od 0,5 do 2, najwyżej 4 cyfry po przecinku, np. 1,2.";
    f.control.append(input); below.append(f.error, offer); f.wrap.append(below);
    function mark(left) {
      var wrong = left && ownWrong(group);
      // Why: the unseen error keeps its line, so showing it on the way out of the field does not move what is being pressed.
      f.error.classList.toggle("is-reserved", !wrong);
      input.setAttribute("aria-invalid", String(wrong)); input.setAttribute("aria-describedby", hint.id + (wrong ? " " + f.error.id : ""));
      return wrong;
    }
    function others() { var own = ownCoefficient(group); return own === null ? [] : valid.filter(function (other) { return other !== group && ownCoefficient(other) !== own; }); }
    // Why: the value is copied, not linked, so a later edit is offered again instead of changing another group unseen.
    function pass() {
      var rest = others(), value = hospital.written(ownCoefficient(group)), named = rest.length > 1 ? "pozostałych grup" : rest[0].group;
      rest.forEach(function (other) { ownCoefficients[ownKey(other)] = value; });
      passed = "Wpisano " + value + " także dla " + named + "."; ownSay(""); syncSetActive(); repaint(offer); offer.firstElementChild.focus({ preventScroll: true });
    }
    function paint() {
      var rest = others();
      if (input.value !== (ownCoefficients[key] || "")) { input.value = ownCoefficients[key] || ""; mark(true); }
      if (rest.length) passed = "";
      var text = passed || (rest.length ? "Użyj " + hospital.written(ownCoefficient(group)) + " także dla " + (rest.length > 1 ? "pozostałych grup" : rest[0].group) : "");
      if (offer.textContent === text) return;
      offer.replaceChildren();
      if (passed) { var said = el("p", text, "own-passed"); said.tabIndex = -1; offer.append(said); }
      else if (text) button(offer, text, "button button-quiet", pass);
    }
    // Why: Chrome also fires change and blur on a focused field that a new answer removes, so it is left only if it is still on the page after the event.
    function leave() { queueMicrotask(function () { if (input.isConnected && mark(true)) ownSay(f.label.textContent + ": " + f.error.textContent); if (input.isConnected) repaint(input); }); }
    input.addEventListener("input", function () {
      ownCoefficients[key] = input.value; passed = ""; mark(false); repaint(input); sayResult(group, valid); syncSetActive();
    });
    input.addEventListener("change", leave);
    input.addEventListener("blur", leave);
    input.value = ownCoefficients[key] || ""; mark(typing !== key);
    return { paint: paint, typed: function () { return f.error.classList.contains("is-reserved"); } };
  }
  function modifierBox(parent, group, day) {
    var list = group.final_points ? group.final_points.modifiers.filter(function (m) { return m.outcome === "possible" || m.outcome === "applied"; }) : [];
    if (!list.length) return;
    var box = el("fieldset", undefined, "modifier-box");
    box.append(el("legend", "Modyfikatory dla tej grupy"), el("p", "Zaznacz tylko, jeśli dokumentacja i umowa potwierdzają wszystkie warunki. Zaznaczenie przelicza wynik.", "group-help"));
    list.forEach(function (m) {
      var label = el("label", undefined, "modifier"), input = el("input"); input.type = "checkbox"; input.checked = m.outcome === "applied"; input.dataset.symbol = m.symbol;
      // A confirmation re-evaluates on its own; the form-level edit handler must not cancel it.
      input.addEventListener("input", function (event) { event.stopPropagation(); });
      input.addEventListener("change", function (event) {
        event.stopPropagation();
        declared = declared.filter(function (s) { return s !== m.symbol && s !== FORMER_SYMBOLS[m.symbol]; }); if (input.checked) declared.push(m.symbol);
        declared.sort(); focusSymbol = m.symbol; refresh(0);
      });
      var text = el("span"); text.append(el("span", "Potwierdzam warunki: " + modifierName(m), "modifier-name")); var needs = hospital.condition(m.symbol, group.group, day); if (needs) text.append(el("span", needs, "modifier-needs"));
      text.append(el("span", m.outcome === "applied" ? "zastosowano" : modifierWorth(m, group.final_points), "group-help"));
      label.append(input, text); box.append(label);
    });
    parent.append(box);
  }
  function firstReason(group) {
    var leaf = group.trace.filter(function (e) { return e.kind !== "all" && e.kind !== "any"; });
    var failed = leaf.filter(function (e) { return e.verdict === (group.status === "invalid" ? "not_met" : "undetermined"); })[0];
    if (failed) { var detail = observed(failed); return describe(failed) + (detail ? " (" + detail + ")" : ""); }
    var reasons = group.reasons.map(function (reason, i) { return [reason, group.explanations[i]]; }).filter(function (pair) { return pair[0] !== "routing_not_restricted" && pair[0] !== "conservative_allowed"; });
    return reasons.length ? reasons[0][1] : "Część warunków nie ma obsługiwanej interpretacji.";
  }

  // Why: read off the painted rule tree, so the copied reasons are the ones on the page.
  function reasonLines(group) {
    if (!group.trace.length) return ["Brak warunków do oceny w źródle."];
    var tree = ruleTree(group);
    return Array.prototype.map.call(tree.querySelectorAll(".rule"), function (rule) {
      var verdict = Object.keys(SPOKEN).filter(function (name) { return rule.classList.contains("rule-" + name); })[0], detail = rule.querySelector(":scope > .rule-line > .rule-detail"), depth = 0;
      for (var above = rule.parentElement.closest(".rule"); above; above = above.parentElement.closest(".rule")) depth++;
      return "  ".repeat(depth) + "- " + SPOKEN[verdict] + rule.querySelector(".rule-text").textContent + (detail ? " (" + detail.textContent + ")" : "");
    });
  }
  function warningTexts(group) { return (group.warnings || []).map(function (warning) { return warning.message; }); }
  function warn(parent, texts) { texts.forEach(function (text) { parent.append(el("p", text, "group-notice")); }); }
  function applied(group) { return group.final_points ? group.final_points.modifiers.filter(function (m) { return m.outcome === "applied"; }) : []; }
  function worth(group) { return (group.final_points || group.base_points).total_hundredths; }
  function copiedPoints(group, valid) {
    var now = counted(group, valid), given = "współczynnikiem szpitala " + now.own + " podanym przez użytkownika";
    if (now.own === null) return points(now.total) + ", " + stayText(group, declaredText(group) + (now.bare ? ", bez współczynnika szpitala" : ""));
    return points(now.total) + ", " + (now.total === null ? now.basis.replace("Twój współczynnik", "współczynnik szpitala") : applied(group).length ? declaredText(group) + " i " + given : "ze " + given);
  }
  function resultText(data, valid, note) {
    var top = valid[0], confirmed = applied(top), own = counted(top, valid).own !== null, bare = points(top.base_points.total_hundredths);
    var lines = ["Grupa JGP: " + top.group + " " + top.title,
      "Punkty: " + copiedPoints(top, valid) + (!own && worth(top) !== top.base_points.total_hundredths ? "; bazowe " + bare : "")];
    if (own) lines.push("Punkty z katalogu: " + bare + ", " + stayText(top, "bez modyfikatorów"));
    if (data.tariff_notice) lines.push(data.tariff_notice);
    lines = lines.concat(warningTexts(top));
    if (confirmed.length) lines.push("Zastosowano: " + confirmed.map(modifierName).join(", "));
    lines = lines.concat(top.final_points ? top.final_points.notes : [], "Katalog " + top.catalog + (top.product_code ? ", produkt " + top.product_code : ""), note);
    if (valid.length > 1) lines.push("Inne możliwe grupy: " + valid.slice(1).map(function (group) { var now = counted(group, valid); return group.group + " " + group.title + " (" + (now.own === null ? points(now.total) + (now.bare ? ", bez współczynnika szpitala" : "") : copiedPoints(group, valid)) + ")"; }).join("; "));
    valid.slice(1).forEach(function (group) { warningTexts(group).forEach(function (text) { lines.push(group.group + ": " + text); }); });
    lines = lines.concat("", "Dlaczego ta grupa:", reasonLines(top));
    if (routingNote(top)) lines.push(routingNote(top));
    lines.push("", "Dzień świadczenia: " + pl(data.service_date));
    if (data.sources.order_number && !data.tariff_notice) lines.push("Według zarządzenia NFZ " + data.sources.order_number + ". Nowsze mogą to zmienić.");
    return lines.concat(data.disclaimer, "minoshealth.pl/gruper").join("\n").replace(/\u00a0/g, " ");
  }
  function copyRow(text) {
    var row = el("div", undefined, "result-copy"), said = el("span"), clearing; said.setAttribute("role", "status");
    button(row, "Kopiuj wynik", "button button-quiet", function () {
      window.clearTimeout(clearing);
      if (result.classList.contains("is-stale")) { said.textContent = "Nie skopiowano, wynik nieaktualny."; return; }
      navigator.clipboard.writeText(text()).then(function () {
        said.textContent = "Skopiowano";
        clearing = window.setTimeout(function () { said.textContent = ""; }, COPIED_MS);
      }, function () { said.textContent = "Nie udało się skopiować."; });
    });
    row.append(said); return row;
  }

  // Why: the row the code lands in may be off screen, so the result takes the focus and its status names the code.
  function addMissing(hint, entry) {
    if (result.classList.contains("is-stale")) return false;
    var procedure = hint.kind === "procedure", empty = (procedure ? procedures : secondary).filter(function (item) { return !filled(item) && !(item.date && item.date.value) && item.where.select.value === (procedure ? "" : "episode"); })[0];
    var item = empty || addCode(procedure ? "procedure" : "secondary");
    if (!item) return false;
    item.search.set({ value: entry.code, label: entry.title || entry.code }); touched.add(item.search.input);
    addedCode = entry.code; addedNeeds = hint.needs; head.focus(); refresh(0); return true;
  }
  function listSearch(hint) {
    var entries = hint.codes.map(function (entry) { return { code: entry.code, title: entry.title, folded: fold(entry.code + " " + (entry.title || "")) }; });
    var idle = "Wpisz fragment nazwy lub kod.";
    return {
      browse: function (show) { show(entries.slice(0, BROWSED_CODES), "", entries.length > BROWSED_CODES ? "Pokazuję pierwsze " + BROWSED_CODES + " z " + entries.length + " kodów. Wpisz fragment nazwy lub kod, aby zawęzić." : "Cała lista według numerów. Możesz też wpisać fragment nazwy lub kod."); },
      placeholder: "nazwa albo kod", idle: idle, empty: "Na tej liście nie ma takiej pozycji.", failed: "", delay: 60,
      lookup: function (query, done) {
        var words = fold(query).split(/\s+/), hits = entries.filter(function (entry) { return words.every(function (word) { return entry.folded.indexOf(word) >= 0; }); });
        done(hits.slice(0, MATCHES_SHOWN), hits.length > MATCHES_SHOWN ? "Pokazuję " + MATCHES_SHOWN + " z " + hits.length + " pasujących." : ""); return null;
      },
      render: function (entry) { return [chip(entry.code), el("span", entry.title, "suggestion-label")]; },
      pick: function (entry) { return addMissing(hint, entry) ? { value: entry.code, label: entry.title || entry.code } : { value: "", label: "", hint: idle }; }
    };
  }
  function missingBox(data, groups) {
    var hints = data.missing_codes || [];
    if (!hints.length) return;
    var box = el("section", undefined, "missing-box"), list = el("ul", undefined, "missing-groups");
    box.append(el("h3", "Brakuje jednego kodu"), el("p", hints[0].explanation, "group-help"));
    var shown = new Map();
    hints.forEach(function (hint) { var key = hint.catalog + "/" + hint.group; shown.set(key, (shown.get(key) || []).concat(hint)); });
    shown.forEach(function (ways) {
      var first = ways[0], group = groups.filter(function (g) { return g.group === first.group && g.catalog === first.catalog; })[0], item = el("li"), name = el("p", undefined, "missing-group"), code = chip(first.group);
      item.dataset.group = first.group; code.id = "missing-" + (++nextId);
      name.append(code, el("span", " " + (group ? group.title : ""))); item.append(name);
      if (ways.length > 1) item.append(el("p", "Wystarczy jedno z dwojga: procedura albo rozpoznanie."));
      ways.forEach(function (hint) { missingWay(item, hint, code.id); });
      list.append(item);
    });
    box.append(list);
    if (data.missing_codes_total > shown.size) box.append(el("p", "Takich grup jest " + data.missing_codes_total + ", pokazujemy " + shown.size + ". Pozostałe są niżej, wśród pozostałych kandydatów.", "group-help"));
    answer.append(box);
  }
  function missingWay(item, hint, groupId) {
    var needed = el("p", (hint.kind === "procedure" ? "Potrzebna jest jeszcze jedna procedura" : "Potrzebne jest jeszcze jedno rozpoznanie współistniejące") + (hint.lists.length ? " z listy " + hint.lists.map(listName).join(" lub ") : "") + ".");
    item.append(needed);
    if (hint.codes.length > FEW_CODES) {
      var search = combobox(item, "Szukaj na tej liście (" + hint.codes.length + " " + plural(hint.codes.length, "kod", "kody", "kodów") + ")", listSearch(hint)), input = search.input;
      needed.id = input.id + "-needed"; search.label.id = input.id + "-label";
      input.setAttribute("aria-labelledby", search.label.id + " " + groupId);
      input.setAttribute("aria-describedby", needed.id + " " + input.getAttribute("aria-describedby"));
      return;
    }
    var codes = el("ul", undefined, "missing-codes");
    hint.codes.forEach(function (entry) {
      var row = el("li"), add = button(row, "", "missing-code", function () { addMissing(hint, entry); });
      add.append(chip(entry.code), el("span", entry.title, "missing-title"), el("span", "Dodaj", "missing-add")); codes.append(row);
    });
    item.append(codes);
  }

  var finalStatus = "", resultPeek = "";
  function render(data) {
    var typing = document.activeElement && document.activeElement.dataset.own, caret = typing ? [document.activeElement.selectionStart, document.activeElement.selectionEnd] : null;
    setStale(false); answer.replaceChildren();
    if (data.status !== "evaluated") {
      painted = "report";
      head.replaceChildren(el("p", "Zestaw reguł nie zawiera katalogów produktów aktu obowiązującego w dniu świadczenia, więc nie można ustalić, które procedury wyłączają podane produkty. Kwalifikacja nie została oceniona.", "group-notice"));
      finalStatus = status.textContent = "Brak oceny dla tego raportu produktów."; peek("Brak oceny");
      return;
    }
    var order = data.ranking.map(function (r) { return r.catalog + "/" + r.group; });
    var groups = data.groups.slice(), valid = order.map(function (key) { return groups.filter(function (g) { return g.catalog + "/" + g.group === key; })[0]; }).filter(Boolean);
    var n = valid.length, top = valid[0], paints = [], fieldsOf = new Map();
    // Why: the numbers stand above the field being typed in, so the page scrolls by what a longer line pushes and the field stays under the eyes.
    function repaint(anchor) {
      var before = anchor && anchor.getBoundingClientRect().top;
      paints.forEach(function (paint) { paint(); });
      var moved = anchor ? anchor.getBoundingClientRect().top - before : 0;
      if (moved && result.scrollHeight > result.clientHeight && getComputedStyle(result).overflowY === "auto") { result.scrollTop += moved; moved = anchor.getBoundingClientRect().top - before; }
      if (moved) window.scrollBy({ top: moved, behavior: "instant" });
    }
    painted = n ? "result" : "none";
    var lead = el("div", undefined, "result-lead" + (n ? "" : " is-empty"));
    if (top) {
      var note = n > 1 ? n + " " + plural(n, "grupa spełnia", "grupy spełniają", "grup spełnia") + " warunki. Wybór należy do świadczeniodawcy." : "Jedyna grupa, której obsługiwane warunki są spełnione.";
      if (data.tariff_notice && n > 1) warn(lead, [data.tariff_notice]);
      var rows = n > 1 ? el("ul", undefined, "lead-rows") : null;
      valid.forEach(function (group) {
        var row = rows ? el("li", undefined, "lead-row") : lead, amount = el("p", undefined, "lead-points"), number = el("strong"), based = el("span", undefined, "lead-basis"), skipped = el("p", "Twój współczynnik pominięty: popraw wartość.", "lead-skipped");
        var name = el("p", undefined, "lead-group"), title = el("span", group.title, "lead-title"); name.append(el("span", group.group, "group-code"), title); amount.append(number, based);
        if (rows) { row.dataset.group = group.group; title.title = group.title; row.append(name, amount, skipped); rows.append(row); }
        else { row.append(amount, skipped); if (data.tariff_notice) warn(row, [data.tariff_notice]); row.append(name); warn(row, warningTexts(group)); }
        paints.push(function () {
          var now = counted(group, valid), own = fieldsOf.get(group);
          put(number, points(now.total)); put(based, now.basis); skipped.hidden = !ownWrong(group) || own.typed();
        });
      });
      if (rows) lead.append(rows);
      lead.append(el("p", note, "lead-note"));
      if (navigator.clipboard) lead.append(copyRow(function () { return resultText(data, valid, note.replace(". Wybór", "; wybór")); }));
    } else lead.append(el("p", "Żadna grupa nie spełnia obsługiwanych warunków", "lead-none"), el("p", "Brak grupy w tej ocenie nie dowodzi braku możliwej grupy. Sprawdź kandydatów poniżej.", "lead-note"));
    head.replaceChildren(lead);
    paints.push(function () {
      var now = top && counted(top, valid);
      resultPeek = top ? top.group + " · " + points(now.total) + (now.own !== null && now.total !== null ? " z Twoim współczynnikiem" : (data.tariff_notice ? ", bazowe" : "") + (now.bare ? ", bez Twojego współczynnika" : "")) : "Brak grupy";
      if (!result.classList.contains("is-stale")) peek(resultPeek);
    });
    finalStatus = status.textContent = n ? "Gotowe: " + n + " " + plural(n, "grupa spełnia", "grupy spełniają", "grup spełnia") + " obsługiwane warunki." : "Gotowe: żadna grupa nie spełnia obsługiwanych warunków.";
    var added = addedCode && data.preparation.procedures.concat(data.preparation.secondary_diagnoses).filter(function (fact) { return fact.code === addedCode; })[0];
    if (added) status.textContent = "Dodano " + addedCode + ". " + (addedNeeds.length && added.outcome === "unresolved" ? "Podaj też " + addedNeeds.map(function (need) { return NEEDED[need]; }).join(" i ") + " wykonania tej procedury. " : "") + finalStatus;
    addedCode = "";
    var ranked = valid.some(function (group) { return applied(group).length; }) ? "punktów z potwierdzonymi modyfikatorami." : "punktów bez modyfikatorów.";
    if (n) {
      var ordering = el("p", undefined, "group-help"); answer.append(ordering);
      paints.push(function () { put(ordering, "Kolejność według " + (data.tariff_status === "bound" ? ranked : "punktów bazowych.") + (n > 1 && valid.some(function (group) { return ownCoefficient(group) !== null; }) ? " Twój współczynnik jej nie zmienia." : "")); });
    }
    if (!n && data.tariff_notice) warn(answer, [data.tariff_notice]);
    if (data.preparation.products.length) {
      var reported = el("section", undefined, "product-effects"), plist = el("ul");
      reported.append(el("h3", "Produkty w raporcie"));
      data.preparation.products.forEach(function (product) {
        var item = el("li", undefined, "product-" + product["class"]), line = el("p");
        var kind = product["class"] === "W" && !(product.started_on && product.ended_on) ? "Wpartial" : product["class"];
        line.append(chip(product.code), el("span", " " + (product.name || (product["class"] === "unknown" ? "Kod nieustalony w katalogach aktu" : "Bez nazwy w katalogu"))));
        item.append(line, el("p", (product.started_on || product.ended_on ? (pl(product.started_on) || "?") + " - " + (pl(product.ended_on) || "?") + ": " : "") + (PRODUCT_CLASS[kind] || ""), "group-help"));
        plist.append(item);
      });
      reported.append(plist);
      [["product_w_interval", "Pominięte procedury: "], ["product_interval_possible", "Procedury nierozstrzygnięte przez produkty: "]].forEach(function (pair) {
        var codes = data.preparation.trace.filter(function (d) { return d.phase === "procedure_product" && d.reason === pair[0]; }).map(function (d) { return (data.preparation.procedures[d.ordinal - 1] || {}).code; }).filter(Boolean);
        if (codes.length) reported.append(el("p", pair[1] + codes.join(", "), "group-help"));
      });
      if (data.preparation.ward_adjusted_days === null) reported.append(el("p", "Czas pobytu po wyłączeniach pozostaje nieustalony, więc warunki czasu pobytu są nierozstrzygnięte.", "group-help"));
      answer.append(reported);
    }
    valid.forEach(function (group, index) {
      var card = el("article", undefined, "verdict-group group-valid" + (index === 0 ? " is-top" : "")); card.dataset.group = group.group;
      var top2 = el("div", undefined, "verdict-head"), name2 = el("div", undefined, "verdict-name"), worth2 = el("div", undefined, "verdict-points");
      var catalog = el("span", "Katalog " + group.catalog + (group.product_code ? ", produkt " + group.product_code : ""), "group-help");
      var based = group.final_points && group.final_points.total_hundredths !== group.base_points.total_hundredths ? el("span", "bazowe " + points(group.base_points.total_hundredths), "group-help") : null;
      // Why: the lead already names the only qualifying group and its points, so its card keeps just what the lead lacks.
      if (n === 1) { card.classList.add("is-sole"); name2.append(catalog); if (based) name2.append(based); top2.append(name2); }
      else {
        name2.append(el("span", group.group, "group-code"), el("span", group.title, "group-title"), catalog);
        var number = el("strong"), said = el("span", undefined, "group-help"); worth2.append(number, said);
        if (based) worth2.append(based);
        top2.append(name2, worth2);
        paints.push(function () { var now = counted(group, valid); put(number, points(now.total)); put(said, now.basis); });
      }
      if (based) paints.push(function () { based.hidden = counted(group, valid).own !== null; });
      card.append(top2);
      if (n > 1) warn(card, warningTexts(group));
      if (group.final_points) group.final_points.notes.forEach(function (note) { card.append(el("p", note, "group-help")); });
      modifierBox(card, group, data.service_date);
      var own = ownField(card, group, valid, typing, repaint); fieldsOf.set(group, own); paints.push(own.paint);
      explain(card, group, index === 0);
      answer.append(card);
    });
    repaint();
    // Why: a sentence about the answer before this one would read out points that no longer stand.
    if (ownHeard) { var heard = valid.filter(function (group) { return ownKey(group) === ownHeard && ownHeard === typing; })[0]; if (heard) sayResult(heard, valid); else ownSay(""); }
    missingBox(data, groups);
    if (data.near_misses.length) {
      var checks = el("section", undefined, "doc-checks");
      checks.append(el("h3", "Do sprawdzenia w dokumentacji"), el("p", data.near_misses[0].explanation, "group-help"));
      var list = el("ul");
      data.near_misses.forEach(function (miss) {
        var group = groups.filter(function (g) { return g.group === miss.group && g.catalog === miss.catalog; })[0];
        var rule = group && group.trace.filter(function (e) { return e.node === miss.node; })[0], seen = rule ? observed(rule) : "";
        list.append(el("li", miss.group + (group ? " (" + group.title + ")" : "") + ": sprawdź " + FACT[miss.fact] + "." + (rule ? " Warunek grupy: " + describe(rule) + (seen ? "; " + seen : "") + "." : "")));
      });
      checks.append(list); answer.append(checks);
    }
    var rest = groups.filter(function (g) { return g.status !== "valid"; });
    if (rest.length) {
      var others = el("details", undefined, "other-candidates"); others.open = !n;
      others.append(el("summary", "Pozostali kandydaci (" + rest.length + ")"));
      [["invalid", "Nie spełniają warunków"], ["undetermined", "Nierozstrzygnięte"]].forEach(function (pair) {
        var part = rest.filter(function (g) { return g.status === pair[0]; }); if (!part.length) return;
        others.append(el("h4", pair[1] + " (" + part.length + ")"));
        var plist2 = el("ul", undefined, "candidate-list");
        part.forEach(function (group) {
          var item = el("li", undefined, "candidate group-" + group.status); item.dataset.group = group.group;
          var line = el("p"); line.append(chip(group.group), el("span", " " + group.title));
          item.append(line, el("p", firstReason(group), "group-help")); if (group.status !== "invalid") warningTexts(group).forEach(function (text) { item.append(el("p", text, "candidate-notice")); }); explain(item, group, false); plist2.append(item);
        });
        others.append(plist2);
      });
      answer.append(others);
    }
    if (!groups.length) answer.append(el("p", "Żaden kod nie trafił na listy kierunkowe. To nie dowodzi braku możliwej grupy.", "group-help"));
    var about = el("details", undefined, "about-result"); about.append(el("summary", "Zakres oceny i założenia"), el("p", data.disclaimer));
    data.limitations.forEach(function (text) { about.append(el("p", text, "group-help")); }); answer.append(about);
    var tech = el("details", undefined, "result-technical"); tech.append(el("summary", "Szczegóły techniczne"));
    var prep = el("details"); prep.append(el("summary", "Przygotowanie faktów i wyłączenia"));
    data.preparation.trace.forEach(function (event) { prep.append(el("p", event.explanation, "group-help")); }); tech.append(prep);
    var skippedCount = data.not_evaluated.reduce(function (sum, entry) { return sum + Object.keys(entry.groups).reduce(function (k, catalog) { return k + entry.groups[catalog].length; }, 0); }, 0);
    var skipped = el("details"); skipped.append(el("summary", "Grupy poza oceną (" + skippedCount + ")"));
    data.not_evaluated.forEach(function (entry) { skipped.append(el("p", entry.explanation)); Object.keys(entry.groups).forEach(function (catalog) { skipped.append(el("p", catalog + ": " + entry.groups[catalog].join(", "), "group-help")); }); });
    tech.append(skipped);
    var identity = el("details"); identity.append(el("summary", "Tożsamość zestawu reguł"), el("pre", JSON.stringify({ dataset_id: data.dataset_id, database_sha256: data.database_sha256, sources: data.sources }, null, 2))); tech.append(identity);
    var raw = el("details"); raw.append(el("summary", "Pełny wynik JSON v1"), el("pre", JSON.stringify(data, null, 2))); tech.append(raw);
    answer.append(tech);
    var resumed = typing && Array.from(answer.querySelectorAll("input[data-own]")).filter(function (input) { return input.dataset.own === typing; })[0];
    if (resumed) { resumed.focus({ preventScroll: true }); resumed.setSelectionRange(caret[0], caret[1]); }
    // Why: the answer to a tick gives the focus back to its box, unless the user has moved on to type a coefficient.
    var box = focusSymbol && !resumed && answer.querySelector("input[data-symbol='" + focusSymbol + "']"); focusSymbol = "";
    if (box) box.focus({ preventScroll: true });
  }

  function currentOwnMap() {
    var out = {};
    Object.keys(ownCoefficients).forEach(function (key) {
      var parsed = hospital.coefficient(ownCoefficients[key] || "");
      if (parsed !== null) out[key] = hospital.written(parsed);
    });
    return out;
  }
  function currentSetDraft(includeOwn) {
    if (!sets) return null;
    var firstWard = wards.length ? wards[0].search.input.value.trim() : "";
    return sets.cleanSet({
      ward: firstWard,
      hospitalization: radio("hospitalization") || "hospitalization",
      principal: code(principal),
      procedures: procedures.map(code).filter(Boolean),
      secondary: secondary.map(code).filter(Boolean),
      modifiers: declared.slice(),
      own: includeOwn ? currentOwnMap() : {}
    }, { strict: false, requireId: false, requireName: false, includeOwn: includeOwn });
  }
  function formHasAnySetInput() {
    var firstWard = wards.length ? wards[0].search.input.value.trim() : "";
    return Boolean(firstWard || code(principal) || procedures.some(filled) || secondary.some(filled));
  }
  function activeSetEdited() {
    if (!activeSet) return false;
    if (wards.length > 1) return true;
    return !sets.sameFacts(currentSetDraft(true), activeSet.facts);
  }
  function hydrateWardLabels() {
    wards.forEach(function (ward) {
      var codeValue = ward.search.input.value.trim();
      if (/^\d{4}$/.test(codeValue) && !ward.search.state.label && specialtyByCode.has(codeValue)) {
        var picked = wardPick({ code: codeValue, everyday: everydayOf(codeValue) });
        ward.search.set({ value: picked.value, label: picked.label, hint: picked.hint });
      }
    });
    wardOptions();
  }
  function saySetFeedback(text) {
    var node = byId("set-feedback");
    if (!node) return;
    window.clearTimeout(setFeedbackTimer);
    if (!text) { node.textContent = ""; return; }
    // Why: VoiceOver skips an identical live-region string, so a repeated notice adds a non-breaking space.
    var spoken = text === lastSetFeedback ? text + "\u00a0" : text;
    lastSetFeedback = text;
    node.textContent = spoken;
    setFeedbackTimer = window.setTimeout(function () { node.textContent = ""; }, SAID_MS);
  }
  function syncSetActive() {
    var bar = byId("set-active-bar"), text = byId("set-active-text"), saveShared = byId("save-shared-set");
    if (!bar || !text || !saveShared) return;
    var readyButtons = byId("ready-sets") ? byId("ready-sets").querySelectorAll(".set-chip") : [];
    readyButtons.forEach(function (btn) { btn.setAttribute("aria-pressed", String(Boolean(activeSet && activeSet.ready && activeSet.id === btn.dataset.setId))); });
    var ownRows = byId("own-sets") ? byId("own-sets").querySelectorAll(".own-set-row") : [];
    ownRows.forEach(function (row) {
      var isOn = Boolean(activeSet && !activeSet.ready && !activeSet.shared && activeSet.id === row.dataset.setId);
      row.classList.toggle("is-active", isOn);
      var applyBtn = row.querySelector(".own-set-apply");
      if (applyBtn) applyBtn.setAttribute("aria-pressed", String(isOn));
    });
    if (!activeSet) { bar.hidden = true; text.textContent = ""; saveShared.hidden = true; return; }
    var edited = activeSetEdited();
    var label = activeSet.shared
      ? "Otwarto zestaw z linku" + (activeSet.name ? ": " + activeSet.name : "")
      : (activeSet.ready ? "Użyto zestawu: " : "Użyto własnego zestawu: ") + activeSet.name;
    put(text, label + (edited ? " (zmieniono)" : "") + ". Wszystkie pola możesz zmienić.");
    saveShared.hidden = !activeSet.shared;
    bar.hidden = false;
  }
  function setSaveError(message, badName) {
    var input = byId("set-name-input"), err = byId("set-name-error");
    if (!input || !err) return;
    err.hidden = !message;
    err.textContent = message || "";
    input.setAttribute("aria-invalid", message && badName ? "true" : "false");
    input.setAttribute("aria-describedby", message ? "set-name-hint set-name-error" : "set-name-hint");
    if (message) saySetFeedback(message);
  }
  function toggleSavePanel(open, prefill) {
    var panel = byId("save-set-panel"), toggle = byId("save-set-toggle"), input = byId("set-name-input");
    if (!panel || !toggle || !input) return;
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    setSaveError("");
    if (open) {
      input.value = typeof prefill === "string" ? prefill : (activeSet && activeSet.shared && activeSet.name ? activeSet.name : "");
      input.focus();
    }
  }
  function shareSet(entry, hadOwn) {
    if (!sets) return;
    var fragment = sets.encodeFragment(entry);
    if (!fragment) {
      saySetFeedback(sets.hasContent(entry) ? "Zestaw jest zbyt długi, aby zmieścić się w linku." : "Wpisz najpierw co najmniej rozpoznanie, procedurę lub oddział.");
      return;
    }
    if (!navigator.clipboard || !navigator.clipboard.writeText) {
      saySetFeedback("Kopiowanie do schowka jest niedostępne w tej przeglądarce.");
      return;
    }
    var url = window.location.origin + window.location.pathname + fragment;
    navigator.clipboard.writeText(url).then(function () {
      saySetFeedback(hadOwn ? "Skopiowano link do zestawu (bez dat, wieku i współczynnika szpitala)." : "Skopiowano link do zestawu (bez dat i wieku).");
    }, function () {
      saySetFeedback("Nie udało się skopiować linku.");
    });
  }
  function persistOwnSets(next) {
    var saved = sets.save(next);
    if (!saved.ok) {
      saySetFeedback(saved.error === "limit" ? "Przekroczono limit zapisanych zestawów w tej przeglądarce." : "Nie udało się zapisać zestawu w tej przeglądarce.");
      return false;
    }
    ownSets = next;
    renderOwnSets();
    syncSetActive();
    return true;
  }
  function renderReadySets() {
    var box = byId("ready-sets");
    if (!box || !sets) return;
    box.replaceChildren();
    sets.READY.forEach(function (entry) {
      var btn = button(box, entry.name, "set-chip", function () { applySet(entry); });
      btn.dataset.setId = entry.id;
      btn.setAttribute("aria-pressed", "false");
    });
  }
  function renderOwnSets() {
    var wrap = byId("own-sets-wrap"), list = byId("own-sets");
    if (!wrap || !list) return;
    list.replaceChildren();
    wrap.hidden = !ownSets.length;
    ownSets.forEach(function (entry, index) {
      var row = el("li", undefined, "own-set-row");
      row.dataset.setId = entry.id;
      if (renamingId === entry.id) {
        var box = el("div", undefined, "own-set-rename");
        var f = field(box, "Nowa nazwa zestawu");
        var input = el("input");
        input.type = "text"; input.id = f.id; input.maxLength = sets.MAX_NAME; input.autocomplete = "off"; input.value = entry.name; notLogin(input);
        f.control.append(input);
        var actions = el("div", undefined, "own-set-rename-actions");
        function commitRename() {
          var nextName = sets.cleanName(input.value);
          if (!nextName) {
            var bad = "Podaj nazwę zestawu (1-" + sets.MAX_NAME + " znaków).";
            f.error.hidden = false; f.error.textContent = bad;
            input.setAttribute("aria-invalid", "true"); input.setAttribute("aria-describedby", f.error.id);
            saySetFeedback(bad); input.focus();
            return;
          }
          var updated = ownSets.map(function (item) { return item.id === entry.id ? Object.assign({}, item, { name: nextName }) : item; });
          var previousRenaming = renamingId;
          renamingId = "";
          if (!persistOwnSets(updated)) { renamingId = previousRenaming; return; }
          if (activeSet && !activeSet.ready && !activeSet.shared && activeSet.id === entry.id) { activeSet.name = nextName; syncSetActive(); }
          saySetFeedback("Zmieniono nazwę zestawu na: " + nextName + ".");
          var focused = list.querySelector("[data-set-id='" + entry.id + "'] .own-set-apply");
          if (focused) focused.focus();
        }
        function cancelRename() {
          renamingId = "";
          renderOwnSets();
          var btn = list.querySelector("[data-set-id='" + entry.id + "'] .own-set-rename-btn");
          if (btn) btn.focus();
        }
        input.addEventListener("input", function () {
          f.error.hidden = true; f.error.textContent = "";
          input.setAttribute("aria-invalid", "false"); input.removeAttribute("aria-describedby");
        });
        input.addEventListener("keydown", function (event) {
          if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); commitRename(); }
          else if (event.key === "Escape") { event.preventDefault(); cancelRename(); }
        });
        button(actions, "Zapisz nazwę", "button button-small", commitRename);
        button(actions, "Anuluj", "button button-quiet button-small", cancelRename);
        box.append(actions);
        row.append(box);
        list.append(row);
        input.focus();
        input.select();
        return;
      }
      var applyBtn = button(row, entry.name, "own-set-apply", function () { applySet(entry); });
      applyBtn.setAttribute("aria-pressed", "false");
      var tools = el("div", undefined, "own-set-actions");
      var copyBtn = button(tools, "Kopiuj link", "link-button", function () { shareSet(entry, Object.keys(entry.own || {}).length > 0); });
      copyBtn.setAttribute("aria-label", "Kopiuj link do zestawu: " + entry.name);
      var renameBtn = button(tools, "Zmień nazwę", "link-button own-set-rename-btn", function () { renamingId = entry.id; renderOwnSets(); });
      renameBtn.setAttribute("aria-label", "Zmień nazwę zestawu: " + entry.name);
      var delBtn = button(tools, "Usuń", "link-button", function () {
        var remaining = ownSets.filter(function (item) { return item.id !== entry.id; });
        var previousRenaming = renamingId;
        renamingId = "";
        if (!persistOwnSets(remaining)) { renamingId = previousRenaming; return; }
        if (activeSet && !activeSet.ready && !activeSet.shared && activeSet.id === entry.id) {
          activeSet = null;
          syncSetActive();
          verifySetCodes(false);
        }
        saySetFeedback("Usunięto zestaw: " + entry.name + ".");
        var nextBtn = list.querySelectorAll(".own-set-apply")[Math.min(index, remaining.length - 1)];
        (nextBtn || byId("save-set-toggle")).focus();
      });
      delBtn.setAttribute("aria-label", "Usuń zestaw: " + entry.name);
      row.append(tools);
      list.append(row);
    });
    syncSetActive();
  }
  function invalidReasonText(check) {
    if (check.reason === "status") return " (status " + check.status + " w CZS)";
    if (check.reason === "before") return " (obowiązuje dopiero od " + pl(check.from) + ")";
    if (check.reason === "after") return " (obowiązywał do " + pl(check.to) + ")";
    return "";
  }
  function abortVerify() {
    clearTimeout(verifyTimer); verifyTimer = 0;
    verifyControllers.forEach(function (controller) { controller.abort(); });
    verifyControllers = [];
  }
  function scheduleVerifySetCodes(wait) {
    clearTimeout(verifyTimer); verifyTimer = 0;
    if (!activeSet) { verifySetCodes(false); return; }
    if (!wait) { verifySetCodes(false); return; }
    verifyTimer = setTimeout(function () { verifyTimer = 0; verifySetCodes(false); }, wait);
  }
  function setBelongs(facts, system, codeValue) {
    if (!facts) return false;
    if (system === "icd9-pl") return facts.procedures.indexOf(codeValue) >= 0;
    return facts.principal === codeValue || facts.secondary.indexOf(codeValue) >= 0;
  }
  function verifySetCodes(force) {
    var notice = byId("set-invalid-codes");
    if (!notice || !sets) return;
    if (!activeSet) { abortVerify(); verifyGen++; verifiedKey = ""; put(notice, ""); return; }
    var facts = activeSet.facts, rows = [];
    if (principal && CODE.test(code(principal)) && setBelongs(facts, "icd10-pl", code(principal))) rows.push({ item: principal, system: "icd10-pl", code: code(principal) });
    procedures.forEach(function (item) { var c = code(item); if (CODE.test(c) && setBelongs(facts, "icd9-pl", c)) rows.push({ item: item, system: "icd9-pl", code: c }); });
    secondary.forEach(function (item) { var c = code(item); if (CODE.test(c) && setBelongs(facts, "icd10-pl", c)) rows.push({ item: item, system: "icd10-pl", code: c }); });
    var day = serviceDate();
    var scope = day || ((releases["icd10-pl"] ? releases["icd10-pl"].release_id : "") + "|" + (releases["icd9-pl"] ? releases["icd9-pl"].release_id : ""));
    var key = scope + "|" + rows.map(function (r) { return r.system + ":" + r.code; }).join(",");
    if (!force && key === verifiedKey) return;
    abortVerify();
    verifiedKey = key;
    var version = ++verifyGen;
    if (!rows.length) { put(notice, ""); return; }
    var unique = [], seen = Object.create(null);
    rows.forEach(function (r) {
      var id = r.system + "|" + r.code;
      if (!seen[id]) { seen[id] = true; unique.push({ id: id, system: r.system, code: r.code }); }
    });
    // Why: bound concurrent verification requests so a large set never exhausts the reference API pool.
    var results = [], nextIndex = 0, workers = Math.min(4, unique.length);
    function worker() {
      if (nextIndex >= unique.length || version !== verifyGen) return Promise.resolve();
      var pair = unique[nextIndex++];
      var release = releases[pair.system];
      if (!day && !release) { results.push([pair.id, { valid: true, unverified: true, label: "" }]); return worker(); }
      var cacheKey = pair.system + "|" + (day || release.release_id) + "|" + pair.code;
      if (codeCache.has(cacheKey)) { results.push([pair.id, codeCache.get(cacheKey)]); return worker(); }
      var controller = new AbortController();
      verifyControllers.push(controller);
      var body = day ? { system: pair.system, service_date: day, query: pair.code, limit: 5 } : { system: pair.system, release_id: release.release_id, query: pair.code, limit: 5 };
      return window.MinosRequest("/api/v1/search", { method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store", credentials: "omit", signal: controller.signal, body: JSON.stringify(body) }, { retry: false }).then(function (data) {
        var verdict = sets.checkCodeHit(pair.system, pair.code, data.results || [], day);
        codeCache.set(cacheKey, verdict);
        results.push([pair.id, verdict]);
      }).catch(function () {
        results.push([pair.id, { valid: true, unverified: true, label: "" }]);
      }).then(worker);
    }
    var jobs = [];
    for (var w = 0; w < workers; w++) jobs.push(worker());
    Promise.all(jobs).then(function () {
      if (version !== verifyGen || !activeSet) return;
      var byIdMap = new Map(results), invalidList = [], seenInvalid = Object.create(null);
      rows.forEach(function (r) {
        var verdict = byIdMap.get(r.system + "|" + r.code);
        if (!verdict || verdict.unverified) return;
        if (verdict.valid) {
          if (code(r.item) === r.code) {
            r.item.search.set({ value: r.code, label: verdict.label, hint: verdict.label || r.code });
          }
          return;
        }
        if (code(r.item) === r.code) {
          var detail = invalidReasonText(verdict);
          r.item.search.state.label = "";
          r.item.search.hint.textContent = "Kod " + r.code + (day ? " nie obowiązuje w dniu " + pl(day) : " nie obowiązuje w bieżącym słowniku") + detail + ".";
        }
        if (!seenInvalid[r.code]) { seenInvalid[r.code] = true; invalidList.push(r.code + invalidReasonText(verdict)); }
      });
      if (!invalidList.length) { put(notice, ""); return; }
      var when = day ? " w dniu świadczenia " + pl(day) : " w bieżącym słowniku";
      put(notice, invalidList.length === 1
        ? "Kod " + invalidList[0] + " z zestawu nie obowiązuje" + when + ". Został w formularzu - sprawdź w dokumentacji."
        : "Kody " + invalidList.join(", ") + " z zestawu nie obowiązują" + when + ". Zostały w formularzu - sprawdź w dokumentacji.");
    });
  }
  function applySet(entry) {
    if (!sets || !entry) return;
    pendingSharedSet = null;
    [principal].concat(secondary, procedures, wards).filter(Boolean).forEach(function (r) { r.search.close(); });
    hideTip(true); calendar.close(false);
    ownCoefficients = entry.own ? Object.assign({}, entry.own) : {};
    ownSay("");
    declared = (entry.modifiers || []).slice().sort();
    addedCode = "";
    var modeInput = form.querySelector("input[name=hospitalization][value='" + (entry.hospitalization || "hospitalization") + "']");
    if (modeInput) modeInput.checked = true;
    wards = []; secondary = []; procedures = []; principal = null;
    ["wards", "principal", "secondary", "procedures"].forEach(function (id) { byId(id).replaceChildren(); });
    var firstWard = addWard();
    if (entry.ward && firstWard) {
      var official = specialtyByCode.get(entry.ward);
      var picked = official ? wardPick({ code: entry.ward, everyday: everydayOf(entry.ward) }) : { value: entry.ward, label: "", hint: entry.ward };
      firstWard.search.set(picked);
      touched.add(firstWard.search.input);
    }
    var mainDiag = addCode("principal");
    if (entry.principal && mainDiag) {
      mainDiag.search.set({ value: entry.principal, label: "", hint: entry.principal });
      touched.add(mainDiag.search.input);
    }
    var procCodes = entry.procedures && entry.procedures.length ? entry.procedures : [""];
    procCodes.forEach(function (procCode) {
      var item = addCode("procedure");
      if (procCode && item) {
        item.search.set({ value: procCode, label: "", hint: procCode });
        touched.add(item.search.input);
      }
    });
    (entry.secondary || []).forEach(function (secCode) {
      var item = addCode("secondary");
      if (secCode && item) {
        item.search.set({ value: secCode, label: "", hint: secCode });
        touched.add(item.search.input);
      }
    });
    wardOptions();
    verifiedKey = "";
    activeSet = {
      id: entry.id || "",
      name: entry.name || "",
      ready: Boolean(entry.ready),
      shared: Boolean(entry.shared),
      facts: sets.cleanSet(entry, { strict: false, requireId: false, requireName: false, includeOwn: true })
    };
    toggleSavePanel(false);
    if (entry.name) saySetFeedback("Wypełniono zestaw: " + entry.name + ".");
    else if (entry.shared) saySetFeedback("Otwarto zestaw z linku.");
    refresh(0);
  }
  function applyPendingShared() {
    if (!pendingSharedSet) return;
    var shared = pendingSharedSet;
    pendingSharedSet = null;
    applySet(shared);
  }

  function clearCase() {
    ownCoefficients = {}; ownSay(""); sequence++; wantedKey = null; clearTimeout(timer); timer = 0;
    var wasRenaming = Boolean(renamingId);
    activeSet = null; verifiedKey = ""; abortVerify(); verifyGen++; renamingId = "";
    [principal].concat(secondary, procedures, wards).filter(Boolean).forEach(function (r) { r.search.close(); });
    form.reset(); touched = new WeakSet(); wards = []; secondary = []; procedures = []; products = []; principal = null; declared = []; addedCode = "";
    ["wards", "principal", "secondary", "procedures", "products"].forEach(function (id) { byId(id).replaceChildren(); });
    hideTip(true); calendar.close(false); toggleSavePanel(false);
    var invalidBox = byId("set-invalid-codes"); if (invalidBox) put(invalidBox, "");
    if (wasRenaming) renderOwnSets();
    addWard(); addCode("principal"); addCode("procedure"); defaultWard();
    syncChoices(); syncSetActive(); paintNeeds(problems());
  }

  form.addEventListener("input", function (event) {
    var target = event.target;
    if (target.closest && target.closest(".grouper-sets")) return;
    if (target.dataset && target.dataset.symbol) return;
    if (target.type !== "radio") touched.delete(target);
    if (target.classList && !(event.inputType || "").startsWith("delete")) { if (target.classList.contains("date-pl")) mask(target, [2, 2, 4]); else if (target.classList.contains("month-pl")) mask(target, [2, 4]); else if (target.id === "age" || target.id === "discharge-mode") target.value = target.value.replace(/\D/g, ""); }
    refresh(SETTLE_MS);
  });
  form.addEventListener("change", function (event) {
    if (event.target.closest && event.target.closest(".grouper-sets")) return;
    if (event.target.dataset && event.target.dataset.symbol) return;
    if (event.target.value) touched.add(event.target);
    refresh(event.target.matches("select, input[type=radio]") ? 0 : SETTLE_MS);
  });
  form.addEventListener("focusout", function (event) {
    var target = event.target;
    if (target.closest && target.closest(".grouper-sets")) return;
    if (!target.matches || !target.matches("input:not([type=radio]), select") || touched.has(target) || !target.value.trim()) return;
    touched.add(target); refresh(SETTLE_MS);
  });
  form.addEventListener("minos:picked", function (event) { touched.add(event.target); refresh(0); });
  form.addEventListener("submit", function (event) { event.preventDefault(); });
  byId("add-ward").addEventListener("click", function () {
    var first = wards[0];
    if (wards.length === 1 && !first.start.value && !first.end.value) { first.start.value = value("admitted"); first.end.value = value("discharged"); }
    var ward = addWard(); wardOptions(); refresh(0); if (ward) ward.search.input.focus();
  });
  byId("add-secondary").addEventListener("click", function () { var item = addCode("secondary"); refresh(0); if (item) item.search.input.focus(); });
  byId("add-procedure").addEventListener("click", function () { var item = addCode("procedure"); refresh(0); if (item) item.search.input.focus(); });
  byId("add-product").addEventListener("click", function () { var item = addProduct(); refresh(0); if (item) item.code.focus(); });
  form.querySelectorAll("input[name=product-report]").forEach(function (input) { input.addEventListener("change", function () { if (input.value === "present" && !products.length) addProduct(); }); });
  byId("clear-case").addEventListener("click", function () {
    if (sets && sets.decodeFragment(window.location.hash)) window.history.replaceState(null, "", window.location.pathname);
    clearCase(); principal.search.input.focus();
  });
  if (sets) {
    var loadedSets = sets.load();
    ownSets = loadedSets.sets;
    renderReadySets();
    renderOwnSets();
    pendingSharedSet = sets.decodeFragment(window.location.hash);
    byId("save-set-toggle").addEventListener("click", function () { toggleSavePanel(byId("save-set-panel").hidden); });
    byId("save-shared-set").addEventListener("click", function () { toggleSavePanel(true, activeSet && activeSet.name ? activeSet.name : ""); });
    byId("save-set-cancel").addEventListener("click", function () { toggleSavePanel(false); byId("save-set-toggle").focus(); });
    byId("share-set-button").addEventListener("click", function () {
      var draft = currentSetDraft(false);
      if (!draft) {
        saySetFeedback(formHasAnySetInput() ? "Popraw błędne pola lub zmniejsz liczbę kodów w formularzu, aby utworzyć link." : "Wpisz najpierw co najmniej rozpoznanie, procedurę lub oddział.");
        return;
      }
      if (activeSet && activeSet.name && !activeSetEdited()) draft.name = activeSet.name;
      shareSet(draft, Object.keys(currentOwnMap()).length > 0);
    });
    function commitSaveSet() {
      var name = sets.cleanName(byId("set-name-input").value);
      if (!name) { setSaveError("Podaj nazwę zestawu (1-" + sets.MAX_NAME + " znaków).", true); byId("set-name-input").focus(); return; }
      var draft = currentSetDraft(true);
      if (!draft) {
        setSaveError(formHasAnySetInput() ? "Popraw błędne pola lub zmniejsz liczbę kodów w formularzu, aby zapisać zestaw." : "Wpisz najpierw co najmniej rozpoznanie, procedurę lub oddział.", false);
        return;
      }
      if (ownSets.length >= sets.MAX_SETS) { setSaveError("Możesz zapisać najwyżej " + sets.MAX_SETS + " własnych zestawów. Usuń jeden, aby dodać nowy.", false); return; }
      var created = { id: sets.nextId(ownSets), name: name, ward: draft.ward, hospitalization: draft.hospitalization, principal: draft.principal, procedures: draft.procedures, secondary: draft.secondary, modifiers: draft.modifiers, own: draft.own };
      if (!persistOwnSets(ownSets.concat([created]))) return;
      activeSet = { id: created.id, name: created.name, ready: false, shared: false, facts: draft };
      toggleSavePanel(false);
      syncSetActive();
      saySetFeedback("Zapisano własny zestaw: " + created.name + ".");
      byId("save-set-toggle").focus();
    }
    byId("save-set-confirm").addEventListener("click", commitSaveSet);
    byId("set-name-input").addEventListener("input", function () { setSaveError("", false); });
    byId("set-name-input").addEventListener("keydown", function (event) {
      if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); commitSaveSet(); }
      else if (event.key === "Escape") { event.preventDefault(); toggleSavePanel(false); byId("save-set-toggle").focus(); }
    });
    window.addEventListener("hashchange", function () {
      var shared = sets.decodeFragment(window.location.hash);
      if (!shared) return;
      if (fields.disabled) pendingSharedSet = shared;
      else applySet(shared);
    });
  }
  window.addEventListener("pagehide", clearCase);
  clearCase();
  // Why: the builder stays hidden without JavaScript, where its controls cannot work.
  document.querySelector(".grouper").hidden = false;
  byId("group-availability").textContent = "Sprawdzamy dostępność zestawu reguł...";
  window.MinosRequest("/api/v1/releases", { cache: "no-store", credentials: "omit" }).then(function (data) {
    window.MinosShowVersions(data);
    data.releases.forEach(function (release) { if (!releases[release.system]) releases[release.system] = release; });
    var available = data.grouping && data.grouping.available;
    fields.disabled = !available;
    if (available) loadDictionaries();
    var scope = "Ocena obejmuje zatwierdzony podzbiór reguł. Warunki spoza niego pozostają nierozstrzygnięte.";
    byId("group-availability").className = available ? "group-callout" : "group-notice";
    byId("group-availability").textContent = available ? scope : "Ten zestaw danych nie zawiera źródeł wymaganych do grupowania.";
    byId("result-scope").textContent = scope;
    byId("result-scope").hidden = !available;
  }).catch(function () { byId("group-availability").textContent = "Nie udało się pobrać zestawu reguł. Odśwież stronę, aby spróbować ponownie."; });
})();
