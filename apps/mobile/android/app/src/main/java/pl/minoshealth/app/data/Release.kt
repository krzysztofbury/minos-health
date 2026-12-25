package pl.minoshealth.app.data

import java.security.KeyFactory
import java.security.PublicKey
import java.security.Signature
import java.security.spec.X509EncodedKeySpec
import java.time.Instant
import java.util.Base64
import org.json.JSONException
import org.json.JSONObject
import pl.minoshealth.reference.Reference

class ReleaseRejected(val reason: Reason) : Exception(reason.name) {
    enum class Reason { UNREADABLE, UNSIGNED, BAD_SIGNATURE, INCOMPATIBLE, ALTERED, OLDER, TOO_LARGE }
}

data class FileIdentity(val sha256: String, val sizeBytes: Long)

/** What `release.json` promises: one bundle and the exact bytes of its files. */
data class Release(
    val datasetId: String,
    val schemaVersion: Int,
    val builtAt: Instant,
    val files: Map<String, FileIdentity>,
) {
    val sizeBytes: Long get() = files.values.sumOf { it.sizeBytes }

    companion object {
        const val DESCRIPTOR = "release.json"
        const val SIGNATURE = "release.sig"
        const val MAX_DESCRIPTOR_BYTES = 64 * 1024
        const val FORMAT = 2
        const val MAX_DATASET_BYTES = 1536L * 1024 * 1024
        val FILES = setOf("minos.db", "manifest.json", "review.txt", "morphology.db")
        private val DIGEST = Regex("[0-9a-f]{64}")

        fun parse(content: ByteArray): Release {
            try {
                val json = JSONObject(content.toString(Charsets.UTF_8))
                if (json.getInt("format") != FORMAT) reject(ReleaseRejected.Reason.INCOMPATIBLE)
                val schema = json.getInt("schema_version")
                if (schema != Reference.SCHEMA) reject(ReleaseRejected.Reason.INCOMPATIBLE)
                val listed = json.getJSONObject("files")
                val files = listed.keys().asSequence().associateWith { name ->
                    val file = listed.getJSONObject(name)
                    FileIdentity(file.getString("sha256"), file.getLong("size_bytes"))
                }
                val id = json.getString("dataset_id")
                val valid = files.keys == FILES && DIGEST.matches(id) &&
                    files.values.all { DIGEST.matches(it.sha256) && it.sizeBytes > 0 }
                if (!valid) reject(ReleaseRejected.Reason.UNREADABLE)
                val release = Release(id, schema, Instant.parse(json.getString("built_at")), files)
                if (files.values.any { it.sizeBytes > MAX_DATASET_BYTES } || release.sizeBytes > MAX_DATASET_BYTES) {
                    reject(ReleaseRejected.Reason.TOO_LARGE)
                }
                return release
            } catch (error: JSONException) {
                throw ReleaseRejected(ReleaseRejected.Reason.UNREADABLE)
            } catch (error: java.time.format.DateTimeParseException) {
                throw ReleaseRejected(ReleaseRejected.Reason.UNREADABLE)
            }
        }

        private fun reject(reason: ReleaseRejected.Reason): Nothing = throw ReleaseRejected(reason)
    }
}

/** ECDSA P-256 over the descriptor's exact bytes; the descriptor pins every other byte. */
class ReleaseSignature(pem: String?) {
    private val key: PublicKey? = pem?.let {
        val body = it.lines().filterNot { line -> line.startsWith("-----") }.joinToString("")
        KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(Base64.getDecoder().decode(body)))
    }

    val configured: Boolean get() = key != null

    fun verify(descriptor: ByteArray, signature: ByteArray?) {
        if (signature == null || key == null) throw ReleaseRejected(ReleaseRejected.Reason.UNSIGNED)
        val valid = try {
            Signature.getInstance("SHA256withECDSA").run {
                initVerify(key)
                update(descriptor)
                verify(signature)
            }
        } catch (error: java.security.SignatureException) {
            false
        }
        if (!valid) throw ReleaseRejected(ReleaseRejected.Reason.BAD_SIGNATURE)
    }
}
