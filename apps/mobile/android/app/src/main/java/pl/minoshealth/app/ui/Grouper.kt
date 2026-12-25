package pl.minoshealth.app.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.io.IOException
import java.time.LocalDate
import java.time.temporal.ChronoUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.reference.CaseRefused
import pl.minoshealth.reference.Grouping
import pl.minoshealth.reference.GroupingUnavailable
import pl.minoshealth.reference.Hospitalization
import pl.minoshealth.reference.Performed
import pl.minoshealth.reference.Ward
import pl.minoshealth.reference.Case as Reported

data class Coded(val code: String, val label: String, val performedOn: LocalDate? = null)
data class Named(val code: Int, val name: String)

enum class Mode(val reported: Hospitalization, val label: String) {
    HOSPITALIZATION(Hospitalization.STANDARD, "Hospitalizacja"),
    PLANNED(Hospitalization.PLANNED, "Planowa"),
    ONE_DAY(Hospitalization.ONE_DAY, "Jednego dnia"),
}

data class Case(
    val admitted: LocalDate? = null,
    val discharged: LocalDate? = null,
    val age: String = "",
    val mode: Mode = Mode.HOSPITALIZATION,
    val principal: Coded? = null,
    val secondary: List<Coded> = emptyList(),
    val procedures: List<Coded> = emptyList(),
    val ward: Ward? = null,
    val dischargeMode: Named? = null,
    val declared: Set<String> = emptySet(),
) {
    /** Names of the facts a result still needs, in form order. */
    fun missing(): List<String> = buildList {
        if (principal == null) add("rozpoznanie zasadnicze")
        if (admitted == null) add("data przyjęcia")
        if (discharged == null) add("data wypisu")
        if (admitted != null && discharged != null && discharged < admitted) add("wypis nie wcześniejszy niż przyjęcie")
        if (age.toIntOrNull()?.let { it in 0..200 } != true) add("wiek")
        if (ward == null) add("oddział")
        if (procedures.any { it.performedOn != null && !within(it.performedOn) }) add("data procedury w czasie pobytu")
    }

    private fun within(date: LocalDate) = (admitted == null || date >= admitted) && (discharged == null || date <= discharged)

    val days: Long? get() =
        if (admitted != null && discharged != null && discharged >= admitted) ChronoUnit.DAYS.between(admitted, discharged) else null

    /** The facts for the engine: codes, dates and numbers, never a label. */
    fun reported() = Reported(
        admitted = checkNotNull(admitted),
        discharged = checkNotNull(discharged),
        hospitalization = mode.reported,
        years = age.toInt(),
        department = checkNotNull(ward).code,
        principal = checkNotNull(principal).code,
        secondary = secondary.map(Coded::code),
        procedures = procedures.map { Performed(it.code, it.performedOn) },
        dischargeMode = dischargeMode?.code,
        declared = declared,
    )
}

sealed interface Answer {
    data object Waiting : Answer
    data object Working : Answer
    data class Failed(val message: String) : Answer
    data class Ready(val grouping: Grouping) : Answer
}

/** One case in memory. Nothing about it is written to storage or a log. */
class GrouperModel(private val engine: EngineHost, private val scope: CoroutineScope) {
    var case by mutableStateOf(Case())
        private set
    var answer by mutableStateOf<Answer>(Answer.Waiting)
        private set
    var wards by mutableStateOf<List<Ward>>(emptyList())
        private set
    var dischargeModes by mutableStateOf<List<Named>>(emptyList())
        private set
    private var running: Job? = null

    fun change(next: Case) {
        // Why: a confirmed modifier belongs to the facts it was confirmed for.
        case = if (next.copy(declared = case.declared) == case) next else next.copy(declared = emptySet())
        cleared = null
        evaluate()
    }

    /** The case cleared last, until another is begun: one tap must not cost the whole entry. */
    var cleared by mutableStateOf<Case?>(null)
        private set

    fun clear() {
        val gone = case
        change(Case())
        cleared = gone
    }

    fun restore() {
        cleared?.let(::change)
    }

    /** Adds a code found elsewhere: a procedure, or a diagnosis that is principal while none is. */
    fun take(source: Source, coded: Coded) = change(
        when {
            source == Source.ICD9 -> case.copy(procedures = case.procedures + coded)
            case.principal == null || case.principal?.code == coded.code -> case.copy(principal = coded)
            else -> case.copy(secondary = (case.secondary + coded).distinctBy(Coded::code))
        },
    )

    /** The old result leaves the screen at once: it must never sit beside different facts. */
    fun evaluate() {
        running?.cancel()
        if (case.missing().isNotEmpty()) {
            answer = Answer.Waiting
            return
        }
        answer = Answer.Working
        val asked = case
        running = scope.launch {
            delay(SETTLE_MS)
            val outcome = try {
                Answer.Ready(engine.ask { it.group(asked.reported()) })
            } catch (error: CaseRefused) {
                Answer.Failed("Gruper nie przyjął danych przypadku. Sprawdź daty, oddział i kody.")
            } catch (error: GroupingUnavailable) {
                Answer.Failed("Dane w telefonie nie mają reguł grupowania dla dnia wypisu. To nie oznacza braku grupy.")
            } catch (error: IOException) {
                Answer.Failed("Nie udało się ocenić przypadku. To nie oznacza braku grupy.")
            }
            if (asked == case) answer = outcome
        }
    }

    fun loadDictionaries() {
        scope.launch {
            try {
                val (offered, modes) = engine.ask { it.wards to it.dischargeModes }
                wards = offered
                dischargeModes = modes.map { (code, name) -> Named(code, name) }
            } catch (error: IOException) {
                wards = emptyList()
            }
        }
    }

    private companion object {
        const val SETTLE_MS = 80L
    }
}
