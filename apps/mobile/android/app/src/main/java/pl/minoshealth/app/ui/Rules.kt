package pl.minoshealth.app.ui

import pl.minoshealth.reference.Checked
import pl.minoshealth.reference.Fact
import pl.minoshealth.reference.Judged
import pl.minoshealth.reference.Modifier
import pl.minoshealth.reference.Role
import pl.minoshealth.reference.Rule
import pl.minoshealth.reference.Status
import pl.minoshealth.reference.Verdict
import pl.minoshealth.reference.explanation

/** The website's wording for a rule trace (apps/web/grouper.js). */
object Rules {
    data class Line(val depth: Int, val verdict: Verdict, val text: String, val detail: String)

    private val shortStays =
        mapOf("same_day_discharge" to "wypis w dniu przyjęcia", "one_day_stay" to "1 dzień", "two_day_stay" to "2 dni")
    val facts = mapOf(Fact.YEARS to "wiek", Fact.DAYS to "czas pobytu", Fact.DISCHARGE_MODE to "tryb wypisu")

    private fun days(count: Int) = "$count " + plural(count, "dzień", "dni", "dni")

    private fun lists(item: Checked): String {
        val source = item.source ?: return ""
        val labels = source.lists.filter { it.isNotEmpty() }
        return when {
            labels.isNotEmpty() -> (if (labels.size > 1) "z list " else "z listy ") + labels.joinToString(", ")
            source.codes.isNotEmpty() -> "spośród kodów " + source.codes.take(6).joinToString(", ") + if (source.codes.size > 6) " i innych" else ""
            source.families.isNotEmpty() -> "z rodzin " + source.families.joinToString(", ")
            else -> "z listy źródłowej"
        }
    }

    fun describe(item: Checked): String = when (val rule = item.rule) {
        is Rule.Diagnosis -> when (rule.role) {
            Role.PRINCIPAL -> "Rozpoznanie zasadnicze "
            Role.SECONDARY -> "Rozpoznanie współistniejące "
            Role.ANY -> "Rozpoznanie "
        } + lists(item)
        is Rule.Procedure -> "Procedura " + lists(item)
        is Rule.Count -> "Liczba procedur ${lists(item)} ≥ ${rule.required}"
        is Rule.Age -> if (rule.inYears) "Wiek ${rule.comparison.sign} ${rule.threshold} r.ż." else "Wiek w nieobsługiwanej jednostce"
        is Rule.Duration -> "Czas pobytu " + rule.bounds.joinToString(" i ") { it.comparison.sign + " " + days(it.days) }
        is Rule.Discharge -> "Tryb wypisu " + rule.modes.joinToString(" lub ")
        is Rule.All -> "Wszystkie poniższe warunki"
        is Rule.Any -> "Co najmniej jeden z poniższych warunków"
        is Rule.Unread -> "Warunek bez obsługiwanej interpretacji"
    }

    fun observed(item: Checked): String {
        if (item.matched.isNotEmpty()) return "w przypadku: " + item.matched.joinToString(", ")
        item.observed?.let { seen ->
            val value = seen.value ?: return "w przypadku: brak danych"
            return "w przypadku: " + when (item.rule) {
                is Rule.Age -> "$value " + plural(value, "rok", "lata", "lat")
                is Rule.Duration -> days(value)
                else -> value.toString()
            }
        }
        return when (item.rule) {
            is Rule.All, is Rule.Any, is Rule.Unread -> ""
            is Rule.Diagnosis, is Rule.Procedure -> when (item.verdict) {
                Verdict.NOT_MET -> "brak w przypadku"
                Verdict.MET -> ""
                Verdict.UNDETERMINED -> explanation(item.reason)
            }
            else -> if (item.verdict == Verdict.MET) "" else explanation(item.reason)
        }
    }

    fun tree(group: Judged): List<Line> {
        val events = group.trace.associateBy(Checked::node)
        val lines = mutableListOf<Line>()
        fun add(node: Int, depth: Int) {
            val item = events[node] ?: return
            if (depth > 16) return
            lines += Line(depth, item.verdict, describe(item), observed(item))
            when (val rule = item.rule) {
                is Rule.All -> rule.children
                is Rule.Any -> rule.children
                else -> emptyList()
            }.forEach { add(it, depth + 1) }
        }
        if (group.roots.size > 1) lines += Line(0, group.conditions, "Jedna z alternatyw w źródle", "")
        group.roots.ifEmpty { group.trace.map(Checked::node) }.forEach { add(it, if (group.roots.size > 1) 1 else 0) }
        return lines
    }

    fun firstReason(group: Judged): String {
        val wanted = if (group.status == Status.INVALID) Verdict.NOT_MET else Verdict.UNDETERMINED
        val failed = group.trace.firstOrNull { it.rule !is Rule.All && it.rule !is Rule.Any && it.verdict == wanted }
        if (failed != null) {
            val detail = observed(failed)
            return describe(failed) + if (detail.isEmpty()) "" else " ($detail)"
        }
        return group.reasons.firstOrNull { it != "routing_not_restricted" && it != "conservative_allowed" }?.let(::explanation)
            ?: "Część warunków nie ma obsługiwanej interpretacji."
    }

    /** A short stay pays less than the full value, so the points say which value they are. */
    fun basis(group: Judged, declared: Boolean): String {
        val text = when {
            group.final == null -> "punkty bazowe"
            declared -> "z potwierdzonymi modyfikatorami"
            else -> "bez modyfikatorów"
        }
        val full = group.base.standard
        if (group.base.reason != "short_stay_value" || full == null || full == group.base.total) return text
        return "krótki pobyt (${shortStays[group.base.measure] ?: "skrócony"}), $text; pełna wartość ${points(full)}"
    }

    fun modifierName(modifier: Modifier): String {
        val section = Regex("section\\s+(\\d+)\\((\\w+)\\)").find(modifier.citation)
        return if (modifier.symbol.startsWith("manual-") && section != null) {
            "dopłata z § ${section.groupValues[1]} ust. ${section.groupValues[2]}"
        } else {
            "modyfikator ${modifier.symbol}"
        }
    }
}
