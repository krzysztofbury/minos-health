package pl.minoshealth.app.data

import android.content.Context
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.PeriodicWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import java.io.IOException
import java.util.concurrent.TimeUnit
import pl.minoshealth.app.MinosApp

/** On Wi-Fi, daily and whenever the app found something to fetch: take the newer bundle and switch it on when nobody is looking. */
class UpdateWorker(context: Context, parameters: WorkerParameters) : Worker(context, parameters) {
    override fun doWork(): Result {
        val app = applicationContext as MinosApp
        return try {
            app.updates.keepUp(free = true)
            app.switchOn()
            Result.success()
        } catch (error: IOException) {
            if (runAttemptCount < 3) Result.retry() else Result.failure()
        } catch (error: ReleaseRejected) {
            Result.failure()
        }
    }

    companion object {
        /** As soon as there is a network without a data limit, even if the app is closed by then. */
        fun soon(context: Context) {
            val request = OneTimeWorkRequest.Builder(UpdateWorker::class.java)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.UNMETERED).setRequiresStorageNotLow(true).build())
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork("dataset-soon", ExistingWorkPolicy.KEEP, request)
        }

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
