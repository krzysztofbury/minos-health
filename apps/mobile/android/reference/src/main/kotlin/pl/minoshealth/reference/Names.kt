package pl.minoshealth.reference

private const val EXPANDED_WEIGHT = 0.9

/** One concept a name reached, best first. */
internal class Candidate(val ordinal: Int, val document: Int, val code: String, val score: Double, val matched: Int, val match: String)

internal class Matches(val candidates: List<Candidate>, val corrections: List<Correction>)

/** A dictionary release's word index with the concept each name belongs to. */
internal class Dictionary(
    val words: WordIndex,
    private val documents: IntArray,
    private val owners: Array<IntArray>,
    private val codes: Map<Int, String>,
) {
    fun rank(query: NameQuery, limit: Int, exclude: Set<Int> = emptySet()): Matches {
        val ranking = words.rank(query.slots, query.typed, 1000)
        val seen = HashSet(exclude)
        val found = ArrayList<Candidate>()
        for (hit in ranking.hits) {
            for (owner in owners[hit.position]) if (seen.add(owner)) {
                val code = codes[owner] ?: throw BundleException("name index names another release")
                found += Candidate(owner, documents[hit.position], code, hit.score, hit.matched, matchType(hit, ranking.slots))
            }
            if (found.size >= limit) break
        }
        return Matches(found.take(limit), ranking.corrections + query.expansions)
    }

    private fun matchType(hit: Ranked, slots: Int): String = when {
        hit.reach == Reach.CORRECTED -> "corrected_tokens"
        hit.reach == Reach.EXPANDED -> "expanded_tokens"
        hit.matched < slots -> "partial_tokens"
        hit.reach == Reach.INNER -> "substring"
        hit.reach == Reach.FOLDED -> "folded_tokens"
        hit.reach == Reach.FORM -> "morphology_tokens"
        else -> "prefix_tokens"
    }

    companion object {
        fun load(database: Database, release: String): Dictionary {
            val (words, rows) = WordIndex.load(database, "dictionary", release)
            val (stored, owning) = rows
            if (stored.size != owning.size) throw BundleException("damaged name index")
            val documents = ArrayList<Int>()
            val owners = ArrayList<IntArray>()
            for (at in stored.indices) {
                if (at > 0 && stored[at - 1] == stored[at]) owners[owners.lastIndex] += owning[at]
                else { documents += stored[at]; owners += intArrayOf(owning[at]) }
            }
            if (documents.size != words.size) throw BundleException("damaged name index")
            val codes = database.rows(
                "SELECT node_ordinal, lookup_code FROM concept WHERE source_release_id=:release", "release" to release,
            ) { it.int(0) to it.getText(1) }.toMap()
            return Dictionary(words, documents.toIntArray(), owners.toTypedArray(), codes)
        }
    }
}

/** A name's typed words and the slots they are ranked by. */
internal class NameQuery(val typed: List<String>, val slots: List<Slot>, val expansions: List<Correction>) {
    companion object {
        fun of(typed: List<String>, analyzer: Words, indexes: List<WordIndex>, unfinished: (String) -> Boolean): NameQuery {
            val variants = typed.associateWith(analyzer::variants)
            val knows = { token: String -> indexes.any { it.knows(token, variants.getValue(token)) } }
            val slots = ArrayList<Slot>()
            val expansions = ArrayList<Correction>()
            val seen = HashSet<String>()
            var position = 0
            while (position < typed.size) {
                val token = typed[position]
                val meaning = Vocabulary.glossary(typed, position)
                    ?: variants.getValue(token).firstNotNullOfOrNull { lemma ->
                        if (lemma == token) null else Vocabulary.glossary(listOf(lemma), 0)
                    }?.let { Meaning(listOf(token), it.parts) }
                    ?: if (isLiteral(token) || knows(token)) null else Vocabulary.segment(token)?.let { Meaning(listOf(token), it) }
                if (meaning == null) {
                    if (seen.add(token)) {
                        slots += Slot(token, listOf(Alternative(token, variants.getValue(token), 1.0)), !(analyzer.known(token) || knows(token) || unfinished(token)))
                    }
                    position++
                    continue
                }
                var pieces = meaning.parts.filter { part -> part.words.isNotEmpty() && typed.none(part.words::contains) }
                // Why: a term an index already spells is searched as typed, widened in place.
                val kept = meaning.typed.size == 1 && knows(token)
                if (kept) pieces = listOf(Part(pieces.flatMap(Part::words)))
                pieces.forEachIndexed { number, part ->
                    val meant = part.words.map { Alternative(it, analyzer.variants(it), EXPANDED_WEIGHT) }
                    val own = if (number == 0) meaning.typed.map { Alternative(it, variants.getValue(it), 1.0) } else emptyList()
                    slots += Slot(meaning.typed[0], own + meant, false)
                }
                expansions += Correction(
                    meaning.typed.joinToString(" "),
                    pieces.flatMap(Part::words).joinToString(" "),
                    kept,
                )
                seen += meaning.typed
                position += meaning.typed.size
            }
            return NameQuery(typed, slots.take(MAX_SLOTS), expansions)
        }
    }
}

/** The query as searched, for a "showing results for" line. */
internal fun searchedAs(query: Query, corrections: List<Correction>): String? {
    if (corrections.isEmpty()) return null
    val shown = LinkedHashMap<String, MutableSet<String>>()
    corrections.forEach { shown.getOrPut(it.typed, ::LinkedHashSet) += if (it.kept) "${it.typed} (${it.used})" else it.used }
    return shown.entries.fold(query.tokens.joinToString(" ")) { searched, (typed, texts) ->
        wholeWords(typed).find(searched)?.let { searched.replaceRange(it.range, texts.joinToString(" / ")) } ?: searched
    }
}

internal fun wholeWords(text: String) = Regex("(?<!$LETTER)" + Regex.escape(text) + "(?!$LETTER)")
