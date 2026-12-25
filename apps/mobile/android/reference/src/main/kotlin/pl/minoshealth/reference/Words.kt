package pl.minoshealth.reference

import java.io.File
import org.json.JSONArray
import org.json.JSONObject

/** The pinned Polish analyzer's answers for every word form the bundle can match. */
internal class Words(file: File) : AutoCloseable {
    private val database = Database(file)
    private val recent = object : LinkedHashMap<String, List<String>>(64, 0.75f, true) {
        override fun removeEldestEntry(eldest: Map.Entry<String, List<String>>) = size > 512
    }

    init {
        val identity = database.rows("SELECT key, value FROM identity") { it.getText(0) to it.getText(1) }.toMap()
        if (identity["format"] != "minos-morphology-2") throw BundleException("word table of another format")
    }

    private fun lemmas(word: String): List<String> = recent.getOrPut(word) {
        database.rows("SELECT lemmas FROM word WHERE form=:form", "form" to word) { it.getText(0) }
            .firstOrNull()?.let { text -> JSONArray(text).let { list -> List(list.length(), list::getString) } }.orEmpty()
    }

    /** Polish knows the word, so it is no misspelling. */
    fun known(word: String): Boolean = word.length < 4 || hasDigit(word) || lemmas(word).isNotEmpty()

    /** The word and the dictionary forms it can come from, sorted. */
    fun variants(word: String): List<String> {
        if (word.length < 4 || hasDigit(word)) return listOf(word)
        val found = sortedSetOf(word)
        for (lemma in lemmas(word)) {
            val text = normalize(lemma.substringBefore(':'))
            if (text.length in 4..MAX_WORD && !hasDigit(text) && tokens(text) == listOf(text)) found += text
        }
        return found.toList()
    }

    /** A release's names; they are packed beside the words, since the bundle's own file must not change. */
    fun shelf(release: String, codes: Map<Int, String>, supplementary: Char?, counts: Map<String, Int>): Shelf =
        Shelf.load(database, release, codes, supplementary, counts)

    override fun close() = database.close()
}

internal class Part(val words: List<String>)

/** What a typed term or compound stands for, piece by piece. */
internal class Meaning(val typed: List<String>, val parts: List<Part>) {
    val used: String get() = parts.filter { it.words.isNotEmpty() }.joinToString(" ") { it.words[0] }
}

/** The site's pinned word formation and glossary; they never name a code or a group. */
internal object Vocabulary {
    private class Form(val form: String, val words: List<String>)

    private val ENDINGS = listOf("", "a", "i", "y", "e", "ę", "ą", "ie", "om", "ami", "ach")
    private val LINKS = listOf("", "o", "i")
    private const val MAX_TERM_WORDS = 3
    private const val MAX_PARTS = 6

    private val pieces = HashMap<String, Form>()
    private val finals: List<Pair<String, Form>>
    private val terms = HashMap<List<String>, String>()

    init {
        val roles = HashMap<String, HashMap<String, Form>>()
        entries("search-word-formation-v1.json").forEach { entry ->
            val words = entry.getJSONArray("words")
            val form = Form(entry.getString("form"), List(words.length(), words::getString))
            roles.getOrPut(entry.getString("role")) { HashMap() }[form.form] = form
        }
        // Why: a stem wins over a prefix of the same spelling, as on the site.
        pieces.putAll(roles.getValue("prefix"))
        pieces.putAll(roles.getValue("stem"))
        finals = roles.getValue("final").values.map { it.form.removeSuffix("a") to it }
            .sortedWith(compareBy({ -it.first.length }, { it.first }))
        entries("search-glossary-v1.json").forEach { entry ->
            terms[entry.getString("term").split(" ").map(::fold)] = entry.getString("means")
        }
    }

    private fun entries(name: String): List<JSONObject> =
        JSONObject(Resources.text("data/$name")).getJSONArray("entries").let { list -> List(list.length(), list::getJSONObject) }

    /** The operation ending of a word (ektomia, tomia), if any. */
    fun finalOf(word: String): String? =
        finals.firstOrNull { (stem, _) -> ENDINGS.any { word.endsWith(stem + it) } }?.second?.form

    /** A compound split into known pieces that end in an operation. */
    fun segment(word: String): List<Part>? {
        if (word.length < 6 || !word.all(Char::isLetter)) return null
        for ((stem, form) in finals) for (ending in ENDINGS) {
            val tail = stem + ending
            if (!word.endsWith(tail) || word.length == tail.length) continue
            head(word.dropLast(tail.length), 0)?.let { return it + Part(form.words) }
        }
        return null
    }

    private fun head(text: String, depth: Int): List<Part>? {
        if (depth >= MAX_PARTS) return null
        for (link in LINKS) {
            if (!text.endsWith(link)) continue
            val body = text.dropLast(link.length)
            for (length in body.length downTo 2) {
                val part = Part((pieces[body.takeLast(length)] ?: continue).words)
                val rest = body.dropLast(length)
                if (rest.isEmpty()) return listOf(part)
                head(rest, depth + 1)?.let { return it + part }
            }
        }
        return null
    }

    /** The longest glossary term typed at `start`. */
    fun glossary(words: List<String>, start: Int): Meaning? {
        for (size in minOf(MAX_TERM_WORDS, words.size - start) downTo 1) {
            val typed = words.subList(start, start + size)
            val means = terms[typed.map(::fold)] ?: continue
            return Meaning(typed, tokens(means).map { Part(listOf(it)) })
        }
        return null
    }
}
