package pl.minoshealth.app.ui

import java.io.IOException
import java.time.LocalDate
import java.time.ZoneId
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.reference.Overview
import pl.minoshealth.reference.QueryRefused
import pl.minoshealth.reference.Reference
import pl.minoshealth.reference.Worth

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

data class Hit(
    val source: Source,
    val code: String,
    val label: String,
    val note: String? = null,
    val points: Long? = null,
    val worth: Worth? = null,
    val strength: Strength = Strength.NAMED,
)

data class Hits(val source: Source, val items: List<Hit>, val more: Boolean, val note: String? = null, val failed: Boolean = false) {
    val strength: Strength get() = items.minOfOrNull(Hit::strength) ?: Strength.GUESSED
}

/** How surely a hit is what was typed; the order is the order of trust. */
enum class Strength { CODE, NAMED, RELATED, GUESSED }

fun strength(match: String): Strength = when (match) {
    "exact_code" -> Strength.CODE
    "exact_description", "prefix_tokens", "morphology_tokens", "folded_tokens" -> Strength.NAMED
    "synonym_tokens", "related_tokens", "procedure_list", "substring" -> Strength.RELATED
    else -> Strength.GUESSED
}

/** Everything one typed text finds, in the order to read it; [loose] waits behind a tap when something surer exists. */
data class Answered(val query: String, val completions: List<String>, val sure: List<Hits>, val loose: List<Hits>) {
    val empty: Boolean get() = sure.all { it.items.isEmpty() && !it.failed }
}

fun arrange(query: String, completions: List<String>, hits: List<Hits>): Answered {
    val shown = hits.filter { it.items.isNotEmpty() || it.failed }
    // Why: in points order a tie goes to the group, then to what is done, then to why.
    val ordered = shown.sortedWith(compareBy({ it.strength }, { ORDER.indexOf(it.source) }))
    val certain = ordered.any { it.items.isNotEmpty() && it.strength < Strength.GUESSED }
    val (loose, sure) = ordered.partition { certain && !it.failed && it.strength == Strength.GUESSED }
    return Answered(query, completions, sure, loose)
}

private val ORDER = listOf(Source.JGP, Source.ICD9, Source.ICD10, Source.ICD11)

fun today(): LocalDate = LocalDate.now(ZoneId.of("Europe/Warsaw"))

fun matchNote(match: String, synonym: String?): String? = when (match) {
    "morphology_tokens" -> "inna forma słowa"
    "folded_tokens" -> "bez polskich znaków"
    "synonym_tokens" -> synonym?.let { "synonim: $it" }
    "substring" -> "fragment słowa"
    "partial_tokens" -> "część słów"
    "corrected_tokens" -> "poprawiona pisownia"
    "expanded_tokens" -> "rozwinięte pojęcie"
    "procedure_list" -> "przez listę procedur"
    else -> null
}

/** What the start screen tells before anything is typed. */
data class Home(val catalog: Overview?, val versions: Map<Source, String>)

class Lookup(private val engine: EngineHost) {
    suspend fun home(): Home? = try {
        val day = today()
        engine.ask { reference ->
            Home(reference.overview(day, FREQUENT), Source.entries.mapNotNull { source -> reference.edition(source.system, day)?.let { source to it.version } }.toMap())
        }
    } catch (error: IOException) {
        null
    }

    /** All chosen dictionaries in one reading, so that the answer reaches the screen whole. */
    suspend fun find(query: String, sources: List<Source>, limit: Int): Answered {
        val day = today()
        return try {
            engine.ask { reference ->
                arrange(query, reference.completions(query, COMPLETIONS, day), sources.map { read(reference, it, query.trim(), limit, day) })
            }
        } catch (error: IOException) {
            Answered(query, emptyList(), listOf(Hits(sources.first(), emptyList(), false, failed = true)), emptyList())
        }
    }

    suspend fun search(source: Source, query: String, limit: Int): Hits = try {
        engine.ask { read(it, source, query, limit, today()) }
    } catch (error: IOException) {
        Hits(source, emptyList(), false, failed = true)
    }

    /** Never throws for a query: a text nobody can search has no hits, a bundle that cannot be read says so. */
    private fun read(reference: Reference, source: Source, query: String, limit: Int, day: LocalDate): Hits = try {
        val found = if (source == Source.JGP) reference.groups(query, limit, day, typing = true)
        else reference.edition(source.system, day)?.let { reference.search(source.system, it.id, query, limit, day, typing = true) }
        val items = found?.hits.orEmpty().mapNotNull { hit ->
            hit.code?.let { code ->
                val worth = if (source == Source.ICD9 || source == Source.ICD10) reference.worth(source.system, code, day) else null
                Hit(source, code, hit.label.trim().replace(Regex("\\s+"), " "), matchNote(hit.match, hit.synonym), hit.points, worth, strength(hit.match))
            }
        }
        Hits(source, items, found?.more == true, found?.searchedAs?.let { "Wyniki dla: $it" })
    } catch (error: QueryRefused) {
        Hits(source, emptyList(), false)
    } catch (error: IOException) {
        Hits(source, emptyList(), false, failed = true)
    }

    private companion object {
        const val COMPLETIONS = 4
        const val FREQUENT = 6
    }
}
