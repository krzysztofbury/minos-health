package pl.minoshealth.app.engine

import java.util.Locale

/** How long lookups took on this phone; holds durations only, never a query, a code or a case. */
class Timings {
    private val taken = linkedMapOf<String, ArrayDeque<Long>>()

    @Synchronized
    fun add(kind: String, nanoseconds: Long) {
        val recent = taken.getOrPut(kind) { ArrayDeque() }
        recent.addLast(nanoseconds)
        if (recent.size > KEPT) recent.removeFirst()
    }

    @Synchronized
    fun lines(): List<String> = taken.map { (kind, recent) ->
        val sorted = recent.sorted()
        "$kind: mediana ${shown(sorted[sorted.size / 2])} ms, najdłużej ${shown(sorted.last())} ms (${sorted.size})"
    }

    private fun shown(nanoseconds: Long) = String.format(Locale.forLanguageTag("pl"), "%.1f", nanoseconds / 1e6)

    private companion object {
        const val KEPT = 200
    }
}
