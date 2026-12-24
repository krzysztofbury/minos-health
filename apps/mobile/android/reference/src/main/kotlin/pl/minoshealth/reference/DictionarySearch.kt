package pl.minoshealth.reference

import org.json.JSONArray
import org.json.JSONObject

data class Hit(
    /** Null for a heading that the dictionary itself gives no code. */
    val code: String?,
    val label: String,
    val match: String,
    val synonym: String? = null,
    val points: Long? = null,
)

data class Results(val hits: List<Hit>, val more: Boolean, val searchedAs: String? = null)

/** The groups that list a code, and the least and most their hospitalization is worth. */
data class Worth(val groups: Int, val least: Long?, val most: Long?)

private class Found(val ordinal: Int, val document: Int, val match: String)

/** Lexical search of one dictionary release, in the site's stages and with the site's SQL. */
internal class DictionarySearch(
    private val database: Database,
    private val analyzer: Words,
    private val synonyms: Synonyms,
    private val system: String,
    private val release: String,
    /** How many JGP groups list each code today; commoner codes lead. */
    counts: Map<String, Int>,
    load: () -> Dictionary,
) {
    private val dictionary by lazy(LazyThreadSafetyMode.NONE, load)
    private val numbers: Map<String, Any?> = database.rows(
        "SELECT id, line, version FROM release_version WHERE release_id=:release", "release" to release,
    ) { mapOf("version_id" to it.int(0), "line" to it.int(1), "version" to it.int(2)) }.singleOrNull()
        ?: throw BundleException("release has no version number")
    private val allCounts = JSONObject(counts).toString()

    fun search(query: Query, limit: Int, unfinished: (String) -> Boolean): Results {
        val literal = stages(query, limit)
        val rewrites = HashMap<Int, String>()
        var found = withSynonyms(query, limit, literal, rewrites)
        var corrections = emptyList<Correction>()
        if (!query.isCode && found.size <= limit) {
            val names = try {
                val words = NameQuery.of(query.tokens, analyzer, listOf(dictionary.words), unfinished)
                dictionary.rank(words, limit + 1 - found.size, found.mapTo(HashSet(), Found::ordinal))
            } catch (limited: LimitReached) {
                Matches(emptyList(), emptyList())
            }
            found = found + names.candidates.map { Found(it.ordinal, it.document, it.match) }
            if (names.candidates.take(limit).any { it.match == "corrected_tokens" || it.match == "expanded_tokens" }) corrections = names.corrections
        }
        val ordered = contradictionsLast(query, found)
        val shown = ordered.take(limit)
        val labels = labels(shown.map(Found::ordinal))
        return Results(
            shown.map {
                val (code, label) = labels[it.ordinal] ?: throw BundleException("search result is unresolved")
                Hit(code, label, it.match, rewrites[it.ordinal])
            },
            ordered.size > limit,
            searchedAs(query, corrections),
        )
    }

    private fun stages(query: Query, limit: Int): List<Found> {
        val words = query.tokens.distinct()
        val found = ArrayList<Found>()
        val base = numbers + mapOf(
            "language" to "pl",
            "text" to query.effective,
            "literal_text" to query.literal,
            "code_key" to query.codeKey,
            "code_upper" to upperBound(query.codeKey),
            "code_like" to if (query.isCode) 1 else 0,
            "ranges" to JSONArray(words.map { range(it, usesPrefix(it)) }).toString(),
            "match" to "token_text : (" + words.joinToString(" AND ") { "\"$it\"" + if (usesPrefix(it)) "*" else "" } + ")",
            // Why: ICD-10 has real X00-X59 codes; only ICD-11 chapter X is supplementary.
            "supplementary_prefix" to if (system == "icd11-pl") "X" else "",
            "jgp_counts" to if (query.isCode) "{}" else allCounts,
        )
        fun stage(name: String, match: String, extra: Map<String, Any?> = emptyMap()) {
            val values = base + extra + mapOf(
                "excluded" to JSONArray(found.map(Found::ordinal)).toString(),
                "row_limit" to limit + 1 - found.size,
            )
            found += database.rows(Resources.sql(name), values) { Found(it.int(0), it.int(1), match) }
        }
        fun frequency(name: String, vararg extra: Pair<String, Any?>): Int =
            database.rows(Resources.sql(name), base + mapOf("cap" to 5000) + extra) { it.int(0) }.single()

        for ((name, match) in listOf(
            "search_exact_code" to "exact_code",
            "search_exact_description" to "exact_description",
            "search_fts" to "prefix_tokens",
        )) {
            stage(name, match)
            if (found.size > limit) return found
        }
        if (query.isCode) return found
        val variants = words.map(analyzer::variants)
            .sortedBy { frequency("search_morphology_frequency", "alternatives" to JSONArray(it).toString()) }
        stage("search_morphology", "morphology_tokens", mapOf("variants" to JSONArray(variants.map(::JSONArray)).toString()))
        if (found.isEmpty() && query.effective.length >= 3) {
            // Why: a word between two others is a whole source word wherever the text occurs.
            val driver = query.tokens.drop(1).dropLast(1).distinct().minByOrNull { frequency("search_token_frequency", "word" to it) }
            stage("search_substring", "substring", mapOf("driver_word" to driver.orEmpty()))
        }
        // Why: folding a typed diacritic would let "rąk" (hands) find "rak" (cancer).
        if (found.size < minOf(5, limit) && fold(query.effective) == query.effective) {
            val ranges = "folded_ranges" to foldedRanges(query)
            val positions = query.tokens.indices.sortedBy { frequency("search_folded_frequency", ranges, "position" to it) }
            stage(
                "search_folded",
                "folded_tokens",
                mapOf(
                    ranges,
                    "folded_text" to fold(query.effective),
                    "folded_positions" to JSONArray(positions).toString(),
                    "driver_position" to positions[0],
                    "second_position" to (positions.getOrNull(1) ?: -1),
                ),
            )
        }
        return found
    }

    private fun range(word: String, prefix: Boolean) =
        JSONObject().put("lower", word).put("upper", upperBound(word)).put("prefix", prefix)

    private fun foldedRanges(query: Query): String = JSONArray(
        query.tokens.flatMapIndexed { position, token ->
            (listOf(token) + analyzer.variants(token)).map(::fold).distinct().sorted().map {
                range(it, usesPrefix(token) && it == fold(token)).put("position", position)
            }
        },
    ).toString()

    /** Reviewed synonyms lead, but half a page stays for what the user typed. */
    private fun withSynonyms(query: Query, limit: Int, original: List<Found>, rewrites: MutableMap<Int, String>): List<Found> {
        val selected = original.filterTo(ArrayList()) { it.match == "exact_code" || it.match == "exact_description" }
        val known = selected.mapTo(HashSet(), Found::ordinal)
        val literal = original.filter { it.ordinal !in known }
        val slots = limit - minOf(literal.size, limit / 2)
        val overflow = ArrayList<Found>()
        for ((rewritten, wording) in synonyms.rewrites(system, release, query)) {
            for (item in stages(rewritten, limit)) if (known.add(item.ordinal)) {
                rewrites[item.ordinal] = wording
                (if (selected.size < slots) selected else overflow) += Found(item.ordinal, item.document, "synonym_tokens")
            }
            if (selected.size + overflow.size > limit) break
        }
        return (selected + literal.filter { it.ordinal !in rewrites } + overflow).take(limit + 1)
    }

    /** Names that contradict a typed "with", "without" or number follow all others. */
    private fun contradictionsLast(query: Query, found: List<Found>): List<Found> {
        if (query.isCode || found.isEmpty()) return found
        val typed = Qualifier(query.tokens)
        val siblings = synonyms.contradictions(system, release, query)
        if (!typed.with && !typed.without && typed.numbers.isEmpty() && siblings.isEmpty()) return found
        val own = texts(
            """SELECT id, normalized_text FROM search_document
            WHERE source_release_id=:release AND id IN (SELECT value FROM json_each(:wanted))""",
            found.map(Found::document),
        )
        // Why: a subcategory title ("Ze śpiączką") means something only under its parents.
        val above = if (siblings.isEmpty()) emptyMap() else texts(
            """WITH RECURSIVE up(start, node, depth) AS (
                SELECT value, value, 0 FROM json_each(:wanted)
                UNION ALL
                SELECT up.start, relation.parent_ordinal, up.depth + 1
                FROM reference_relation AS relation JOIN up
                  ON relation.source_release_id=:release AND relation.child_ordinal=up.node
                WHERE up.depth < 3)
            SELECT up.start, description.normalized_text FROM up
            JOIN concept_description AS description
              ON description.source_release_id=:release AND description.node_ordinal=up.node
             AND description.description_type='preferred' AND description.language='pl'
            LIMIT 1000""",
            found.map(Found::ordinal),
        )
        val (last, first) = found.partition { item ->
            val words = own[item.document].orEmpty()
            val titled = words + above[item.ordinal].orEmpty()
            typed.contradictedBy(Qualifier(words)) || siblings.any { (wording, kept) -> titled.containsAll(wording) && !titled.containsAll(kept) }
        }
        return first + last
    }

    private fun texts(sql: String, wanted: List<Int>): Map<Int, Set<String>> =
        database.rows(sql, "release" to release, "wanted" to JSONArray(wanted).toString()) { it.int(0) to it.getText(1) }
            .groupBy({ it.first }, { tokens(it.second) }).mapValues { (_, words) -> words.flatten().toSet() }

    private fun labels(ordinals: List<Int>): Map<Int, Pair<String?, String>> = database.rows(
        Resources.sql("search_context_nodes"), "nodes" to JSONArray(ordinals.distinct().sorted().map { JSONArray(listOf(release, it)) }).toString(),
    ) { it.int(1) to (it.textOrNull(2) to it.getText(4)) }.toMap()
}

