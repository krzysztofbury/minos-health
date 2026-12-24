package pl.minoshealth.app.data

import java.io.IOException
import java.io.InputStream
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext

/** What the Dane screen shows, and the only place that starts an install. */
class Updates(
    private val updater: Updater,
    private val store: DatasetStore,
    private val allowUnsignedImport: Boolean,
) {
    data class State(
        val active: Release? = null,
        val pending: Release? = null,
        val progress: Float? = null,
        val message: String? = null,
        val failed: Boolean = false,
    )

    private val mutable = MutableStateFlow(State())
    val state: StateFlow<State> = mutable.asStateFlow()

    init {
        refresh()
    }

    fun refresh() {
        mutable.value = mutable.value.copy(active = store.active()?.release, pending = store.pending()?.release)
    }

    fun say(message: String) {
        mutable.value = mutable.value.copy(message = message, failed = false)
    }

    fun runInBackground() {
        if (!begin()) return
        try {
            updater.update(::progress)
        } finally {
            end(null, false)
        }
    }

    suspend fun download() = attempt {
        when (updater.update(::progress)) {
            is Updater.Result.Installed -> "Nowe dane są gotowe."
            Updater.Result.NotPublished -> "Serwis nie udostępnia jeszcze danych dla aplikacji."
            else -> "Masz najnowsze dane."
        }
    }

    suspend fun import(open: () -> InputStream?) = attempt {
        val source = open() ?: throw IOException("file unavailable")
        source.use { store.install(it, allowUnsignedImport, allowOlder = true, ::progress) }
        "Dane z pliku są gotowe."
    }

    private suspend fun attempt(work: () -> String) = withContext(Dispatchers.IO) {
        if (!begin()) return@withContext
        try {
            end(work(), false)
        } catch (error: ReleaseRejected) {
            end(explain(error.reason), true)
        } catch (error: IOException) {
            end("Nie udało się pobrać danych. Dotychczasowe dane działają bez zmian.", true)
        } finally {
            if (mutable.value.progress != null) end(null, false)
        }
    }

    @Synchronized
    private fun begin(): Boolean {
        if (mutable.value.progress != null) return false
        mutable.value = mutable.value.copy(progress = 0f, message = null, failed = false)
        return true
    }

    private fun progress(value: Float) {
        // Why: a 170 MB package reports thousands of steps; the bar needs a hundred.
        val shown = mutable.value.progress ?: return
        if (value - shown >= 0.01f) mutable.value = mutable.value.copy(progress = value)
    }

    private fun end(message: String?, failed: Boolean) {
        mutable.value = State(store.active()?.release, store.pending()?.release, null, message, failed)
    }

    private fun explain(reason: ReleaseRejected.Reason): String = when (reason) {
        ReleaseRejected.Reason.UNSIGNED -> "Plik nie ma podpisu Minos, więc go odrzucono."
        ReleaseRejected.Reason.BAD_SIGNATURE -> "Podpis danych jest nieprawidłowy, więc je odrzucono."
        ReleaseRejected.Reason.ALTERED -> "Dane są uszkodzone lub niepełne, więc je odrzucono."
        ReleaseRejected.Reason.INCOMPATIBLE -> "Te dane wymagają nowszej wersji aplikacji."
        ReleaseRejected.Reason.OLDER -> "Te dane są starsze niż używane."
        ReleaseRejected.Reason.TOO_LARGE -> "Plik jest większy niż dozwolony."
        ReleaseRejected.Reason.UNREADABLE -> "To nie jest pakiet danych Minos."
    } + " Dotychczasowe dane działają bez zmian."
}
