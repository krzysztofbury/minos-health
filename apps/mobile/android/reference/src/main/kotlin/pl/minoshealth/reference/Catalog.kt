package pl.minoshealth.reference

import java.time.LocalDate
import java.time.temporal.ChronoUnit
import org.json.JSONArray
import org.json.JSONObject

/** One group as the catalog lists it; [points] are base points for a hospitalization, in hundredths. */
data class Listed(val catalog: String, val position: Int, val chapter: String, val code: String, val name: String, val procedural: Boolean, val points: Long?, val marker: Int?)

data class Scope(val position: Int, val label: String)

data class Marked(val label: String, val marker: Int)

/** A catalog value: hundredths of a point, or days when [days] is set. */
data class Value(val measure: String, val days: Boolean, val amount: Long)

/** The act a day is answered from. */
data class Act(
    val number: String, val published: LocalDate, val from: LocalDate, val evidence: String, val url: String,
    val known: LocalDate, val sha256: String,
) {
    /** A later act may exist that this bundle's authors had not seen. */
    fun beyond(day: LocalDate): Boolean = day > known
}

data class Catalog(val day: LocalDate, val act: Act, val groups: List<Listed>, val scopes: List<Scope>)

data class Clause(val text: String, val alternative: Boolean)

data class ListRef(val catalog: String, val id: Int, val label: String, val system: String, val codes: Int)

data class SourceLine(val row: Int, val text: String)

data class Sheet9(val act: String, val worksheet: String, val url: String, val publisher: String, val license: String, val notices: List<String>)

/** What attachment 9 says about a group, in its own words. */
data class Terms(val clauses: List<Clause>, val interpreted: Boolean, val lists: List<ListRef>, val lines: List<SourceLine>, val source: Sheet9)

data class RowWindow(val ordinal: Int, val from: LocalDate, val to: LocalDate?, val evidence: String)

data class Tally(val low: Int, val high: Int)

data class Month(val month: String, val report: String, val provisional: Boolean, val stays: Tally?, val points: Long?)

/** The day's catalog in brief: its size and the groups hospitals settled most often between two months. */
data class Overview(val groups: Int, val act: Act, val frequent: List<Listed>, val from: String?, val to: String?)

data class Level(val name: String, val stays: Tally?, val points: Long?)

/** NFZ settlement figures of a group; points in ten-thousandths. Statistics, never a rule. */
data class Settled(val dataset: String, val license: String, val months: List<Month>, val from: String?, val to: String?, val span: Int, val stays: Tally?, val points: Long?, val levels: List<Level>)

data class GroupCard(
    val day: LocalDate, val act: Act, val code: String, val catalog: String, val name: String, val product: String?, val procedural: Boolean?,
    val chapter: String?, val position: Int?, val notes: String?, val values: List<Value>, val scopes: List<Marked>, val window: RowWindow?,
    val terms: Terms?, val settled: Settled?, val before: LocalDate?, val after: LocalDate?,
)

data class Member(val row: Int, val code: String, val text: String, val known: Boolean)

data class SourceList(val label: String, val system: String, val catalog: String, val total: Int, val members: List<Member>, val source: Sheet9)

/** A group whose lists name a code. [name] is null when the catalog has no row for it that day. */
data class Membership(
    val catalog: String, val code: String, val name: String?, val title: String, val procedural: Boolean?,
    val values: List<Value>, val notes: String?, val clauses: List<Clause>, val interpreted: Boolean,
)

data class Shared(val catalog: String, val code: String, val label: String, val groups: List<String>)

data class Snapshot(
    val name: String, val product: String, val chapter: String, val procedural: Boolean, val notes: String?,
    val values: List<Value>, val scopes: List<Marked>,
)

data class Change(val catalog: String, val code: String, val before: Snapshot?, val after: Snapshot?)

