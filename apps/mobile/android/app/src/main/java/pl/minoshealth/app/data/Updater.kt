package pl.minoshealth.app.data

import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * One-way updates from the website: the phone sends no identifier and no data.
 *
 * `release.json` and its signature are read first, so a phone that is already
 * current moves about a kilobyte. The package follows with a resumable download.
 */
class Updater(
    private val site: String,
    private val store: DatasetStore,
    private val signature: ReleaseSignature,
    private val downloads: File,
) {
    sealed interface Result {
        data object Current : Result
        data object NotPublished : Result
        data class Available(val release: Release) : Result
        data class Installed(val release: Release) : Result
    }

    fun check(): Result {
        val descriptor = small("release.json", Release.MAX_DESCRIPTOR_BYTES) ?: return Result.NotPublished
        signature.verify(descriptor, small("release.sig", 1024))
        val release = Release.parse(descriptor)
        val newest = listOfNotNull(store.active(), store.pending()).filter { it.release.datasetId != store.broken() }.maxByOrNull { it.release.builtAt }?.release
        val known = newest?.datasetId == release.datasetId || store.refused(release.datasetId)
        return if (known || (newest != null && release.builtAt <= newest.builtAt)) Result.Current
        else Result.Available(release)
    }

    fun update(progress: (Float) -> Unit = {}): Result {
        val found = check()
        if (found !is Result.Available) return found
        val partial = File(downloads, "${found.release.datasetId}.zip")
        downloads.mkdirs()
        downloads.listFiles().orEmpty().filter { it != partial }.forEach { it.delete() }
        download(partial) { progress(it * 0.7f) }
        try {
            val installed = partial.inputStream().use { source ->
                store.install(source, allowUnsigned = false, allowOlder = false) { progress(0.7f + it * 0.3f) }
            }
            // Why: the site may publish between the check and the download; either signed release is fine.
            return Result.Installed(installed)
        } finally {
            partial.delete()
        }
    }

    private fun open(name: String): HttpURLConnection =
        (URL("$site/mobile/v1/$name").openConnection() as HttpURLConnection).apply {
            connectTimeout = 15_000
            readTimeout = 30_000
            instanceFollowRedirects = false
            setRequestProperty("User-Agent", "MinosHealth-Android")
        }

    private fun small(name: String, limit: Int): ByteArray? {
        val connection = open(name)
        try {
            when (connection.responseCode) {
                200 -> Unit
                404 -> return null
                else -> throw IOException("update server answered ${connection.responseCode}")
            }
            val content = connection.inputStream.use { source ->
                val buffer = ByteArray(limit + 1)
                var size = 0
                while (size < buffer.size) {
                    val count = source.read(buffer, size, buffer.size - size)
                    if (count < 0) break
                    size += count
                }
                buffer.copyOf(size)
            }
            if (content.size > limit) throw ReleaseRejected(ReleaseRejected.Reason.TOO_LARGE)
            return content
        } finally {
            connection.disconnect()
        }
    }

    private fun download(target: File, progress: (Float) -> Unit) {
        val have = target.length()
        val connection = open("data.zip")
        if (have > 0) connection.setRequestProperty("Range", "bytes=$have-")
        try {
            val status = connection.responseCode
            if (status == 416) {
                target.delete()
                throw IOException("stale partial download")
            }
            if (status != 200 && status != 206) throw IOException("update server answered $status")
            val resumed = status == 206
            val total = connection.contentLengthLong.let { if (it < 0) it else it + if (resumed) have else 0 }
            if (total > Release.MAX_DATASET_BYTES) throw ReleaseRejected(ReleaseRejected.Reason.TOO_LARGE)
            var size = if (resumed) have else 0L
            connection.inputStream.use { source ->
                FileOutputStream(target, resumed).use { output ->
                    val buffer = ByteArray(128 * 1024)
                    while (true) {
                        val count = source.read(buffer)
                        if (count < 0) break
                        size += count
                        if (size > Release.MAX_DATASET_BYTES) throw ReleaseRejected(ReleaseRejected.Reason.TOO_LARGE)
                        output.write(buffer, 0, count)
                        if (total > 0) progress((size.toDouble() / total).toFloat())
                    }
                }
            }
            if (total >= 0 && size != total) throw IOException("download ended early")
        } finally {
            connection.disconnect()
        }
    }
}
