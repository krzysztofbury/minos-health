package pl.minoshealth.app.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import java.time.ZoneId
import kotlinx.coroutines.launch
import pl.minoshealth.app.BuildConfig
import pl.minoshealth.app.MinosApp
import pl.minoshealth.app.data.Release
import pl.minoshealth.app.data.Reports
import pl.minoshealth.app.engine.EngineHost

private const val UNLOCK_TAPS = 7
private val WARSAW = ZoneId.of("Europe/Warsaw")

private fun built(release: Release) = polish(release.builtAt.atZone(WARSAW).toLocalDate())
private fun megabytes(release: Release) = "${(release.sizeBytes + 999_999) / 1_000_000} MB"

/** What data the phone holds and how old they are. Newer ones come by themselves; a file is for those who set phones up. */
@Composable
fun DataScreen(app: MinosApp, engine: EngineHost.State, onOpen: (Place) -> Unit) {
    val state by app.updates.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) app.scope.launch {
            app.updates.import { context.contentResolver.openInputStream(uri) }
            if (app.updates.state.value.pending != null) app.engine.start()
        }
    }
    var taps by rememberSaveable { mutableStateOf(0) }
    val unlocked = taps >= UNLOCK_TAPS
    val busy = state.progress != null || engine == EngineHost.State.Starting
    val active = state.active
    Column(Modifier.fillMaxSize()) {
        TitleBand("Dane w telefonie")
        Column(Modifier.verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Panel(null) {
                when {
                    engine == EngineHost.State.Starting -> Text("Otwieram dane", style = MaterialTheme.typography.bodyLarge)
                    engine == EngineHost.State.Failed -> {
                        Text(
                            "Danych nie udało się otworzyć." + if (app.updates.automatic) " Pobiorą się od nowa przez Wi-Fi." else " Wczytaj je jeszcze raz z pliku.",
                            Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                            style = MaterialTheme.typography.bodyLarge,
                            color = Tokens.bad,
                        )
                        FilledTonalButton({ app.engine.start() }, Modifier.fillMaxWidth(), enabled = !busy) { Text("Spróbuj otworzyć jeszcze raz") }
                    }
                    active == null -> Text(
                        "Słowniki i Gruper działają bez internetu, gdy dane są już w telefonie." +
                            if (app.updates.automatic) " Pobiorą się same przez Wi-Fi." else "",
                        style = MaterialTheme.typography.bodyLarge,
                    )
                    else -> {
                        Heading("Wersja z ${built(active)}, ${megabytes(active)}")
                        Small("Wyszukiwarka i Gruper korzystają tylko z tych danych. Wpisane słowa, kody i przypadki nie opuszczają telefonu.")
                    }
                }
                val pending = state.pending
                val waiting = state.waiting
                when {
                    engine == EngineHost.State.Starting -> Unit
                    !app.updates.automatic -> Small("Wersja testowa: automatyczne pobieranie ruszy, gdy serwis zacznie publikować dane.")
                    pending != null -> Text("Nowa wersja z ${built(pending)} jest gotowa. Włączy się sama, gdy wyjdziesz z aplikacji.", style = MaterialTheme.typography.bodyMedium)
                    waiting != null && !busy -> {
                        Text("Nowa wersja z ${built(waiting)} pobierze się sama przez Wi-Fi.", style = MaterialTheme.typography.bodyMedium)
                        FilledTonalButton({ app.scope.launch { app.updates.download() } }, Modifier.fillMaxWidth()) {
                            Text("Pobierz teraz, do ${megabytes(waiting)}")
                        }
                    }
                    active != null && engine is EngineHost.State.Ready -> Small("Nowe wersje pobierają się i włączają same." + app.updates.checkedAt?.let { " Sprawdzono ${polish(it.atZone(WARSAW).toLocalDate())}." }.orEmpty())
                }
                state.progress?.takeIf { it > 0 }?.let { progress ->
                    LinearProgressIndicator({ progress }, Modifier.fillMaxWidth())
                    Small("Pobieranie i sprawdzanie danych")
                }
                // Why: a file that arrived whole is no good news while the data do not open.
                state.message?.takeIf { state.failed || engine != EngineHost.State.Failed }?.let {
                    Text(
                        it,
                        Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                        style = MaterialTheme.typography.bodyMedium,
                        color = if (state.failed) Tokens.bad else Tokens.ok,
                    )
                }
                // Why: a test build has no other way to its first data.
                if (unlocked || (!app.updates.automatic && engine !is EngineHost.State.Ready)) {
                    TextButton(onClick = { picker.launch(arrayOf("application/zip", "application/octet-stream")) }, Modifier.fillMaxWidth(), enabled = !busy) {
                        Text("Wczytaj z pliku")
                    }
                }
            }
            Statistics(app.reports)
            Menu {
                if (engine is EngineHost.State.Ready) {
                    MenuRow("Źródła, wersje i licencje", "Dokumenty NFZ, RSK i WHO, z których powstały dane") { onOpen(Place.Documents) }
                }
                MenuRow("Napisz, czego brakuje", "kontakt@minoshealth.pl") {
                    try {
                        context.startActivity(Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:kontakt@minoshealth.pl")))
                    } catch (error: ActivityNotFoundException) {
                        app.updates.say("Napisz na adres kontakt@minoshealth.pl.")
                    }
                }
                MenuRow("Polityka prywatności serwisu", "Strona, wymaga internetu") { open(context, BuildConfig.SITE + "/polityka-prywatnosci") }
                MenuRow("Regulamin", "Strona, wymaga internetu", last = true) { open(context, BuildConfig.SITE + "/regulamin") }
            }
            Small("Minos Health ${BuildConfig.VERSION_NAME}. Pokazuje treść oficjalnych słowników i nie zastępuje dokumentacji medycznej ani decyzji NFZ.", Modifier.pointerInput(Unit) { detectTapGestures { taps++ } })
        }
    }
}

/** What the app reports, in the words of the decision that allowed it, and the switch that stops it. */
@Composable
private fun Statistics(reports: Reports) {
    var allowed by remember { mutableStateOf(reports.allowed) }
    Panel(null) {
        Row(
            Modifier.fillMaxWidth().toggleable(allowed, role = Role.Switch) {
                reports.allowed = it
                allowed = it
            },
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text("Anonimowe statystyki", style = MaterialTheme.typography.titleSmall)
                Small("Które ekrany są otwierane i w którym miejscu aplikacja przestała działać. Nigdy wpisane słowa, kody ani przypadki. Liczy je Plausible w Unii Europejskiej.")
                if (!reports.active) Small("Ta wersja testowa niczego nie liczy ani nie wysyła.")
            }
            Switch(allowed, onCheckedChange = null)
        }
    }
}
