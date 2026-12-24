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
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.app.engine.LookupFailed

data class Coded(val code: String, val label: String, val performedOn: LocalDate? = null)
data class Ward(val code: String, val name: String, val official: String)
data class Named(val code: Int, val name: String)

enum class Mode(val wire: String, val label: String) {
    HOSPITALIZATION("hospitalization", "Hospitalizacja"),
    PLANNED("planned", "Planowa"),
    ONE_DAY("one_day", "Jednego dnia"),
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

    fun payload(): JSONObject {
        val start = checkNotNull(admitted).toString()
        val end = checkNotNull(discharged)
        val encounter = JSONObject()
            .put("admitted_on", start)
            .put("discharged_on", end.toString())
            .put("age_completed_years", age.toInt())
            .put("hospitalization_type", mode.wire)
            .put("principal_diagnosis", diagnosis(checkNotNull(principal)))
            .put("secondary_diagnoses", JSONArray(secondary.map(::diagnosis)))
            .put("procedures", JSONArray(procedures.map(::procedure)))
            .put(
                "stays",
                JSONArray().put(
                    JSONObject().put("identifier", STAY).put("department", checkNotNull(ward).code)
                        .put("admitted_on", start).put("discharged_on", end.toString()),
                ),
            )
            .put("product_reporting", "complete")
            .put("settlement_products", JSONArray())
        dischargeMode?.let { encounter.put("discharge_mode", it.code) }
        return JSONObject()
            .put("schema_version", 1)
            .put("encounter", encounter)
            .put("service_date", end.toString())
            .put("reporting_month", end.withDayOfMonth(1).toString())
            .put("declared_modifiers", JSONArray(declared.sorted()))
    }

    private fun diagnosis(item: Coded) = JSONObject().put("code", item.code).put("hospitalization_level", true)

    private fun procedure(item: Coded): JSONObject {
        val fact = JSONObject().put("code", item.code).put("stay_id", STAY)
        item.performedOn?.let { fact.put("performed_on", it.toString()) }
        return fact
    }

    private companion object {
        const val STAY = "oddzial-1"
    }
}

sealed interface Verdict {
    data object Waiting : Verdict
    data object Working : Verdict
    data class Failed(val message: String) : Verdict
    data class Ready(val answer: JSONObject) : Verdict
}

/** One case in memory. Nothing about it is written to storage or a log. */
class GrouperModel(private val engine: EngineHost, private val scope: CoroutineScope) {
    var case by mutableStateOf(Case())
        private set
    var verdict by mutableStateOf<Verdict>(Verdict.Waiting)
        private set
    var wards by mutableStateOf<List<Ward>>(emptyList())
        private set
    var dischargeModes by mutableStateOf<List<Named>>(emptyList())
        private set
    private var running: Job? = null

    fun change(next: Case) {
        // Why: a confirmed modifier belongs to the facts it was confirmed for.
        case = if (next.copy(declared = case.declared) == case) next else next.copy(declared = emptySet())
        evaluate()
    }

    fun clear() = change(Case())

    /** The old result leaves the screen at once: it must never sit beside different facts. */
    fun evaluate() {
        running?.cancel()
        if (case.missing().isNotEmpty()) {
            verdict = Verdict.Waiting
            return
        }
        verdict = Verdict.Working
        val asked = case
        running = scope.launch {
            delay(SETTLE_MS)
            val outcome = try {
                Verdict.Ready(engine.json("POST", "/api/v1/group", asked.payload()))
            } catch (error: LookupFailed) {
                Verdict.Failed(
                    if (error.code == "invalid_request") "Gruper nie przyjął danych przypadku. Sprawdź daty, oddział i kody."
                    else "Nie udało się ocenić przypadku. To nie oznacza braku grupy.",
                )
            } catch (error: IOException) {
                Verdict.Failed("Nie udało się ocenić przypadku. To nie oznacza braku grupy.")
            }
            if (asked == case) verdict = outcome
        }
    }

    fun loadDictionaries() {
        scope.launch {
            try {
                val data = engine.json("GET", "/api/v1/grouping/dictionaries")
                val official = data.getJSONObject("specialties").getJSONArray("entries").objects()
                val names = official.associate { it.getString("code") to it.getString("name") }
                val everyday = data.optJSONArray("wards")?.objects().orEmpty().mapNotNull { ward ->
                    val code = ward.getString("specialty")
                    names[code]?.let { Ward(code, ward.getString("name"), it) }
                }
                // Why: as on the website, hospital wards come before clinics and listed codes before derived ones.
                val ranked = official.sortedBy {
                    (if (it.getString("section").startsWith("Oddziały szpitalne")) 0 else 2) + (if (it.getBoolean("derived")) 1 else 0)
                }
                wards = everyday + ranked.map { Ward(it.getString("code"), it.getString("name"), it.getString("name")) }
                dischargeModes = data.getJSONObject("discharge_modes").getJSONArray("entries").objects()
                    .map { Named(it.getInt("code"), it.getString("name")) }
            } catch (error: LookupFailed) {
                wards = emptyList()
            } catch (error: IOException) {
                wards = emptyList()
            } catch (error: JSONException) {
                wards = emptyList()
            }
        }
    }

    private companion object {
        const val SETTLE_MS = 250L
    }
}
