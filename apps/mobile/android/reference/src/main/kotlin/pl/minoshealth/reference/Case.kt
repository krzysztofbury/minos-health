package pl.minoshealth.reference

import java.time.LocalDate

enum class Hospitalization { STANDARD, PLANNED, ONE_DAY }

data class Performed(val code: String, val on: LocalDate? = null)

/**
 * What the app reports about one hospitalization: a single ward for the whole stay and no
 * separately settled products. The site's engine also takes several wards and products; this one
 * refuses to be asked about them, because the type cannot say it.
 */
data class Case(
    val admitted: LocalDate,
    val discharged: LocalDate,
    val hospitalization: Hospitalization,
    val years: Int,
    val department: String,
    val principal: String,
    val secondary: List<String> = emptyList(),
    val procedures: List<Performed> = emptyList(),
    val dischargeMode: Int? = null,
    val declared: Set<String> = emptySet(),
) {
    internal val sameDay: Boolean get() = admitted == discharged

    init {
        val days = admitted..discharged
        val codes = secondary + principal + procedures.map(Performed::code)
        val valid = discharged >= admitted && years in 0..200 && DEPARTMENT.matches(department) &&
            codes.all(CODE::matches) && procedures.all { it.on == null || it.on in days } &&
            (dischargeMode == null || dischargeMode in 1..99) && secondary.size <= 100 && procedures.size <= 1000
        if (!valid) throw CaseRefused()
    }

    private companion object {
        val CODE = Regex("[A-Z0-9][A-Z0-9.\\-]{0,15}")
        val DEPARTMENT = Regex("[0-9]{4}")
    }
}

/** The reported facts are not a hospitalization the engine can read; carries no value of the case. */
class CaseRefused : IllegalArgumentException("invalid case")

/** This bundle cannot group on that day: no act, no algorithm, or one this engine does not implement. */
class GroupingUnavailable(reason: String) : Exception(reason)

enum class Verdict { MET, NOT_MET, UNDETERMINED }

enum class Status { VALID, INVALID, UNDETERMINED }

/** Whether the catalog row of a group marks a scope of the reported ward; a warning, never a verdict. */
enum class WardListing { LISTED, NOT_LISTED, UNKNOWN }

enum class Role { PRINCIPAL, SECONDARY, ANY }

enum class Comparison(val sign: String) {
    LT("<"), LE("≤"), GT(">"), GE("≥");

    internal fun holds(value: Int, threshold: Int): Boolean = when (this) {
        LT -> value < threshold
        LE -> value <= threshold
        GT -> value > threshold
        GE -> value >= threshold
    }
}

data class Bound(val comparison: Comparison, val days: Int)

/** One condition of a group as the regulation states it. */
sealed interface Rule {
    data class Diagnosis(internal val selector: Int, val role: Role) : Rule
    data class Procedure(internal val selector: Int) : Rule
    data class Count(internal val selector: Int, val required: Int, internal val repeats: Boolean, internal val scoped: Boolean) : Rule
    data class Age(val comparison: Comparison, val threshold: Int, val inYears: Boolean) : Rule
    data class Duration(val bounds: List<Bound>) : Rule
    data class Discharge(val modes: List<Int>) : Rule
    data class All(val children: List<Int>) : Rule
    data class Any(val children: List<Int>) : Rule

    /** Kept as an open question: the text has no reviewed reading, or this engine no executable one. */
    data class Unread(val kind: String?) : Rule
}

/** Where a condition's codes come from. */
data class Source(val lists: List<String>, val codes: List<String>, val families: List<String>)

data class Checked(
    val node: Int,
    val verdict: Verdict,
    val reason: String,
    val rule: Rule,
    val matched: List<String>,
    /** The one number the condition was compared with; null inside means the case does not say. */
    val observed: Observed?,
    val source: Source?,
)

data class Observed(val value: Int?)

data class BasePoints(
    val reason: String,
    val measure: String? = null,
    val base: Long? = null,
    val extra: Long = 0,
    val standard: Long? = null,
) {
    /** Hundredths of a point. */
    val total: Long? get() = base?.plus(extra)
}

enum class Outcome { APPLIED, POSSIBLE, REJECTED }

data class Modifier(val symbol: String, val citation: String, val outcome: Outcome, val wouldAdd: Long?)

data class FinalPoints(val total: Long?, val modifiers: List<Modifier>, val notes: List<String>)

data class Judged(
    val catalog: String,
    val code: String,
    val title: String,
    val product: String?,
    val row: Int?,
    val status: Status,
    val conditions: Verdict,
    val reasons: List<String>,
    val roots: List<Int>,
    val trace: List<Checked>,
    val base: BasePoints,
    /** Null when no reviewed modifiers govern the day; base points are never shown as final. */
    val final: FinalPoints?,
    val ward: WardListing = WardListing.UNKNOWN,
) {
    val total: Long? get() = if (final != null) final.total else base.total
}

enum class Fact { YEARS, DAYS, DISCHARGE_MODE }

/** One reported fact that, if it were recorded wrongly by one, would decide the group. */
data class NearMiss(val catalog: String, val group: String, val node: Int, val fact: Fact)

data class Grouping(
    val day: LocalDate,
    val groups: List<Judged>,
    /** The groups whose conditions are met, highest points first. */
    val ranking: List<Judged>,
    val nearMisses: List<NearMiss>,
    /** False when no reviewed modifiers govern the day, so every value is a base value. */
    val tariffBound: Boolean,
)
