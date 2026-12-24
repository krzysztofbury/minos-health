package pl.minoshealth.app.data

import android.content.Context
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.io.IOException
import java.util.concurrent.TimeUnit
import pl.minoshealth.app.MinosApp

/** Daily, on Wi-Fi: fetch a newer bundle and leave it pending for the next start. */
class UpdateWorker(context: Context, parameters: WorkerParameters) : Worker(context, parameters) {
    override fun doWork(): Result {
        val app = applicationContext as MinosApp
        return try {
            app.updates.runInBackground()
            Result.success()
        } catch (error: IOException) {
            if (runAttemptCount < 3) Result.retry() else Result.failure()
        } catch (error: ReleaseRejected) {
            Result.failure()
        }
    }

    companion object {
        fun schedule(context: Context) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.UNMETERED)
                .setRequiresBatteryNotLow(true)
                .setRequiresStorageNotLow(true)
                .build()
            val request = PeriodicWorkRequest.Builder(UpdateWorker::class.java, 24, TimeUnit.HOURS)
                .setConstraints(constraints)
                .build()
            WorkManager.getInstance(context)
                .enqueueUniquePeriodicWork("dataset", ExistingPeriodicWorkPolicy.KEEP, request)
        }
    }
}
