package pl.minoshealth.app

import android.app.Activity
import android.content.Intent
import android.graphics.Bitmap
import android.webkit.WebView
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasSetTextAction
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createEmptyComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onLast
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.test.espresso.IdlingPolicies
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import pl.minoshealth.app.engine.EngineHost

/**
 * The whole offline journey on a device, with a package of the synthetic test bundle:
 *
 *   adb push minos-data.zip /data/local/tmp/ && ./gradlew :app:connectedDebugAndroidTest
 */
@OptIn(ExperimentalTestApi::class)
class OfflineJourneyTest {
    @get:Rule
    val screen = createEmptyComposeRule()
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val app = instrumentation.targetContext.applicationContext as MinosApp

    /** An emulator without hardware acceleration needs minutes where a phone needs moments. */
    @Before
    fun waitForSlowDevices() {
        IdlingPolicies.setIdlingResourceTimeout(5, TimeUnit.MINUTES)
        IdlingPolicies.setMasterPolicyTimeout(5, TimeUnit.MINUTES)
    }

    private fun sees(text: String) = screen.waitUntil(PATIENCE) { screen.onAllNodesWithText(text, substring = true).fetchSemanticsNodes().isNotEmpty() }

    private fun tap(text: String) {
        sees(text)
        screen.onAllNodesWithText(text, substring = true).onFirst().performClick()
    }

    private fun type(hint: String, text: String) {
        sees(hint)
        screen.onNode(hasSetTextAction() and hasText(hint)).performTextInput(text)
    }

    private fun keep(name: String) {
        screen.waitForIdle()
        val picture = instrumentation.uiAutomation.takeScreenshot() ?: return
        File(app.getExternalFilesDir(null), "$name.png").outputStream().use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    /** Opens the app with text shared from another one, as "Szukaj w Minos" does. */
    private fun look(text: String): Activity {
        if (app.engine.state.value !is EngineHost.State.Ready) {
            runBlocking { app.updates.import { File("/data/local/tmp/minos-data.zip").inputStream() } }
            app.engine.start()
            screen.waitUntil(PATIENCE) { app.engine.state.value is EngineHost.State.Ready }
        }
        val start = Intent(Intent.ACTION_PROCESS_TEXT).setClass(app, MainActivity::class.java)
            .setType("text/plain").putExtra(Intent.EXTRA_PROCESS_TEXT, text).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return instrumentation.startActivitySync(start)
    }

    @Test
    fun aSearchLeadsToAGroupedCase() {
        look("E11")
        sees("Wariant zerowy")
        keep("1-search")

        screen.onNodeWithText("Gruper").performClick()
        tap("Zasadnicze")
        type("Rozpoznanie: kod lub nazwa", "E11")
        tap("Wariant zerowy")
        tap("Dodaj procedurę")
        type("Procedura: kod lub nazwa", "100.01")
        tap("Użyj wpisanego kodu")
        for ((field, day) in listOf("Przyjęcie" to ", 8 grudnia 2026", "Wypis" to ", 10 grudnia 2026")) {
            screen.onNodeWithText(field).performScrollTo()
            tap(field)
            tap(day)
            tap("Ustaw datę")
            screen.waitForIdle()
        }
        screen.onNode(hasText("Wiek", substring = true) and hasSetTextAction()).performScrollTo().performTextInput("40")
        screen.onNodeWithText("Oddział").performScrollTo()
        keep("2-case")
        tap("Oddział")
        type("Oddział: nazwa lub kod", "interna")
        tap("interna (choroby")
        sees("A01 · 13\u00a0586\u00a0pkt")
        screen.onNodeWithText("Pokaż").performClick()
        sees("Dlaczego ta grupa?")
        keep("3-result")
    }

    @Test
    fun theJgpCatalogueOpensFromThePhone() {
        val activity = look("A01")
        sees("Zabiegi wewnątrzczaszkowe")
        screen.onAllNodesWithText("JGP").onLast().performClick()
        var title = ""
        screen.waitUntil(PATIENCE) {
            instrumentation.runOnMainSync { title = page(activity.window.decorView)?.takeIf { it.progress == 100 }?.title.orEmpty() }
            title.contains("JGP")
        }
        Thread.sleep(SETTLE)
        keep("4-jgp")
    }

    private fun page(view: android.view.View): WebView? = when (view) {
        is WebView -> view
        is android.view.ViewGroup -> (0 until view.childCount).firstNotNullOfOrNull { page(view.getChildAt(it)) }
        else -> null
    }

    private companion object {
        const val PATIENCE = 300_000L
        const val SETTLE = 5_000L
    }
}
