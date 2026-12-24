package pl.minoshealth.app.ui

import java.io.IOException
import java.time.LocalDate
import java.time.ZoneId
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.reference.QueryRefused

enum class Source(val system: String, val label: String, val detail: String) {
    ICD10("icd10-pl", "ICD-10", "rozpoznania"),
    ICD9("icd9-pl", "ICD-9", "procedury"),
    JGP("jgp", "JGP", "grupy"),
    ICD11("icd11-pl", "ICD-11", "wersja przedostateczna"),
    ;

    companion object {
        fun of(system: String): Source? = entries.find { it.system == system }
    }
}

data class Hit(val source: Source, val code: String, val label: String, val note: String? = null, val points: Long? = null)

data class Hits(val source: Source, val items: List<Hit>, val more: Boolean, val note: String? = null, val failed: Boolean = false)

fun today(): LocalDate = LocalDate.now(ZoneId.of("Europe/Warsaw"))

fun matchNote(match: String, synonym: String?): String? = when (match) {
    "morphology_tokens" -> "inna forma słowa"
    "folded_tokens" -> "bez polskich znaków"
    "synonym_tokens" -> synonym?.let { "synonim: $it" }
    "substring" -> "fragment słowa"
    "partial_tokens" -> "część słów"
    "corrected_tokens" -> "poprawiona pisownia"
    "expanded_tokens" -> "rozwinięte pojęcie"
    else -> null
}

class Lookup(private val engine: EngineHost) {
    /** Never throws for a query: a text nobody can search has no hits, a bundle that cannot be read says so. */
    suspend fun search(source: Source, query: String, limit: Int): Hits = try {
        val day = today()
        val found = engine.ask("Szukanie") { reference ->
            if (source == Source.JGP) reference.groups(query, limit, day)
            else reference.edition(source.system, day)?.let { reference.search(source.system, it.id, query, limit, day) }
        }
        val items = found?.hits.orEmpty().mapNotNull { hit ->
            hit.code?.let { Hit(source, it, hit.label.trim().replace(Regex("\\s+"), " "), matchNote(hit.match, hit.synonym), hit.points) }
        }
        Hits(source, items, found?.more == true, found?.searchedAs?.let { "Wyniki dla: $it" })
    } catch (error: QueryRefused) {
        Hits(source, emptyList(), false)
    } catch (error: IOException) {
        Hits(source, emptyList(), false, failed = true)
    }
}
