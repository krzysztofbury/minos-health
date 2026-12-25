package pl.minoshealth.reference

private const val CONTEXT = 'c'

/** What a search reached: a concept and the name that led to it. */
internal class Found(val ordinal: Int, val document: Int, val match: String)

/**
 * One release's names in memory, for the site's staged search.
 *
 * The site asks SQLite for each stage. On the phone those statements took nearly
 * all of every search, so the stages read these columns and keep the site's order.
 */
internal class Shelf(
    texts: String,
    private val kinds: String,
    private val documents: IntArray,
    private val places: IntArray,
    private val owners: Runs,
    private val words: Runs,
    private val lemmas: Runs,
    private val codes: Map<Int, String>,
    /** ICD-11 keeps its supplementary chapter behind everything else. */
    private val supplementary: Char?,
    /** How many JGP groups list each code today; commoner codes lead. */
    counts: Map<String, Int>,
) {
    private val names = Lines(texts)
    private val spellings by lazy(LazyThreadSafetyMode.NONE) { Lines(words.keys.joinToString("\n")) }
    private val order: LongArray
    private val coded = codes.entries.sortedWith(compareBy({ it.value }, { it.key }))

    /** Every word under its own spelling and its dictionary forms, without Polish letters. */
    private val folded by lazy(LazyThreadSafetyMode.NONE) {
        val found = ArrayList<Pair<String, Int>>(words.values.size)
        words.keys.forEachIndexed { at, word -> found += fold(word) to at }
        lemmas.keys.forEachIndexed { at, lemma -> fold(lemma).let { bare -> lemmas.each(at) { found += bare to it } } }
        found.sortedBy { it.first }
    }

    init {
        val sizes = listOf(kinds.length, documents.size, places.size, owners.size)
        if (sizes.any { it != names.size } || words.values.any { it !in documents.indices } || lemmas.values.any { it !in words.keys.indices } || owners.values.any { it < 0 }) {
            throw BundleException("damaged names")
        }
        order = LongArray((owners.values.maxOrNull() ?: -1) + 1)
        for (owner in owners.values) if (order[owner] == 0L) order[owner] = rank(owner, codes[owner], counts)
    }

    /** Later chapters, longer codes and codes fewer groups list come after; then the order of the dictionary. */
    private fun rank(owner: Int, code: String?, counts: Map<String, Int>): Long {
        val late = if (code != null && code[0] == supplementary) 1L else 0L
        val length = (code?.count { it != '.' } ?: 99).coerceAtMost(127).toLong()
        val rare = 0xFFFF - (code?.let(counts::get) ?: 0).coerceIn(0, 0xFFFF).toLong()
        return late shl LATE or (length shl 40) or (rare shl 24) or owner.toLong()
    }

    /** Codes that start with the typed one, the shortest first. */
    fun coded(key: String, limit: Int, excluded: Set<Int>): List<Found> {
        val start = coded.binarySearchBy(key) { it.value }.let { if (it < 0) -it - 1 else it }
        var first = start
        while (first > 0 && coded[first - 1].value == key) first--
        return coded.subList(first, coded.size).asSequence().takeWhile { it.value.startsWith(key) }
            .filter { it.key !in excluded }.map { rank(it.key, it.value, emptyMap()) }
            .sorted().take(limit).map { Found((it and OWNER).toInt(), 0, "prefix_tokens") }.toList()
    }

    fun code(key: String): List<Found> {
        val any = coded.binarySearchBy(key) { it.value }
        if (any < 0) return emptyList()
        var first = any
        while (first > 0 && coded[first - 1].value == key) first--
        return coded.subList(first, coded.size).takeWhile { it.value == key }.map { Found(it.key, 0, "exact_code") }
    }

    /** Names that are exactly this text. */
    fun exact(text: String, limit: Int, excluded: Set<Int>): List<Found> {
        val word = tokens(text).firstOrNull()?.let(words::find) ?: return emptyList()
        if (word < 0) return emptyList()
        val best = HashMap<Int, Int>()
        words.each(word) { name ->
            val place = places[name]
            if (kinds[name] != CONTEXT && place !in excluded && names.equal(name, text)) {
                best.merge(place, name) { left, right -> if (kinds[left] <= kinds[right]) left else right }
            }
        }
        return best.entries.sortedBy { it.key }.take(limit).map { Found(it.key, documents[it.value], "exact_description") }
    }

    /** Names with every typed word, a long one also unfinished. */
    fun prefixed(query: Query, limit: Int, excluded: Set<Int>): List<Found> = best(
        holding(query.tokens.distinct().map { token -> if (usesPrefix(token)) starting(token) else listOfNotNull(words.find(token).takeIf { it >= 0 }) }),
        limit, excluded, "prefix_tokens",
    ) { names.starts(it, query.effective) }

    /** Names with a form of every typed word. */
    fun inflected(query: Query, variants: List<List<String>>, limit: Int, excluded: Set<Int>): List<Found> = best(
        holding(variants.map(::formed)), limit, excluded, "morphology_tokens",
    ) { names.starts(it, query.effective) }

    private fun formed(variants: List<String>): List<Int> = variants.flatMap { lemma ->
        val key = lemmas.find(lemma)
        if (key < 0) emptyList() else ArrayList<Int>().also { found -> lemmas.each(key, found::add) }
    }

    /** Names that hold the text anywhere, a short word of it whole. */
    fun containing(query: Query, limit: Int, excluded: Set<Int>): List<Found> {
        // Why: a text can start and end inside a word, and what lies between is whole words, so the words alone rule out nearly every name.
        val typed = query.tokens
        val reached = holding(typed.mapIndexed { at, token ->
            when {
                !usesPrefix(token) || at in 1 until typed.lastIndex -> listOfNotNull(words.find(token).takeIf { it >= 0 })
                typed.size == 1 -> spellings.holding(token)
                at == 0 -> spellings.holding(token).filter { words.keys[it].endsWith(token) }
                else -> starting(token)
            }
        })
        val held = reached.filter { names.holds(it, query.effective) }.toIntArray()
        return best(held, limit, excluded, "substring") { names.starts(it, query.effective) }
    }

    /** Names with every typed word or its form once Polish letters are read as plain ones. */
    fun folded(query: Query, variants: (String) -> List<String>, limit: Int, excluded: Set<Int>): List<Found> {
        val text = fold(query.effective)
        return best(
            holding(query.tokens.map { token ->
                val bare = fold(token)
                (listOf(token) + variants(token)).mapTo(LinkedHashSet(), ::fold).flatMap { spelled(it, usesPrefix(token) && it == bare) }
            }),
            limit, excluded, "folded_tokens",
        ) { names.startsFolded(it, text) }
    }

    private fun starting(token: String): List<Int> {
        val start = words.find(token).let { if (it < 0) -it - 1 else it }
        var end = start
        while (end < words.keys.size && words.keys[end].startsWith(token)) end++
        return (start until end).toList()
    }

    private fun spelled(bare: String, prefix: Boolean): List<Int> {
        var first = folded.binarySearchBy(bare) { it.first }.let { if (it < 0) -it - 1 else it }
        while (first > 0 && folded[first - 1].first == bare) first--
        val found = ArrayList<Int>()
        while (first < folded.size && (folded[first].first == bare || (prefix && folded[first].first.startsWith(bare)))) found += folded[first++].second
        return found
    }

    /** Names that hold one word of every group. */
    private fun holding(groups: List<List<Int>>): IntArray {
        if (groups.isEmpty() || groups.any(List<Int>::isEmpty)) return IntArray(0)
        val reached = ByteArray(documents.size)
        groups.sortedBy { group -> group.sumOf(words::size) }.forEachIndexed { at, group ->
            for (word in group) words.each(word) { if (reached[it].toInt() == at) reached[it] = (at + 1).toByte() }
        }
        val all = groups.size
        var count = 0
        for (state in reached) if (state.toInt() == all) count++
        val found = IntArray(count)
        count = 0
        for (name in reached.indices) if (reached[name].toInt() == all) found[count++] = name
        return found
    }

    /** Each concept once, by its best name, in the site's order. */
    private inline fun best(reached: IntArray, limit: Int, excluded: Set<Int>, match: String, leads: (Int) -> Boolean): List<Found> {
        if (reached.isEmpty()) return emptyList()
        val chosen = HashMap<Int, Int>()
        val grade = { name: Int, starts: Boolean -> (if (kinds[name] == CONTEXT) 2 else 0) + (if (starts) 0 else 1) }
        val grades = ByteArray(reached.size)
        reached.forEachIndexed { at, name -> grades[at] = grade(name, leads(name)).toByte() }
        for (at in reached.indices) owners.each(reached[at]) { owner ->
            // Why: names are stored by place and kind, so the first of equals is the site's choice.
            chosen[owner].let { if (it == null || grades[at] < grades[it]) chosen[owner] = at }
        }
        val keys = LongArray(chosen.size)
        var count = 0
        for ((owner, at) in chosen) if (owner !in excluded) {
            val key = order[owner]
            keys[count++] = (key and LATE_BIT) or (grades[at].toLong() shl GRADE) or (key and LATE_BIT.inv())
        }
        java.util.Arrays.sort(keys, 0, count)
        return List(minOf(count, limit)) { at ->
            val owner = (keys[at] and OWNER).toInt()
            Found(owner, documents[reached[chosen.getValue(owner)]], match)
        }
    }

    companion object {
        private const val LATE = 52
        private const val LATE_BIT = 1L shl LATE
        private const val GRADE = 48
        private const val OWNER = 0xFFFFFFL

        fun load(words: Database, release: String, codes: Map<Int, String>, supplementary: Char?, counts: Map<String, Int>): Shelf = words.rows(
            """SELECT texts, kinds, documents, places, owner_starts, owners, words, word_starts, postings,
                lemmas, lemma_starts, lemma_words FROM shelf WHERE release_id=:release""",
            "release" to release,
        ) { row ->
            val runs = { keys: Int -> Runs(lines(row.getText(keys)), integers(row.getBlob(keys + 1)), integers(row.getBlob(keys + 2))) }
            val starts = integers(row.getBlob(4))
            Shelf(
                row.getText(0), row.getText(1), integers(row.getBlob(2)), integers(row.getBlob(3)),
                Runs(emptyArray(), starts, integers(row.getBlob(5))), runs(6), runs(9), codes, supplementary, counts,
            )
        }.singleOrNull() ?: throw BundleException("names are missing")
    }
}

