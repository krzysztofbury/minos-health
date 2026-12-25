package pl.minoshealth.reference

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.ln
import kotlin.math.sqrt

/** How a word reached a name, from the most to the least direct. */
internal enum class Reach { EXACT, FORM, FOLDED, STEM, INNER, EXPANDED, CORRECTED }

internal class Alternative(val word: String, val variants: List<String>, val factor: Double)

/** One query position: the typed word first, then what it stands for. */
internal class Slot(val token: String, val words: List<Alternative>, val correctable: Boolean)

internal data class Correction(val typed: String, val used: String, val kept: Boolean = false)

internal class Ranked(val position: Int, val score: Double, val matched: Int, val reach: Reach)

internal class Ranking(val slots: Int, val hits: List<Ranked>, val corrections: List<Correction>)

/** Words a source name says "with", "without" and in numbers. */
internal class Qualifier(words: Collection<String>) {
    val with = words.any(WITH::contains)
    val without = words.any(WITHOUT::contains)
    val numbers = words.filterTo(HashSet(), ::isNumber)

    /** The name says the opposite of this typed text, or only other numbers. */
    fun contradictedBy(source: Qualifier): Boolean =
        (with && !without && source.without && !source.with) ||
            (without && !with && source.with && !source.without) ||
            (numbers.isNotEmpty() && source.numbers.isNotEmpty() && numbers.none(source.numbers::contains))

    companion object {
        val WITH = setOf("z", "ze", "with")
        val WITHOUT = setOf("bez", "without")
    }
}

private val NEGATIONS = setOf("bez", "nie", "without", "not")
private const val EXACT = 1.0
private const val LEMMA = 0.95
private const val FOLDED = 0.95
private const val COMPLETION = 0.85
private const val INNER = 0.8
private const val STEM_FLOOR = 0.6
private val TYPO = doubleArrayOf(1.0, 0.8, 0.7)
private const val MAX_VISITS = 1_500_000
internal const val MAX_SLOTS = 48

private class Term(val word: Int, val similarity: Double, val reach: Reach)

/** Integer runs, under sorted, unique keys or, without any, under their own number. */
internal class Runs(val keys: Array<String>, val starts: IntArray, val values: IntArray) {
    val size: Int get() = starts.size - 1

    init {
        val whole = starts.isNotEmpty() && starts[0] == 0 && starts.last() == values.size && (keys.isEmpty() || keys.size == size)
        if (!whole || (1 until starts.size).any { starts[it - 1] > starts[it] } || (1 until keys.size).any { keys[it - 1] >= keys[it] }) {
            throw BundleException("damaged name index")
        }
    }

    fun find(key: String): Int = keys.binarySearch(key)

    inline fun each(key: Int, visit: (Int) -> Unit) {
        for (at in starts[key] until starts[key + 1]) visit(values[at])
    }

    fun size(key: Int): Int = starts[key + 1] - starts[key]
}

internal fun integers(content: ByteArray): IntArray =
    ByteBuffer.wrap(content).order(ByteOrder.LITTLE_ENDIAN).asIntBuffer().let { from -> IntArray(from.remaining()).also(from::get) }

internal fun lines(text: String): Array<String> = if (text.isEmpty()) emptyArray() else text.split('\n').toTypedArray()

/** Ranks short source names by their words; a faithful port of the site's `store/word_index.py`. */
internal class WordIndex(private val documents: Runs, private val norms: DoubleArray, private val byLemma: Runs) {
    val size: Int get() = norms.size
    private val words = documents.keys
    private val idf = DoubleArray(words.size) { ln((norms.size + 1).toDouble() / (documents.size(it) + 1)) + 1.0 }
    private val highestIdf = idf.maxOrNull() ?: 1.0
    private val blob: String
    private val offsets = IntArray(words.size)
    private val folded = HashMap<String, IntArray>()
    private val flags = ByteArray(norms.size)
    private val numbers = HashMap<Int, MutableSet<String>>()

