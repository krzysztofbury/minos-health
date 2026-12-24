package pl.minoshealth.reference

import java.io.File
import java.time.LocalDate

/** The dictionaries and the JGP catalog of one verified bundle, read on the phone. Use from one thread at a time. */
class Reference(directory: File) : AutoCloseable {
    private val database = Database(File(directory, "minos.db"))
    private val analyzer: Words
    private val knowledge by lazy(LazyThreadSafetyMode.NONE) { Knowledge(database) }
    private val grouper by lazy(LazyThreadSafetyMode.NONE) { Grouper(database, knowledge) }
    private val synonyms = Synonyms(database)
    private val dictionaries = HashMap<String, Dictionary>()
    private val searches = HashMap<Triple<String, String, LocalDate>, DictionarySearch>()
    private var groups: Pair<LocalDate, GroupSearch>? = null

    init {
        try {
            if (database.rows("PRAGMA user_version") { it.int(0) } != listOf(SCHEMA)) throw BundleException("bundle of another schema")
            analyzer = Words(File(directory, "morphology.db"))
        } catch (error: BundleException) {
            database.close()
            throw error
        }
    }

    /** Dictionary releases a search may name, newest first. */
    val releases: Map<String, List<String>> = database.rows(
        """SELECT system, id FROM source_release
        WHERE id NOT IN (SELECT key FROM json_each(coalesce(
            (SELECT value FROM build_metadata WHERE key='supporting_sources'), '{}')))
        ORDER BY id DESC""",
    ) { it.getText(0) to it.getText(1) }.groupBy({ it.first }, { it.second })

    /** Codes and names of one dictionary; an unusable text throws [QueryRefused]. */
    fun search(system: String, release: String, text: String, limit: Int, day: LocalDate): Results {
        val query = Query.of(text)
        val search = searches.getOrPut(Triple(system, release, day)) {
            val counts = knowledge.conditions(day)?.counts(database, system, release).orEmpty()
            DictionarySearch(database, analyzer, synonyms, system, release, counts) { dictionary(release) }
        }
        return search.search(query, limit)
    }

    /** JGP groups for a code or a name, with base points; null on a day no catalog covers. */
    fun groups(text: String, limit: Int, day: LocalDate): Results? {
        val query = Query.of(text)
        val search = groups?.takeIf { it.first == day }?.second
            ?: GroupSearch(database, analyzer, synonyms, knowledge, ::dictionary, day).also { groups = day to it }
        return search.search(query, limit)
    }

    /** JGP groups the case may be settled in, with their conditions and points. */
    fun group(case: Case): Grouping = grouper.group(case)

    /** Reads what the first search and the first case would otherwise wait for. */
    fun prepare(day: LocalDate) = grouper.prepare(day)

    private fun dictionary(release: String): Dictionary = dictionaries.getOrPut(release) { Dictionary.load(database, release) }

    override fun close() {
        analyzer.close()
        database.close()
    }

    companion object {
        const val SCHEMA = 14
    }
}
