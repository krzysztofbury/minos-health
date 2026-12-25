package pl.minoshealth.app

import com.sun.net.httpserver.HttpServer
import java.io.File
import java.io.IOException
import java.net.InetSocketAddress
import java.time.Instant
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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
import pl.minoshealth.app.data.Updates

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

    private fun updates(automatic: Boolean = true) = Updates(updater, store, false, automatic, File(folder.root, "checked"))

    @Test
    fun `new data come by themselves, and over a paid network only when asked`() {
        val updates = updates()
        val release = packages.build('a', "2026-12-01T10:00:00Z")
        publish(release)
        updates.keepUp(free = false)
        assertEquals(release.id, updates.state.value.waiting?.datasetId)
        assertTrue(asked.none { "data.zip" in it })
        assertTrue("what still waits is asked for at the next opening", updates.due(Instant.now()))
        updates.keepUp(free = true)
        assertEquals(release.id, updates.state.value.pending?.datasetId)
        assertNull(updates.state.value.waiting)
        store.activatePending()
        assertFalse(updates.due(Instant.now()))
        assertTrue(updates.due(Instant.now().plusSeconds(7 * 3600)))
    }

    @Test
    fun `data that went bad on the phone are fetched again, once`() {
        val release = packages.build('a', "2026-12-01T10:00:00Z")
        publish(release)
        val updates = updates()
        updates.keepUp(free = true)
        store.activatePending()
        store.opened(release.id)
        assertNull(store.rollBack())
        assertTrue(updates.due(Instant.now()))
        updates.keepUp(free = true)
        assertEquals(release.id, updates.state.value.pending?.datasetId)
        store.activatePending()
        assertNull(store.rollBack())
        asked.clear()
        updates.keepUp(free = true)
        assertTrue("the same copy is not fetched for ever", asked.none { "data.zip" in it })
    }

    @Test
    fun `a failed check changes nothing and is repeated`() {
        val release = packages.build('a', "2026-12-01T10:00:00Z", size = 400_000)
        publish(release)
        cutAfter = release.zip.size / 2
        val updates = updates()
        assertThrows(IOException::class.java) { updates.keepUp(free = true) }
        assertNull(updates.state.value.progress)
        assertNull(updates.checkedAt)
        cutAfter = null
        updates.keepUp(free = true)
        assertEquals(release.id, updates.state.value.pending?.datasetId)
    }

    @Test
    fun `data for a newer app ask for the app, not for patience`() {
        publish(packages.build('a', "2026-12-01T10:00:00Z", schema = 99))
        val updates = updates()
        assertThrows(ReleaseRejected::class.java) { updates.keepUp(free = true) }
        assertTrue(updates.state.value.message!!.contains("nowej wersji aplikacji"))
    }

    @Test
    fun `a build without a key never asks the site`() {
        updates(automatic = false).keepUp(free = true)
        assertEquals(emptyList<String>(), asked)
    }

    @Test
    fun `a descriptor signed by someone else stops before the package`() {
        publish(Packages().build('a', "2026-12-01T10:00:00Z"))
        val error = assertThrows(ReleaseRejected::class.java) { updater.update() }
        assertEquals(ReleaseRejected.Reason.BAD_SIGNATURE, error.reason)
        assertTrue(asked.none { "data.zip" in it })
    }
}
