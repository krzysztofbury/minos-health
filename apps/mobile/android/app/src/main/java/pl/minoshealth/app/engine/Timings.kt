package pl.minoshealth.app.engine

/** How long the engine took on this phone; holds durations only, never a query, a code or a case. */
class Timings {
    private val taken = linkedMapOf<String, ArrayDeque<Long>>()

    @Synchronized
    fun add(kind: String, millis: Long) {
        val recent = taken.getOrPut(kind) { ArrayDeque() }
        recent.addLast(millis)
        if (recent.size > KEPT) recent.removeFirst()
    }

    @Synchronized
    fun lines(): List<String> = taken.map { (kind, recent) ->
        val sorted = recent.sorted()
        "$kind: mediana ${sorted[sorted.size / 2]} ms, najdłużej ${sorted.last()} ms (${sorted.size})"
    }

    companion object {
        private const val KEPT = 200

        fun kind(path: String) = when (path) {
            "/api/v1/search" -> "Szukanie"
            "/api/v1/group" -> "Gruper"
            else -> "Strony"
        }
    }
}
