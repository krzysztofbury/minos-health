package pl.minoshealth.app

import android.app.Application
import android.net.ConnectivityManager
import android.os.Build
import android.util.Log
import java.io.File
import java.io.FileNotFoundException
import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import pl.minoshealth.app.data.DatasetStore
import pl.minoshealth.app.data.ReleaseRejected
import pl.minoshealth.app.data.ReleaseSignature
import pl.minoshealth.app.data.ReportWorker
import pl.minoshealth.app.data.Reports
import pl.minoshealth.app.data.UpdateWorker
import pl.minoshealth.app.data.Updater
import pl.minoshealth.app.data.Updates
import pl.minoshealth.app.engine.EngineHost

class MinosApp : Application() {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    lateinit var updates: Updates
        private set
    lateinit var engine: EngineHost
        private set
    lateinit var reports: Reports
        private set

    override fun onCreate() {
        super.onCreate()
        reports = Reports(noBackupFilesDir, BuildConfig.REPORTS, BuildConfig.VERSION_NAME, Build.VERSION.RELEASE) { ReportWorker.schedule(this) }
        val system = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, error ->
            // Why: whatever goes wrong here, the system must still see the original crash.
            runCatching { reports.crashed(error) }
            system?.uncaughtException(thread, error)
        }
        val signature = ReleaseSignature(releaseKey())
        val store = DatasetStore(noBackupFilesDir, signature)
        updates = Updates(
            Updater(BuildConfig.SITE, store, signature, File(cacheDir, "downloads")),
            store,
            BuildConfig.ALLOW_UNSIGNED_IMPORT,
            signature.configured,
            File(noBackupFilesDir, "checked"),
        )
        engine = EngineHost(store, scope, updates::refresh)
        engine.start()
        if (signature.configured) UpdateWorker.schedule(this)
    }

    /** On screen, or left with a case in Gruper: either way a result must not change underneath. */
    @Volatile
    private var held = false

    fun opened() {
        held = true
        if (!updates.due(Instant.now())) return
        scope.launch(Dispatchers.IO) {
            val network = getSystemService(ConnectivityManager::class.java)
            try {
                if (network.activeNetwork != null) updates.keepUp(free = !network.isActiveNetworkMetered)
            } catch (error: IOException) {
                Log.i("minos", "the site was not reached")
            } catch (error: ReleaseRejected) {
                Log.w("minos", "a release was refused: ${error.reason}")
            }
            val state = updates.state.value
            if (state.waiting != null || (state.active == null && state.pending == null)) UpdateWorker.soon(this@MinosApp)
        }
    }

    fun left(caseOpen: Boolean) {
        held = caseOpen
        switchOn()
    }

    /** Newer data take over while the app is out of sight; otherwise at its next start. */
    fun switchOn() {
        if (updates.state.value.pending != null) engine.switchOn { held }
    }

    private fun releaseKey(): String? = try {
        assets.open("release-key.pem").use { it.readBytes().toString(Charsets.US_ASCII) }
    } catch (error: FileNotFoundException) {
        null
    }
}
