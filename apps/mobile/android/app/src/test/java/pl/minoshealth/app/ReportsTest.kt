package pl.minoshealth.app

import java.io.IOException
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import pl.minoshealth.app.data.Reports
import pl.minoshealth.app.data.Shown

class ReportsTest {
    @get:Rule
    val folder = TemporaryFolder()

    private fun reports(site: String = "app.example") = Reports(folder.root, site, "1.0", "16") {}

    private fun sent(reports: Reports) = mutableListOf<JSONObject>().also { all -> reports.send { all += JSONObject(it) } }

    @Test
    fun offlineCountsSurviveARestartAndASendThatBreaks() {
        reports().run { repeat(3) { shown(Shown.SEARCH) }; shown(Shown.CODE) }
        var tries = 0
        assertThrows(IOException::class.java) { reports().send { if (++tries == 3) throw IOException("offline") } }
        assertEquals(listOf("app://app.example/szukaj", "app://app.example/slowniki/kod"), sent(reports()).map { it.getString("url") })
        assertEquals(0, sent(reports()).size)
    }

    @Test
    fun aCrashNamesItsPlaceAndNeverItsMessage() {
        val reports = reports()
        reports.shown(Shown.GROUPER)
        reports.crashed(RuntimeException("J18.9 Jan Kowalski", IllegalStateException("typed words")))
        val crash = sent(reports).first()
        assertEquals("Awaria", crash.getString("name"))
        val facts = crash.getJSONObject("props")
        assertEquals(setOf("blad", "miejsce", "ekran", "wersja"), facts.keys().asSequence().toSet())
        assertEquals("java.lang.IllegalStateException", facts.getString("blad"))
        assertEquals("/gruper", facts.getString("ekran"))
        assertEquals("ReportsTest.kt", facts.getString("miejsce").substringBefore(':'))
        assertFalse(crash.toString().contains("Kowalski") || crash.toString().contains("typed"))
    }

    @Test
    fun switchedOffNothingWaitsAndNothingIsKept() {
        val reports = reports()
        reports.shown(Shown.SEARCH)
        reports.crashed(RuntimeException())
        reports.allowed = false
        reports.shown(Shown.GROUPS)
        reports.crashed(RuntimeException())
        reports().allowed = true
        assertEquals(0, sent(reports()).size)
    }

    @Test
    fun aPhoneThatIsNeverOnlineKeepsABoundedCount() {
        val reports = reports()
        repeat(Reports.MOST + 5) { reports.shown(Shown.SEARCH) }
        assertEquals(Reports.MOST, sent(reports).size)
    }

    @Test
    fun aBuildWithoutACounterKeepsNothing() {
        reports(site = "").shown(Shown.SEARCH)
        assertEquals(0, folder.root.list()!!.size)
    }
}
