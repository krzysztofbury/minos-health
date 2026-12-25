package pl.minoshealth.reference

import java.io.File
import java.time.LocalDate
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Test

/** The Kotlin search answers as the site's Python does; `scripts/build_mobile_parity.py` records the answers. */
class SearchParityTest {
    private val directory: String? = System.getProperty("minos.parity")

    private fun row(hit: Hit) = listOf(hit.code, hit.label, hit.match, hit.synonym, hit.points)

    private fun row(hit: JSONArray) = List(5) { at -> if (hit.isNull(at)) null else if (at == 4) hit.getLong(at) else hit.getString(at) }

    @Test
    fun everyRecordedSearchHasTheSameAnswer() {
        assumeTrue("no recorded answers", directory != null)
        val recorded = JSONObject(File(directory, "search.json").readText())
        val day = LocalDate.parse(recorded.getString("day"))
        val releases = recorded.getJSONObject("releases")
        val cases = recorded.getJSONArray("cases").let { list -> List(list.length(), list::getJSONObject) }
        val began = System.nanoTime()
        Reference(File(directory, "package")).use { reference ->
            for (system in releases.keys()) reference.search(system, releases.getString(system), "cukrzyca", 20, day)
            reference.groups("cukrzyca", 20, day)
            println("ready in ${(System.nanoTime() - began) / 1_000_000} ms")
            val spent = ArrayList<Double>()
            val wrong = ArrayList<String>()
            for (case in cases) {
                val system = case.getString("system")
                val query = case.getString("query")
                val start = System.nanoTime()
                val answer = try {
                    if (system == "jgp") reference.groups(query, 20, day) else reference.search(system, releases.getString(system), query, 20, day)
                } catch (refused: QueryRefused) {
                    null
                }
                spent += (System.nanoTime() - start) / 1e6
                val expected = if (case.optBoolean("refused")) null else listOf(
                    case.getJSONArray("results").let { list -> List(list.length()) { row(list.getJSONArray(it)) } },
                    case.getBoolean("truncated"),
                    if (case.isNull("spelling")) null else case.getString("spelling"),
                )
                val actual = answer?.let { listOf(it.hits.map(::row), it.more, it.searchedAs) }
                if (expected != actual) wrong += "$system '$query'\n  site  $expected\n  phone $actual"
            }
            spent.sort()
            println("${cases.size} searches, median %.2f ms, p95 %.2f ms, max %.1f ms".format(spent[spent.size / 2], spent[spent.size * 95 / 100], spent.last()))
            println("${wrong.size} answers differ")
            wrong.take(6).forEach { println(it.take(1500)) }
            assertEquals(0, wrong.size)
        }
    }
}
