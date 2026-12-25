package pl.minoshealth.reference

import java.text.Normalizer
import java.util.Locale

/** The typed text cannot be searched: empty, too long, or without a word. */
class QueryRefused : Exception()

/** A query reaches more of the bundle than one search may read. */
internal class LimitReached : java.io.IOException()

internal const val MAX_WORD = 64
private const val MAX_QUERY = 256
private const val MAX_QUERY_WORDS = 16
private const val FROM = "ąćęłńóśźż"
private const val TO = "acelnoszz"
internal const val LETTER = "[\\p{L}\\p{N}_]"
private val TOKEN = Regex("[\\p{L}\\p{N}]+")
private val SPACE = Regex("[\\s\\p{Z}\\u0085]+")
private val CODE = Regex("(?=.*[0-9])[a-z0-9]+(?:[.-][a-z0-9]+)*\\.?")
private val WRAPPER = Regex(
    "^(?:pokaż|pokaz|wyświetl|wyswietl)(?: mi)? (?:możliwe |mozliwe )?kody(?: icd-10)? (?:dla|dotyczące)\\s+",
)
private val LITERAL = setOf("bez", "nie", "z", "typ", "without", "with", "not", "type")

internal fun normalize(text: String): String =
    Normalizer.normalize(text, Normalizer.Form.NFC).lowercase(Locale.ROOT)
        .replace("ß", "ss").replace('ſ', 's').replace('ς', 'σ')
        .split(SPACE).filter { it.isNotEmpty() }.joinToString(" ")

internal fun tokens(text: String): List<String> = TOKEN.findAll(text).map { it.value }.toList()

internal fun fold(text: String): String {
    if (text.none { it in FROM }) return text
    return String(CharArray(text.length) { at -> FROM.indexOf(text[at]).let { if (it < 0) text[at] else TO[it] } })
}

internal fun hasDigit(text: String): Boolean = text.any(Char::isDigit)
internal fun isNumber(text: String): Boolean = text.isNotEmpty() && text.all(Char::isDigit)
internal fun isLiteral(token: String): Boolean = token.length < 4 || token in LITERAL || hasDigit(token)
internal fun usesPrefix(token: String): Boolean = token.length >= 4 && !hasDigit(token)
internal fun upperBound(token: String): String = token.dropLast(1) + (token.last() + 1)

internal class Query(
    val literal: String,
    val effective: String,
    val tokens: List<String>,
) {
    val codeKey: String = effective.uppercase(Locale.ROOT)
    val isCode: Boolean = CODE.matches(effective)

    /** No Polish letter was typed, so names are also read without them. */
    val bare: Boolean = fold(effective) == effective
    private val prefixes = tokens.filterTo(HashSet(), ::usesPrefix)

    /** A long word may still go on. */
    fun unfinished(token: String): Boolean = token in prefixes

    companion object {
        fun of(text: String): Query {
            val length = text.codePointCount(0, text.length)
            if (length !in 1..MAX_QUERY || text.codePoints().anyMatch(::unprintable)) throw QueryRefused()
            val literal = normalize(text)
            val effective = WRAPPER.replaceFirst(literal, "")
            val words = tokens(effective)
            if (words.size !in 1..MAX_QUERY_WORDS || words.any { it.length > MAX_WORD }) throw QueryRefused()
            return Query(literal, effective, words)
        }

        private fun unprintable(point: Int): Boolean = when (Character.getType(point).toByte()) {
            Character.CONTROL, Character.FORMAT, Character.SURROGATE, Character.PRIVATE_USE, Character.UNASSIGNED -> true
            else -> false
        }
    }
}

/** Source text on one line, without the workbook's line breaks and double spaces. */
internal fun String.squeezed(): String = replace(SPACE, " ").trim()