/** The JGP catalog and the conditions of attachment 9 as reference pages; a port of `store/jgp_*.py`. */
internal class CatalogReader(private val database: Database, private val knowledge: Knowledge) {
    private val reach = HashMap<Pair<String, String>, Map<Int, Set<String>>>()
    private val clauses = HashMap<Pair<String, String>, Map<String, List<Clause>>>()
    private val sheets = HashMap<Pair<String, String>, Sheet9>()

    /** Days on which the catalog's answer can change, earliest covered first. */
    val calendar: List<LocalDate> by lazy(LazyThreadSafetyMode.NONE) {
        database.rows(
            """SELECT day FROM (SELECT service_from AS day FROM catalog_release UNION SELECT service_from FROM group_definition
            UNION SELECT date(service_to, '+1 day') FROM group_definition WHERE service_to IS NOT NULL) ORDER BY day""",
        ) { LocalDate.parse(it.getText(0)) }
    }

    private fun act(release: String): Act = database.rows(
        """SELECT act_number, published_on, service_from, service_evidence, json_extract(manifest_json, '$.document_url'),
        (SELECT as_of FROM catalog_knowledge), workbook_sha256 FROM catalog_release WHERE id=:release""", "release" to release,
    ) { Act(it.getText(0), it.day(1), it.day(2), it.getText(3), it.getText(4), it.day(5), it.getText(6)) }.single()

    fun catalog(day: LocalDate, scope: Int?): Catalog? {
        val release = knowledge.catalog(day) ?: return null
        val groups = database.rows(
            """SELECT grouped.catalog, grouped.chapter_position, grouped.chapter, grouped.code, grouped.name, grouped.procedural,
                (SELECT amount FROM group_base_value AS value WHERE value.release_id=grouped.release_id AND value.catalog=grouped.catalog
                  AND value.source_row=grouped.source_row AND value.measure='hospitalization'),
                (SELECT mark.marker FROM group_scope AS mark WHERE mark.release_id=grouped.release_id AND mark.catalog=grouped.catalog
                  AND mark.source_row=grouped.source_row AND mark.position=:scope) AS marker
            FROM group_definition AS grouped
            WHERE grouped.release_id=:release AND grouped.service_from<=:day AND (grouped.service_to IS NULL OR :day<=grouped.service_to)
              AND (:scope IS NULL OR marker IS NOT NULL)
            ORDER BY grouped.catalog, grouped.chapter_position, grouped.source_row""",
            "scope" to scope, "release" to release, "day" to day.toString(),
        ) {
            Listed(it.getText(0), it.int(1), it.getText(2), it.getText(3), it.getText(4), it.int(5) == 1, it.longOrNull(6), it.longOrNull(7)?.toInt())
        }
        val scopes = database.rows("SELECT DISTINCT position, label FROM catalog_scope WHERE release_id=:release ORDER BY position", "release" to release) {
            Scope(it.int(0), it.getText(1))
        }
        return Catalog(day, act(release), groups, scopes)
    }

    fun group(day: LocalDate, code: String): GroupCard? {
        val release = knowledge.catalog(day) ?: return null
        val act = act(release)
        val card = database.rows(
            """SELECT catalog, source_row, ordinal, product_code, name, procedural, chapter, chapter_position, notes, service_from, service_to,
            applicability_evidence FROM group_definition
            WHERE release_id=:release AND code=:code AND service_from<=:day AND (service_to IS NULL OR :day<=service_to)""",
            "release" to release, "code" to code, "day" to day.toString(),
        ) {
            val catalog = it.getText(0)
            it.int(1) to GroupCard(
                day, act, code, catalog, it.getText(4), it.getText(3), it.int(5) == 1, it.getText(6), it.int(7), it.textOrNull(8),
                emptyList(), emptyList(), RowWindow(it.int(2), it.day(9), it.textOrNull(10)?.let(LocalDate::parse), it.getText(11)), null, null, null, null,
            )
        }
        if (card.size > 1) throw BundleException("several catalog rows apply to one group")
        val conditions = knowledge.conditions(day)?.takeIf { it.catalogRelease == release }
        val (row, found) = card.firstOrNull() ?: return unlisted(day, act, code, conditions)
        val window = found.window!!
        return found.copy(
            values = values(release, found.catalog, listOf(row))[row].orEmpty(),
            scopes = marks(release, found.catalog, row),
            terms = conditions?.takeIf { found.catalog in it.catalogs }?.let { terms(it.release, found.catalog, code) },
            settled = settled(code),
            before = window.from.minusDays(1).takeIf { has(it, code) },
            after = window.to?.plusDays(1)?.takeIf { has(it, code) },
        )
    }

