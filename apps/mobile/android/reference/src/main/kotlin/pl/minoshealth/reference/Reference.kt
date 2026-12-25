package pl.minoshealth.reference

import java.io.File
import java.time.LocalDate
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CompletionException
import org.json.JSONObject

/** The dictionaries and the JGP catalog of one verified bundle, read on the phone. Use from one thread at a time. */
class Reference(private val directory: File) : AutoCloseable {
    private val database = Database(File(directory, DATABASE))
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
            analyzer = Words(File(directory, WORDS))
        } catch (error: BundleException) {
            database.close()
            throw error
        }
    }

    /** Every published dictionary in the bundle, the supporting ones included. */
    val editions: List<Edition> = Edition.read(database)
    /** Whether any dictionary is a test fixture, whose names, codes and points mean nothing. */
    val invented: Boolean = editions.any { edition -> (edition.notices + edition.license).any { it.contains("synthetic", ignoreCase = true) } }
    private val trees = HashMap<String, Tree>()
    private val catalog by lazy(LazyThreadSafetyMode.NONE) { CatalogReader(database, knowledge) }

    /** The dictionary that governs a day, or null when the bundle has none of that system. */
    fun edition(system: String, day: LocalDate): Edition? = Edition.inForce(editions, system, day)

    /**
     * Codes and names of one dictionary; an unusable text throws [QueryRefused].
     * While the user is [typing], the start of a known word is never taken for a misspelling of another.
     */
    fun search(system: String, release: String, text: String, limit: Int, day: LocalDate, typing: Boolean = false): Results {
        val query = Query.of(text)
        val search = searches.getOrPut(Triple(system, release, day)) {
            val dictionary = dictionary(release)
            DictionarySearch(database, analyzer, synonyms, system, release, dictionary, shelf(database, analyzer, knowledge, dictionary, system, release, day))
        }
        return search.search(query, limit, unfinished(day, typing))
    }

    private fun shelf(from: Database, words: Words, acts: Knowledge, dictionary: Dictionary, system: String, release: String, day: LocalDate): Shelf =
        // Why: only ICD-11 has a supplementary chapter X; ICD-10 has real X00-X59 codes.
        words.shelf(release, dictionary.codes, if (system == "icd11-pl") 'X' else null, acts.conditions(day)?.counts(from, system, release).orEmpty())

    /** Reads what every search needs. A phone has cores to spare, so each dictionary is read beside the groups, over a connection of its own. */
    fun open(day: LocalDate) {
        val read = listOf("icd10-pl", "icd9-pl").mapNotNull { system -> edition(system, day)?.let { system to it.id } }.map { (system, release) ->
            Triple(system, release, CompletableFuture.supplyAsync {
                Database(File(directory, DATABASE)).use { own ->
                    Words(File(directory, WORDS)).use { words ->
                        val dictionary = Dictionary.load(own, release)
                        dictionary to shelf(own, words, Knowledge(own), dictionary, system, release, day)
                    }
                }
            })
        }
        try {
            groupSearch(day)
        } finally {
            // Why: nothing may still read the files once this bundle is closed.
            read.forEach { (_, _, future) -> runCatching { future.join() } }
        }
        for ((system, release, future) in read) {
            val (dictionary, shelf) = try {
                future.join()
            } catch (error: CompletionException) {
                throw error.cause ?: error
            }
            dictionaries[release] = dictionary
            searches[Triple(system, release, day)] = DictionarySearch(database, analyzer, synonyms, system, release, dictionary, shelf)
        }
    }

    /** JGP groups for a code or a name, with base points; null on a day no catalog covers. */
    fun groups(text: String, limit: Int, day: LocalDate, typing: Boolean = false): Results? =
        groupSearch(day).search(Query.of(text), limit, unfinished(day, typing))

    /** What the groups listing a code are worth; null when no list in force on the day names it. */
    fun worth(system: String, code: String, day: LocalDate): Worth? = groupSearch(day).worth(system, code)

    /** Words the last, unfinished word of a text may become, commonest first, one form of each. */
    fun completions(text: String, limit: Int, day: LocalDate): List<String> {
        val typed = tokens(normalize(text)).lastOrNull() ?: return emptyList()
        if (text.last().isWhitespace() || typed.length < 3 || hasDigit(typed)) return emptyList()
        val counts = HashMap<String, Int>()
        for (index in vocabulary(day)) for ((word, names) in index.starting(typed)) counts.merge(word, names, Int::plus)
        val chosen = ArrayList<String>()
        if (counts.keys.any { fold(it) == fold(typed) }) chosen += typed
        for ((word, _) in counts.entries.sortedWith(compareBy({ -it.value }, { it.key }))) {
            // Why: forms of one word (kolonoskopia, kolonoskopii) are one suggestion.
            if (chosen.none { fold(it).commonPrefixWith(fold(word)).length >= minOf(it.length, word.length) - 3 && kotlin.math.abs(it.length - word.length) <= 3 }) chosen += word
            if (chosen.size > limit) break
        }
        return (chosen - typed).take(limit)
    }

    private fun groupSearch(day: LocalDate): GroupSearch = groups?.takeIf { it.first == day }?.second
        ?: GroupSearch(database, analyzer, synonyms, knowledge, ::dictionary, day).also { groups = day to it }

    private fun vocabulary(day: LocalDate): List<WordIndex> =
        listOf("icd9-pl", "icd10-pl").mapNotNull { edition(it, day)?.let { edition -> dictionary(edition.id).words } } + listOfNotNull(groupSearch(day).names)

    private fun unfinished(day: LocalDate, typing: Boolean): (String) -> Boolean =
        if (typing) { token -> vocabulary(day).any { it.starting(token).any() } } else { _ -> false }

    /** JGP groups the case may be settled in, with their conditions and points. */
    fun group(case: Case): Grouping = grouper.group(case)

    /** Reads what the first search and the first case would otherwise wait for. */
    fun prepare(day: LocalDate) = grouper.prepare(day)

    private fun dictionary(release: String): Dictionary = dictionaries.getOrPut(release) { Dictionary.load(database, release) }

    private fun tree(edition: Edition): Tree = trees.getOrPut(edition.id) {
        Tree(database, edition.id, editions.singleOrNull { it.supports == edition.id }?.id)
    }

    /** One level of a dictionary; a null [node] lists its chapters. */
    fun browse(edition: Edition, node: Int?): Listing = tree(edition).list(node)

    /** Everything the bundle says about one code of the dictionaries in force on a day. */
    fun page(system: String, code: String, day: LocalDate): CodePage? {
        val edition = edition(system, day) ?: return null
        val tree = tree(edition)
        val details = tree.details(code) ?: return null
        val grouped = system != "icd11-pl"
        val other = if (system == "icd11-pl") "icd10-pl" else "icd11-pl"
        val target = edition(other, day)?.let(::tree)
        val rows = if (system == "icd9-pl") emptyList() else database.rows(
            Resources.sql(if (system == "icd10-pl") "map_from_icd10" else "map_from_icd11"),
            "release_id" to mapped, "code" to code, "limit" to 1000,
        ) {
            val shift = if (system == "icd10-pl") 4 else 2
            val counterpart = it.textOrNull(shift)
            Mapped(it.getText(0), counterpart, it.textOrNull(if (shift == 4) 6 else 3).orEmpty(), counterpart != null && target?.find(counterpart) != null)
        }
        return CodePage(
            edition, details, tree.supported,
            if (system == "icd9-pl" && details.entry.canonical) rank(edition.id, code) else null,
            rows,
            if (grouped) catalog.memberships(system, code, day) else null,
            if (system == "icd10-pl") catalog.shared(code, edition.id, day) else emptyList(),
        )
    }

    private val mapped: String by lazy(LazyThreadSafetyMode.NONE) {
        database.rows("SELECT id FROM icd11_map_release") { it.getText(0) }.firstOrNull().orEmpty()
    }

    private fun rank(edition: String, code: String): Rank? {
        val (release, version, url) = database.rows("SELECT id, algorithm_version, manifest_json, icd9_release_id FROM algorithm_release") {
            val manifest = JSONObject(it.getText(2))
            val reviewed = manifest.optJSONArray("additional_icd9_release_ids")?.strings().orEmpty() + it.getText(3)
            Triple(it.getText(0), it.getText(1), manifest.getJSONObject("ranks").getString("source_url")).takeIf { edition in reviewed }
        }.firstOrNull { it != null } ?: return null
        return database.rows(
            "SELECT rank, source_title, worksheet FROM procedure_rank WHERE release_id=:release AND grouper_type='SZP' AND code=:code",
            "release" to release, "code" to code,
        ) { Rank(it.int(0), it.getText(1), it.getText(2), version, url) }.firstOrNull() ?: Rank(null, "", "", version, url)
    }

    /** Days on which the JGP catalog changes, earliest covered first. */
    val calendar: List<LocalDate> get() = catalog.calendar

    /** The JGP catalog of a day, whole or only what one scope of services may settle. */
    fun catalog(day: LocalDate, scope: Int? = null): Catalog? = catalog.catalog(day, scope)

    fun overview(day: LocalDate, limit: Int): Overview? = catalog.overview(day, limit)

    fun card(day: LocalDate, code: String): GroupCard? = catalog.group(day, code)

    fun settled(code: String): Settled? = catalog.settled(code)

    fun list(day: LocalDate, catalog: String, id: Int): SourceList? = this.catalog.list(day, catalog, id)

    fun changes(before: LocalDate, after: LocalDate): List<Change>? = catalog.changes(before, after)

    /** Wards by the name staff use, then every official specialty, hospital wards first. */
    val wards: List<Ward> by lazy(LazyThreadSafetyMode.NONE) {
        val official = database.rows("SELECT code, name, section, derivation FROM specialty_code ORDER BY position") {
            val rank = (if (it.getText(2).startsWith("Oddziały szpitalne")) 0 else 2) + if (it.getText(3) == "children_rule") 1 else 0
            rank to Ward(it.getText(0), it.getText(1), it.getText(1))
        }
        val names = official.associate { it.second.code to it.second.name }
        val everyday = Resources.text("wards.tsv").lines().filter(String::isNotEmpty).mapNotNull { line ->
            val (code, name) = line.split('\t')
            names[code]?.let { Ward(code, name, it) }
        }
        everyday + official.sortedBy { it.first }.map { it.second }
    }

    val dischargeModes: List<Pair<Int, String>> by lazy(LazyThreadSafetyMode.NONE) {
        database.rows("SELECT code, name FROM discharge_mode ORDER BY code") { it.int(0) to it.getText(1) }
    }

    /** The documents this bundle was built from, for attribution. */
    val documents: List<Document> by lazy(LazyThreadSafetyMode.NONE) {
        val dictionaries = editions.map { Document(it.system, it.version, it.publisher, it.license, it.url, it.notices) }
        val told = { kind: String, version: String, manifest: JSONObject, url: String ->
            Document(kind, version, manifest.optString("publisher"), manifest.optString("license"), url, manifest.optJSONArray("notices")?.strings().orEmpty())
        }
        dictionaries +
            database.rows("SELECT act_number, manifest_json FROM catalog_release ORDER BY service_from DESC, id DESC") {
                val manifest = JSONObject(it.getText(1))
                told("catalog", it.getText(0), manifest, manifest.optString("document_url"))
            } +
            database.rows("SELECT manifest_json FROM characteristics_release ORDER BY valid_from DESC, id DESC") {
                val manifest = JSONObject(it.getText(0))
                told("conditions", manifest.getString("act_number"), manifest, manifest.getJSONObject("workbook").getString("source_url"))
            } +
            database.rows("SELECT algorithm_version, manifest_json FROM algorithm_release") {
                val manifest = JSONObject(it.getText(1))
                told("algorithm", it.getText(0), manifest, manifest.getJSONObject("algorithm").getString("source_url"))
            } +
            database.rows("SELECT kind, manifest_json FROM grouping_dictionary_release ORDER BY kind DESC") {
                val manifest = JSONObject(it.getText(1))
                told(it.getText(0), manifest.optString("act"), manifest, manifest.optJSONObject("source")?.optString("source_url").orEmpty())
            } +
            database.rows("SELECT manifest_json FROM icd11_map_release") {
                val manifest = JSONObject(it.getText(0))
                told("map", manifest.optString("source_version"), manifest, manifest.optString("source_url"))
            } +
            database.rows("SELECT manifest_json FROM jgp_statistics_release") {
                val manifest = JSONObject(it.getText(0))
                told("statistics", "", manifest, manifest.getString("dataset"))
            }
    }

    override fun close() {
        analyzer.close()
        database.close()
    }

    companion object {
        const val SCHEMA = 14
        private const val DATABASE = "minos.db"
        private const val WORDS = "morphology.db"
    }
}
