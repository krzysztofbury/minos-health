package pl.minoshealth.app.ui

import java.time.LocalDate
import java.time.format.DateTimeFormatter

private const val NBSP = '\u00a0'
private val POLISH_DATE = DateTimeFormatter.ofPattern("dd.MM.yyyy")

/** Exact hundredths, as on the website: 3 340 pkt, 3 431,50 pkt. */
fun points(hundredths: Long?): String {
    if (hundredths == null) return "nieustalone"
    val size = Math.abs(hundredths)
    val whole = (size / 100).toString().reversed().chunked(3).joinToString(NBSP.toString()).reversed()
    val fraction = size % 100
    val decimals = if (fraction == 0L) "" else "," + fraction.toString().padStart(2, '0')
    return (if (hundredths < 0) "-" else "") + whole + decimals + NBSP + "pkt"
}

/** 1 grupa, 22 grupy, 25 grup. */
fun plural(count: Int, one: String, few: String, many: String): String = when {
    count == 1 -> one
    count % 10 in 2..4 && count % 100 !in 12..14 -> few
    else -> many
}

fun polish(date: LocalDate): String = date.format(POLISH_DATE)

/** A code is specific from its second character; two letters of a word match too much. */
fun searchable(query: String): Boolean {
    val text = query.trim()
    return text.length >= if (Regex("^[A-Za-z]?\\d.*").matches(text)) 2 else 3
}

private const val FOLDED_FROM = "ąćęłńóśźż"
private const val FOLDED_TO = "acelnoszz"

fun fold(text: String): String = text.lowercase().map { character ->
    val at = FOLDED_FROM.indexOf(character)
    if (at < 0) character else FOLDED_TO[at]
}.joinToString("")
