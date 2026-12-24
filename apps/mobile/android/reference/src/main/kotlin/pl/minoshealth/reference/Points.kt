package pl.minoshealth.reference

import java.math.BigInteger
import java.time.LocalDate
import java.time.temporal.ChronoUnit
import org.json.JSONArray
import org.json.JSONObject

/** Catalog base points per way of settlement; a port of the site's `grouper/points.py`. */
internal fun basePoints(catalog: String, values: Map<String, Long>, case: Case, days: Int?): BasePoints {
    val ward = catalog == "1ae"
    if (case.hospitalization == Hospitalization.ONE_DAY) return when {
        !case.sameDay -> BasePoints("one_day_dates_inconsistent")
        ward -> BasePoints("day_stay_hours_unknown")
        else -> values["one_day_treatment"]?.let { BasePoints("one_day_treatment", "one_day_treatment", it) } ?: BasePoints("mode_value_absent")
    }
    if (days == null) return BasePoints("duration_unresolved")
    if (days <= 0 && !case.sameDay) return BasePoints("ward_duration_not_positive")
    if (ward && case.sameDay) return BasePoints("day_stay_hours_unknown")
    val standard = if (case.hospitalization == Hospitalization.STANDARD) "hospitalization" else "planned_hospitalization"
    val short = when {
        ward -> null
        case.sameDay -> "same_day_discharge"
        days == 1 -> "one_day_stay"
        days == 2 -> "two_day_stay"
        else -> null
    }
    values[short]?.let { return BasePoints("short_stay_value", short, it, 0, values[standard]) }
    val base = values[standard] ?: return BasePoints("mode_value_absent")
    val suffix = if (ward) "_excluding_day_stay" else ""
    val financed = values["financed_stay$suffix"]
    val extra = values["extra_stay_day$suffix"]
    val over = if (financed == null || extra == null || case.hospitalization != Hospitalization.STANDARD) 0 else maxOf(0L, days - financed)
    // A blank short-stay column leaves the group's standard value.
    return BasePoints(if (short == null) "standard_value" else "short_stay_column_blank", standard, base, over * (extra ?: 0))
}

/** The reviewed modifiers of one catalog release; a port of the site's `grouper/tariff.py`. */
internal class Modifiers(overlay: JSONObject) {
    private class Mapping(val symbol: String, val citation: String, val group: String, val coefficient: Long, val from: String, val to: String, val months: IntRange)

    private class Supplement(val symbol: String, val citation: String, val groups: List<String>, val coefficient: Long, val from: String, val to: String)

    private class Offer(val symbol: String, val citation: String, val coefficient: Long)

    private val mappings = overlay.getJSONArray("rows").objects().mapNotNull { row ->
        val fields = row.getJSONArray("mapping")
        if (fields.getString(2) != "A" || fields.isNull(3) || fields.isNull(6)) null
        else Mapping(
            fields.getString(0), fields.getString(1), fields.getString(6), millionths(fields.getString(5)),
            row.getString("service_from"), row.getString("service_to"), fields.getInt(3)..fields.getInt(4),
        )
    }
    private val supplements = overlay.getJSONArray("supplements").objects().map { rule ->
        val groups = rule.getJSONArray("groups")
        Supplement(
            rule.getString("symbol"), rule.getString("clause"), List(groups.length(), groups::getString),
            millionths(rule.getString("coefficient_text")), rule.getString("service_from"), rule.getString("service_to"),
        )
    }

    fun apply(group: String, inForce: Set<String>, base: BasePoints, case: Case): FinalPoints {
        val notes = ArrayList<String>()
        val day = case.discharged
        if (day <= FOOD_RATIO_END) notes += FOOD_RATIO_NOTE
        val amount = base.total ?: return FinalPoints(null, emptyList(), notes + "base points undetermined")
        val offers = offers(group, inForce, day)
        val decided = offers.map { offer ->
            val years = AGES[offer.symbol]
            when {
                years != null && case.years !in years -> Modifier(offer.symbol, offer.citation, Outcome.REJECTED, null)
                offer.symbol in case.declared -> Modifier(offer.symbol, offer.citation, Outcome.APPLIED, null)
                else -> Modifier(offer.symbol, offer.citation, Outcome.POSSIBLE, multiplied(amount, listOf(offer.coefficient)) - amount)
            }
        }
        (case.declared - offers.mapTo(HashSet(), Offer::symbol)).sorted().forEach { notes += "declared $it is not mapped to $group on this date" }
        val applied = offers.zip(decided).filter { it.second.outcome == Outcome.APPLIED }.map { it.first }
        // Tiers of one clause are alternatives; two cannot both apply.
        if (applied.distinctBy(Offer::citation).size != applied.size) {
            return FinalPoints(null, decided, notes + "declared alternatives from one clause")
        }
        decided.forEach { offer -> RISKS[offer.symbol to group]?.let { notes += it } }
        return FinalPoints(multiplied(amount, applied.map(Offer::coefficient)), decided.sortedWith(compareBy({ it.outcome }, { it.symbol })), notes)
    }

