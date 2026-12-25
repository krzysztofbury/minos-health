package pl.minoshealth.reference

/**
 * Every word the bundle's dictionaries and catalogs hold; a port of the site's `store/known_words.py`.
 * The start of a word another dictionary has ("kolono" for "kolonoskopia") is not a misspelling.
 */
internal class KnownWords(words: Collection<String>) {
    private val spelled = words.joinToString("") { "\n$it" }
    private val bare = fold(spelled)

    /** Words stripped of Polish letters hold none, so a typed one has to match as it is. */
    fun begins(token: String): Boolean = "\n$token".let { it in spelled || it in bare }

    companion object {
        fun load(database: Database): KnownWords = KnownWords(
            database.rows("SELECT words FROM name_index WHERE language='pl'") { lines(it.getBlob(0).decodeToString()) }
                .flatMapTo(HashSet()) { it.asIterable() },
        )
    }
}
