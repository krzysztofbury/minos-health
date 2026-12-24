package pl.minoshealth.app

import android.app.Application
import android.os.Build
import java.io.File
import java.io.FileNotFoundException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import pl.minoshealth.app.data.DatasetStore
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
        )
        engine = EngineHost(store, scope, updates::refresh)
        engine.start()
        if (signature.configured) UpdateWorker.schedule(this)
    }

    private fun releaseKey(): String? = try {
        assets.open("release-key.pem").use { it.readBytes().toString(Charsets.US_ASCII) }
    } catch (error: FileNotFoundException) {
        null
    }
}