    private fun offers(group: String, inForce: Set<String>, day: LocalDate): List<Offer> {
        val date = day.toString()
        return mappings.filter { date in it.from..it.to && day.monthValue in it.months && resolves(it.group, group, inForce) }
            .map { Offer(it.symbol, it.citation, it.coefficient) } +
            supplements.filter { rule -> date in rule.from..rule.to && rule.groups.any { resolves(it, group, setOf(group)) } }
                .map { Offer(it.symbol, it.citation, it.coefficient) }
    }

    /** The owner's reading of the dictionary's group references: exact, or one trailing `.` or `_` too many. */
    private fun resolves(literal: String, group: String, inForce: Set<String>): Boolean =
        literal == group || (literal !in inForce && (ASSUMED[literal] == group || (literal.dropLast(1) == group && literal.last() in "._")))

    /** One half-up rounding to 0.01 point, after all coefficients. */
    private fun multiplied(amount: Long, coefficients: List<Long>): Long {
        val scale = MILLION.pow(coefficients.size)
        val exact = coefficients.fold(BigInteger.valueOf(amount)) { product, each -> product * BigInteger.valueOf(each) }
        return ((exact * BigInteger.TWO + scale) / (scale * BigInteger.TWO)).toLong()
    }

    private fun millionths(text: String): Long =
        text.substringBefore('.').toLong() * 1_000_000 + text.substringAfter('.', "").padEnd(6, '0').toLong()

    private fun JSONArray.objects(): List<JSONObject> = List(length(), ::getJSONObject)

    companion object {
        private val MILLION = BigInteger.valueOf(1_000_000)
        private val FOOD_RATIO_END = LocalDate.of(2026, 8, 31)
        private const val FOOD_RATIO_NOTE =
            "14/2026 section 2 food-standard ratio may apply to January-August services; not computed (owner decision 2026-10-07)"
        private val ASSUMED = mapOf("Z01_S" to "Z01")

        /** Completed years the clause itself states (46/2026 section 17). */
        private val AGES = mapOf("17.1" to 0..17, "17.10" to 0..2, "17.11" to 3..8)

        /** #129: differences between the dictionary and the act, answered by assumption and shown. */
        private val RISKS: Map<Pair<String, String>, String> = buildMap {
            for (group in listOf("DU58", "Q16E")) put("M5" to group, "#129: M5 for this group follows MODTAR, not the act")
            for (group in listOf("S21", "S22", "S23")) put("17.1" to group, "#129: 17.1 for this group follows MODTAR")
            for (group in listOf("F45R", "L31R", "M22R")) put("17.18" to group, "#129: 17.18 for this group follows MODTAR")
            for (symbol in listOf("17.10", "17.11")) for (group in listOf("PZA04", "PZF13", "PZD04A")) {
                put(symbol to group, "#129: $symbol for this group follows MODTAR")
            }
        }

        /** Null when no reviewed modifiers govern the day. */
        fun on(database: Database, catalog: String, day: LocalDate): Modifiers? = database.rows(
            """SELECT binding.overlay_json FROM modifier_binding AS binding
            JOIN modifier_release AS release ON release.id=binding.modifier_release_id
            WHERE binding.catalog_release_id=:catalog AND release.year=:year
              AND binding.knowledge_from<=(SELECT as_of FROM catalog_knowledge)
              AND EXISTS (SELECT 1 FROM modifier_binding_window AS covered
                          WHERE covered.catalog_release_id=binding.catalog_release_id
                            AND covered.service_from<=:day AND covered.service_to>=:day)""",
            "catalog" to catalog, "year" to day.year, "day" to day.toString(),
        ) { Modifiers(JSONObject(it.getText(0))) }.singleOrNull()
    }
}

internal fun daysBetween(case: Case): Int = ChronoUnit.DAYS.between(case.admitted, case.discharged).toInt()
