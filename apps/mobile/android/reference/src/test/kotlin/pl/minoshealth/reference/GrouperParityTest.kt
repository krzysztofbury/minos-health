package pl.minoshealth.reference

import java.io.File
import java.time.LocalDate
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Test

/** Every verdict, reason and point is the site's; `scripts/build_mobile_parity.py` records them. */
class GrouperParityTest {
    private val directory: String? = System.getProperty("minos.parity")

    private fun JSONArray.objects() = List(length(), ::getJSONObject)
    private fun JSONArray.strings() = List(length()) { get(it).toString() }
    private fun JSONObject.orNull(name: String): Any? = if (isNull(name)) null else get(name)
    private fun JSONObject.long(name: String): Long? = if (isNull(name)) null else getLong(name)

    private fun case(request: JSONObject): Case {
        val facts = request.getJSONObject("encounter")
        return Case(
            LocalDate.parse(facts.getString("admitted_on")),
            LocalDate.parse(facts.getString("discharged_on")),
            mapOf("hospitalization" to Hospitalization.STANDARD, "planned" to Hospitalization.PLANNED, "one_day" to Hospitalization.ONE_DAY)
                .getValue(facts.getString("hospitalization_type")),
            facts.getInt("age_completed_years"),
            facts.getJSONArray("stays").getJSONObject(0).getString("department"),
            facts.getJSONObject("principal_diagnosis").getString("code"),
            facts.getJSONArray("secondary_diagnoses").objects().map { it.getString("code") },
            facts.getJSONArray("procedures").objects().map { Performed(it.getString("code"), it.optString("performed_on").ifEmpty { null }?.let(LocalDate::parse)) },
            if (facts.has("discharge_mode")) facts.getInt("discharge_mode") else null,
            request.getJSONArray("declared_modifiers").strings().toSet(),
        )
    }

    private fun siteEvent(event: JSONObject): List<Any?> {
        val facts = event.getJSONObject("parameters")
        val selector = event.optJSONObject("selector")
        val seen = event.getJSONObject("observed")
        val kind = event.orNull("kind")
        val rule = when (kind) {
            "diagnosis_presence" -> listOf(facts.getString("role"))
            "procedure_count" -> listOf(facts.getInt("required_count"))
            "patient_age" -> listOf(facts.getString("comparison"), facts.getInt("threshold"), facts.getString("unit") == "completed_years")
            "episode_duration" -> facts.getJSONArray("bounds").objects().map { it.getString("comparison") to it.getInt("days") }
            "discharge_mode" -> facts.getJSONArray("allowed_reported_codes").strings()
            "all", "any" -> listOf(kind) + facts.getJSONArray("children").strings()
            else -> emptyList()
        }
        return listOf(
            event.getInt("node"), event.getString("verdict"), event.getString("reason"), event.getString("explanation"), rule,
            event.getJSONArray("matched_codes").strings(),
            seen.keys().asSequence().toList().map { if (seen.isNull(it)) null else seen.getInt(it) },
            // Why: the app explains only these; it calls the others unreadable.
            selector?.takeIf { kind in setOf("diagnosis_presence", "procedure_presence", "procedure_count") }
                ?.let { listOf(it.getJSONArray("list_labels").strings(), it.getJSONArray("explicit_codes").strings(), it.getJSONArray("families").strings()) },
        )
    }

    private fun phone(event: Checked): List<Any?> {
        val rule = when (val rule = event.rule) {
            is Rule.Diagnosis -> listOf(mapOf(Role.PRINCIPAL to "principal", Role.SECONDARY to "secondary", Role.ANY to "source_unspecified")[rule.role])
            is Rule.Count -> listOf(rule.required)
            is Rule.Age -> listOf(rule.comparison.name.lowercase(), rule.threshold, rule.inYears)
            is Rule.Duration -> rule.bounds.map { it.comparison.name.lowercase() to it.days }
            is Rule.Discharge -> rule.modes.map(Int::toString)
            is Rule.All -> listOf("all") + rule.children.map(Int::toString)
            is Rule.Any -> listOf("any") + rule.children.map(Int::toString)
            is Rule.Procedure, is Rule.Unread -> emptyList()
        }
        return listOf(
            event.node, event.verdict.name.lowercase(), event.reason, explanation(event.reason), rule, event.matched,
            listOfNotNull(event.observed).map { it.value }, event.source?.let { listOf(it.lists, it.codes, it.families) },
        )
    }

