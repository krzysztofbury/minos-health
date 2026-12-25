package pl.minoshealth.app

import java.io.File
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
import pl.minoshealth.app.data.ReleaseRejected.Reason

class DatasetStoreTest {
    @get:Rule
    val folder = TemporaryFolder()
    private val packages = Packages()
    private val old = packages.build('a', "2026-12-01T10:00:00Z")
    private val new = packages.build('b', "2026-12-20T10:00:00Z")
    private lateinit var store: DatasetStore

    @Before
    fun open() {
        store = DatasetStore(folder.root, packages.trust)
    }

    private fun install(source: Packages.Package, unsigned: Boolean = false, older: Boolean = false) =
        store.install(source.zip.inputStream(), unsigned, older)

    private fun refused(source: Packages.Package, unsigned: Boolean = false) =
        assertThrows(ReleaseRejected::class.java) { install(source, unsigned) }.reason

    @Test
    fun `a new bundle waits until it is activated`() {
        install(old)
        assertNull(store.active())
        assertEquals(old.id, store.activatePending()?.release?.datasetId)
        install(new)
        assertEquals(old.id, store.active()?.release?.datasetId)
        assertEquals(new.id, store.pending()?.release?.datasetId)
        store.activatePending()
        assertEquals(new.id, DatasetStore(folder.root, packages.trust).active()?.release?.datasetId)
        assertNull(store.pending())
    }

    @Test
    fun `every refusal leaves the active bundle and no leftovers`() {
        install(old)
        store.activatePending()
        assertEquals(Reason.ALTERED, refused(packages.build('c', "2026-12-21T10:00:00Z", altered = true)))
        assertEquals(Reason.UNSIGNED, refused(packages.build('c', "2026-12-21T10:00:00Z", signed = false)))
        assertEquals(Reason.BAD_SIGNATURE, refused(Packages().build('c', "2026-12-21T10:00:00Z")))
        assertEquals(Reason.INCOMPATIBLE, refused(packages.build('c', "2026-12-21T10:00:00Z", schema = 99)))
        assertEquals(Reason.INCOMPATIBLE, refused(packages.build('c', "2026-12-21T10:00:00Z", schema = 13)))
        assertEquals(Reason.UNREADABLE, refused(packages.build('c', "2026-12-21T10:00:00Z", extra = "../escape")))
        assertEquals(Reason.OLDER, refused(packages.build('c', "2026-11-01T10:00:00Z")))
        val cut = new.zip.copyOf(new.zip.size / 2)
        assertThrows(ReleaseRejected::class.java) { store.install(cut.inputStream(), false, false) }
        assertEquals(old.id, store.active()?.release?.datasetId)
        assertNull(store.pending())
        assertEquals(listOf(old.id), File(folder.root, "datasets").list()?.toList())
        assertTrue(File(folder.root, "staging").listFiles().orEmpty().isEmpty())
        assertFalse(File(folder.root.parentFile, "escape").exists())
    }

    @Test
    fun `a debug build may import an unsigned file but never a wrongly signed one`() {
        assertEquals(old.id, install(packages.build('a', "2026-12-01T10:00:00Z", signed = false), unsigned = true).datasetId)
        assertEquals(Reason.BAD_SIGNATURE, refused(Packages().build('c', "2026-12-21T10:00:00Z"), unsigned = true))
    }

    /** What the engine does with a bundle that opens. */
    private fun works(source: Packages.Package) {
        install(source)
        store.activatePending()
        assertTrue(store.mayOpen(source.id))
        store.opened(source.id)
    }

    private fun reopened() = DatasetStore(folder.root, packages.trust)

    @Test
    fun `a bundle the engine refuses gives way to the previous one`() {
        works(old)
        install(new)
        store.activatePending()
        assertEquals(old.id, store.rollBack()?.release?.datasetId)
        assertEquals(old.id, store.active()?.release?.datasetId)
        assertTrue(store.refused(new.id))
        assertNull(store.rollBack())
        assertEquals(old.id, store.active()?.release?.datasetId)
    }

    @Test
    fun `a bundle that never opened does not push out the one that works`() {
        val newest = packages.build('c', "2026-12-21T10:00:00Z")
        works(old)
        install(new)
        store.activatePending()
        install(newest)
        store.activatePending()
        assertEquals(old.id, store.rollBack()?.release?.datasetId)
    }

    @Test
    fun `an app that dies while opening a bundle gives it up at the third start`() {
        works(old)
        install(new)
        store.activatePending()
        repeat(2) { assertTrue(reopened().mayOpen(new.id)) }
        assertFalse(reopened().mayOpen(new.id))
        assertEquals(old.id, reopened().rollBack()?.release?.datasetId)
        assertTrue(reopened().mayOpen(old.id))
    }

    @Test
    fun `a death that was not the bundle's is forgotten once it opens`() {
        works(old)
        assertTrue(store.mayOpen(old.id))
        store.opened(old.id)
        repeat(2) { assertTrue(store.mayOpen(old.id)) }
        assertFalse(store.mayOpen(old.id))
        assertNull(store.rollBack())
        assertTrue("the user may try again", store.mayOpen(old.id))
    }

    @Test
    fun `a copy damaged on the phone is replaced and kept if it had worked`() {
        works(old)
        val file = File(folder.root, "datasets/${old.id}/minos.db")
        val whole = file.readBytes()
        file.writeBytes(ByteArray(10))
        assertNull(store.rollBack())
        assertEquals(old.id, store.broken())
        install(old)
        assertTrue(file.readBytes().contentEquals(whole))
        assertNull(store.broken())
        assertEquals(old.id, reopened().activatePending()?.release?.datasetId)
        install(new)
        store.activatePending()
        assertEquals(old.id, store.rollBack()?.release?.datasetId)
    }

    @Test
    fun `what a kill left behind is swept at the next start and an unpacking one is spared`() {
        works(old)
        val orphan = File(folder.root, "datasets/${"d".repeat(64)}").apply { mkdirs() }
        val left = File(folder.root, "staging/left").apply { mkdirs() }
        store.activatePending()
        assertFalse(orphan.exists())
        assertFalse(left.exists())
        store.install(new.zip.inputStream(), false, false) { store.activatePending() }
        assertEquals(new.id, store.pending()?.release?.datasetId)
    }
}
