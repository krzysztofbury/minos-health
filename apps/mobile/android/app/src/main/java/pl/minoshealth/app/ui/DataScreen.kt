package pl.minoshealth.app.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import java.time.ZoneId
import kotlinx.coroutines.launch
import pl.minoshealth.app.BuildConfig
import pl.minoshealth.app.MinosApp
import pl.minoshealth.app.data.Release
import pl.minoshealth.app.engine.EngineHost

private fun built(release: Release) = polish(release.builtAt.atZone(ZoneId.of("Europe/Warsaw")).toLocalDate())
private fun megabytes(release: Release) = "${(release.sizeBytes + 999_999) / 1_000_000} MB"

/** What data the phone holds, how old it is, and the only two ways to replace it. */
@Composable
fun DataScreen(app: MinosApp, engine: EngineHost.State, onOpen: (String) -> Unit) {
    val state by app.updates.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) app.scope.launch { app.updates.import { context.contentResolver.openInputStream(uri) } }
    }
    val busy = state.progress != null || engine == EngineHost.State.Starting
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("Dane w telefonie", Modifier.semantics { heading() }, style = MaterialTheme.typography.headlineMedium)
        val active = state.active
        when {
            engine == EngineHost.State.Starting -> Text("Otwieram dane", style = MaterialTheme.typography.bodyLarge)
            engine == EngineHost.State.Failed ->
                Text("Tego zestawu danych nie udało się otworzyć. Pobierz albo wczytaj inny.", color = Tokens.bad)
            active == null -> Text(
                "Słowniki i Gruper działają bez internetu po jednorazowym pobraniu danych. Potem internet jest potrzebny tylko do aktualizacji.",
                style = MaterialTheme.typography.bodyLarge,
            )
            else -> {
                Text("Wersja z ${built(active)}, ${megabytes(active)}", style = MaterialTheme.typography.titleMedium)
                Text("Wyszukiwarka i Gruper korzystają tylko z tych danych i nic nie wysyłają.", style = MaterialTheme.typography.bodyMedium, color = Tokens.muted)
            }
        }
        state.pending?.takeIf { engine != EngineHost.State.Starting }?.let { pending ->
            Text("Nowa wersja z ${built(pending)} jest gotowa. Włączy się przy następnym uruchomieniu aplikacji.", style = MaterialTheme.typography.bodyMedium)
            Button(onClick = app.engine::start, Modifier.fillMaxWidth(), enabled = !busy) { Text("Włącz teraz") }
        }
        state.progress?.let { progress ->
            LinearProgressIndicator({ progress }, Modifier.fillMaxWidth())
            Text("Pobieranie i sprawdzanie danych", style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
        }
        state.message?.let {
            Text(
                it,
                Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                style = MaterialTheme.typography.bodyMedium,
                color = if (state.failed) Tokens.bad else Tokens.ok,
            )
        }
        val download: () -> Unit = { app.scope.launch { app.updates.download() } }
        if (active == null) Button(download, Modifier.fillMaxWidth(), enabled = !busy) { Text("Pobierz z minoshealth.pl") }
        else OutlinedButton(download, Modifier.fillMaxWidth(), enabled = !busy) { Text("Sprawdź aktualizacje") }
        OutlinedButton(onClick = { picker.launch(arrayOf("application/zip", "application/octet-stream")) }, Modifier.fillMaxWidth(), enabled = !busy) {
            Text("Wczytaj z pliku")
        }
        if (engine is EngineHost.State.Ready) {
            TextButton(onClick = { onOpen("/zrodla") }) { Text("Źródła i wersje dokumentów") }
        }
        TextButton(onClick = { onOpen("/polityka-prywatnosci") }) { Text("Polityka prywatności serwisu") }
        TextButton(onClick = { onOpen("/regulamin") }) { Text("Regulamin") }
        TextButton(onClick = {
            try {
                context.startActivity(Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:kontakt@minoshealth.pl")))
            } catch (error: ActivityNotFoundException) {
                app.updates.say("Napisz na adres kontakt@minoshealth.pl.")
            }
        }) { Text("Napisz, czego brakuje") }
        if (BuildConfig.DEBUG) {
            Text("Czasy na tym telefonie", Modifier.semantics { heading() }, style = MaterialTheme.typography.titleMedium)
            for (line in app.engine.timings.lines()) Text(line, style = MaterialTheme.typography.bodyMedium)
        }
    }
}
