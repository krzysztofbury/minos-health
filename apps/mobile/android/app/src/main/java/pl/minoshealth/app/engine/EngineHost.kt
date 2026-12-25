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
    private var ready: State.Ready? = null

    /** Activate a pending bundle, if any, and open the active one. */
    fun start() {
        mutable.value = State.Starting
        scope.launch(lane) { restart() }
    }

    /** Like [start], unless a result is [held]. */
    fun switchOn(held: () -> Boolean) {
        scope.launch(lane) {
            // Why: asked on the lane, since the app may come back on screen while this waits for its turn.
            if (!held()) restart()
        }
    }

    /** Let go of the bundle, as the end of the process would. */
    fun close() {
        scope.launch(lane) { release() }
    }

    private fun release() {
        ready = null
        reference?.close()
        reference = null
    }

    private fun restart() {
        val present = ready
        if (present != null && store.pending() == null) {
            mutable.value = present
            return
        }
        release()
        mutable.value = State.Starting
        val found = try {
            store.undisturbed(::settle)
        } catch (error: IOException) {
            android.util.Log.e("minos", "the data could not be chosen: " + error.javaClass.simpleName)
            State.Failed
        }
        changed()
        ready = found as? State.Ready
        mutable.value = found
        // Why: the first case would otherwise wait while the day's rules are read.
        reference?.runCatching { prepare(today()) }
    }

    private fun settle(): State {
        var installed = try {
            store.activatePending()
        } catch (error: IOException) {
            // Why: without room to note the switch, the present data go on.
            store.active()
        } ?: return State.NoData
        while (true) {
            val id = installed.release.datasetId
            val opened = if (store.mayOpen(id)) open(installed) else null
            if (opened != null) {
                store.opened(id)
                reference = opened
                return State.Ready(id, opened.invented)
            }
            installed = store.rollBack() ?: return State.Failed
        }
    }

    // Why: whatever a bundle makes the engine throw, the phone needs the previous one, not a crash at every start.
    @Suppress("TooGenericExceptionCaught")
    private fun open(installed: DatasetStore.Installed): Reference? {
        var opened: Reference? = null
        return try {
            val day: LocalDate = today()
            opened = Reference(installed.directory)
            opened.open(day)
            for (system in listOf("icd10-pl", "icd9-pl")) opened.edition(system, day)?.let { opened.search(system, it.id, "zapalenie", 1, day) }
            opened.groups("zapalenie", 1, day)
            opened
        } catch (error: Exception) {
            // Why: a message may carry paths; its class is enough to tell an altered bundle from a bug.
            android.util.Log.e("minos", "a bundle was refused: " + error.javaClass.simpleName)
            opened?.close()
            null
        }
    }

    /** Reads the bundle off the main thread. */
    suspend fun <T> ask(read: (Reference) -> T): T = withContext(lane) {
        read(reference ?: throw IOException("no bundle is open"))
    }
}