    private fun has(day: LocalDate, code: String): Boolean {
        val release = knowledge.catalog(day) ?: return false
        return database.rows(
            "SELECT 1 FROM group_definition WHERE release_id=:release AND code=:code AND service_from<=:day AND (service_to IS NULL OR :day<=service_to)",
            "release" to release, "code" to code, "day" to day.toString(),
        ) { true }.isNotEmpty()
    }

    /** Attachment 9 describes the group, but the catalog has no row for it that day. */
    private fun unlisted(day: LocalDate, act: Act, code: String, conditions: Conditions?): GroupCard? {
        val (catalog, terms) = conditions?.catalogs.orEmpty().firstNotNullOfOrNull { catalog -> terms(conditions!!.release, catalog, code)?.let { catalog to it } } ?: return null
        val title = database.rows(
            """SELECT text.source_text FROM characteristics_group AS grouped JOIN characteristics_evidence AS text
            ON text.release_id=grouped.release_id AND text.catalog=grouped.catalog AND text.row=grouped.title_row
            WHERE grouped.release_id=:release AND grouped.catalog=:catalog AND grouped.code=:code""",
            "release" to conditions!!.release, "catalog" to catalog, "code" to code,
        ) { it.getText(0) }.single()
        return GroupCard(day, act, code, catalog, title.removePrefix(code).trim(), null, null, null, null, null, emptyList(), emptyList(), null, terms, settled(code), null, null)
    }

    private fun values(release: String, catalog: String, rows: List<Int>): Map<Int, List<Value>> = database.rows(
        """SELECT source_row, measure, unit, amount FROM group_base_value WHERE release_id=:release AND catalog=:catalog
        AND source_row IN (SELECT value FROM json_each(:rows)) ORDER BY source_column""",
        "release" to release, "catalog" to catalog, "rows" to JSONArray(rows).toString(),
    ) { it.int(0) to Value(it.getText(1), it.getText(2) == "days", it.getLong(3)) }.groupBy({ it.first }, { it.second })

    private fun marks(release: String, catalog: String, row: Int): List<Marked> = database.rows(
        """SELECT scope.label, mark.marker FROM group_scope AS mark JOIN catalog_scope AS scope ON scope.release_id=mark.release_id
        AND scope.catalog=mark.catalog AND scope.position=mark.position
        WHERE mark.release_id=:release AND mark.catalog=:catalog AND mark.source_row=:row ORDER BY scope.position""",
        "release" to release, "catalog" to catalog, "row" to row,
    ) { Marked(it.getText(0), it.int(1)) }

    private fun source(release: String, catalog: String): Sheet9 = sheets.getOrPut(release to catalog) {
        database.rows(
            """SELECT release.manifest_json, sheet.worksheet FROM characteristics_release AS release JOIN characteristics_sheet AS sheet
            ON sheet.release_id=release.id WHERE release.id=:release AND sheet.catalog=:catalog""", "release" to release, "catalog" to catalog,
        ) {
            val manifest = JSONObject(it.getText(0))
            Sheet9(
                manifest.getString("act_number"), it.getText(1), manifest.getJSONObject("workbook").getString("source_url"),
                manifest.getString("publisher"), manifest.getString("license"), manifest.getJSONArray("notices").strings(),
            )
        }.single()
    }