    init {
        if (documents.values.any { it !in norms.indices } || byLemma.values.any { it !in words.indices } || norms.any { !(it > 0) || it.isInfinite() }) {
            throw BundleException("damaged name index")
        }
        val text = StringBuilder("\n")
        words.forEachIndexed { position, word ->
            offsets[position] = text.length
            text.append(word).append('\n')
            val bare = fold(word)
            if (bare != word) folded[bare] = (folded[bare] ?: IntArray(0)) + position
            val flag = (if (word in Qualifier.WITH) 1 else 0) or (if (word in Qualifier.WITHOUT) 2 else 0)
            if (flag != 0) documents.each(position) { flags[it] = (flags[it].toInt() or flag).toByte() }
            else if (isNumber(word)) documents.each(position) { numbers.getOrPut(it) { HashSet(2) } += word }
        }
        blob = text.toString()
    }

    private fun find(word: String): Int = words.binarySearch(word)

    /** The word, one of its dictionary forms or its spelling without Polish letters is indexed. */
    fun knows(token: String, variants: List<String>): Boolean =
        find(token) >= 0 || variants.any { byLemma.keys.binarySearch(it) >= 0 } || (fold(token) == token && token in folded)

    /** Every spelling an unfinished word may still become, without Polish letters too when none was typed. */
    private val spelled by lazy(LazyThreadSafetyMode.NONE) {
        words.indices.map { fold(words[it]) to it }.sortedBy { it.first }
    }

    /** Indexed words that start with [prefix] and how many names hold each. */
    fun starting(prefix: String): Sequence<Pair<String, Int>> {
        val bare = fold(prefix)
        val start = spelled.binarySearchBy(bare) { it.first }.let { if (it < 0) -it - 1 else it }
        var first = start
        while (first > 0 && spelled[first - 1].first == bare) first--
        return spelled.subList(first, spelled.size).asSequence().takeWhile { it.first.startsWith(bare) }
            .filter { bare == prefix || words[it.second].startsWith(prefix) }.map { words[it.second] to documents.size(it.second) }
    }

    fun rank(slots: List<Slot>, typed: List<String>, limit: Int): Ranking {
        val corrections = ArrayList<Correction>()
        val scores = DoubleArray(size)
        val matched = IntArray(size)
        val weakest = ByteArray(size)
        val meaningful = BooleanArray(size)
        val dropped = BooleanArray(size)
        val lastSlot = IntArray(size)
        val touched = IntArray(size)
        var touchedCount = 0
        val negated = typed.zipWithNext().filter { (first, word) -> first in NEGATIONS && word !in NEGATIONS }
            .associate { (first, word) -> word to first }
        var visits = 0
        var total = 0.0
        slots.forEachIndexed { number, slot ->
            val mark = number + 1
            val (terms, correction) = terms(slot)
            correction?.let(corrections::add)
            val weight = terms.maxOfOrNull { idf[it.word] } ?: highestIdf
            total += weight * weight
            val counts = slot.words.any { !isLiteral(it.word) }
            // Why: best value first, so each name keeps its first, best term.
            for (term in terms.sortedByDescending { it.similarity * idf[it.word] }) {
                visits += documents.size(term.word)
                if (visits > MAX_VISITS) throw LimitReached()
                val amount = weight * (term.similarity * idf[term.word])
                val reach = term.reach.ordinal
                documents.each(term.word) { document ->
                    if (lastSlot[document] != mark) {
                        lastSlot[document] = mark
                        if (matched[document]++ == 0) touched[touchedCount++] = document
                        scores[document] += amount
                        if (reach > weakest[document]) weakest[document] = reach.toByte()
                        if (counts) meaningful[document] = true
                    }
                }
            }
            negated[slot.token]?.let { negation ->
                val carried = find(negation)
                val agree = if (carried < 0) emptySet() else HashSet<Int>().also { set -> documents.each(carried, set::add) }
                for (at in 0 until touchedCount) touched[at].let { if (lastSlot[it] == mark && it !in agree) dropped[it] = true }
            }
        }
        val norm = sqrt(total).takeIf { it != 0.0 } ?: 1.0
        val asked = Qualifier(typed)
        val opposite = if (asked.with && !asked.without) 2 else if (asked.without && !asked.with) 1 else -1
        var kept = 0
        val keys = DoubleArray(touchedCount)
        for (at in 0 until touchedCount) {
            val document = touched[at]
            if (!meaningful[document] || dropped[document] || flags[document].toInt() == opposite) continue
            if (asked.numbers.isNotEmpty() && numbers[document]?.none(asked.numbers::contains) == true) continue
            touched[kept] = document
            keys[kept++] = -scores[document] / norms[document]
        }
        val threshold = if (kept > limit) keys.copyOf(kept).apply { sort() }[limit - 1] else Double.POSITIVE_INFINITY
        val best = (0 until kept).filter { keys[it] <= threshold }
            .sortedWith { left, right -> keys[left].compareTo(keys[right]).takeIf { it != 0 } ?: touched[left].compareTo(touched[right]) }
        return Ranking(
            slots.size,
            best.take(limit).map { touched[it] }.map {
                Ranked(it, scores[it] / (norm * norms[it]), matched[it], Reach.entries[weakest[it].toInt()])
            },
            corrections,
        )
    }

