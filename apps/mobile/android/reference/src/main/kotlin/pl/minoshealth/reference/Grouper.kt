package pl.minoshealth.reference

import java.time.LocalDate
import org.json.JSONObject

private const val ALL = "WSZYSTKIE"

/**
 * JGP groups for one case, by the rules in force on its discharge day; a port of the site's
 * `grouper/pipeline.py`. Reference only: the site and this engine are checked on the same cases.
 */
internal class Grouper(private val database: Database, private val knowledge: Knowledge) {
    private class Algorithm(val icd9: String, val from: String, val ranks: Map<String, Int>, val wards: Map<String, Pair<String, String>>)

    private class Row(val number: Int, val name: String, val product: String, val procedural: Boolean)

    private val algorithm: Algorithm by lazy(LazyThreadSafetyMode.NONE, ::readAlgorithm)
    private val sheets = HashMap<String, List<Sheet>>()
    private var modifiers: Pair<Pair<String, LocalDate>, Modifiers?>? = null

    private fun readAlgorithm(): Algorithm {
        val (release, pin) = database.rows("SELECT id, icd9_release_id, algorithm_version, reporting_from, manifest_json FROM algorithm_release") {
            it.getText(0) to listOf(it.getText(1), it.getText(2), it.getText(3), JSONObject(it.getText(4)).getJSONObject("algorithm").getString("sha256"))
        }.singleOrNull() ?: throw GroupingUnavailable("no single algorithm")
        // Why: these rules were written from one published document; another one may say otherwise.
        if (pin[1] != "1.1.2026" || pin[3] != ALGORITHM_SHA256) throw GroupingUnavailable("another algorithm")
        return Algorithm(
            pin[0],
            pin[2],
            database.rows("SELECT code, rank FROM procedure_rank WHERE release_id=:release AND grouper_type='SZP'", "release" to release) {
                it.getText(0) to it.int(1)
            }.toMap(),
            database.rows("SELECT code, service_codes, icd_codes FROM department_specialty WHERE release_id=:release AND grouper_type='SZP'", "release" to release) {
                it.getText(0) to (it.getText(1) to it.getText(2))
            }.toMap(),
        )
    }

    private fun sheets(conditions: Conditions): List<Sheet> = sheets.getOrPut(conditions.release) {
        conditions.catalogs.sorted().map { Sheet(database, conditions.release, it) }
    }

    /** Reads the rules of a day ahead of the first case. */
    fun prepare(day: LocalDate) {
        algorithm.ranks.size
        knowledge.conditions(day)?.let(::sheets)
    }

    fun group(case: Case): Grouping {
        val day = case.discharged
        val conditions = knowledge.conditions(day) ?: throw GroupingUnavailable("no conditions in force")
        val catalog = knowledge.catalog(day) ?: throw GroupingUnavailable("no catalog in force")
        if (conditions.catalogRelease != catalog) throw GroupingUnavailable("catalog and conditions disagree")
        if (conditions.icd9 != algorithm.icd9) throw GroupingUnavailable("algorithm and conditions disagree")
        if (day.withDayOfMonth(1).toString() < algorithm.from) throw GroupingUnavailable("before the algorithm")
        val facts = facts(case)
        val inForce = inForce(catalog, day)
        val tariff = modifiers(catalog, day)
        val near = ArrayList<NearMiss>()
        val judged = sheets(conditions).flatMap(Sheet::groups).filter { candidate(it, facts) }
            .map { judge(it, inForce[it.catalog to it.code].orEmpty(), catalog, facts, case, tariff, inForce.keys, near) }
        return Grouping(
            day,
            judged,
            judged.filter { it.status == Status.VALID }
                .sortedWith(compareBy({ it.total == null }, { -(it.total ?: 0) }, { it.catalog }, { it.code })),
            near,
            tariff != null,
        )
    }

    private fun inForce(catalog: String, day: LocalDate): Map<Pair<String, String>, List<Row>> = database.rows(
        """SELECT catalog, code, source_row, name, product_code, procedural FROM group_definition
        WHERE release_id=:catalog AND service_from<=:day AND (service_to IS NULL OR service_to>=:day)
        ORDER BY source_row""",
        "catalog" to catalog, "day" to day.toString(),
    ) { (it.getText(0) to it.getText(1)) to Row(it.int(2), it.getText(3), it.getText(4), it.int(5) == 1) }.groupBy({ it.first }, { it.second })

    private fun modifiers(catalog: String, day: LocalDate): Modifiers? {
        val key = catalog to day
        modifiers?.takeIf { it.first == key }?.let { return it.second }
        return Modifiers.on(database, catalog, day).also { modifiers = key to it }
    }