    private fun terms(release: String, catalog: String, code: String): Terms? {
        val scope = arrayOf<Pair<String, Any?>>("release" to release, "catalog" to catalog)
        if (database.rows("SELECT 1 FROM characteristics_group WHERE $SCOPE AND code=:code", *scope, "code" to code) { true }.isEmpty()) return null
        val nodes = database.rows("SELECT payload_json FROM group_condition WHERE $SCOPE AND group_code=:code ORDER BY source_order", *scope, "code" to code) {
            JSONObject(it.getText(0))
        }
        val interpreted = nodes.isNotEmpty() && nodes.all { it.getString("status") == "proposed" }
        val selectors = selectors(scope, nodes.flatMap { named(it.optJSONObject("payload")) })
        val rows = (nodes + selectors).flatMap { it.optJSONArray("source_rows")?.integers().orEmpty() }.toSortedSet()
        val evidence = database.rows(
            """SELECT row, source_text, category, context=:code FROM characteristics_evidence WHERE $SCOPE AND (
            (context=:code AND category IN ('title','label','connector','unbound_member') AND category<>'member')
            OR row IN (SELECT value FROM json_each(:rows))) ORDER BY row""", *scope, "code" to code, "rows" to JSONArray(rows).toString(),
        ) { SourceLine(it.int(0), it.getText(1)) to it.getText(2).takeIf { _ -> it.int(3) == 1 } }
        var alternative = false
        val clauses = evidence.mapNotNull { (line, category) ->
            when (category) {
                "connector" -> null.also { alternative = true }
                "label" -> Clause(line.text.squeezed(), alternative).also { alternative = false }
                else -> null
            }
        }
        val printed = if (interpreted) emptySet() else evidence.filter { it.second == "label" }.flatMapTo(sortedSetOf()) { namedLists(it.first.text) }
        val ids = selectors.flatMapTo(sortedSetOf()) { it.getJSONObject("body").optJSONArray("list_ids")?.integers().orEmpty() }
        ids += database.rows(
            "SELECT id FROM directional_list WHERE $SCOPE AND (trim(context)=:code OR system || ':' || label IN (SELECT value FROM json_each(:named)))",
            *scope, "code" to code, "named" to JSONArray(printed).toString(),
        ) { it.int(0) }
        val lists = database.rows(
            """SELECT list.id, list.label, list.system, (SELECT count(*) FROM directional_member AS member WHERE member.release_id=:release
              AND member.catalog=:catalog AND member.list_id=list.id) FROM directional_list AS list
            WHERE list.release_id=:release AND list.catalog=:catalog AND list.id IN (SELECT value FROM json_each(:ids)) ORDER BY list.id""",
            *scope, "ids" to JSONArray(ids).toString(),
        ) { ListRef(catalog, it.int(0), it.getText(1), it.getText(2), it.int(3)) }.filter { it.codes > 0 }
        return Terms(clauses, interpreted, lists, evidence.map { it.first }, source(release, catalog))
    }

    private fun named(payload: JSONObject?): List<Int> = buildList {
        if (payload == null) return@buildList
        if (!payload.isNull("selector_id")) add(payload.getInt("selector_id"))
        payload.optJSONArray("selector_ids")?.integers()?.let(::addAll)
        payload.optJSONArray("occurrence_sets")?.let { sets -> repeat(sets.length()) { addAll(sets.getJSONArray(it).integers()) } }
    }

    private fun selectors(scope: Array<Pair<String, Any?>>, first: List<Int>): List<JSONObject> {
        val found = sortedMapOf<Int, JSONObject>()
        var pending = first.toSet()
        var left = 33
        while (pending.isNotEmpty()) {
            if (left-- == 0) throw BundleException("selector is too deep")
            val read = database.rows(
                "SELECT id, payload_json FROM condition_selector WHERE $SCOPE AND id IN (SELECT value FROM json_each(:ids))",
                *scope, "ids" to JSONArray(pending).toString(),
            ) { it.int(0) to JSONObject(it.getText(1)) }
            found += read
            pending = read.flatMap { it.second.getJSONObject("body").optJSONArray("selector_ids")?.integers().orEmpty() }.toSet() - found.keys
        }
        return found.values.toList()
    }

