package pl.minoshealth.reference

import androidx.sqlite.driver.bundled.BundledSQLiteDriver
import androidx.sqlite.execSQL
import java.io.File
import java.nio.file.Files
import java.time.LocalDate
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Test

/** The dictionary and JGP pages hold what the site's pages do; `scripts/mobile_parity_pages.py` records them. */
class PagesParityTest {
    private val directory: String? = System.getProperty("minos.parity")
    private val wrong = ArrayList<String>()
    private var checked = 0

    private fun JSONArray.arrays() = List(length(), ::getJSONArray)
    private fun JSONArray.objects() = List(length(), ::getJSONObject)
    private fun list(vararg items: Any?) = items.toList()
    private fun plain(value: Any?): Any? = when (value) {
        is JSONArray -> List(value.length()) { plain(value.get(it)) }
        JSONObject.NULL -> null
        is Int -> value.toLong()
        is List<*> -> value.map(::plain)
        else -> value
    }

    private fun same(what: String, site: Any?, phone: Any?) {
        checked += 1
        if (plain(site) != plain(phone)) wrong += "$what\n  site  ${plain(site)}\n  phone ${plain(phone)}"
    }

    private fun values(items: List<Value>) = items.map { list(it.measure, if (it.days) "days" else "points_hundredths", it.amount) }
    private fun clauses(items: List<Clause>) = items.map { list(it.text, it.alternative) }
    private fun branches(items: List<Branch>): List<Any?> = items.map { list(it.entry.code, it.entry.label, branches(it.members)) }
    private fun tally(tally: Tally?) = tally?.let { list(it.low, it.high) }
    private fun settled(all: Settled?) = all?.let {
        list(
            it.months.map { month -> list(month.month, month.report, month.provisional, tally(month.stays), month.points) }, tally(it.stays), it.points,
            it.levels.map { level -> list(level.name, tally(level.stays), level.points) },
        )
    }

    private fun code(reference: Reference, site: JSONObject, day: LocalDate) {
        val code = site.getString("code")
        val what = site.getString("system") + " " + code
        val page = reference.page(site.getString("system"), code, day)
        if (page == null) {
            // Why: the site has no page either for a code only a condition names.
            same("$what absent", false, site.has("label"))
            return
        }
        val details = page.details
        if (site.has("label")) {
            same("$what label", site.get("label"), details.entry.label)
            same("$what canonical", site.get("canonical"), details.entry.canonical)
            same("$what attributes", site.get("attributes"), details.attributes.map { list(it.key, it.name, it.value) })
            same("$what notes", site.get("notes"), details.notes.map { list(it.kind.name.lowercase(), it.code, it.text) })
            same("$what path", site.get("path"), details.path.map { list(it.node, it.code) })
            same("$what children", site.get("children"), branches(details.children))
            same("$what siblings", site.get("siblings"), details.siblings.map { list(it.code, it.label) })
        }
        if (site.has("maps")) same("$what maps", site.get("maps"), page.counterparts.map { list(it.table, it.code, it.title) })
        if (site.has("rank")) same("$what rank", site.get("rank"), list(page.rank?.rank, page.rank?.title))
        if (site.has("shared")) same("$what shared", site.get("shared"), page.shared.map { list(it.catalog, it.code, it.label, it.groups.take(20)) })
        if (site.has("groups")) {
            same("$what groups", site.get("groups"), page.groups.orEmpty().groupBy(Membership::catalog).flatMap { it.value.take(100) }.map {
                list(it.catalog, it.code, it.name, it.title, it.procedural, values(it.values), it.notes, clauses(it.clauses), it.interpreted)
            })
        }
    }

    private fun group(reference: Reference, site: JSONObject, day: LocalDate) {
        val code = site.getString("code")
        val card = reference.card(day, code)
        if (site.optBoolean("absent")) return same("$code absent", null, card)
        if (card == null) return same("$code present", code, null)
        same("$code group", site.get("group"), list(card.catalog, card.name, card.product, card.procedural, card.notes))
        same("$code values", site.get("values"), values(card.values))
        same("$code scopes", site.get("scopes"), card.scopes.map { list(it.label, it.marker) })
        same("$code interpreted", site.get("interpreted"), card.terms?.interpreted)
        same("$code clauses", site.get("clauses"), clauses(card.terms?.clauses.orEmpty()))
        same("$code lists", site.get("lists"), card.terms?.lists.orEmpty().map { list(it.id, it.label, it.system, it.codes) })
        same("$code lines", site.get("lines"), card.terms?.lines.orEmpty().map { list(it.row, it.text) })
        same("$code settled", site.get("settled"), settled(card.settled))
    }

