package pl.minoshealth.reference

import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import org.json.JSONArray
import org.json.JSONObject

private val POLAND = ZoneId.of("Europe/Warsaw")

/** One published dictionary; [supports] names the release whose hierarchy it carries. */
class Edition(
    val id: String,
    val system: String,
    val origin: String,
    val version: String,
    val publisher: String,
    val license: String,
    val url: String,
    val notices: List<String>,
    internal val supports: String?,
    private val from: Instant?,
    private val created: Instant?,
    private val fetched: Instant,
) {
    internal val start: LocalDate get() = from?.atZone(POLAND)?.toLocalDate() ?: LocalDate.MIN
    private val order get() = listOf<Comparable<*>>(start, from ?: fetched, created ?: fetched, fetched, id)

    internal companion object {
        private val RECENCY = Comparator<Edition> { left, right ->
            left.order.zip(right.order).firstNotNullOfOrNull { (one, other) -> compareValues(one, other).takeIf { it != 0 } } ?: 0
        }

        fun read(database: Database): List<Edition> {
            val supporting = database.rows("SELECT value FROM build_metadata WHERE key='supporting_sources'") { JSONObject(it.getText(0)) }.firstOrNull()
            val instant = { text: String? -> text?.let { OffsetDateTime.parse(it).toInstant() } }
            return database.rows(
                """SELECT id, system, origin, source_version, publisher, license, source_url, notices_json, valid_from,
                source_created_at, fetched_at FROM source_release ORDER BY id""",
            ) {
                val id = it.getText(0)
                Edition(
                    id, it.getText(1), it.getText(2), it.getText(3), it.getText(4), it.getText(5), it.getText(6),
                    JSONArray(it.getText(7)).strings(), supporting?.optString(id)?.ifEmpty { null },
                    instant(it.textOrNull(8)), instant(it.textOrNull(9)), instant(it.getText(10))!!,
                )
            }
        }

        /** As on the site: a release governs until the next one starts; a day before all takes the earliest. */
        fun inForce(editions: List<Edition>, system: String, day: LocalDate): Edition? {
            val releases = editions.filter { it.system == system && it.supports == null }.sortedWith(RECENCY)
            return releases.lastOrNull { it.start <= day } ?: releases.lastOrNull { it.start == releases.first().start }
        }
    }
}

internal fun JSONArray.strings(): List<String> = List(length()) { getString(it) }