    fun list(day: LocalDate, catalog: String, id: Int): SourceList? {
        val release = knowledge.conditions(day)?.takeIf { catalog in it.catalogs }?.release ?: return null
        val scope = arrayOf<Pair<String, Any?>>("release" to release, "catalog" to catalog, "id" to id)
        val (label, system) = database.rows("SELECT label, system FROM directional_list WHERE $SCOPE AND id=:id", *scope) { it.getText(0) to it.getText(1) }.firstOrNull() ?: return null
        val members = database.rows(
            """SELECT member.row, member.code, text.source_text, code.correspondence FROM directional_member AS member
            JOIN characteristics_evidence AS text ON text.release_id=member.release_id AND text.catalog=member.catalog AND text.row=member.row
            JOIN characteristics_code AS code ON code.release_id=member.release_id AND code.catalog=member.catalog
              AND code.system=member.system AND code.code=member.code
            WHERE member.release_id=:release AND member.catalog=:catalog AND member.list_id=:id ORDER BY member.row""", *scope,
        ) {
            val code = it.getText(1)
            Member(it.int(0), code, it.getText(2).squeezed().removePrefix("$code "), it.getText(3) == "matched")
        }
        return SourceList(label, system, catalog, members.size, members, source(release, catalog))
    }

    /** Which groups' selectors name each list; read once, because it opens every condition of the sheet. */
    private fun reach(release: String, catalog: String): Map<Int, Set<String>> = reach.getOrPut(release to catalog) {
        val scope = arrayOf<Pair<String, Any?>>("release" to release, "catalog" to catalog)
        val bodies = database.rows("SELECT id, payload_json FROM condition_selector WHERE $SCOPE", *scope) {
            it.int(0) to JSONObject(it.getText(1)).getJSONObject("body")
        }.toMap()
        val lists = HashMap<Int, Set<Int>>()
        fun lists(id: Int, depth: Int): Set<Int> = lists[id] ?: run {
            if (depth > 32) throw BundleException("selector is too deep")
            val body = bodies[id] ?: throw BundleException("selector is unresolved")
            val own = body.optJSONArray("list_ids")?.integers().orEmpty().toSet()
            (own + body.optJSONArray("selector_ids")?.integers().orEmpty().flatMap { lists(it, depth + 1) }).also { lists[id] = it }
        }
        val found = HashMap<Int, MutableSet<String>>()
        database.rows("SELECT group_code, payload_json FROM group_condition WHERE $SCOPE", *scope) { it.getText(0) to JSONObject(it.getText(1)).optJSONObject("payload") }
            .forEach { (group, payload) -> named(payload).flatMap { lists(it, 0) }.forEach { found.getOrPut(it, ::HashSet) += group } }
        database.rows(
            """SELECT list.id, grouped.code FROM directional_list AS list JOIN characteristics_group AS grouped
            ON grouped.release_id=list.release_id AND grouped.catalog=list.catalog AND grouped.code=trim(list.context)
            WHERE list.release_id=:release AND list.catalog=:catalog""", *scope,
        ) { it.int(0) to it.getText(1) }.forEach { (list, group) -> found.getOrPut(list, ::HashSet) += group }
        found
    }

    private fun clauses(release: String, catalog: String): Map<String, List<Clause>> = clauses.getOrPut(release to catalog) {
        val found = HashMap<String, MutableList<Clause>>()
        val connected = HashSet<String>()
        database.rows(
            "SELECT context, category, source_text FROM characteristics_evidence WHERE $SCOPE AND category IN ('label', 'connector') ORDER BY row",
            "release" to release, "catalog" to catalog,
        ) { Triple(it.textOrNull(0).orEmpty().trim(), it.getText(1), it.getText(2)) }.forEach { (code, category, text) ->
            if (category == "connector") {
                connected += code
            } else {
                val listed = found.getOrPut(code, ::ArrayList)
                val joined = connected.remove(code)
                listed += Clause(text.squeezed(), listed.isNotEmpty() && joined)
            }
        }
        found
    }

