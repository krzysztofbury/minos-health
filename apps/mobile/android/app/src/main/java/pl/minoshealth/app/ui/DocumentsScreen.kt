package pl.minoshealth.app.ui

import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.reference.Document
import pl.minoshealth.reference.notice

private val KINDS = mapOf(
    "icd10-pl" to "Słownik ICD-10", "icd9-pl" to "Słownik ICD-9", "icd11-pl" to "Słownik ICD-11", "catalog" to "Katalog grup JGP, zarządzenie",
    "conditions" to "Charakterystyka grup, załącznik 9 do zarządzenia", "algorithm" to "Algorytm grupera i wykaz rang", "specialty" to "Specjalności komórek",
    "discharge_mode" to "Tryby wypisu", "map" to "Tabele WHO między ICD-10 a ICD-11", "statistics" to "Statystyka JGP z dane.gov.pl",
)

/** Every document the data on the phone comes from, with its licence. */
@Composable
fun DocumentsScreen(engine: EngineHost, dataset: String) {
    val context = LocalContext.current
    Reading(engine, "Źródła", dataset, read = { it.documents }) { documents: List<Document> ->
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp, 8.dp, 16.dp, 32.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            items(documents) { document ->
                Panel("${KINDS[document.kind] ?: document.kind} ${document.version}".trim()) {
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Small(document.publisher)
                        if (document.license.isNotEmpty()) Small("Licencja: ${document.license}")
                        document.notices.forEach { Small(it) }
                    }
                    if (document.url.startsWith("https://")) TextButton(onClick = { open(context, document.url) }) { Text("Dokument źródłowy (wymaga internetu)") }
                }
            }
            item {
                Panel("Formy polskich słów i pisma") {
                    Small("Morfeusz 2 i słownik SGJP (licencja BSD-2-Clause) oraz krój Atkinson Hyperlegible (licencja OFL).")
                    LICENSES.forEach { (name, text) -> Folded(name, false) { Small(remember(name) { text(context) }) } }
                }
            }
        }
    }
}

private val LICENSES = listOf<Pair<String, (Context) -> String>>(
    "Licencja Morfeusz 2" to { _ -> notice("morfeusz2") },
    "Licencja SGJP" to { _ -> notice("sgjp") },
    "Licencja kroju pisma" to { context -> context.assets.open("OFL.txt").use { it.readBytes().toString(Charsets.UTF_8) } },
)
