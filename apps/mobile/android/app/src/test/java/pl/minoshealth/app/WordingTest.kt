package pl.minoshealth.app

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import pl.minoshealth.app.ui.Case
import pl.minoshealth.app.ui.Coded
import pl.minoshealth.app.ui.HOSPITALIZATION
import pl.minoshealth.app.ui.Hit
import pl.minoshealth.app.ui.Hits
import pl.minoshealth.app.ui.Rules
import pl.minoshealth.app.ui.Source
import pl.minoshealth.app.ui.Strength
import pl.minoshealth.app.ui.arrange
import pl.minoshealth.app.ui.complete
import pl.minoshealth.app.ui.difference
import pl.minoshealth.app.ui.marks
import pl.minoshealth.app.ui.matching
import pl.minoshealth.app.ui.points
import pl.minoshealth.app.ui.polishText
import pl.minoshealth.app.ui.searchable
import pl.minoshealth.app.ui.span
import pl.minoshealth.reference.BasePoints
import pl.minoshealth.reference.Change
import pl.minoshealth.reference.Checked
import pl.minoshealth.reference.Comparison
import pl.minoshealth.reference.FinalPoints
import pl.minoshealth.reference.Judged
import pl.minoshealth.reference.Listed
import pl.minoshealth.reference.Observed
import pl.minoshealth.reference.Rule
import pl.minoshealth.reference.Snapshot
import pl.minoshealth.reference.Status
import pl.minoshealth.reference.Value
import pl.minoshealth.reference.Verdict
import pl.minoshealth.reference.Ward
import pl.minoshealth.reference.Worth
import pl.minoshealth.reference.Source as Cited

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
    fun `the engine gets the facts and no label`() {
        val reported = case.reported()
        assertEquals("K40.9", reported.principal)
        assertEquals("4500", reported.department)
        assertEquals(null, reported.dischargeMode)
        assertFalse(reported.toString().contains("Przepuklina"))
    }

    private fun judged(base: BasePoints, trace: List<Checked> = emptyList(), roots: List<Int> = emptyList()) = Judged(
        "1a", "F72", "Grupa", null, 7, Status.INVALID, Verdict.NOT_MET, emptyList(), roots, trace, base, FinalPoints(base.total, emptyList(), emptyList()),
    )

    @Test
    fun `a short stay names the full value`() {
        val group = judged(BasePoints("short_stay_value", "one_day_stay", 100_000, 0, 406_700))
        assertEquals("krótki pobyt (1 dzień), bez modyfikatorów; pełna wartość 4\u00a0067\u00a0pkt", Rules.basis(group, false))
    }

    @Test
    fun `a rule trace reads as the website words it`() {
        val age = Checked(2, Verdict.NOT_MET, "age_compared", Rule.Age(Comparison.LT, 18, true), emptyList(), Observed(61), null)
        val trace = listOf(
            Checked(1, Verdict.NOT_MET, "child_not_met", Rule.All(listOf(2, 3)), emptyList(), null, null),
            age,
            Checked(3, Verdict.UNDETERMINED, "unresolved_fact", Rule.Discharge(listOf(9)), emptyList(), Observed(null), Cited(listOf("F72"), emptyList(), emptyList())),
        )
        val group = judged(BasePoints("standard_value", "hospitalization", 100), trace, listOf(1))
        assertEquals(listOf("Wszystkie poniższe warunki", "Wiek < 18 r.ż.", "Tryb wypisu 9"), Rules.tree(group).map { it.text })
        assertEquals("Wiek < 18 r.ż. (w przypadku: 61 lat)", Rules.firstReason(group))
        assertEquals("w przypadku: brak danych", Rules.observed(trace[2]))
    }

    private fun listed(code: String, name: String) = Listed("1a", 1, "Rozdział", code, name, false, null, null)

    @Test
    fun `a catalogue filter reads codes and names without Polish letters`() {
        val groups = listOf(listed("H21", "Endoproteza łokcia"), listed("A01", "Zabiegi wewnątrzczaszkowe"))
        assertEquals(listOf("H21"), matching(groups, "lokcia endo").map { it.code })
        assertEquals(listOf("A01"), matching(groups, "a01").map { it.code })
        assertEquals(2, matching(groups, " ").size)
    }

    @Test
    fun `a change names what differs`() {
        val old = Snapshot("Nazwa", "5.51", "Rozdział", false, null, listOf(Value(HOSPITALIZATION, false, 100_000)), emptyList())
        val new = old.copy(notes = "Nowa uwaga", values = listOf(Value(HOSPITALIZATION, false, 120_000)))
        assertEquals("hospitalizacja: 1\u00a0000\u00a0pkt, teraz 1\u00a0200\u00a0pkt\nZmieniono: uwagi", difference(Change("1a", "A01", old, new)))
        assertEquals("Grupa usunięta", difference(Change("1a", "A01", old, null)))
    }

    @Test
    fun `source dates read in Polish order and other text stays`() {
        assertEquals("01.07.2026", polishText("2026-07-01"))
        assertEquals("07.2026", polishText("2026-07"))
        assertEquals("A00-B99", polishText("A00-B99"))
    }

    private fun hits(source: Source, vararg strengths: Strength) =
        Hits(source, strengths.mapIndexed { at, strength -> Hit(source, "A0$at", "Nazwa", strength = strength) }, false)

    @Test
    fun `sure matches lead with groups first and guesses wait`() {
        val found = arrange(
            "kolono", emptyList(),
            listOf(hits(Source.JGP, Strength.RELATED), hits(Source.ICD9, Strength.NAMED), hits(Source.ICD10, Strength.GUESSED)),
        )
        assertEquals(listOf(Source.ICD9, Source.JGP), found.sure.map { it.source })
        assertEquals(listOf(Source.ICD10), found.loose.map { it.source })
        val tie = arrange("A01", emptyList(), listOf(hits(Source.ICD10, Strength.CODE), hits(Source.JGP, Strength.CODE)))
        assertEquals(listOf(Source.JGP, Source.ICD10), tie.sure.map { it.source })
    }

    @Test
    fun `guesses are shown when nothing surer exists`() {
        val found = arrange("kolanp", emptyList(), listOf(hits(Source.ICD10, Strength.GUESSED), hits(Source.ICD9)))
        assertEquals(listOf(Source.ICD10), found.sure.map { it.source })
        assertEquals(0, found.loose.size)
    }

    @Test
    fun `typed words are marked where they start`() {
        assertEquals(listOf(0..5), marks("Kolonoskopia", "kolono"))
        assertEquals(listOf(6..9), marks("Ostra żyła", "zyla"))
        assertEquals(emptyList<IntRange>(), marks("Podkolanowa", "kolan"))
    }

    @Test
    fun `a completion replaces only the unfinished word`() {
        assertEquals("cukrzyca śpiączka ", complete("cukrzyca spia", "śpiączka"))
        assertEquals("kolonoskopia ", complete("kolono", "kolonoskopia"))
    }

    @Test
    fun `a code is worth at most its best group`() {
        assertEquals("do 200\u00a0pkt", span(Worth(3, 10_000, 20_000)))
        assertEquals("100\u00a0pkt", span(Worth(1, 10_000, 10_000)))
        assertEquals(null, span(Worth(1, null, null)))
    }
}