    /** Groups whose lists name the code, in the order of the source sheet; null when no act covers the day. */
    fun memberships(system: String, code: String, day: LocalDate): List<Membership>? {
        val conditions = knowledge.conditions(day) ?: return null
        val linked = knowledge.catalog(day) == conditions.catalogRelease
        return conditions.catalogs.flatMap { catalog ->
            val scope = arrayOf<Pair<String, Any?>>("release" to conditions.release, "catalog" to catalog)
            val reach = reach(conditions.release, catalog)
            val codes = database.rows("SELECT DISTINCT list_id FROM directional_member WHERE $SCOPE AND system=:system AND code=:code", *scope, "system" to system, "code" to code) {
                it.int(0)
            }.flatMapTo(sortedSetOf()) { reach[it].orEmpty() }
            if (codes.isEmpty()) return@flatMap emptyList()
            val asked = JSONArray(codes).toString()
            val rows = if (!linked) emptyMap() else database.rows(
                """SELECT code, source_row, name, procedural, notes FROM group_definition WHERE release_id=:release AND catalog=:catalog
                AND code IN (SELECT value FROM json_each(:codes)) AND service_from<=:day AND (service_to IS NULL OR :day<=service_to)""",
                "release" to conditions.catalogRelease, "catalog" to catalog, "codes" to asked, "day" to day.toString(),
            ) { it.getText(0) to CatalogRow(it.int(1), it.getText(2), it.int(3) == 1, it.textOrNull(4)?.squeezed()?.ifEmpty { null }) }.toMap()
            val values = if (rows.isEmpty()) emptyMap() else values(conditions.catalogRelease, catalog, rows.values.map(CatalogRow::number))
            val clauses = clauses(conditions.release, catalog)
            database.rows(
                """SELECT grouped.code, text.source_text, NOT EXISTS (SELECT 1 FROM group_condition AS node WHERE node.release_id=:release
                  AND node.catalog=:catalog AND node.group_code=grouped.code AND node.interpretation_status='unsupported')
                FROM characteristics_group AS grouped JOIN characteristics_evidence AS text ON text.release_id=grouped.release_id
                  AND text.catalog=grouped.catalog AND text.row=grouped.title_row
                WHERE grouped.release_id=:release AND grouped.catalog=:catalog AND grouped.code IN (SELECT value FROM json_each(:codes))
                ORDER BY grouped.title_row, grouped.code""", *scope, "codes" to asked,
            ) {
                val group = it.getText(0)
                val row = rows[group]
                Membership(
                    catalog, group, row?.name, it.getText(1), row?.procedural, row?.let { values[row.number] }.orEmpty(), row?.notes,
                    clauses[group].orEmpty(), it.int(2) == 1,
                )
            }
        }
    }

    private class CatalogRow(val number: Int, val name: String, val procedural: Boolean, val notes: String?)

    /** Procedures listed by the groups that also list a diagnosis; shared listing, not usual treatment. */
    fun shared(code: String, icd10: String, day: LocalDate): List<Shared> {
        val conditions = knowledge.conditions(day)?.takeIf { it.icd10 == icd10 } ?: return emptyList()
        return conditions.catalogs.flatMap { catalog ->
            database.rows(
                Resources.sql("jgp_shared_procedures"),
                "icd9_release" to conditions.icd9, "release" to conditions.release, "catalog" to catalog, "code" to code,
            ) { Shared(catalog, it.getText(0), it.getText(1), JSONArray(it.getText(2)).strings()) }.take(20)
        }
    }

    private class Cell(val month: String, val report: String, val level: String, val stays: Int?, val hidden: Boolean, val points: Long?)

