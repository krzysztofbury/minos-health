package pl.minoshealth.app.ui

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import java.time.LocalDate
import pl.minoshealth.app.R
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.reference.Catalog
import pl.minoshealth.reference.Listed
import pl.minoshealth.reference.Scope

val MARKERS = mapOf(1 to "pierwszy z zakresów w nagłówku", 2 to "drugi z zakresów w nagłówku", 3 to "wszystkie zakresy w nagłówku")

/** How the reader left the catalogue; kept while a group is open. */
data class CatalogChoice(val day: LocalDate? = null, val scope: Scope? = null, val filter: String = "")

private class Found(val catalog: Catalog?, val calendar: List<LocalDate>)

@Composable
fun CatalogScreen(engine: EngineHost, dataset: String, choice: CatalogChoice, onChoice: (CatalogChoice) -> Unit, onOpen: (Place) -> Unit) {
    val day = choice.day ?: today()
    Column(Modifier.fillMaxSize().imePadding()) {
        TitleBand("Grupy JGP") { Filter(choice, onChoice) }
        DayRow("Katalog na dzień", day, Modifier.padding(start = 16.dp, end = 4.dp)) { onChoice(choice.copy(day = it.takeIf { it != today() })) }
        Reading(engine, day, choice.scope, dataset, read = { Found(it.catalog(day, choice.scope?.position), it.calendar) }) { found ->
            val catalog = found.catalog
            if (catalog == null) {
                Notice("Brak zweryfikowanego katalogu JGP dla tego dnia. Dane obejmują świadczenia od ${found.calendar.firstOrNull()?.let(::polish) ?: "nieznanej daty"}.")
            } else {
                Groups(catalog, found.calendar, choice, day, onChoice, onOpen)
            }
        }
    }
}

@Composable
private fun Filter(choice: CatalogChoice, onChoice: (CatalogChoice) -> Unit) {
    OutlinedTextField(
        choice.filter,
        { if (it.length <= 80) onChoice(choice.copy(filter = it)) },
        Modifier.fillMaxWidth().padding(16.dp, 0.dp, 16.dp, 14.dp),
        placeholder = { Text("Filtruj, np. H21 albo endoproteza") },
        leadingIcon = { Icon(painterResource(R.drawable.ic_search), null) },
        trailingIcon = {
            if (choice.filter.isNotEmpty()) IconButton(onClick = { onChoice(choice.copy(filter = "")) }) { Icon(painterResource(R.drawable.ic_close), "Wyczyść") }
        },
        singleLine = true,
        shape = MaterialTheme.shapes.medium,
        colors = OutlinedTextFieldDefaults.colors(focusedContainerColor = Tokens.surface, unfocusedContainerColor = Tokens.surface),
    )
}

/** Every word of the filter must appear in the code or the name, with or without Polish letters. */
fun matching(groups: List<Listed>, filter: String): List<Listed> {
    val words = fold(filter).split(' ').filter(String::isNotEmpty)
    return if (words.isEmpty()) groups else groups.filter { group -> fold("${group.code} ${group.name}").let { text -> words.all(text::contains) } }
}

@Composable
private fun Groups(catalog: Catalog, calendar: List<LocalDate>, choice: CatalogChoice, day: LocalDate, onChoice: (CatalogChoice) -> Unit, onOpen: (Place) -> Unit) {
    var picking by remember { mutableStateOf(false) }
    val folds = rememberFolds()
    // Why: a single chapter has nothing to choose between, so its groups show at once.
    val alone = remember(catalog) { catalog.groups.distinctBy(Listed::chapter).size == 1 }
    val shown = remember(catalog, choice.filter) { matching(catalog.groups, choice.filter) }
    Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        FilterChip(choice.scope != null, { picking = true }, label = { Text(choice.scope?.label ?: "Wszystkie zakresy świadczeń") })
        if (choice.scope != null) TextButton(onClick = { onChoice(choice.copy(scope = null)) }) { Text("Wszystkie zakresy") }
        if (calendar.size > 1) TextButton(onClick = { onOpen(Place.Changes(day)) }) { Text("Co się zmieniło?") }
    }
    LazyColumn(Modifier.fillMaxSize(), rememberReadingList(), contentPadding = PaddingValues(bottom = 32.dp)) {
        if (shown.isEmpty()) item { Notice(if (choice.filter.isEmpty()) "Brak grup dla tego wyboru w tym dniu." else "Żadna grupa nie pasuje do filtra.") }
        for ((sheet, listed) in shown.groupBy(Listed::catalog)) {
            item(key = sheet) { Small("Katalog $sheet, ${listed.size} ${plural(listed.size, "grupa", "grupy", "grup")}", Modifier.padding(16.dp, 14.dp, 16.dp, 6.dp)) }
            for ((position, groups) in listed.groupBy(Listed::position)) {
                val key = "$sheet-$position"
                // Why: a filtered list is short and already the answer, so nothing in it stays folded.
                val open = choice.filter.isNotBlank() || (key in folds) != alone
                item(key = key) { FoldRow(groups.first().chapter, open, groups.size) { folds.toggle(key) } }
                if (open) items(groups, key = { "$key-${it.code}" }) { group ->
                    LinkRow(group.code, group.name, group.marker?.let(MARKERS::get), value = group.points?.let(::points) ?: "brak wartości") {
                        onOpen(Place.Group(group.code, choice.day))
                    }
                }
            }
        }
        item(key = "act") {
            Column(Modifier.padding(16.dp, 16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Small("Punkty bazowe za hospitalizację według katalogu, bez modyfikatorów. To nie są punkty do rozliczenia.")
                ActNote(catalog.act, day)
            }
        }
    }
    if (picking) ScopePicker(catalog.scopes, { picking = false; onChoice(choice.copy(scope = it)) }) { picking = false }
}
