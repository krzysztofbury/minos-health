package pl.minoshealth.app.data

import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import java.util.UUID
import java.util.zip.ZipException
import java.util.zip.ZipInputStream

/**
 * Installed bundles and the one the engine opens.
 *
 * A package is unpacked and checked in a private staging directory, then moved
 * into place whole. The pointer changes last, so a crash at any step leaves the
 * previous bundle active. `pending` waits for the next start or the user's tap:
 * a result on screen never changes its data underneath.
 */
class DatasetStore(private val root: File, private val signature: ReleaseSignature) {
    private val datasets = File(root, "datasets")
    private val staging = File(root, "staging")

    data class Installed(val directory: File, val release: Release)

    fun active(): Installed? = pointed(ACTIVE)

    fun pending(): Installed? = pointed(PENDING)?.takeIf { it.release.datasetId != active()?.release?.datasetId }

    /** Check and unpack a package; the caller chooses when to activate it. */
    @Synchronized
    fun install(source: InputStream, allowUnsigned: Boolean, allowOlder: Boolean, progress: (Float) -> Unit = {}): Release {
        val work = File(staging, UUID.randomUUID().toString())
        if (!work.mkdirs()) throw IOException("staging unavailable")
        try {
            val release = unpack(source, work, allowUnsigned, progress)
            val current = active()?.release
            if (!allowOlder && current != null && release.builtAt < current.builtAt) {
                throw ReleaseRejected(ReleaseRejected.Reason.OLDER)
            }
            val target = File(datasets, release.datasetId)
            datasets.mkdirs()
            if (current?.datasetId != release.datasetId) {
                target.deleteRecursively()
                Files.move(work.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE)
            }
            point(PENDING, release.datasetId)
            return release
        } finally {
            work.deleteRecursively()
        }
    }

    private fun unpack(source: InputStream, work: File, allowUnsigned: Boolean, progress: (Float) -> Unit): Release {
        var release: Release? = null
        var descriptor: ByteArray? = null
        var trusted = false
        var written = 0L
        val seen = mutableSetOf<String>()
        try {
            ZipInputStream(source.buffered(256 * 1024)).use { zip ->
                while (true) {
                    val entry = zip.nextEntry ?: break
                    val name = entry.name
                    if (!seen.add(name)) throw ReleaseRejected(ReleaseRejected.Reason.UNREADABLE)
                    when {
                        name == Release.DESCRIPTOR && descriptor == null -> {
                            descriptor = bounded(zip, Release.MAX_DESCRIPTOR_BYTES)
                            release = Release.parse(descriptor)
                        }
                        name == Release.SIGNATURE && descriptor != null && !trusted -> {
                            signature.verify(descriptor, bounded(zip, 1024))
                            trusted = true
                        }
                        else -> {
                            val expected = release?.files?.get(name)
                                ?: throw ReleaseRejected(ReleaseRejected.Reason.UNREADABLE)
                            // Why: nothing past the descriptor is written before its signature is accepted.
                            if (!trusted && !allowUnsigned) throw ReleaseRejected(ReleaseRejected.Reason.UNSIGNED)
                            val total = release.sizeBytes
                            copy(zip, File(work, name), expected) { count ->
                                written += count
                                progress((written.toDouble() / total).toFloat().coerceAtMost(1f))
                            }
                        }
                    }
                }
            }
        } catch (error: ZipException) {
            throw ReleaseRejected(ReleaseRejected.Reason.UNREADABLE)
        } catch (error: java.io.EOFException) {
            throw ReleaseRejected(ReleaseRejected.Reason.ALTERED)
        }
        val found = release ?: throw ReleaseRejected(ReleaseRejected.Reason.UNREADABLE)
        if (!seen.containsAll(found.files.keys)) throw ReleaseRejected(ReleaseRejected.Reason.ALTERED)
        File(work, Release.DESCRIPTOR).writeBytes(checkNotNull(descriptor))
        return found
    }

    private fun bounded(source: InputStream, limit: Int): ByteArray {
        val output = java.io.ByteArrayOutputStream()
        val buffer = ByteArray(4096)
        while (true) {
            val count = source.read(buffer)
            if (count < 0) return output.toByteArray()
            if (output.size() + count > limit) throw ReleaseRejected(ReleaseRejected.Reason.TOO_LARGE)
            output.write(buffer, 0, count)
        }
    }

    private fun copy(source: InputStream, target: File, expected: FileIdentity, wrote: (Int) -> Unit) {
        val digest = MessageDigest.getInstance("SHA-256")
        var size = 0L
        FileOutputStream(target).use { output ->
            val buffer = ByteArray(256 * 1024)
            while (true) {
                val count = source.read(buffer)
                if (count < 0) break
                size += count
                if (size > expected.sizeBytes) throw ReleaseRejected(ReleaseRejected.Reason.ALTERED)
                digest.update(buffer, 0, count)
                output.write(buffer, 0, count)
                wrote(count)
            }
            output.fd.sync()
        }
        val actual = digest.digest().joinToString("") { "%02x".format(it) }
        if (size != expected.sizeBytes || actual != expected.sha256) {
            throw ReleaseRejected(ReleaseRejected.Reason.ALTERED)
        }
    }

    /** Make the pending bundle active and keep the replaced one to fall back to. */
    @Synchronized
    fun activatePending(): Installed? {
        val next = pending() ?: return active()
        active()?.let { point(PREVIOUS, it.release.datasetId) }
        point(ACTIVE, next.release.datasetId)
        File(root, PENDING).delete()
        sweep()
        return next
    }

    /** The engine refused the active bundle: return to the previous one, or null if there is none. */
    @Synchronized
    fun rollBack(): Installed? {
        val previous = pointed(PREVIOUS)
        val refused = active()
        if (previous == null || previous.release.datasetId == refused?.release?.datasetId) {
            // Why: without a previous bundle the refused one stays, since the failure may be the phone's, not the data's.
            return null
        }
        point(ACTIVE, previous.release.datasetId)
        refused?.let { point(REFUSED, it.release.datasetId) }
        File(root, PREVIOUS).delete()
        sweep()
        return previous
    }

    /** A bundle this app version could not open is not downloaded again. */
    fun refused(datasetId: String): Boolean = read(REFUSED) == datasetId

    private fun sweep() {
        val kept = setOfNotNull(read(ACTIVE), read(PENDING), read(PREVIOUS))
        datasets.listFiles().orEmpty().filter { it.name !in kept }.forEach { it.deleteRecursively() }
        staging.deleteRecursively()
    }

    private fun read(name: String): String? =
        File(root, name).takeIf { it.isFile }?.readText()?.trim()?.takeIf { ID.matches(it) }

    private fun pointed(name: String): Installed? {
        val directory = File(datasets, read(name) ?: return null)
        val descriptor = File(directory, Release.DESCRIPTOR)
        if (!descriptor.isFile) return null
        return try {
            Installed(directory, Release.parse(descriptor.readBytes()))
        } catch (error: ReleaseRejected) {
            null
        }
    }

    private fun point(name: String, datasetId: String) {
        val temporary = File(root, "$name.new")
        FileOutputStream(temporary).use {
            it.write(datasetId.toByteArray())
            it.fd.sync()
        }
        Files.move(
            temporary.toPath(),
            File(root, name).toPath(),
            StandardCopyOption.ATOMIC_MOVE,
            StandardCopyOption.REPLACE_EXISTING,
        )
    }

    private companion object {
        const val ACTIVE = "active"
        const val PENDING = "pending"
        const val PREVIOUS = "previous"
        const val REFUSED = "refused"
        val ID = Regex("[0-9a-f]{64}")
    }
}