    /** Every month comes from the newest report that covers it, even when that report lists no settlement. */
    fun settled(code: String): Settled? {
        val (release, manifest) = database.rows("SELECT id, manifest_json FROM jgp_statistics_release") { it.getText(0) to JSONObject(it.getText(1)) }.firstOrNull() ?: return null
        val cells = database.rows(
            """SELECT month, report_month, hospital_level, hospitalizations, suppressed, points_ten_thousandths
            FROM jgp_group_statistic WHERE release_id=:release AND code=:code""", "release" to release, "code" to code,
        ) { Cell(it.getText(0), it.getText(1), it.getText(2), it.longOrNull(3)?.toInt(), it.int(4) == 1, it.longOrNull(5)) }
        val covering = covering(release)
        val chosen = cells.filter { covering[it.month] == it.report }
        val months = if (cells.isEmpty()) emptyList() else covering.map { (month, report) ->
            val own = chosen.filter { it.month == month }
            Month(month, report, provisional(month, report), stays(own), points(own))
        }
        val mature = months.filterNot(Month::provisional).takeLast(12)
        val window = mature.mapTo(HashSet(), Month::month)
        val within = chosen.filter { it.month in window }
        return Settled(
            manifest.getString("dataset"), manifest.getString("license"), months, mature.firstOrNull()?.month, mature.lastOrNull()?.month, mature.size,
            stays(within), points(within), within.groupBy(Cell::level).toSortedMap().map { (level, own) -> Level(level, stays(own), points(own)) },
        )
    }

    /** Each settled month and the newest report that covers it. */
    private fun covering(release: String): Map<String, String> {
        val covering = sortedMapOf<String, String>()
        database.rows("SELECT report_month FROM jgp_statistics_report WHERE release_id=:release", "release" to release) { it.getText(0) }.forEach { report ->
            for (age in listOf(0L, 1L, 12L)) {
                val month = LocalDate.parse("$report-01").minusMonths(age).toString().take(7)
                covering[month] = maxOf(covering[month] ?: report, report)
            }
        }
        return covering
    }

    private fun provisional(month: String, report: String) =
        ChronoUnit.MONTHS.between(LocalDate.parse("$month-01"), LocalDate.parse("$report-01")) < 12

    /** Counts NFZ hides are under five, too few to change which groups lead. */
    fun overview(day: LocalDate, limit: Int): Overview? {
        val catalog = catalog(day, null) ?: return null
        val release = database.rows("SELECT id FROM jgp_statistics_release") { it.getText(0) }.firstOrNull()
        val months = release?.let(::covering).orEmpty().filter { (month, report) -> !provisional(month, report) }.toList().takeLast(12)
        val stays = HashMap<String, Long>()
        for ((month, report) in months) {
            database.rows(
                """SELECT code, sum(coalesce(hospitalizations, 0)) FROM jgp_group_statistic
                WHERE release_id=:release AND month=:month AND report_month=:report GROUP BY code""",
                "release" to release, "month" to month, "report" to report,
            ) { it.getText(0) to it.getLong(1) }.forEach { (code, count) -> stays.merge(code, count, Long::plus) }
        }
        val frequent = catalog.groups.filter { (stays[it.code] ?: 0) > 0 && it.points != null }.sortedByDescending { stays[it.code] }.take(limit)
        return Overview(catalog.groups.size, catalog.act, frequent, months.firstOrNull()?.first, months.lastOrNull()?.first)
    }

    /** NFZ hides counts of one to four, so a total may only be a range. */
    private fun stays(cells: List<Cell>): Tally? {
        if (cells.any { it.stays == null && !it.hidden }) return null
        val exact = cells.sumOf { it.stays ?: 0 }
        val hidden = cells.count(Cell::hidden)
        return Tally(exact + hidden, exact + 4 * hidden)
    }

    private fun points(cells: List<Cell>): Long? = if (cells.any { it.points == null }) null else cells.sumOf { it.points!! }

