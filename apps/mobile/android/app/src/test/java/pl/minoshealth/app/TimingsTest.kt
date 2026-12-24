package pl.minoshealth.app

import org.junit.Assert.assertEquals
import org.junit.Test
import pl.minoshealth.app.engine.Timings

class TimingsTest {
    @Test
    fun reportsTheMedianAndTheSlowestOfTheLastTwoHundred() {
        val timings = Timings()
        timings.add(Timings.kind("/api/v1/search"), 9_000)
        for (millis in 1L..200L) timings.add(Timings.kind("/api/v1/search"), millis)
        timings.add(Timings.kind("/jgp/A01"), 30)
        assertEquals(
            listOf("Szukanie: mediana 101 ms, najdłużej 200 ms (200)", "Strony: mediana 30 ms, najdłużej 30 ms (1)"),
            timings.lines(),
        )
    }
}
