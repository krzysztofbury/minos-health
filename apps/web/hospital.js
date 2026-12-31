(function () {
  "use strict";
  var MILLION = 1000000, LOWEST = 500000, HIGHEST = 2000000, LAST_YEAR = "W poprzednim roku szpital wykonał ";
  // Why: the thresholds come from the NFZ orders for 2026 services; from 2027 quality indicators replace several of them.
  var THRESHOLDS_YEAR = "2026";
  var HIP = LAST_YEAR + "co najmniej 90 pierwotnych całkowitych alloplastyk stawu biodrowego.";
  var KNEE = LAST_YEAR + "co najmniej 60 pierwotnych alloplastyk stawu kolanowego";
  var CATARACT = LAST_YEAR + "co najmniej 250 zabiegów leczenia jaskry lub zaćmy.";
  var VITRECTOMY = LAST_YEAR + "co najmniej 400 witrektomii lub fakowitrektomii.";
  var GROWTH = ", a udział wzrósł o co najmniej 2% (wzrost nie jest wymagany, gdy kwartał wcześniej było co najmniej 40%).";
  function cancer(patient, count, diagnoses) { return patient + " " + diagnoses + ", a w poprzednim roku szpital wykonał co najmniej " + count + " takich zabiegów."; }
  function dilo(count, diagnoses) { return cancer("Karta DiLO i rozpoznanie zasadnicze", count, diagnoses); }
  function complex(count, diagnoses) { return cancer("Rozpoznanie zasadnicze", count, diagnoses); }
  function network(limit, groups) { return "Szpital onkologiczny lub ogólnopolski albo ponad " + limit + " operacji z " + (groups || "tej grupy") + " w poprzednim roku."; }
  function births(share, more) { return "W poprzednim kwartale znieczulenie miało " + share + " porodów drogami natury" + (more || "."); }
  function place(position) { return "W poprzednim kwartale udział porodów drogami natury ze znieczuleniem był " + position + "."; }
  var CONDITIONS = {
    M6: HIP, M7: KNEE + ".", "M11-H01": KNEE + "; dotyczy tylko procedury 81.541.",
    M8: LAST_YEAR + "co najmniej 10 operacji rewizyjnych endoprotezy stawu biodrowego lub kolanowego.",
    M9: LAST_YEAR + "co najmniej 50 operacji rewizyjnych stawu biodrowego lub kolanowego po endoprotezoplastyce w innym szpitalu.",
    M14: { B11: CATARACT, BU11: CATARACT, B72: CATARACT, B16: VITRECTOMY, B16G: VITRECTOMY, B17: VITRECTOMY, B17G: VITRECTOMY },
    M16: "Średni czas oczekiwania (przypadek stabilny) skrócił się o co najmniej 20%, a z listy skreślono po wykonaniu świadczenia więcej osób niż w poprzednim okresie.",
    "17.12": "W poprzednim kwartale mniej niż 80% pobytów dorosłych pacjentów szpitala w grupach zaćmy B18G i B19G (od lipca BU18G i BU19G) kończyło się w dniu przyjęcia, a ten pobyt trwał dłużej. Pacjent ma co najmniej 18 lat.",
    M_po_8: dilo(70, "C34 lub C78.0"), M_po_9: dilo(30, "C67"),
    M_po_10: "Karta DiLO i rozpoznanie zasadnicze C56, gdy w poprzednim roku szpital wykonał co najmniej 30 takich zabiegów, albo C53-C55, gdy co najmniej 60.", M_po_11: dilo(75, "C18-C20"),
    M_po_12: dilo(50, "C64-C65"), M_po_13: dilo(250, "C50"), M_po_14: dilo(75, "C61"), M_po_15: dilo(30, "C25"),
    M_po_16: dilo(30, "C16"), M_po_18: dilo(75, "C73 lub C75.0"),
    M_po_19: dilo(150, "C70, C71, C75.1, C75.3, D32, D33.0-D33.4, D35.2 lub D35.4"),
    M_po_20: dilo(50, "C02, C04, C06, C13, C31 lub C32"),
    "KON-P2": complex(250, "C50"), "KON-JG": complex(75, "C18-C20"),
    KOS_3: "W tym kwartale co najmniej 60% pacjentów szpitala z ostrym zawałem serca było leczonych w programie KOS-zawał.",
    PSZ_ONK_1: network(15), PSZ_ONK_2: network(20), PSZ_ONK_3: network(180),
    PSZ_ONK_4: network(20), PSZ_ONK_5: network(20), PSZ_ONK_6: network(15),
    PSZ_ONK_7: network(140, "grup M11 i M20 łącznie"), PSZ_ONK_8: network(140, "grup M11 i M20 łącznie"),
    PSZ_ONK_9: "Szpital onkologiczny, ogólnopolski lub pulmonologiczny albo co najmniej 200 operacji z tej grupy w poprzednim roku.",
    PSZ_ONK_10: LAST_YEAR + "co najmniej 20 operacji z tej grupy.",
    "N01-N03_1": births("mniej niż 5%"), "N01-N03_2": births("ponad 10%", GROWTH), "N01-N03_3": births("ponad 20%", GROWTH), "N01-N03_4": births("ponad 35%", GROWTH),
    "N01-N02_1": place("poniżej pierwszego decyla"), "N01-N02_2": place("między pierwszym decylem a pierwszym kwartylem"),
    "N01-N02_3": place("powyżej trzeciego kwartyla"), "N01-N02_4": place("powyżej dziewiątego decyla")
  };
  var CHILDREN_SHARE = "Pacjent ma mniej niż 18 lat, a w poprzednim roku szpital wykonał ponad 10% wszystkich świadczeń z tej grupy udzielonych w Polsce pacjentom poniżej 18 lat.";
  function condition(symbol, group, serviceDate) {
    if (String(serviceDate).slice(0, 4) !== THRESHOLDS_YEAR) return "";
    if (symbol.indexOf("17.16") === 0) return CHILDREN_SHARE;
    var found = CONDITIONS[symbol] || "";
    return typeof found === "string" ? found : found[group] || "";
  }
  function coefficient(text) {
    var parts = /^(\d)(?:[.,](\d{0,4}))?$/.exec(text.trim());
    if (!parts) return null;
    var value = Number(parts[1]) * MILLION + Number((parts[2] || "").padEnd(6, "0"));
    return value >= LOWEST && value <= HIGHEST ? value : null;
  }
  function factor(group, own) {
    return (group.final_points ? group.final_points.modifiers : []).reduce(function (sum, m) { return m.outcome === "applied" ? sum + m.coefficient_millionths - MILLION : sum; }, own);
  }
  function written(millionths) { return String(millionths / MILLION).replace(".", ","); }
  // Why: 46/2026/DSOZ section 26(22) adds coefficients, [sum(Wi) - (n - 1)] x (Wg + Wopl), rounded half up once like tariff.py; BigInt keeps the product exact.
  function total(group, own) {
    var base = group.base_points.total_hundredths, final = group.final_points;
    if (!Number.isSafeInteger(base) || final && final.total_hundredths === null) return null;
    return Number((BigInt(base) * BigInt(factor(group, own)) * 2n + BigInt(MILLION)) / BigInt(2 * MILLION));
  }
  window.MinosHospital = { condition: condition, coefficient: coefficient, factor: factor, written: written, total: total };
})();
