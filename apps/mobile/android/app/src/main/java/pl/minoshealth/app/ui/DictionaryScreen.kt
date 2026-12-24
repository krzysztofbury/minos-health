package pl.minoshealth.app.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.reference.Entry
import pl.minoshealth.reference.Listing

private val DICTIONARIES = listOf(Source.ICD10, Source.ICD9, Source.ICD11)

/** The chapters of one dictionary; each opens like any other code. */
@Composable
fun DictionaryScreen(engine: EngineHost, dataset: String, source: Source, onSource: (Source) -> Unit, onOpen: (Place) -> Unit) {
    Column(Modifier.fillMaxSize()) {
        Text("Słowniki", Modifier.padding(16.dp, 16.dp, 16.dp, 10.dp).semantics { heading() }, style = MaterialTheme.typography.headlineMedium)
        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
            DICTIONARIES.forEachIndexed { index, item ->
                SegmentedButton(
                    selected = item == source,
                    onClick = { onSource(item) },
                    shape = SegmentedButtonDefaults.itemShape(index, DICTIONARIES.size),
                    icon = {},
                    label = { Text(item.label) },
                )
            }
        }
        val day = today()
        Reading(engine, "Spis słownika", source, dataset, day, read = { reference ->
            reference.edition(source.system, day)?.let { it.version to reference.browse(it, null) }
        }) { found ->
            if (found == null) Notice("Te dane nie zawierają słownika ${source.label}.")
            else Level(source, found.second, "${source.label} ${source.detail}, wersja ${found.first}", onOpen)
        }
    }
}

/** What a titled part of a dictionary lists. */
@Composable
fun LevelScreen(engine: EngineHost, dataset: String, place: Place.Level, onOpen: (Place) -> Unit) {
    val day = today()
    Reading(engine, "Spis słownika", place, dataset, day, read = { reference ->
        reference.edition(place.source.system, day)?.let { reference.browse(it, place.node) }
    }) { listing -> if (listing != null) Level(place.source, listing, place.title, onOpen) }
}

@Composable
private fun Level(source: Source, listing: Listing, note: String, onOpen: (Place) -> Unit) {
    val folds = rememberFolds()
    fun open(entry: Entry) {
        val code = entry.code
        val node = entry.node
        if (code != null) onOpen(Place.Code(source, code)) else if (node != null) onOpen(Place.Level(source, node, entry.label))
    }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 32.dp)) {
        item { Small(note, Modifier.padding(16.dp, 12.dp)) }
        items(listing.entries) { entry -> LinkRow(entry.code, entry.label) { open(entry) } }
        if (listing.cut) item { Notice("Pokazano pierwsze pozycje. Użyj wyszukiwania, aby znaleźć pozostałe.") }
        if (listing.unplaced.isNotEmpty()) {
            part(folds, "unplaced", "Kody spoza hierarchii (${listing.unplaced.size}${if (listing.unplacedCut) "+" else ""})") {
                items(listing.unplaced) { entry -> LinkRow(entry.code, entry.label) { open(entry) } }
                if (listing.unplacedCut) item { Notice("Pokazano pierwsze pozycje. Użyj wyszukiwania, aby znaleźć pozostałe.") }
            }
        }
    }
}
