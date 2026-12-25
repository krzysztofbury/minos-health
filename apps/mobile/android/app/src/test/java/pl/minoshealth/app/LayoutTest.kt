package pl.minoshealth.app

import android.graphics.Bitmap
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsNode
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.hasClickAction
import androidx.compose.ui.test.hasScrollToNodeAction
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isRoot
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.text.TextLayoutResult
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModelProvider
import androidx.test.core.app.ActivityScenario
import androidx.test.core.app.ApplicationProvider
import java.io.File
import java.time.LocalDate
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.ParameterizedRobolectricTestRunner.Parameters
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.app.ui.Case
import pl.minoshealth.app.ui.Coded
import pl.minoshealth.reference.TARIFF_NOTICE
import pl.minoshealth.reference.WARD_NOTICE

/** Every screen on the phones where a layout breaks first: nothing is cut off, and everything can be hit with a thumb. */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35])
class LayoutTest(private val name: String, private val phone: String, private val letters: Float) {
    @get:Rule
    val screen = createEmptyComposeRule()
    private val data = System.getProperty("minos.package").orEmpty()
    private val faults = sortedSetOf<String>()

    private fun waitFor(text: String) =
        screen.waitUntil(8_000) { screen.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isNotEmpty() }

    private fun tap(text: String) {
        val rows = screen.onAllNodes(hasScrollToNodeAction())
        // Why: on a small phone the row may lie below the edge, where a lazy list has not built it.
        if (screen.onAllNodes(hasText(text, substring = true)).fetchSemanticsNodes().isEmpty()) rows.onLast().performScrollToNode(hasText(text, substring = true))
        val target = screen.onAllNodes(hasText(text, substring = true) and hasClickAction()).onLast()
        target.performClick()
        screen.waitForIdle()
    }

    private fun look(place: String) {
        screen.waitForIdle()
        val density = RuntimeEnvironment.getApplication().resources.displayMetrics.density
        val nodes = screen.onAllNodes(androidx.compose.ui.test.SemanticsMatcher("any") { true }, useUnmergedTree = true).fetchSemanticsNodes()
        nodes.forEach { node ->
            if (!node.boundsInRoot.isEmpty && SemanticsActions.OnClick in node.config && whole(node)) {
                val touch = node.touchBoundsInRoot
                if (touch.height / density < 47.5f || touch.width / density < 47.5f) {
                    faults += "$place: ${label(node)} is ${(touch.width / density).toInt()} x ${(touch.height / density).toInt()} dp to touch"
                }
            }
            val layouts = mutableListOf<TextLayoutResult>()
            node.config.getOrNull(SemanticsActions.GetTextLayoutResult)?.action?.invoke(layouts)
            layouts.forEach { if (cut(it)) faults += "$place: cut off: ${label(node)}" }
        }
        val folder = System.getProperty("minos.pictures") ?: return
        val picture = screen.onAllNodes(isRoot()).onLast().captureToImage().asAndroidBitmap()
        File(folder).mkdirs()
        File(folder, "$name-$place.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    // Why: `hasVisualOverflow` is also true for a rounded pixel.
    private fun cut(text: TextLayoutResult) = (0 until text.lineCount).any {
        text.isLineEllipsized(it) || text.getLineBottom(it) > text.size.height + 2 || text.getLineRight(it) - text.getLineLeft(it) > text.size.width + 2 || broken(text, it)
    }

    private fun broken(text: TextLayoutResult, line: Int): Boolean {
        val end = text.getLineEnd(line)
        val words = text.layoutInput.text
        return end in 1..<words.length && words[end - 1].isLetterOrDigit() && words[end].isLetterOrDigit()
    }

    /** Rows at the edge of a list are cut by it and grow when scrolled in. */
    private fun whole(node: SemanticsNode) = node.boundsInRoot.height >= node.size.height - 1 && node.boundsInRoot.width >= node.size.width - 1

    private fun label(node: SemanticsNode): String {
        val own = node.config.getOrNull(SemanticsProperties.Text)?.joinToString(" ") { it.text }
            ?: node.config.getOrNull(SemanticsProperties.ContentDescription)?.joinToString(" ")
        return (own ?: node.children.firstOrNull()?.let(::label) ?: "?").take(60)
    }

    @Test
    fun everyScreenFits() {
        assumeTrue("no data package", data.isNotEmpty())
        RuntimeEnvironment.setQualifiers(phone)
        RuntimeEnvironment.setFontScale(letters)
        val app = ApplicationProvider.getApplicationContext<MinosApp>()
        runBlocking { app.updates.import { File(data).inputStream() } }
        app.engine.start()
        screen.waitUntil(8_000) { app.engine.state.value is EngineHost.State.Ready }
        val window = ActivityScenario.launch(MainActivity::class.java).moveToState(Lifecycle.State.RESUMED)
        waitFor("Nazwa albo kod")
        look("start")
        screen.onAllNodes(hasSetTextAction()).onFirst().performTextInput("A01")
        waitFor("Operacja przepukliny")
        look("search")
        tap("Operacja przepukliny")
        waitFor("punkty bazowe")
        look("group")
        tap("Gruper")
        waitFor("Zasadnicze")
        look("grouper")
        window.onActivity { activity ->
            val model = ViewModelProvider(activity)[Screen::class.java].grouper(app.engine)
            model.change(
                Case(
                    december, december.plusDays(3), "40", principal = Coded("A05", "Incydentaloma nadnerczy o długiej nazwie"),
                    procedures = listOf(Coded("03.958", "Operacja klasyczna przepukliny z wszczepem syntetycznym")), ward = model.wards.first(),
                ),
            )
        }
        waitFor("Pokaż")
        look("case")
        tap("Pokaż")
        look("result")
        window.onActivity { activity ->
            val model = ViewModelProvider(activity)[Screen::class.java].grouper(app.engine)
            model.change(
                model.case.copy(
                    age = "19", discharged = LocalDate.of(2027, 1, 2), principal = Coded("E11.0", "Cukrzyca typu 2 ze śpiączką"),
                    procedures = listOf(Coded("03.537", "Pierwsza operacja syntetyczna"), Coded("22.257", "Druga operacja syntetyczna")),
                ),
            )
        }
        waitFor(TARIFF_NOTICE)
        tap("Pokaż")
        waitFor(WARD_NOTICE)
        look("result-january")
        tap("Słowniki")
        waitFor("ICD-10 rozpoznania")
        look("dictionary")
        tap("A01")
        waitFor("wersja")
        look("code")
        tap("JGP")
        waitFor("Katalog na dzień")
        look("catalogue")
        tap("Dane")
        waitFor("Wersja z")
        look("data")
        assertEquals("", faults.joinToString("\n"))
    }

    companion object {
        private val december = LocalDate.of(2026, 12, 1)

        @JvmStatic
        @Parameters(name = "{0}")
        fun phones() = listOf(
            arrayOf<Any>("usual", "pl-w412dp-h915dp-420dpi", 1f),
            arrayOf<Any>("small", "pl-w320dp-h568dp-320dpi", 1f),
            arrayOf<Any>("large-letters", "pl-w360dp-h740dp-420dpi", 2f),
            arrayOf<Any>("landscape", "pl-w800dp-h360dp-land-420dpi", 1f),
            arrayOf<Any>("tablet", "pl-w800dp-h1280dp-320dpi", 1.3f),
        )
    }
}
