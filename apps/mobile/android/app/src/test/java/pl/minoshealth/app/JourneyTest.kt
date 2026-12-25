package pl.minoshealth.app

import android.graphics.Bitmap
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.test.ComposeTimeoutException
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.hasAnyAncestor
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.isDialog
import androidx.compose.ui.test.isRoot
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.click
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTouchInput
import androidx.lifecycle.Lifecycle
import androidx.test.core.app.ActivityScenario
import androidx.test.core.app.ApplicationProvider
import java.io.File
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import pl.minoshealth.app.engine.EngineHost

/** The real screens over a real package, drawn on this computer: `-Pminos.package=minos-data.zip`. */
@OptIn(ExperimentalTestApi::class)
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "pl-w412dp-h915dp-420dpi")
class JourneyTest {
    @get:Rule
    val screen = createEmptyComposeRule()
    private lateinit var window: ActivityScenario<MainActivity>
    private val app: MinosApp get() = ApplicationProvider.getApplicationContext()
    private val data = System.getProperty("minos.package").orEmpty()

    @Before
    fun openTheApp() {
        assumeTrue("no data package", data.isNotEmpty())
        runBlocking { app.updates.import { File(data).inputStream() } }
        app.engine.start()
        screen.waitUntil(PATIENCE) { app.engine.state.value.let { it is EngineHost.State.Ready || it is EngineHost.State.Failed } }
        check(app.engine.state.value is EngineHost.State.Ready) { "the package did not open: ${app.engine.state.value}" }
        window = ActivityScenario.launch(MainActivity::class.java).moveToState(Lifecycle.State.RESUMED)
    }

    private fun sees(text: String) = try {
        screen.waitUntil(PATIENCE) { screen.onAllNodesWithText(text, substring = true).fetchSemanticsNodes().isNotEmpty() }
    } catch (error: ComposeTimeoutException) {
        keep("missing")
        throw AssertionError("not on the screen: $text", error)
    }

    private fun tap(text: String, last: Boolean = false) {
        sees(text)
        screen.onAllNodesWithText(text, substring = true).let { if (last) it.onLast() else it.onFirst() }.performClick()
        screen.waitForIdle()
    }

    private fun dialogs() = screen.onAllNodes(isDialog()).fetchSemanticsNodes().isNotEmpty()

    private fun type(hint: String, text: String) {
        sees(hint)
        val field = if (dialogs()) hasSetTextAction() and hasAnyAncestor(isDialog()) else hasSetTextAction()
        screen.onAllNodes(field).onFirst().performTextInput(text)
    }