    private fun site(answer: JSONObject): List<Any?> = listOf(
        answer.getJSONArray("limitations").strings(),
        answer.orNull("tariff_notice"),
        answer.getJSONArray("ranking").objects().map { it.getString("catalog") to it.getString("group") },
        answer.getJSONArray("near_misses").objects().map { listOf(it.getString("catalog"), it.getString("group"), it.getInt("node"), it.getString("fact"), it.getString("explanation")) },
        answer.getJSONArray("groups").objects().map { group ->
            val base = group.getJSONObject("base_points")
            listOf(
                group.getString("catalog"), group.getString("group"), group.getString("title"), group.orNull("product_code"), group.orNull("catalog_row"),
                group.getString("status"), group.getString("conditions"), group.getJSONArray("reasons").strings(), group.getJSONArray("explanations").strings(),
                group.getJSONArray("roots").strings(), group.getJSONArray("trace").objects().map(::siteEvent),
                listOf(base.getString("reason"), base.getString("explanation"), base.orNull("measure"), base.long("total_hundredths"), base.long("standard_hundredths")),
                group.getString("ward_listing"), group.orNull("ward_notice"),
                group.optJSONObject("final_points")?.let { final ->
                    listOf(
                        final.long("total_hundredths"), final.getJSONArray("notes").strings(),
                        final.getJSONArray("modifiers").objects().map { listOf(it.getString("symbol"), it.getString("source_citation"), it.getString("outcome"), it.long("would_add_hundredths")) },
                    )
                },
            )
        },
    )

    private fun phone(answer: Grouping): List<Any?> = listOf(
        LIMITATIONS,
        TARIFF_NOTICE.takeUnless { answer.tariffBound },
        answer.ranking.map { it.catalog to it.code },
        answer.nearMisses.map {
            val fact = mapOf(Fact.YEARS to "completed_years", Fact.DAYS to "duration_days", Fact.DISCHARGE_MODE to "discharge_mode")[it.fact]
            listOf(it.catalog, it.group, it.node, fact, NEAR_MISS_NOTICE)
        },
        answer.groups.map { group ->
            listOf(
                group.catalog, group.code, group.title, group.product, group.row, group.status.name.lowercase(), group.conditions.name.lowercase(),
                group.reasons, group.reasons.map(::explanation), group.roots.map(Int::toString), group.trace.map(::phone),
                listOf(group.base.reason, explanation(group.base.reason), group.base.measure, group.base.total, group.base.standard),
                group.ward.name.lowercase(), WARD_NOTICE.takeIf { group.ward == WardListing.NOT_LISTED },
                group.final?.let { final -> listOf(final.total, final.notes, final.modifiers.map { listOf(it.symbol, it.citation, it.outcome.name.lowercase(), it.wouldAdd) }) },
            )
        },
    )

    @Test
    fun everyRecordedCaseHasTheSameAnswer() {
        assumeTrue("no recorded answers", directory != null)
        val cases = JSONArray(File(directory, "groups.json").readText()).objects()
        Reference(File(directory, "package")).use { reference ->
            val began = System.nanoTime()
            reference.prepare(LocalDate.of(2026, 12, 24))
            println("rules ready in ${(System.nanoTime() - began) / 1_000_000} ms")
            val spent = ArrayList<Double>()
            val wrong = ArrayList<String>()
            for (recorded in cases) {
                val case = case(recorded.getJSONObject("request"))
                val start = System.nanoTime()
                val answer = reference.group(case)
                spent += (System.nanoTime() - start) / 1e6
                val expected = site(recorded.getJSONObject("answer"))
                val actual = phone(answer)
                if (expected != actual) wrong += "$case\n" + differences(expected, actual, "").take(4).joinToString("\n")
            }
            spent.sort()
            println("${cases.size} cases, median %.2f ms, p95 %.2f ms".format(spent[spent.size / 2], spent[spent.size * 95 / 100]))
            println("${wrong.size} answers differ")
            wrong.take(6).forEach { println(it.take(1500)) }
            assertEquals(0, wrong.size)
        }
    }

    private fun differences(site: Any?, phone: Any?, path: String): List<String> =
        if (site is List<*> && phone is List<*> && site.size == phone.size) site.indices.flatMap { differences(site[it], phone[it], "$path/$it") }
        else if (site == phone) emptyList() else listOf("  $path site ${site.toString().take(200)} phone ${phone.toString().take(200)}")
}