    private fun terms(slot: Slot): Pair<Collection<Term>, Correction?> {
        val found = LinkedHashMap<Int, Term>()
        var correction: Correction? = null
        slot.words.forEachIndexed { position, alternative ->
            val terms = if (position == 0 && alternative.word == slot.token) {
                typedTerms(slot).also { correction = it.second }.first
            } else {
                expand(alternative.word, alternative.variants).map { Term(it.word, it.similarity * alternative.factor, Reach.EXPANDED) }
            }
            terms.forEach { found.keep(it) }
        }
        return found.values to correction
    }

    private fun MutableMap<Int, Term>.keep(term: Term) {
        val current = this[term.word]
        if (current == null || current.similarity < term.similarity) this[term.word] = term
    }

    private fun typedTerms(slot: Slot): Pair<Collection<Term>, Correction?> {
        val token = slot.token
        val terms = expand(token, slot.words[0].variants)
        if (!slot.correctable || isLiteral(token) || terms.any { it.reach != Reach.STEM && it.reach != Reach.INNER }) return terms to null
        val used = misspelling(token) ?: return terms to null
        val factor = TYPO[minOf(distance(token, used, 2), 2)]
        val corrected = expand(used, listOf(used)).map { Term(it.word, it.similarity * factor, Reach.CORRECTED) }
        return corrected + terms.filter { it.reach == Reach.INNER } to Correction(token, used)
    }

    // Why: one typed letter asks for the same words up to three times, and the words before it stay the same.
    private val expanded = Recent<Pair<String, List<String>>, Collection<Term>>(64)
    private val corrected = Recent<String, String?>(64)

    private fun expand(token: String, variants: List<String>): Collection<Term> = expanded.of(token to variants) { spread(token, variants) }

    private fun spread(token: String, variants: List<String>): Collection<Term> {
        val found = LinkedHashMap<Int, Term>()
        find(token).let { if (it >= 0) found.keep(Term(it, EXACT, Reach.EXACT)) }
        if (isLiteral(token)) return found.values
        for (lemma in variants) {
            val key = byLemma.keys.binarySearch(lemma)
            if (key >= 0) byLemma.each(key) { found.keep(Term(it, LEMMA, Reach.FORM)) }
        }
        // Why: a typed diacritic is deliberate, so only bare input is widened.
        if (fold(token) == token) folded[token]?.forEach { found.keep(Term(it, FOLDED, Reach.FOLDED)) }
        stems(token, found)
        inner(token, found)
        return found.values
    }

    private fun stems(token: String, found: MutableMap<Int, Term>) {
        // Why: Polish genitive plurals drop the ending (żyła, żył; rana, ran).
        for (length in maxOf(3, ceil(token.length * 0.65).toInt()) until token.length) {
            val shorter = find(token.take(length))
            if (shorter >= 0) found.keep(Term(shorter, LEMMA * length / token.length, Reach.STEM))
        }
        val stem = token.take(maxOf(4, ceil(token.length * 0.6).toInt()))
        var position = find(stem).let { if (it < 0) -it - 1 else it }
        while (position < words.size && words[position].startsWith(stem)) {
            val word = words[position]
            val shared = token.commonPrefixWith(word).length
            if (shared == token.length && word.length > token.length) {
                found.keep(Term(position, COMPLETION, Reach.FORM))
            } else {
                val similarity = LEMMA * shared / maxOf(token.length, word.length)
                if (similarity >= STEM_FLOOR) found.keep(Term(position, similarity, Reach.STEM))
            }
            position++
        }
    }

