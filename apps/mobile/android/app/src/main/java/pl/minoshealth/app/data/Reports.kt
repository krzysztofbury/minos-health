package pl.minoshealth.app.data

import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import org.json.JSONException
import org.json.JSONObject

/** The only names a screen count can carry. None says which code, group or case was open. */
enum class Shown(val path: String) {
    SEARCH("/szukaj"), GROUPER("/gruper"), DICTIONARIES("/slowniki"), GROUPS("/jgp"), DATA("/dane"),
    CODE("/slowniki/kod"), LEVEL("/slowniki/poziom"), GROUP("/jgp/grupa"), CODES("/jgp/lista"), CHANGES("/jgp/zmiany"), DOCUMENTS("/zrodla"),
}

/**
 * Anonymous screen counts and the place of the last crash, kept until the phone is online.
 *
 * Without a [site] nothing is counted. Switched off, what waits is deleted.
 */
class Reports(private val folder: File, private val site: String, private val version: String, private val system: String, private val waiting: () -> Unit) {
    private val off = File(folder, "reports-off")
    private val counts = File(folder, "reports.json")
    private val crash = File(folder, "crash.json")

    @Volatile
    private var last: Shown? = null

    val active: Boolean get() = site.isNotEmpty()

    var allowed: Boolean
        @Synchronized get() = !off.exists()
        @Synchronized set(value) {
            if (value) off.delete() else {
                off.writeText("")
                counts.delete()
                crash.delete()
            }
        }

    /** At most [MOST] wait, so a phone that is always offline keeps a file of a few hundred bytes. */
    @Synchronized
    fun shown(screen: Shown) {
        last = screen
        if (!active || !allowed) return
        val pending = pending()
        if (pending.values.sum() < MOST) keep(pending + (screen to (pending[screen] ?: 0) + 1))
        waiting()
    }

    /** Runs in a dying process: the error's class and code lines only, because a message may quote what was typed. */
    @Synchronized
    fun crashed(error: Throwable) {
        if (!active || !allowed) return
        val cause = generateSequence(error) { it.cause }.take(10).last()
        val own = cause.stackTrace.filter { it.className.startsWith("pl.minoshealth.") }.ifEmpty { cause.stackTrace.toList() }
        val place = own.take(4).joinToString(" < ") { "${it.fileName}:${it.lineNumber}" }
        crash.writeText(JSONObject(mapOf("blad" to cause.javaClass.name, "miejsce" to place, "ekran" to last?.path.orEmpty(), "wersja" to version)).toString())
    }

    /** Sends everything that waits, one event at a time, so an interrupted send repeats at most one. */
    fun send(post: (String) -> Unit) {
        while (true) {
            val body = next() ?: return
            post(body.first)
            body.second()
        }
    }

    @Synchronized
    private fun next(): Pair<String, () -> Unit>? {
        if (!active || !allowed) return null
        if (crash.exists()) {
            val facts = try {
                JSONObject(crash.readText())
            } catch (error: JSONException) {
                null
            }
            if (facts != null) return event(CRASH, facts.getString("ekran"), facts) to { crash.delete() }
            crash.delete()
        }
        val screen = pending().keys.firstOrNull() ?: return null
        return event("pageview", screen.path, null) to { sent(screen) }
    }

    @Synchronized
    private fun sent(screen: Shown) {
        val pending = pending()
        val left = (pending[screen] ?: return) - 1
        keep(if (left > 0) pending + (screen to left) else pending - screen)
    }

    private fun event(name: String, path: String, facts: JSONObject?): String =
        JSONObject().put("name", name).put("domain", site).put("url", "app://$site$path").putOpt("props", facts).toString()

    private fun pending(): Map<Shown, Int> = try {
        val kept = JSONObject(counts.readText())
        Shown.entries.associateWith { kept.optInt(it.path) }.filterValues { it > 0 }
    } catch (error: IOException) {
        emptyMap()
    } catch (error: JSONException) {
        emptyMap()
    }

    private fun keep(pending: Map<Shown, Int>) = counts.writeText(JSONObject(pending.mapKeys { it.key.path }).toString())

    /** Plausible tells phones apart for one day by address and this header, so it names no model. */
    fun post(body: String) {
        val connection = URL(ENDPOINT).openConnection() as HttpURLConnection
        try {
            connection.connectTimeout = 15_000
            connection.readTimeout = 15_000
            connection.instanceFollowRedirects = false
            connection.requestMethod = "POST"
            connection.doOutput = true
            connection.setRequestProperty("Content-Type", "application/json")
            connection.setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android $system; Mobile) MinosHealth/$version")
            connection.outputStream.use { it.write(body.toByteArray()) }
            if (connection.responseCode >= 500) throw IOException("the counter answered ${connection.responseCode}")
        } finally {
            connection.disconnect()
        }
    }

    companion object {
        const val MOST = 200
        const val CRASH = "Awaria"
        private const val ENDPOINT = "https://plausible.io/api/event"
    }
}
