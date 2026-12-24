package pl.minoshealth.app

import com.sun.net.httpserver.HttpServer
import java.io.File
import java.io.IOException
import java.net.InetSocketAddress
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import pl.minoshealth.app.data.DatasetStore
import pl.minoshealth.app.data.ReleaseRejected
import pl.minoshealth.app.data.Updater

class UpdaterTest {
    @get:Rule
    val folder = TemporaryFolder()
    private val packages = Packages()
    private val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
    private val served = mutableMapOf<String, ByteArray>()
    private val asked = mutableListOf<String>()
    private var cutAfter: Int? = null
    private lateinit var store: DatasetStore
    private lateinit var updater: Updater

    @Before
    fun open() {
        server.createContext("/") { exchange ->
            val range = exchange.requestHeaders.getFirst("Range")
            asked += exchange.requestMethod + " " + exchange.requestURI + (range?.let { " $it" } ?: "")
            val content = served[exchange.requestURI.path]
            if (content == null) {
                exchange.sendResponseHeaders(404, -1)
            } else {
                val from = range?.removePrefix("bytes=")?.removeSuffix("-")?.toInt() ?: 0
                exchange.sendResponseHeaders(if (range == null) 200 else 206, (content.size - from).toLong())
                val until = cutAfter?.takeIf { exchange.requestURI.path.endsWith("data.zip") } ?: content.size
                exchange.responseBody.write(content, from, until - from)
                exchange.responseBody.flush()
            }
            exchange.close()
        }
        server.start()
        store = DatasetStore(folder.newFolder("store"), packages.trust)
        updater = Updater("http://127.0.0.1:${server.address.port}", store, packages.trust, File(folder.root, "downloads"))
    }

    @After
    fun close() = server.stop(0)

    private fun publish(source: Packages.Package) {
        served["/mobile/v1/release.json"] = source.descriptor
        served["/mobile/v1/release.sig"] = source.signature
        served["/mobile/v1/data.zip"] = source.zip
    }

    @Test
    fun `a site without a package is not an error`() {
        assertEquals(Updater.Result.NotPublished, updater.update())
    }

    @Test
    fun `a phone that is current downloads no package`() {
        publish(packages.build('a', "2026-12-01T10:00:00Z"))
        assertTrue(updater.update() is Updater.Result.Installed)
        store.activatePending()
        asked.clear()
        assertEquals(Updater.Result.Current, updater.update())
        assertEquals(listOf("GET /mobile/v1/release.json", "GET /mobile/v1/release.sig"), asked)
        publish(packages.build('0', "2026-11-01T10:00:00Z"))
        assertEquals(Updater.Result.Current, updater.update())
    }

    @Test
    fun `a broken download resumes where it stopped`() {
        val release = packages.build('a', "2026-12-01T10:00:00Z", size = 400_000)
        publish(release)
        cutAfter = release.zip.size / 2
        assertThrows(IOException::class.java) { updater.update() }
        assertNull(store.pending())
        cutAfter = null
        assertTrue(updater.update() is Updater.Result.Installed)
        assertTrue(asked.last(), asked.last().startsWith("GET /mobile/v1/data.zip bytes="))
        assertEquals(release.id, store.activatePending()?.release?.datasetId)
    }

    @Test
    fun `a descriptor signed by someone else stops before the package`() {
        publish(Packages().build('a', "2026-12-01T10:00:00Z"))
        val error = assertThrows(ReleaseRejected::class.java) { updater.update() }
        assertEquals(ReleaseRejected.Reason.BAD_SIGNATURE, error.reason)
        assertTrue(asked.none { "data.zip" in it })
    }
}
