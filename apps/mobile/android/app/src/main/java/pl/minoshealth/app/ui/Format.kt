package pl.minoshealth.app.ui

import java.time.LocalDate
import java.time.format.DateTimeFormatter
import pl.minoshealth.reference.Value

private const val NBSP = '\u00a0'
private val POLISH_DATE = DateTimeFormatter.ofPattern("dd.MM.yyyy")

fun grouped(whole: Long): String = whole.toString().reversed().chunked(3).joinToString(NBSP.toString()).reversed()

/** Exact hundredths, as on the website: 3 340 pkt, 3 431,50 pkt. */
fun points(hundredths: Long?): String {
    if (hundredths == null) return "nieustalone"
    val size = Math.abs(hundredths)
    val whole = grouped(size / 100)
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

/** A source's own ISO date or month in Polish order; anything else stays as the source has it. */
fun polishText(text: String): String = text.split('-').let { parts ->
    if (parts.size in 2..3 && parts[0].length == 4 && parts.all { part -> part.all(Char::isDigit) }) parts.reversed().joinToString(".") else text
}

private const val MEASURE_DAYS = "dni w ryczałcie"
const val HOSPITALIZATION = "hospitalization"

/** Short names of the catalog's value columns, in the order of the source. */
val MEASURES = mapOf(
    HOSPITALIZATION to "hospitalizacja",
    "planned_hospitalization" to "hospitalizacja planowa",
    "one_day_treatment" to "leczenie jednego dnia",
    "same_day_discharge" to "przyjęcie i wypis tego samego dnia",
    "one_day_stay" to "pobyt 1-dniowy",
    "two_day_stay" to "pobyt 2-dniowy",
    "day_stay_under_12_hours" to "pobyt dzienny do 12 godzin",
    "financed_stay" to MEASURE_DAYS,
    "financed_stay_excluding_day_stay" to "$MEASURE_DAYS (bez pobytu dziennego)",
    "extra_stay_day" to "osobodzień ponad ryczałt",
    "extra_stay_day_excluding_day_stay" to "osobodzień ponad ryczałt (bez pobytu dziennego)",
)

fun value(value: Value): String = if (value.days) "${value.amount} " + plural(value.amount.toInt(), "dzień", "dni", "dni") else points(value.amount)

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
