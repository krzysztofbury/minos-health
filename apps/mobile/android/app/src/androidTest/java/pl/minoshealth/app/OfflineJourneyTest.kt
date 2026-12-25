package pl.minoshealth.app

import android.content.Intent
import android.graphics.Bitmap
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
 * The whole offline journey on a device, with the package `scripts.build_mobile_parity` writes:
 *
 *   adb push data.zip /data/local/tmp/minos-data.zip && ./gradlew :app:connectedDebugAndroidTest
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
    private fun look(text: String) {
        if (app.engine.state.value !is EngineHost.State.Ready) {
            runBlocking { app.updates.import { File("/data/local/tmp/minos-data.zip").inputStream() } }
            app.engine.start()
            screen.waitUntil(PATIENCE) { app.engine.state.value is EngineHost.State.Ready }
        }
        val start = Intent(Intent.ACTION_PROCESS_TEXT).setClass(app, MainActivity::class.java)
            .setType("text/plain").putExtra(Intent.EXTRA_PROCESS_TEXT, text).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        instrumentation.startActivitySync(start)
    }

    @Test
    fun aSearchLeadsToAGroupedCase() {
        look("A05")
        sees("Incydentaloma nadnerczy")
        keep("1-search")

        screen.onNodeWithText("Gruper").performClick()
        tap("Zasadnicze")
        type("Rozpoznanie: kod lub nazwa", "A05")
        tap("Incydentaloma nadnerczy")
        tap("Dodaj procedurę")
        type("Procedura: kod lub nazwa", "03.958")
        tap("Operacja klasyczna")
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
        sees("Żadna grupa nie spełnia warunków")
        screen.onNodeWithText("Pokaż").performClick()
        sees("Pozostali kandydaci")
        keep("3-result")
    }

    @Test
    fun theJgpCatalogueOpensFromThePhone() {
        look("A01")
        sees("Operacja przepukliny w kresie białej")
        screen.onAllNodesWithText("JGP").onLast().performClick()
        sees("Grupy JGP")
        sees("Katalog 1a")
        keep("4-jgp")
    }

    private companion object {
        const val PATIENCE = 300_000L
    }
}
