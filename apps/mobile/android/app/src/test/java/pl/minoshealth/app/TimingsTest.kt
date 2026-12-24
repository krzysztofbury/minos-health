package pl.minoshealth.app

import org.junit.Assert.assertEquals
import org.junit.Test
import pl.minoshealth.app.engine.Timings

class TimingsTest {
    @Test
    fun reportsTheMedianAndTheSlowestOfTheLastTwoHundred() {
        val timings = Timings()
        timings.add("Szukanie", 9_000_000_000)
        for (millis in 1L..200L) timings.add("Szukanie", millis * 1_000_000)
        timings.add("Strona kodu", 1_250_000)
        assertEquals(
            listOf("Szukanie: mediana 101,0 ms, najdłużej 200,0 ms (200)", "Strona kodu: mediana 1,3 ms, najdłużej 1,3 ms (1)"),
            timings.lines(),
        )
    }
}
