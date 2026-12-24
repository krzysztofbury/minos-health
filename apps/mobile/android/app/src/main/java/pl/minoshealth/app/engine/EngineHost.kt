package pl.minoshealth.app.engine

import android.content.Context
import android.os.SystemClock
import com.chaquo.python.PyException
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.IOException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import pl.minoshealth.app.data.DatasetStore

class Answer(val status: Int, val contentType: String, val location: String, val body: ByteArray)

class LookupFailed(val code: String) : Exception(code)

/** The canonical Python engine, holding the active bundle open for the process. */
class EngineHost(
    private val context: Context,
    private val store: DatasetStore,
    private val scope: CoroutineScope,
    private val changed: () -> Unit,
) {
    sealed interface State {
        data object NoData : State
        data object Starting : State
        data class Ready(val datasetId: String) : State
        data object Failed : State
    }

    private val mutable = MutableStateFlow<State>(State.Starting)
    val state: StateFlow<State> = mutable.asStateFlow()
    val timings = Timings()
    private val switching = Mutex()
    // Why: Python runs one lookup at a time anyway, and a queued one whose query changed is dropped unstarted.
    private val lane = Dispatchers.IO.limitedParallelism(1)

    @Volatile
    private var engine: PyObject? = null

    /** Activate a pending bundle, if any, and open the active one. */
    fun start() {
        scope.launch(Dispatchers.IO) {
            switching.withLock {
                mutable.value = State.Starting
                val old = engine
                engine = null
                old?.runCatching { callAttr("close") }
                var installed = store.activatePending()
                while (installed != null) {
                    val opened = open(installed)
                    if (opened != null) {
                        engine = opened
                        break
                    }
                    installed = store.rollBack()
                    if (installed == null) {
                        mutable.value = State.Failed
                        changed()
                        return@withLock
                    }
                }
                changed()
                mutable.value = installed?.let { State.Ready(it.release.datasetId) } ?: State.NoData
            }
        }
    }

    private fun open(installed: DatasetStore.Installed): PyObject? = try {
        val begun = SystemClock.elapsedRealtime()
        if (!Python.isStarted()) Python.start(AndroidPlatform(context))
        Python.getInstance().getModule("minos_mobile.host").callAttr("open_engine", installed.directory.path)
            .also { timings.add("Start silnika", SystemClock.elapsedRealtime() - begun) }
    } catch (error: PyException) {
        // Why: the message may carry paths; its class is enough to tell an altered bundle from a bug.
        android.util.Log.e("minos", "engine refused a bundle: " + error.message?.substringBefore('\n')?.take(160))
        null
    }

    fun request(method: String, path: String, body: ByteArray = ByteArray(0)): Answer {
        val running = engine ?: throw IOException("engine is not running")
        try {
            val begun = SystemClock.elapsedRealtime()
            val answer = running.callAttr("request", method, path, body).asList()
            timings.add(Timings.kind(path), SystemClock.elapsedRealtime() - begun)
            return Answer(
                answer[0].toInt(),
                answer[1].toString(),
                answer[2].toString(),
                answer[3].toJava(ByteArray::class.java),
            )
        } catch (error: PyException) {
            android.util.Log.w("minos", "$path failed: " + error.message?.substringBefore(':'))
            throw IOException("engine request failed")
        }
    }

    suspend fun json(method: String, path: String, body: JSONObject? = null): JSONObject =
        withContext(lane) {
            val answer = request(method, path, body?.toString()?.toByteArray() ?: ByteArray(0))
            val json = JSONObject(answer.body.toString(Charsets.UTF_8))
            if (answer.status != 200) {
                val code = json.optJSONObject("error")?.optString("code") ?: "unavailable"
                android.util.Log.w("minos", "$path answered ${answer.status} $code")
                throw LookupFailed(code)
            }
            json
        }
}
