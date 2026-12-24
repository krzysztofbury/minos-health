package pl.minoshealth.reference

import java.io.File
import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

class TypingTest {
    private val folder = System.getProperty("minos.parity").orEmpty()
    private val day = LocalDate.of(2026, 12, 24)

    private fun reading(check: Reference.() -> Unit) {
        assumeTrue("no parity data", folder.isNotEmpty())
        Reference(File(folder, "package")).use(check)
    }

    private fun Reference.found(system: String, text: String) = search(system, checkNotNull(edition(system, day)).id, text, 20, day, typing = true)

    @Test
    fun `the start of a known word is not a misspelling of another`() = reading {
        assertEquals(emptyList<Hit>(), found("icd10-pl", "kolono").hits)
        assertTrue(found("icd9-pl", "kolono").hits.all { "kolonoskopia" in it.label.lowercase() })
        assertEquals(null, checkNotNull(groups("kolono", 20, day, typing = true)).searchedAs)
    }

    @Test
    fun `a word nothing starts with is still corrected`() = reading {
        assertEquals("kolano", found("icd10-pl", "kolanp").searchedAs)
    }

    @Test
    fun `an unfinished word is completed once whatever its forms`() = reading {
        assertEquals(listOf("kolonoskopia"), completions("kolono", 4, day))
        assertEquals("śpiączką", completions("cukrzyca spiacz", 4, day).first())
        assertEquals(emptyList<String>(), completions("kolono ", 4, day))
        assertEquals(emptyList<String>(), completions("A01", 4, day))
    }

    @Test
    fun `a code is worth what its own page says`() = reading {
        for (system in listOf("icd10-pl", "icd9-pl")) for (text in listOf("A", "zapal", "operacj")) for (hit in found(system, text).hits) {
            val code = checkNotNull(hit.code)
            val groups = checkNotNull(page(system, code, day)).groups.orEmpty()
            val amounts = groups.mapNotNull { group -> group.values.find { it.measure == "hospitalization" }?.amount }
            val worth = worth(system, code, day)
            assertEquals(code, groups.size, worth?.groups ?: 0)
            assertEquals(code, amounts.minOrNull() to amounts.maxOrNull(), worth?.least to worth?.most)
        }
    }
}