    private fun snapshots(day: LocalDate): Map<Pair<String, String>, Snapshot>? {
        val release = knowledge.catalog(day) ?: return null
        val values = database.rows("SELECT catalog, source_row, measure, unit, amount FROM group_base_value WHERE release_id=:release ORDER BY source_column", "release" to release) {
            (it.getText(0) to it.int(1)) to Value(it.getText(2), it.getText(3) == "days", it.getLong(4))
        }.groupBy({ it.first }, { it.second })
        val marks = database.rows(
            """SELECT mark.catalog, mark.source_row, scope.label, mark.marker FROM catalog_scope AS scope JOIN group_scope AS mark
            ON mark.release_id=scope.release_id AND mark.catalog=scope.catalog AND mark.position=scope.position
            WHERE scope.release_id=:release ORDER BY scope.label""", "release" to release,
        ) { (it.getText(0) to it.int(1)) to Marked(it.getText(2), it.int(3)) }.groupBy({ it.first }, { it.second })
        return database.rows(
            """SELECT catalog, code, source_row, name, product_code, chapter, procedural, notes FROM group_definition
            WHERE release_id=:release AND service_from<=:day AND (service_to IS NULL OR :day<=service_to) ORDER BY catalog, code""",
            "release" to release, "day" to day.toString(),
        ) {
            val row = it.getText(0) to it.int(2)
            (it.getText(0) to it.getText(1)) to Snapshot(
                it.getText(3), it.getText(4), it.getText(5), it.int(6) == 1, it.textOrNull(7), values[row].orEmpty(), marks[row].orEmpty(),
            )
        }.toMap()
    }

    /** What differs in the catalog between two days; null when one of them is not covered. */
    fun changes(before: LocalDate, after: LocalDate): List<Change>? {
        val old = snapshots(before) ?: return null
        val new = snapshots(after) ?: return null
        return (old.keys + new.keys).sortedWith(compareBy({ it.first }, { it.second }))
            .filter { old[it] != new[it] }.map { Change(it.first, it.second, old[it], new[it]) }
    }

    private companion object {
        const val SCOPE = "release_id=:release AND catalog=:catalog"

        // Why: \w and \s read Polish letters and hard spaces differently on Android and on a computer.
        const val WORD = "[\\p{L}\\p{N}_]"
        const val GAP = "[\\s\\u00a0]"
        const val LABEL = "[A-Z]$WORD{0,15}(?![.\\p{L}\\p{N}_])"
        val REFERENCE = Regex("[Ll]ist$WORD*(?:$GAP+(?:procedur|rozpoznań|dodatkow$WORD+):?)*$GAP+($LABEL(?:(?:$GAP*[,-]$GAP*|$GAP+(?:lub|albo|i)$GAP+)$LABEL|-\\d{1,4}(?![.\\p{L}\\p{N}_]))*)")
        val RANGE = Regex("([A-Z]$WORD{0,15}?)(\\d{1,4})$GAP*-$GAP*(?:\\1)?(\\d{1,4})")
        val KIND = Regex("procedur|rozpozn", RegexOption.IGNORE_CASE)
        val LABELS = Regex(LABEL)

        /** `system:label` of each list a clause names; the kind is the nearest noun before the labels. */
        fun namedLists(clause: String): Set<String> = REFERENCE.findAll(clause).flatMapTo(HashSet()) { match ->
            val labels = match.groups[1]!!
            val kind = KIND.findAll(clause.take(match.range.last + 1 - labels.value.length)).lastOrNull()?.value?.lowercase()
            val systems = when (kind) {
                "procedur" -> listOf("icd9-pl")
                "rozpozn" -> listOf("icd10-pl")
                else -> listOf("icd9-pl", "icd10-pl")
            }
            val named = LABELS.findAll(labels.value).mapTo(HashSet(), MatchResult::value)
            RANGE.findAll(labels.value).forEach { range ->
                val (prefix, low, high) = range.destructured
                for (number in low.toInt()..minOf(high.toInt(), low.toInt() + 32)) named += prefix + number.toString().padStart(low.length, '0')
            }
            systems.flatMap { system -> named.map { "$system:$it" } }
        }
    }
}