    private fun inner(token: String, found: MutableMap<Int, Term>) {
        if (token.length < 5) return
        val least = maxOf(5, token.length - 2)
        val piece = token.take(least)
        var start = blob.indexOf(piece)
        while (start != -1) {
            if (blob[start - 1] != '\n') {
                val word = offsets.binarySearch(start).let { if (it < 0) -it - 2 else it }
                var length = least
                while (length < token.length && blob[start + length] == token[length]) length++
                found.keep(Term(word, INNER * length / token.length, Reach.INNER))
            }
            start = blob.indexOf(piece, start + 1)
        }
    }

    /** The one indexed word a few edits away; a tie of different words is no answer. */
    private fun misspelling(token: String): String? = corrected.of(token) { closest(token) }

    private fun closest(token: String): String? {
        if (token.length < 5 || Vocabulary.segment(token) != null || Vocabulary.glossary(listOf(token), 0) != null) return null
        var closest = if (token.length < 8) 1 else 2
        val best = ArrayList<Int>()
        for (position in words.indices) {
            val edits = distance(token, words[position], closest)
            if (edits > closest) continue
            if (edits < closest) best.clear()
            closest = edits
            best += position
        }
        if (best.isEmpty()) return null
        best.sortWith(compareBy({ -documents.size(it) }, { it }))
        val tied = best.map(words::get)
        // Why: a tie between forms of one word (cukrzyca, cukrzycy) is no ambiguity.
        if (tied.reduce { left, right -> left.commonPrefixWith(right) }.length < tied.minOf(String::length) - 2) return null
        return tied[0].takeIf { Vocabulary.finalOf(it) == Vocabulary.finalOf(token) }
    }

    companion object {
        fun load(database: Database, kind: String, release: String): Pair<WordIndex, Pair<IntArray, IntArray>> =
            database.rows(
                """SELECT version, words, posting_starts, postings, norms, lemmas, lemma_starts,
                    lemma_words, coalesce(documents, x''), coalesce(owners, x'')
                FROM name_index WHERE kind=:kind AND release_id=:release AND language='pl'""",
                "kind" to kind, "release" to release,
            ) { row ->
                if (row.int(0) != 1) throw BundleException("name index of another version")
                val text = { column: Int -> lines(row.getBlob(column).toString(Charsets.UTF_8)) }
                val whole = { column: Int -> integers(row.getBlob(column)) }
                val norms = ByteBuffer.wrap(row.getBlob(4)).order(ByteOrder.LITTLE_ENDIAN).asDoubleBuffer().let { from -> DoubleArray(from.remaining()).also(from::get) }
                WordIndex(Runs(text(1), whole(2), whole(3)), norms, Runs(text(5), whole(6), whole(7))) to (whole(8) to whole(9))
            }.singleOrNull() ?: throw BundleException("name index is missing")
    }
}

/** The last few answers to a question asked again. */
internal class Recent<K, V>(private val most: Int) {
    private val known = object : LinkedHashMap<K, V>(most, 0.75f, true) {
        override fun removeEldestEntry(eldest: Map.Entry<K, V>) = size > most
    }

    fun of(key: K, answer: () -> V): V {
        if (key in known) return known.getValue(key)
        return answer().also { known[key] = it }
    }
}

/** Edits between two words, or `most + 1` once they are further apart. */
internal fun distance(left: String, right: String, most: Int): Int {
    if (abs(left.length - right.length) > most) return most + 1
    var above = IntArray(right.length + 1) { it }
    var row = IntArray(right.length + 1)
    for (i in 1..left.length) {
        row[0] = i
        var least = i
        for (j in 1..right.length) {
            val change = above[j - 1] + if (left[i - 1] == right[j - 1]) 0 else 1
            row[j] = minOf(change, above[j] + 1, row[j - 1] + 1)
            least = minOf(least, row[j])
        }
        if (least > most) return most + 1
        above = row.also { row = above }
    }
    return minOf(above[right.length], most + 1)
}
