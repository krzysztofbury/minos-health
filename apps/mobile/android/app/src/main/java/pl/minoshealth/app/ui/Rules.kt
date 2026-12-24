package pl.minoshealth.app.ui

import org.json.JSONObject

/** The website's wording for a rule trace (apps/web/grouper.js), over the same JSON. */
object Rules {
    data class Line(val depth: Int, val verdict: String, val text: String, val detail: String)

    private val comparisons = mapOf("lt" to "<", "le" to "≤", "gt" to ">", "ge" to "≥")
    private val shortStays =
        mapOf("same_day_discharge" to "wypis w dniu przyjęcia", "one_day_stay" to "1 dzień", "two_day_stay" to "2 dni")
    private val known = setOf(
        "diagnosis_presence", "procedure_presence", "procedure_count", "patient_age", "episode_duration", "discharge_mode", "all", "any",
    )
    val facts = mapOf("completed_years" to "wiek", "duration_days" to "czas pobytu", "discharge_mode" to "tryb wypisu")

    private fun days(count: Int) = "$count " + plural(count, "dzień", "dni", "dni")

    private fun lists(event: JSONObject): String {
        val selector = event.optJSONObject("selector") ?: return ""
        val labels = selector.optJSONArray("list_labels")?.strings().orEmpty().filter { it.isNotEmpty() && it != "null" }
        if (labels.isNotEmpty()) return (if (labels.size > 1) "z list " else "z listy ") + labels.joinToString(", ")
        val codes = selector.optJSONArray("explicit_codes")?.strings().orEmpty()
        if (codes.isNotEmpty()) {
            return "spośród kodów " + codes.take(6).joinToString(", ") + if (codes.size > 6) " i innych" else ""
        }
        val families = selector.optJSONArray("families")?.strings().orEmpty()
        return if (families.isNotEmpty()) "z rodzin " + families.joinToString(", ") else "z listy źródłowej"
    }

    fun describe(event: JSONObject): String {
        val facts = event.optJSONObject("parameters") ?: JSONObject()
        val comparison = comparisons[facts.optString("comparison")].orEmpty()
        return when (event.getString("kind")) {
            "diagnosis_presence" -> when (facts.text("role")) {
                "principal" -> "Rozpoznanie zasadnicze "
                "secondary" -> "Rozpoznanie współistniejące "
                else -> "Rozpoznanie "
            } + lists(event)
            "procedure_presence" -> "Procedura " + lists(event)
            "procedure_count" -> "Liczba procedur ${lists(event)} $comparison ${facts.opt("required_count")}"
            "patient_age" ->
                if (facts.optString("unit") == "completed_years") "Wiek $comparison ${facts.opt("threshold")} r.ż."
                else "Wiek w nieobsługiwanej jednostce"
            "episode_duration" -> "Czas pobytu " + facts.optJSONArray("bounds")?.objects().orEmpty().joinToString(" i ") {
                comparisons[it.optString("comparison")].orEmpty() + " " + days(it.getInt("days"))
            }
            "discharge_mode" -> "Tryb wypisu " + facts.optJSONArray("allowed_reported_codes")?.strings().orEmpty().joinToString(" lub ")
            "all" -> "Wszystkie poniższe warunki"
            "any" -> "Co najmniej jeden z poniższych warunków"
            else -> "Warunek bez obsługiwanej interpretacji"
        }
    }

    fun observed(event: JSONObject): String {
        val matched = event.optJSONArray("matched_codes")?.strings().orEmpty()
        if (matched.isNotEmpty()) return "w przypadku: " + matched.joinToString(", ")
        val seen = event.optJSONObject("observed") ?: JSONObject()
        seen.keys().asSequence().firstOrNull()?.let { key ->
            if (seen.isNull(key)) return "w przypadku: brak danych"
            return "w przypadku: " + when (key) {
                "completed_years" -> seen.getInt(key).let { "$it " + plural(it, "rok", "lata", "lat") }
                "duration_days" -> days(seen.getInt(key))
                else -> seen.get(key).toString()
            }
        }
        val kind = event.getString("kind")
        if (kind !in known) return ""
        val verdict = event.getString("verdict")
        if (verdict == "not_met" && (kind == "diagnosis_presence" || kind == "procedure_presence")) return "brak w przypadku"
        return if (verdict == "met" || kind == "all" || kind == "any") "" else event.optString("explanation")
    }

    fun tree(group: JSONObject): List<Line> {
        val trace = group.getJSONArray("trace").objects()
        val events = trace.associateBy { it.getInt("node") }
        val lines = mutableListOf<Line>()
        fun add(node: Int, depth: Int) {
            val event = events[node] ?: return
            if (depth > 16) return
            lines += Line(depth, event.getString("verdict"), describe(event), observed(event))
            val children = event.optJSONObject("parameters")?.optJSONArray("children") ?: return
            for (at in 0 until children.length()) add(children.getInt(at), depth + 1)
        }
        val roots = group.getJSONArray("roots").let { all -> List(all.length()) { all.getInt(it) } }
        if (roots.size > 1) lines += Line(0, group.text("conditions") ?: "undetermined", "Jedna z alternatyw w źródle", "")
        roots.ifEmpty { trace.map { it.getInt("node") } }.forEach { add(it, if (roots.size > 1) 1 else 0) }
        return lines
    }

    fun firstReason(group: JSONObject): String {
        val wanted = if (group.getString("status") == "invalid") "not_met" else "undetermined"
        val failed = group.getJSONArray("trace").objects()
            .firstOrNull { it.getString("kind") !in setOf("all", "any") && it.getString("verdict") == wanted }
        if (failed != null) {
            val detail = observed(failed)
            return describe(failed) + if (detail.isEmpty()) "" else " ($detail)"
        }
        val explanations = group.getJSONArray("explanations").strings()
        return group.getJSONArray("reasons").strings().zip(explanations)
            .firstOrNull { it.first != "routing_not_restricted" && it.first != "conservative_allowed" }?.second
            ?: "Część warunków nie ma obsługiwanej interpretacji."
    }

    fun total(group: JSONObject): Long? =
        (group.optJSONObject("final_points") ?: group.getJSONObject("base_points")).long("total_hundredths")

    /** A short stay pays less than the full value, so the points say which value they are. */
    fun basis(group: JSONObject, declared: Boolean): String {
        val base = group.getJSONObject("base_points")
        val text = when {
            group.optJSONObject("final_points") == null -> "punkty bazowe"
            declared -> "z potwierdzonymi modyfikatorami"
            else -> "bez modyfikatorów"
        }
        val full = base.long("standard_hundredths")
        if (base.optString("reason") != "short_stay_value" || full == null || full == base.long("total_hundredths")) return text
        return "krótki pobyt (${shortStays[base.optString("measure")] ?: "skrócony"}), $text; pełna wartość ${points(full)}"
    }

    fun modifierName(modifier: JSONObject): String {
        val symbol = modifier.getString("symbol")
        val section = Regex("section\\s+(\\d+)\\((\\w+)\\)").find(modifier.optString("source_citation"))
        return if (symbol.startsWith("manual-") && section != null) {
            "dopłata z § ${section.groupValues[1]} ust. ${section.groupValues[2]}"
        } else {
            "modyfikator $symbol"
        }
    }

    /** Qualifying groups in the engine's own ranking order. */
    fun ranked(answer: JSONObject): List<JSONObject> {
        val groups = answer.getJSONArray("groups").objects()
        return answer.getJSONArray("ranking").objects().mapNotNull { place ->
            groups.find { it.getString("catalog") == place.getString("catalog") && it.getString("group") == place.getString("group") }
        }
    }
}