/** Lines of one text, compared in place: one long string costs far less than thousands of short ones. */
internal class Lines(private val text: String) {
    private val starts: IntArray

    init {
        var count = 0
        for (letter in text) if (letter == '\n') count++
        val found = IntArray(if (text.isEmpty()) 1 else count + 2)
        if (text.isNotEmpty()) {
            var at = 1
            for (position in text.indices) if (text[position] == '\n') found[at++] = position + 1
            found[at] = text.length + 1
        }
        starts = found
    }

    val size: Int get() = starts.size - 1

    private fun length(line: Int) = starts[line + 1] - starts[line] - 1

    fun equal(line: Int, other: String) = length(line) == other.length && text.startsWith(other, starts[line])

    fun starts(line: Int, other: String) = length(line) >= other.length && text.startsWith(other, starts[line])

    fun startsFolded(line: Int, other: String) =
        length(line) >= other.length && fold(text.substring(starts[line], starts[line] + other.length)) == other

    /** Every line with [other] in it, in one pass over the whole text. */
    fun holding(other: String): List<Int> {
        val found = ArrayList<Int>()
        var at = text.indexOf(other)
        while (at >= 0) {
            val line = starts.binarySearch(at).let { if (it < 0) -it - 2 else it }
            found += line
            at = text.indexOf(other, starts[line + 1])
        }
        return found
    }

    fun holds(line: Int, other: String): Boolean {
        for (at in starts[line]..starts[line + 1] - 1 - other.length) if (text.startsWith(other, at)) return true
        return false
    }
}
