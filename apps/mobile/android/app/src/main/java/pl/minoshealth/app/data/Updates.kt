package pl.minoshealth.app.data

import java.io.File
import java.io.IOException
import java.io.InputStream
import java.time.Duration
import java.time.Instant
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.withContext

/** What the Dane screen shows, and the only place that starts an install. Without [automatic] the site is never asked. */
class Updates(
    private val updater: Updater,
    private val store: DatasetStore,
    private val allowUnsignedImport: Boolean,
    val automatic: Boolean,
    private val checked: File,
) {
    data class State(
        val active: Release? = null,
        val pending: Release? = null,
        /** A newer release that waits for a network without a data limit. */
        val waiting: Release? = null,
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

    /** When the site last had nothing newer than this phone, or null. */
    val checkedAt: Instant? get() = checked.lastModified().takeIf { it > 0 }?.let(Instant::ofEpochMilli)

    /** Opening the app asks the site again only after a while, unless something is still missing. */
    fun due(now: Instant): Boolean = automatic && (store.active() == null || store.broken() != null || checkedAt?.plus(REST)?.isAfter(now) != true)

    /** Takes a newer release over a [free] network, and only notes it on one that may cost money. */
    fun keepUp(free: Boolean) {
        if (!automatic || !begin()) return
        var waiting = mutable.value.waiting
        var message: String? = null
        try {
            waiting = (if (free) updater.update(::progress) else updater.check()).let { (it as? Updater.Result.Available)?.release }
            if (waiting == null) {
                checked.writeText("")
                checked.setLastModified(System.currentTimeMillis())
            }
        } catch (error: ReleaseRejected) {
            // Why: only this refusal needs the user; the others are the site's to repair, and the present data work on.
            if (error.reason == ReleaseRejected.Reason.INCOMPATIBLE) message = "Nowsze dane wymagają nowej wersji aplikacji. Zaktualizuj ją."
            throw error
        } finally {
            end(message, message != null, waiting)
        }
    }

    /** The user would rather spend mobile data than wait. */
    suspend fun download() = attempt {
        if (updater.update(::progress) is Updater.Result.Installed) "Nowe dane są gotowe." else "Masz najnowsze dane."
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
            end("Nie udało się pobrać danych. Dotychczasowe dane działają bez zmian.", true, mutable.value.waiting)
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

    private fun end(message: String?, failed: Boolean, waiting: Release? = null) {
        mutable.value = State(store.active()?.release, store.pending()?.release, waiting, null, message, failed)
    }

    private fun explain(reason: ReleaseRejected.Reason): String = when (reason) {
        ReleaseRejected.Reason.UNSIGNED -> "Plik nie ma podpisu Minos, więc go odrzucono."
        ReleaseRejected.Reason.BAD_SIGNATURE -> "Podpis danych jest nieprawidłowy, więc je odrzucono."
        ReleaseRejected.Reason.ALTERED -> "Dane są uszkodzone lub niepełne, więc je odrzucono."
        ReleaseRejected.Reason.INCOMPATIBLE -> "Te dane wymagają innej wersji aplikacji."
        ReleaseRejected.Reason.OLDER -> "Te dane są starsze niż używane."
        ReleaseRejected.Reason.TOO_LARGE -> "Plik jest większy niż dozwolony."
        ReleaseRejected.Reason.UNREADABLE -> "To nie jest pakiet danych Minos."
    } + " Dotychczasowe dane działają bez zmian."

    private companion object {
        val REST: Duration = Duration.ofHours(6)
    }
}
