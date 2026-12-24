package pl.minoshealth.app.engine

import java.io.IOException
import java.time.LocalDate
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import pl.minoshealth.app.data.DatasetStore
import pl.minoshealth.app.ui.today
import pl.minoshealth.reference.Reference

/** The active bundle, held open for the process and read on one thread. */
class EngineHost(private val store: DatasetStore, private val scope: CoroutineScope, private val changed: () -> Unit) {
    sealed interface State {
        data object NoData : State
        data object Starting : State
        data class Ready(val datasetId: String, val invented: Boolean) : State
        data object Failed : State
    }

    private val mutable = MutableStateFlow<State>(State.Starting)
    val state: StateFlow<State> = mutable.asStateFlow()

    // Why: a bundle is read by one thread at a time, and a queued lookup whose query changed is dropped unstarted.
    private val lane = Dispatchers.IO.limitedParallelism(1)

    // Why: only the lane reads or replaces it, so no lookup meets a closed bundle.
    private var reference: Reference? = null

    /** Activate a pending bundle, if any, and open the active one. */
    fun start() {
        mutable.value = State.Starting
        scope.launch(lane) {
            reference?.close()
            reference = null
            var installed = store.activatePending()
            while (installed != null) {
                reference = open(installed)
                if (reference != null) break
                installed = store.rollBack()
                if (installed == null) {
                    mutable.value = State.Failed
                    changed()
                    return@launch
                }
            }
            changed()
            mutable.value = installed?.let { State.Ready(it.release.datasetId, reference?.invented == true) } ?: State.NoData
            // Why: the first case would otherwise wait while the day's rules are read.
            reference?.runCatching { prepare(today()) }
        }
    }

    private fun open(installed: DatasetStore.Installed): Reference? {
        val opened = try {
            Reference(installed.directory)
        } catch (error: IOException) {
            // Why: a message may carry paths; its class is enough to tell an altered bundle from a bug.
            android.util.Log.e("minos", "a bundle was refused: " + error.javaClass.simpleName)
            return null
        }
        return try {
            val day: LocalDate = today()
            for (system in listOf("icd10-pl", "icd9-pl")) opened.edition(system, day)?.let { opened.search(system, it.id, "zapalenie", 1, day) }
            opened.groups("zapalenie", 1, day)
            opened
        } catch (error: IOException) {
            android.util.Log.e("minos", "a bundle could not be read: " + error.javaClass.simpleName)
            opened.close()
            null
        }
    }

    /** Reads the bundle off the main thread. */
    suspend fun <T> ask(read: (Reference) -> T): T = withContext(lane) {
        read(reference ?: throw IOException("no bundle is open"))
    }
}