    /** Ward exclusions, ranks and length of stay (algorithm paragraphs 74-79, 119-125, 145-152). */
    private fun facts(case: Case): Facts {
        val rule = algorithm.wards[case.department]
        val ward = if (rule == null) Use.RETAINED else if (rule.first == ALL && rule.second == ALL) Use.EXCLUDED else Use.UNRESOLVED
        val procedures = case.procedures.sortedWith(compareBy({ it.code }, { it.on != null }, { it.on })).map { item ->
            val rank = algorithm.ranks[item.code].takeIf { ward == Use.RETAINED }
            Counted(item.code, item.on, if (ward != Use.RETAINED) ward else if (rank == null) Use.UNRESOLVED else if (rank == 0) Use.EXCLUDED else Use.RETAINED, rank)
        }
        val days = when {
            case.hospitalization == Hospitalization.ONE_DAY && !case.sameDay -> null
            ward == Use.UNRESOLVED -> null
            case.sameDay -> 1
            ward == Use.EXCLUDED -> null
            else -> daysBetween(case)
        }
        return Facts(case.principal, case.secondary, procedures, case.years, days, case.dischargeMode)
    }

    /** A group is evaluated once a list it names holds, or may hold, a reported code. */
    private fun candidate(rules: GroupRules, facts: Facts): Boolean = rules.leads.any { lead ->
        val possible = { code: String -> lead.selector.lists(code) || lead.selector.inFamily(code) }
        if (lead.diagnosis) possible(facts.principal) || (!lead.principal && facts.secondary.any(possible))
        else facts.procedures.any { it.use != Use.EXCLUDED && possible(it.code) }
    }

    private fun judge(
        rules: GroupRules, rows: List<Row>, catalog: String, facts: Facts, case: Case,
        tariff: Modifiers?, inForce: Set<Pair<String, String>>, near: MutableList<NearMiss>,
    ): Judged {
        val row = rows.singleOrNull()
        val title = rows.lastOrNull()
        val base = if (row == null) BasePoints("governing_catalog_row_not_unique") else basePoints(rules.catalog, values(catalog, rules.catalog, row.number), case, facts.days)
        if (rows.isEmpty()) {
            return Judged(rules.catalog, rules.code, rules.code, null, null, Status.INVALID, Verdict.UNDETERMINED, listOf("not_in_governing_catalog"), emptyList(), emptyList(), base, null)
        }
        val evaluation = Evaluation(rules, facts)
        val conditions = evaluation.conditions()
        val (routing, why) = if (row == null) Verdict.UNDETERMINED to "catalog_rows_ambiguous" else evaluation.routing(row.procedural)
        val reasons = buildList {
            if (row == null) add("catalog_rows_ambiguous")
            if (rules.roots.size > 1) add("roots_as_alternatives") else if (rules.roots.isEmpty()) add("no_reference_root")
            add(why)
        }
        val status = status(conditions.verdict, routing, row)
        if (status == Status.INVALID && row != null) nearMisses(rules, conditions, facts, row, near)
        val codes = if (tariff == null || status != Status.VALID) emptySet() else inForce.mapTo(HashSet()) { it.second }
        return Judged(
            rules.catalog, rules.code, title!!.name, title.product.ifEmpty { null }, row?.number, status, conditions.verdict, reasons, rules.roots,
            conditions.trace, base, if (status == Status.VALID) tariff?.apply(rules.code, codes, base, case) else null,
            if (row == null) WardListing.UNKNOWN else WardScopes.listing(case.department, marks(catalog, rules.catalog, row.number)),
        )
    }

    private fun status(conditions: Verdict, routing: Verdict, row: Row?): Status = when {
        conditions == Verdict.NOT_MET || routing == Verdict.NOT_MET -> Status.INVALID
        conditions == Verdict.MET && routing == Verdict.MET && row != null -> Status.VALID
        else -> Status.UNDETERMINED
    }

    private fun nearMisses(rules: GroupRules, conditions: Evaluation.Conditions, facts: Facts, row: Row, near: MutableList<NearMiss>) {
        for (item in conditions.trace) {
            if (item.verdict != Verdict.NOT_MET) continue
            val (fact, trials) = Evaluation.nearby(item.rule, facts) ?: continue
            // Why: the changed fact may also decide other conditions, so the whole group is judged again.
            val decides = trials.any { Evaluation(rules, it).run { status(conditions().verdict, routing(row.procedural).first, row) } == Status.VALID }
            if (decides) near += NearMiss(rules.catalog, rules.code, item.node, fact)
        }
    }

    private fun values(release: String, catalog: String, row: Int): Map<String, Long> = database.rows(
        "SELECT measure, amount FROM group_base_value WHERE release_id=:release AND catalog=:catalog AND source_row=:row",
        "release" to release, "catalog" to catalog, "row" to row,
    ) { it.getText(0) to it.getLong(1) }.toMap()

    private fun marks(release: String, catalog: String, row: Int): List<Marked> = database.rows(
        """SELECT scope.label, mark.marker FROM group_scope AS mark JOIN catalog_scope AS scope ON scope.release_id=mark.release_id
        AND scope.catalog=mark.catalog AND scope.position=mark.position
        WHERE mark.release_id=:release AND mark.catalog=:catalog AND mark.source_row=:row""",
        "release" to release, "catalog" to catalog, "row" to row,
    ) { Marked(it.getText(0), it.int(1)) }

    private companion object {
        const val ALGORITHM_SHA256 = "a233b231e2d20448f14d28187590803bce743371b727d3c7d6c5dd4fba8de51c"
    }
}
