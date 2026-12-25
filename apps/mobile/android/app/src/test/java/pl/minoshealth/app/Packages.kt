package pl.minoshealth.app

import java.io.ByteArrayOutputStream
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.MessageDigest
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.util.Base64
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import org.json.JSONObject
import pl.minoshealth.app.data.Release
import pl.minoshealth.app.data.ReleaseSignature

/** Synthetic packages shaped like scripts/build_mobile_package.py writes them. */
class Packages {
    private val keys: KeyPair =
        KeyPairGenerator.getInstance("EC").apply { initialize(ECGenParameterSpec("secp256r1")) }.generateKeyPair()
    val trust = ReleaseSignature(
        "-----BEGIN PUBLIC KEY-----\n" + Base64.getMimeEncoder().encodeToString(keys.public.encoded) + "\n-----END PUBLIC KEY-----\n",
    )

    class Package(val id: String, val descriptor: ByteArray, val signature: ByteArray, val zip: ByteArray)

    fun build(
        id: Char,
        builtAt: String,
        schema: Int = 14,
        signed: Boolean = true,
        altered: Boolean = false,
        extra: String? = null,
        size: Int = 40_000,
    ): Package {
        val files = Release.FILES.associateWith { name -> ByteArray(size) { ((it * 31 + name.length) xor id.code).toByte() } }
        val listed = JSONObject()
        files.forEach { (name, content) -> listed.put(name, JSONObject().put("sha256", digest(content)).put("size_bytes", content.size)) }
        val dataset = id.toString().repeat(64)
        val descriptor = JSONObject().put("format", 2).put("schema_version", schema).put("dataset_id", dataset)
            .put("built_at", builtAt).put("files", listed).toString().toByteArray()
        val signature = Signature.getInstance("SHA256withECDSA").run {
            initSign(keys.private)
            update(descriptor)
            sign()
        }
        val output = ByteArrayOutputStream()
        ZipOutputStream(output).use { zip ->
            fun put(name: String, content: ByteArray) {
                zip.putNextEntry(ZipEntry(name))
                zip.write(content)
                zip.closeEntry()
            }
            put("release.json", descriptor)
            if (signed) put("release.sig", signature)
            files.forEach { (name, content) ->
                if (altered && name == "minos.db") content[7] = (content[7] + 1).toByte()
                put(name, content)
            }
            extra?.let { put(it, ByteArray(1)) }
        }
        return Package(dataset, descriptor, signature, output.toByteArray())
    }

    private fun digest(content: ByteArray) =
        MessageDigest.getInstance("SHA-256").digest(content).joinToString("") { "%02x".format(it) }
}