/** Reviewed wordings that stand for a typed term; one phrase is replaced, never a chain. */
internal class Synonyms(private val database: Database) {
    private class Entry(val id: String, val term: String, val wording: String, val whole: Boolean)

    private val known = HashMap<Pair<String, String>, List<Entry>>()

    private fun entries(system: String, release: String) = known.getOrPut(system to release) {
        database.rows(
            """SELECT id, term, source_wording, coalesce(json_extract(entry_json,'$.whole_query_only'), 0)
            FROM search_synonym WHERE system=:system AND
            (json_extract(entry_json,'$.release_id') IS NULL OR json_extract(entry_json,'$.release_id')=:release)
            ORDER BY id""",
            "system" to system, "release" to release,
        ) { Entry(it.getText(0), it.getText(1), it.getText(2), it.int(3) != 0) }
    }

    fun rewrites(system: String, release: String, query: Query): List<Pair<Query, String>> {
        if (query.isCode) return emptyList()
        val folded = fold(query.effective)
        return entries(system, release).sortedWith(compareBy({ -it.term.length }, { it.id })).asSequence().mapNotNull { entry ->
            if (entry.whole && folded != entry.term) return@mapNotNull null
            val place = wholeWords(entry.term).find(folded) ?: return@mapNotNull null
            query.effective.replaceRange(place.range, entry.wording).takeIf { it.length <= 256 }?.let { Query.of(it) to entry.wording }
        }.take(3).toList()
    }

    /** "typ 2" rules out the wording of a sibling "typ 1"; each pair is (ruled out, kept). */
    fun contradictions(system: String, release: String, query: Query): List<Pair<Set<String>, Set<String>>> {
        val folded = " " + query.tokens.joinToString(" ", transform = ::fold) + " "
        val entries = entries(system, release)
        return entries.flatMap { entry ->
            val words = tokens(entry.term)
            if (" ${words.joinToString(" ")} " !in folded || words.none(::isNumber)) return@flatMap emptyList()
            entries.filter { other ->
                val others = tokens(other.term)
                other.term != entry.term && others.size == words.size &&
                    words.zip(others).all { (left, right) -> left == right || (isNumber(left) && isNumber(right)) }
            }.map { tokens(it.wording).toSet() to tokens(entry.wording).toSet() }
        }
    }
}
