package pl.minoshealth.app.ui

import java.time.LocalDate
import java.time.ZoneId
import org.json.JSONArray
import org.json.JSONObject
import pl.minoshealth.app.engine.EngineHost

fun JSONArray.objects(): List<JSONObject> = List(length()) { getJSONObject(it) }
fun JSONArray.strings(): List<String> = List(length()) { getString(it) }
fun JSONObject.text(name: String): String? = if (isNull(name)) null else optString(name).takeIf { it.isNotEmpty() }
fun JSONObject.long(name: String): Long? = if (isNull(name)) null else getLong(name)

enum class Source(val system: String, val label: String, val detail: String, val slug: String?) {
    ICD10("icd10-pl", "ICD-10", "rozpoznania", "icd-10"),
    ICD9("icd9-pl", "ICD-9", "procedury", "icd-9"),
    JGP("jgp", "JGP", "grupy", null),
    ICD11("icd11-pl", "ICD-11", "wersja przedostateczna", "icd-11"),
}

data class Hit(
    val source: Source,
    val code: String,
    val label: String,
    val path: String,
    val note: String?,
    val points: Long? = null,
)

data class Hits(val source: Source, val items: List<Hit>, val more: Boolean, val note: String?, val failed: Boolean = false)

fun today(): LocalDate = LocalDate.now(ZoneId.of("Europe/Warsaw"))

private fun matchNote(hit: JSONObject): String? = when (hit.optString("match_type")) {
    "morphology_tokens" -> "inna forma słowa"
    "folded_tokens" -> "bez polskich znaków"
    "synonym_tokens" -> hit.text("synonym_source_wording")?.let { "synonim: $it" }
    "substring" -> "fragment słowa"
    "partial_tokens" -> "część słów"
    "corrected_tokens" -> "poprawiona pisownia"
    "expanded_tokens" -> "rozwinięte pojęcie"
    else -> null
}

class Lookup(private val engine: EngineHost) {
    private var releases: Pair<String, Map<String, String>>? = null

    /** The first release of a system is the one in force today. */
    private suspend fun release(system: String): String? {
        val dataset = (engine.state.value as? EngineHost.State.Ready)?.datasetId ?: return null
        val known = releases?.takeIf { it.first == dataset }?.second ?: buildMap {
            for (release in engine.json("GET", "/api/v1/releases").getJSONArray("releases").objects()) {
                putIfAbsent(release.getString("system"), release.getString("release_id"))
            }
        }.also { releases = dataset to it }
        return known[system]
    }

    suspend fun search(source: Source, query: String, limit: Int): Hits {
        val body = JSONObject().put("system", source.system).put("query", query).put("limit", limit)
        if (source != Source.JGP) {
            val release = release(source.system) ?: return Hits(source, emptyList(), false, null)
            body.put("release_id", release)
        }
        val answer = engine.json("POST", "/api/v1/search", body)
        val items = answer.optJSONArray("results")?.objects().orEmpty().mapNotNull { hit ->
            val code = hit.text("code") ?: return@mapNotNull null
            Hit(
                source,
                code,
                hit.getString("label").trim().replace(Regex("\\s+"), " "),
                if (source == Source.JGP) hit.getString("href") else "/slowniki/${source.slug}/$code",
                matchNote(hit),
                hit.long("hospitalization_hundredths").takeIf { source == Source.JGP && hit.has("hospitalization_hundredths") },
            )
        }
        return Hits(source, items, answer.optBoolean("truncated"), corrections(answer))
    }

    private fun corrections(answer: JSONObject): String? =
        answer.optJSONObject("spelling")?.text("query")?.let { "Wyniki dla: $it" }
}