    private fun keep(name: String) {
        val folder = System.getProperty("minos.pictures") ?: return
        screen.waitForIdle()
        val picture = (if (dialogs()) screen.onAllNodes(isDialog()) else screen.onAllNodes(isRoot())).onLast().captureToImage().asAndroidBitmap()
        File(folder).mkdirs()
        File(folder, "$name.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    private fun back() {
        screen.onAllNodes(hasContentDescription("Wróć")).onLast().performClick()
        screen.waitForIdle()
    }

    @Test
    fun aSearchLeadsToACodeItsGroupAndTheGroupsList() {
        sees("Najczęściej rozliczane grupy")
        keep("0-start")
        type("Nazwa albo kod", "A01")
        sees("Operacja przepukliny w kresie")
        keep("1-search")
        tap("Operacja przepukliny w kresie")
        sees("Warunek NFZ")
        keep("2-group")
        tap("Lista: ")
        sees("źródłow")
        keep("3-list")
        back()
        back()
        sees("Operacja przepukliny w kresie")
        screen.onAllNodes(hasContentDescription("Wyczyść")).onFirst().performClick()
        sees("Ostatnio otwarte")
        keep("14-recent")
    }

    @Test
    fun aTestBundleSaysSoOnEveryScreen() {
        val notice = "Dane próbne: nazwy, kody i punkty są zmyślone."
        listOf("Gruper", "Słowniki", "JGP", "Dane").forEach {
            sees(notice)
            tap(it, last = true)
        }
        sees(notice)
    }

    @Test
    fun theStartScreenLeadsToTheDictionaryItNames() {
        tap("Słownik ICD-9")
        sees("ICD-9 procedury, wersja")
    }

    @Test
    fun anUnfinishedWordFindsWhatItStartsAndIsCompleted() {
        type("Nazwa albo kod", "kolono")
        sees("Procedury")
        sees("pkt")
        assertEquals(0, screen.onAllNodesWithText("kolano", substring = true, ignoreCase = true).fetchSemanticsNodes().size)
        keep("15-kolono")
        tap("kolonoskopia")
        sees("Mniej pewne dopasowania")
        keep("16-kolonoskopia")
        tap("Kolonoskopia diagnostyczna")
        sees("Policz przypadek w Gruperze")
        keep("17-procedure")
        tap("Policz przypadek w Gruperze")
        sees("Gruper JGP")
        sees("Kolonoskopia diagnostyczna")
    }

    @Test
    fun aMisspelledWordSaysWhatItIsReadAs() {
        type("Nazwa albo kod", "kolanp")
        sees("Wyniki dla")
        keep("18-kolanp")
    }

    @Test
    fun theDictionaryOpensLevelByLevel() {
        tap("Słowniki")
        sees("ICD-10 rozpoznania, wersja")
        keep("4-dictionary")
        tap("A01")
        sees("Kody podrzędne")
        keep("5-code")
    }

    @Test
    fun theCatalogueFiltersAndUnfolds() {
        tap("JGP", last = true)
        sees("Katalog 1a")
        keep("6-catalogue")
        type("Filtruj", "przepukliny")
        screen.waitForIdle()
        keep("7-filtered")
    }

    @Test
    fun aCaseIsGroupedAndExplained() {
        aCase()
        keep("11-case")
        tap("Pokaż")
        screen.waitForIdle()
        keep("12-result")
        tap("Popraw")
        sees("Pokaż")
        tap("Wyczyść")
        sees("Brakuje: rozpoznanie zasadnicze")
        tap("Cofnij czyszczenie")
        sees("Pokaż")
    }

    private fun aCase() {
        tap("Gruper")
        tap("Zasadnicze")
        type("Rozpoznanie", "A05")
        tap("Incydentaloma nadnerczy")
        tap("Dodaj procedurę")
        type("Procedura", "03.958")
        tap("Operacja klasyczna")
        val today = LocalDate.now()
        val first = today.withDayOfMonth(1).format(DateTimeFormatter.ofPattern(", d MMMM yyyy", Locale.forLanguageTag("pl")))
        for (field in listOf("Przyjęcie", "Wypis")) {
            screen.onAllNodesWithText(field).onFirst().performScrollTo()
            tap(field)
            tap(first)
            tap("Ustaw datę")
        }
        screen.onAllNodes(hasSetTextAction()).onLast().performScrollTo().performTextInput("40")
        screen.onAllNodesWithText("Oddział").onFirst().performScrollTo()
        tap("Oddział")
        type("Oddział", "interna")
        tap("interna (choroby")
        sees("Pokaż")
    }

    /** A signed-looking bundle whose databases are noise: installed by a file, refused by the engine. */
    private fun unreadable(id: Char) = runBlocking {
        val bundle = Packages().build(id, "2036-01-01T10:00:00Z", signed = false)
        app.updates.import { bundle.zip.inputStream() }
        checkNotNull(app.updates.state.value.pending)
    }

    private fun opened() = app.engine.state.value as? EngineHost.State.Ready

    private fun settles() = screen.waitUntil(PATIENCE) { app.engine.state.value != EngineHost.State.Starting }

    @Test
    fun turningThePhoneKeepsTheQueryThePageAndTheCase() {
        aCase()
        window.recreate()
        sees("Incydentaloma nadnerczy")
        sees("Pokaż")
        tap("Szukaj")
        type("Nazwa albo kod", "A01")
        tap("Operacja przepukliny w kresie")
        sees("Warunek NFZ")
        window.recreate()
        sees("Warunek NFZ")
        back()
        sees("Operacja przepukliny w kresie")
    }

    @Test
    fun newDataWaitWhileACaseIsOpen() {
        aCase()
        val before = checkNotNull(opened()).datasetId
        unreadable('e')
        window.moveToState(Lifecycle.State.CREATED)
        app.switchOn()
        settles()
        assertEquals("nothing changes under an open case", before, app.updates.state.value.active?.datasetId)
        assertEquals("e".repeat(64), app.updates.state.value.pending?.datasetId)
        window.moveToState(Lifecycle.State.RESUMED)
        sees("Pokaż")
    }

    @Test
    fun aBundleThatCannotBeReadGivesWayToTheOneInUse() {
        val before = checkNotNull(opened()).datasetId
        unreadable('e')
        assertEquals("nothing changes on screen", before, opened()?.datasetId)
        window.moveToState(Lifecycle.State.CREATED)
        screen.waitUntil(PATIENCE) { app.updates.state.value.pending == null && opened() != null }
        assertEquals(before, opened()?.datasetId)
        window.moveToState(Lifecycle.State.RESUMED)
        type("Nazwa albo kod", "A01")
        sees("Operacja przepukliny w kresie")
    }

    @Test
    fun dataThatWentBadSaySoAndCanBeRepaired() {
        val folder = File(app.noBackupFilesDir, "datasets/${checkNotNull(opened()).datasetId}")
        val whole = folder.listFiles().orEmpty().associateWith { it.readBytes() }
        folder.listFiles().orEmpty().filter { it.name.endsWith(".db") }.forEach { it.writeBytes(ByteArray(4096)) }
        // Why: the same files read by a new process; the open connections still hold the old ones.
        app.engine.close()
        app.engine.start()
        sees("Danych nie udało się otworzyć")
        keep("19-unreadable")
        tap("Spróbuj otworzyć jeszcze raz")
        sees("Danych nie udało się otworzyć")
        whole.forEach { (file, content) -> file.writeBytes(content) }
        tap("Spróbuj otworzyć jeszcze raz")
        sees("Najczęściej rozliczane grupy")
    }

    @Test
    fun theDocumentsNameTheirLicences() {
        tap("Dane", last = true)
        keep("8-data")
        assertEquals(0, screen.onAllNodesWithText("Wczytaj z pliku").fetchSemanticsNodes().size)
        repeat(7) { screen.onAllNodesWithText("nie zastępuje dokumentacji", substring = true).onFirst().performScrollTo().performTouchInput { click() } }
        sees("Wczytaj z pliku")
        screen.onAllNodesWithText("Źródła, wersje i licencje").onFirst().performScrollTo().performClick()
        sees("Słownik ICD-10")
        keep("9-sources")
    }

    private companion object {
        const val PATIENCE = 8_000L
    }
}
