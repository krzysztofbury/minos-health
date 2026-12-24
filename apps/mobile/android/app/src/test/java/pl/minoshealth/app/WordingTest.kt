package pl.minoshealth.app

import java.time.LocalDate
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import pl.minoshealth.app.ui.Case
import pl.minoshealth.app.ui.Coded
import pl.minoshealth.app.ui.Rules
import pl.minoshealth.app.ui.Ward
import pl.minoshealth.app.ui.points
import pl.minoshealth.app.ui.searchable

class WordingTest {
    private val case = Case(
        admitted = LocalDate.of(2026, 12, 1),
        discharged = LocalDate.of(2026, 12, 5),
        age = "61",
        principal = Coded("K40.9", "Przepuklina"),
        procedures = listOf(Coded("53.03", "Zabieg")),
        ward = Ward("4500", "Chirurgia", "Oddział chirurgiczny ogólny"),
    )

    @Test
    fun `points keep exact hundredths`() {
        assertEquals("4\u00a0067\u00a0pkt", points(406_700))
        assertEquals("1\u00a0234\u00a0567,05\u00a0pkt", points(123_456_705))
        assertEquals("nieustalone", points(null))
    }

    @Test
    fun `a code is searchable sooner than a word`() {
        assertTrue(searchable("J1"))
        assertFalse(searchable("ka"))
        assertTrue(searchable("kat"))
    }

    @Test
    fun `an incomplete or impossible case is never sent`() {
        assertEquals(emptyList<String>(), case.missing())
        assertEquals(5, Case().missing().size)
        assertEquals(listOf("wiek"), case.copy(age = "201").missing())
        assertEquals(1, case.copy(discharged = LocalDate.of(2026, 11, 30), procedures = emptyList()).missing().size)
        val outside = listOf(Coded("53.03", "Zabieg", LocalDate.of(2026, 12, 9)))
        assertEquals(listOf("data procedury w czasie pobytu"), case.copy(procedures = outside).missing())
    }

    @Test
    fun `a payload carries the facts and nothing else`() {
        val payload = case.payload()
        assertEquals("2026-12-05", payload.getString("service_date"))
        assertEquals("2026-12-01", payload.getString("reporting_month"))
        val encounter = payload.getJSONObject("encounter")
        assertEquals("K40.9", encounter.getJSONObject("principal_diagnosis").getString("code"))
        assertFalse(encounter.has("discharge_mode"))
        assertFalse(payload.toString().contains("Przepuklina"))
    }

    @Test
    fun `a short stay names the full value`() {
        val group = JSONObject(
            """{"base_points":{"total_hundredths":100000,"standard_hundredths":406700,"reason":"short_stay_value","measure":"one_day_stay"},
            "final_points":{"total_hundredths":100000}}""",
        )
        assertEquals("krótki pobyt (1 dzień), bez modyfikatorów; pełna wartość 4\u00a0067\u00a0pkt", Rules.basis(group, false))
    }

    @Test
    fun `a rule trace reads as the website words it`() {
        val group = JSONObject(
            """{"status":"invalid","roots":[1],"reasons":[],"explanations":[],"trace":[
            {"node":1,"kind":"all","verdict":"not_met","parameters":{"children":[2,3]},"observed":{}},
            {"node":2,"kind":"patient_age","verdict":"not_met","parameters":{"unit":"completed_years","comparison":"lt","threshold":18},"observed":{"completed_years":61}},
            {"node":3,"kind":"procedure_presence","verdict":"met","parameters":{"role":null},"matched_codes":["53.03"],"observed":{},"selector":{"list_labels":["F72"]}}]}""",
        )
        assertEquals(
            listOf("Wszystkie poniższe warunki", "Wiek < 18 r.ż.", "Procedura z listy F72"),
            Rules.tree(group).map { it.text },
        )
        assertEquals("Wiek < 18 r.ż. (w przypadku: 61 lat)", Rules.firstReason(group))
    }
}