    @Test
    fun everyRecordedPageHoldsTheSameFacts() {
        assumeTrue("no recorded pages", directory != null)
        val site = JSONObject(File(directory, "pages.json").readText())
        val day = LocalDate.parse(site.getString("day"))
        Reference(File(directory, "package")).use { reference ->
            same("calendar", site.get("calendar"), reference.calendar.map(LocalDate::toString))
            same("scopes", site.get("scopes"), reference.catalog(day)!!.scopes.map { list(it.position, it.label) })
            same("wards", site.get("wards"), reference.wards.take(site.getJSONArray("wards").length()).map { list(it.code, it.name) })
            for (level in site.getJSONArray("levels").objects()) {
                val listing = reference.browse(reference.edition(level.getString("system"), day)!!, null)
                same("${level.get("system")} chapters", level.get("entries"), listing.entries.map { list(it.node, it.code, it.label, it.opens, it.canonical) })
                same("${level.get("system")} unplaced", level.get("unplaced"), listing.unplaced.map { list(it.code, it.label) })
            }
            val spent = site.getJSONArray("codes").objects().map { item ->
                val began = System.nanoTime()
                reference.page(item.getString("system"), item.getString("code"), day)
                ((System.nanoTime() - began) / 1e6).also { code(reference, item, day) }
            }.sorted()
            for (catalog in site.getJSONArray("catalogs").objects()) {
                val scope = if (catalog.isNull("scope")) null else catalog.getInt("scope")
                same("catalog $scope", catalog.get("groups"), reference.catalog(day, scope)!!.groups.map {
                    list(it.catalog, it.position, it.chapter, it.code, it.name, it.procedural, it.points, it.marker)
                })
            }
            site.getJSONArray("groups").objects().forEach { group(reference, it, day) }
            for (item in site.getJSONArray("lists").arrays()) {
                val list = reference.list(day, item.getString(0), item.getInt(1))!!
                same("list ${item.get(1)}", item, list(list.catalog, item.get(1), list.label, list.total, list.members.take(100).map { list(it.row, it.code, it.known) }))
            }
            for (item in site.getJSONArray("settled").arrays()) same("settled ${item.get(0)}", item.get(1), settled(reference.settled(item.getString(0))))
            val overview = reference.overview(day, 6)!!
            val leading = overview.frequent.map { reference.settled(it.code)!! }
            same("settled months", leading.map { list(it.from, it.to) }.distinct(), listOf(list(overview.from, overview.to)))
            val others = reference.catalog(day)!!.groups.filter { it.points != null && it !in overview.frequent }.mapNotNull { reference.settled(it.code)?.stays?.low }
            same("groups settled more often", others.count { it > leading.minOf { group -> group.stays!!.high } }, 0)
            println("$checked page parts, ${wrong.size} differ; code page median %.2f ms, p95 %.2f ms, max %.1f ms".format(spent[spent.size / 2], spent[spent.size * 95 / 100], spent.last()))
            println("${reference.documents.size} source documents")
        }
        wrong.take(8).forEach { println(it.take(1200)) }
        assertEquals(0, wrong.size)
    }

    @Test
    fun comparingTwoDaysNamesOnlyWhatChanged() {
        assumeTrue("no recorded pages", directory != null)
        val copy = Files.createTempDirectory("minos").toFile()
        try {
            for (name in listOf("minos.db", "morphology.db")) File(directory, "package/$name").copyTo(File(copy, name))
            BundledSQLiteDriver().open(File(copy, "minos.db").path).let { database ->
                database.execSQL("UPDATE group_definition_record SET service_to='2026-12-31' WHERE code IN ('A06', 'A07')")
                database.execSQL(
                    """INSERT INTO group_definition_record SELECT sheet_id, 9000, ordinal, code, product_code, 'Nowa nazwa', procedural, chapter,
                    chapter_position, notes, '2027-01-01', NULL, applicability_evidence FROM group_definition_record WHERE code='A07'""",
                )
                database.close()
            }
            Reference(copy).use { reference ->
                assertEquals(listOf("2026-07-01", "2027-01-01"), reference.calendar.map(LocalDate::toString))
                val changes = reference.changes(LocalDate.parse("2026-12-24"), LocalDate.parse("2027-01-02"))!!
                assertEquals(listOf("A06", "A07"), changes.map(Change::code))
                assertEquals(null, changes[0].after)
                assertEquals("Nowa nazwa", changes[1].after?.name)
                assertEquals(LocalDate.parse("2027-01-01"), reference.card(LocalDate.parse("2026-12-24"), "A07")?.after)
            }
        } finally {
            copy.deleteRecursively()
        }
    }
}
