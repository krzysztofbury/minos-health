package pl.minoshealth.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import java.time.LocalDate
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.reference.Act
import pl.minoshealth.reference.Change
import pl.minoshealth.reference.Clause
import pl.minoshealth.reference.GroupCard
import pl.minoshealth.reference.Settled
import pl.minoshealth.reference.Sheet9
import pl.minoshealth.reference.Snapshot
import pl.minoshealth.reference.Tally
import pl.minoshealth.reference.Value

@Composable
fun Terms(clauses: List<Clause>) {
    if (clauses.isEmpty()) return
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Small("Warunek NFZ")
        clauses.forEach {
            if (it.alternative) Small("lub")
            Text(it.text, style = MaterialTheme.typography.bodyMedium)
        }
    }
}

@Composable
fun Values(values: List<Value>) {
    val order = MEASURES.keys.toList()
    values.sortedBy { order.indexOf(it.measure) }.forEach {
        Row(Modifier.fillMaxWidth()) {
            Text(MEASURES[it.measure] ?: it.measure, Modifier.weight(1f).padding(end = 12.dp), style = MaterialTheme.typography.bodySmall, color = Tokens.inkSoft)
            Text(value(it), style = MaterialTheme.typography.bodySmall, fontWeight = FontWeight.SemiBold)
        }
    }
}

@Composable
fun ActNote(act: Act, day: LocalDate) {
    Small("Zarządzenie ${act.number} z ${polish(act.published)}, świadczenia od ${polish(act.from)}.")
    if (act.beyond(day)) Small("Według źródeł sprawdzonych do ${polish(act.known)}; późniejszego zarządzenia te dane nie znają.")
}

/** One group: the points and the condition first, evidence one tap away. */
@Composable
fun GroupScreen(engine: EngineHost, place: Place.Group, dataset: String, onDay: (LocalDate) -> Unit, onOpen: (Place) -> Unit) {
    val day = place.day ?: today()
    Reading(engine, "Karta grupy", place, day, dataset, read = { it.card(day, place.code) }) { card ->
        if (card != null) Card(card, onDay, onOpen)
        else Column {
            Notice("Grupy ${place.code} nie ma w katalogu na ten dzień.")
            DayRow("Katalog na dzień", day, Modifier.padding(horizontal = 16.dp), onDay)
        }
    }
}

@Composable
private fun Card(card: GroupCard, onDay: (LocalDate) -> Unit, onOpen: (Place) -> Unit) {
    val folds = rememberFolds("notes")
    val context = LocalContext.current
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 32.dp)) {
        item(key = "head") {
            Column(Modifier.padding(16.dp, 8.dp, 16.dp, 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                CodeChip(card.code)
                Text(card.name.trimEnd(' ', '*'), Modifier.semantics { heading() }, style = MaterialTheme.typography.titleLarge)
                Small(
                    listOfNotNull("Katalog ${card.catalog}", card.product?.let { "produkt $it" }, "grupa zabiegowa".takeIf { card.procedural == true }).joinToString(" · "),
                )
                val points = card.values.find { it.measure == HOSPITALIZATION }?.amount
                if (points != null) {
                    Text(points(points), style = MaterialTheme.typography.headlineLarge)
                    Small("hospitalizacja, punkty bazowe bez modyfikatorów")
                } else {
                    Badge(if (card.window == null) "Charakterystyka opisuje grupę, ale katalog nie ma dla niej wiersza na ten dzień" else "Brak wartości w katalogu na ten dzień")
                }
                Values(card.values.filter { it.measure != HOSPITALIZATION })
            }
        }
        item(key = "terms") {
            Panel(null, Modifier.padding(horizontal = 16.dp)) {
                val terms = card.terms
                if (terms == null) Text("Brak zweryfikowanej charakterystyki dla tego dnia i katalogu.", style = MaterialTheme.typography.bodyMedium)
                else {
                    Terms(terms.clauses)
                    if (!terms.interpreted) Small("Tego zapisu jeszcze nie zinterpretowano w całości, więc Gruper pozostawia go nierozstrzygniętym.", color = Tokens.warn)
                }
            }
        }
        items(card.terms?.lists.orEmpty()) { list ->
            val kind = if (list.system == "icd9-pl") "procedury" else "rozpoznania"
            LinkRow(list.label, "Lista: $kind", "${list.codes} ${plural(list.codes, "pozycja", "pozycje", "pozycji")}") {
                onOpen(Place.Codes(list.catalog, list.id, list.label, card.day))
            }
        }
        card.notes?.takeIf { it.isNotBlank() }?.let { notes ->
            // Why: some are settlement limits, so they stay in view like the points.
            part(folds, "notes", "Uwagi w katalogu") {
                item { Text(notes.lines().filter(String::isNotBlank).joinToString("\n"), Modifier.padding(16.dp, 10.dp), style = MaterialTheme.typography.bodyMedium) }
            }
        }
        item(key = "day") {
            Column(Modifier.padding(start = 16.dp, end = 4.dp, top = 8.dp)) {
                DayRow("Katalog na dzień", card.day, onDay = onDay)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    card.before?.let { day -> OutlinedButton(onClick = { onDay(day) }) { Text("Wcześniej: ${polish(day)}") } }
                    card.after?.let { day -> OutlinedButton(onClick = { onDay(day) }) { Text("Od ${polish(day)}") } }
                }
            }
        }
        card.settled?.let { settled -> part(folds, "settled", "Rozliczenia NFZ") { item { Statistics(settled) } } }
        if (card.scopes.isNotEmpty()) {
            part(folds, "scopes", "Zakresy świadczeń (${card.scopes.size})") { items(card.scopes) { LinkRow(null, it.label, MARKERS[it.marker], onClick = null) } }
        }
        card.terms?.let { terms ->
            part(folds, "lines", "Zapis źródłowy") {
                items(terms.lines) { FactRow("wiersz ${it.row}", it.text) }
                item { SheetNote(terms.source) }
            }
        }
        part(folds, "act", "Wydanie katalogu") {
            item {
                Column(Modifier.padding(16.dp, 10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    ActNote(card.act, card.day)
                    Small("Podstawa: ${card.act.evidence}")
                    card.window?.let { window ->
                        Small("Wiersz Lp. ${window.ordinal} stosuje się do świadczeń od ${polish(window.from)}${window.to?.let { " do " + polish(it) }.orEmpty()}. ${window.evidence}")
                    }
                    Small("SHA-256 skoroszytu: ${card.act.sha256}")
                    TextButton(onClick = { open(context, card.act.url) }) { Text("Zarządzenie na stronie NFZ (wymaga internetu)") }
                }
            }
        }
        item(key = "reading") {
            Small(
                "Charakterystyka referencyjna, nie wynik grupowania. Obecność kodu na liście nie oznacza kwalifikacji przypadku ani możliwości rozliczenia.",
                Modifier.padding(16.dp, 14.dp),
            )
        }
    }
}

@Composable
private fun SheetNote(source: Sheet9) {
    val context = LocalContext.current
    Column(Modifier.padding(16.dp, 10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Small("Źródło: załącznik 9 do zarządzenia ${source.act}, ${source.worksheet}. ${source.publisher}. ${source.license}")
        source.notices.forEach { Small(it) }
        TextButton(onClick = { open(context, source.url) }) { Text("Skoroszyt NFZ (wymaga internetu)") }
    }
}

private fun stays(tally: Tally?): String = when {
    tally == null -> "brak danych"
    tally.low == tally.high -> grouped(tally.low.toLong())
    else -> "od ${grouped(tally.low.toLong())} do ${grouped(tally.high.toLong())}"
}

private fun settledPoints(points: Long?): String = points?.let { grouped((it + 5_000) / 10_000) + "\u00a0pkt" } ?: "brak danych"

@Composable
private fun Statistics(settled: Settled) {
    Column(Modifier.padding(16.dp, 10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Small(
            "Statystyka rozliczonych hospitalizacji z raportów NFZ (${settled.dataset}, licencja ${settled.license}). To nie reguła grupowania: punkty rozliczone, " +
                "nie punkty bazowe. NFZ ukrywa liczby mniejsze niż 5, dlatego część wartości to przedziały.",
        )
        if (settled.months.isEmpty()) Text("Raporty NFZ nie wykazują rozliczeń tej grupy.", style = MaterialTheme.typography.bodyMedium)
        val from = settled.from
        val to = settled.to
        if (from != null && to != null) {
            Text("Od ${polishText(from)} do ${polishText(to)} (${settled.span} mies.)", style = MaterialTheme.typography.titleSmall)
            Text("Hospitalizacje: ${stays(settled.stays)}", style = MaterialTheme.typography.bodyMedium)
            Text("Punkty rozliczone: ${settledPoints(settled.points)}", style = MaterialTheme.typography.bodyMedium)
            settled.levels.forEach { Small("${it.name}: ${stays(it.stays)}, ${settledPoints(it.points)}") }
        }
        if (settled.months.isNotEmpty()) {
            Folded("Miesiące", false) {
                settled.months.asReversed().forEach {
                    Small("${polishText(it.month)}: ${stays(it.stays)}, ${settledPoints(it.points)}" + if (it.provisional) " (dane wstępne)" else "")
                }
            }
        }
    }
}

/** The codes of one source list, in its own order. */
@Composable
fun CodesScreen(engine: EngineHost, place: Place.Codes, dataset: String, onOpen: (Place) -> Unit) {
    Reading(engine, "Lista kodów", place, dataset, read = { it.list(place.day, place.catalog, place.id) }) { list ->
        if (list == null) Notice("Tej listy nie ma w charakterystyce na ten dzień.")
        else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 32.dp)) {
            item {
                Column(Modifier.padding(16.dp, 8.dp, 16.dp, 12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Lista ${list.label}", Modifier.semantics { heading() }, style = MaterialTheme.typography.titleLarge)
                    Small("Katalog ${list.catalog}, ${list.total} ${plural(list.total, "pozycja źródłowa", "pozycje źródłowe", "pozycji źródłowych")}, ${polish(place.day)}")
                }
            }
            items(list.members) { member ->
                val source = Source.of(list.system)
                LinkRow(member.code, member.text, "brak odpowiednika w słowniku".takeIf { !member.known }, onClick = source?.takeIf { member.known }?.let { { onOpen(Place.Code(it, member.code, place.day.takeIf { day -> day != today() })) } })
            }
            item { SheetNote(list.source) }
        }
    }
}

private class Compared(val before: LocalDate?, val after: LocalDate, val changes: List<Change>?)

/** What the last change of the catalogue before a day changed. */
@Composable
fun ChangesScreen(engine: EngineHost, place: Place.Changes, dataset: String, onOpen: (Place) -> Unit) {
    Reading(engine, "Zmiany w katalogu", place, dataset, read = { reference ->
        val edge = reference.calendar.drop(1).lastOrNull { it <= place.day } ?: reference.calendar.drop(1).firstOrNull()
        val before = edge?.minusDays(1)
        Compared(before, edge ?: place.day, before?.let { reference.changes(it, edge) })
    }) { found ->
        val changes = found.changes
        if (found.before == null || changes == null) Notice("Te dane obejmują jedno wydanie katalogu, więc nie ma czego porównać.")
        else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 32.dp)) {
            item {
                Text(
                    "Od ${polish(found.after)} zmienia się ${changes.size} ${plural(changes.size, "grupa", "grupy", "grup")}.",
                    Modifier.padding(16.dp, 8.dp, 16.dp, 12.dp),
                    style = MaterialTheme.typography.titleMedium,
                )
            }
            items(changes) { change ->
                val shown = change.after ?: change.before
                LinkRow(change.code, shown?.name.orEmpty(), difference(change)) { onOpen(Place.Group(change.code, if (change.after == null) found.before else found.after)) }
            }
        }
    }
}

fun difference(change: Change): String {
    val before = change.before ?: return "Nowa grupa: " + (headline(change.after)?.let(::points) ?: "brak wartości")
    val after = change.after ?: return "Grupa usunięta"
    val old = before.values.associateBy(Value::measure)
    val new = after.values.associateBy(Value::measure)
    val values = MEASURES.keys.filter { old[it] != new[it] }.map { "${MEASURES[it]}: ${old[it]?.let(::value) ?: "brak"}, teraz ${new[it]?.let(::value) ?: "brak"}" }
    val fields = listOfNotNull(
        "nazwa".takeIf { before.name != after.name }, "kod produktu".takeIf { before.product != after.product }, "rozdział".takeIf { before.chapter != after.chapter },
        "oznaczenie zabiegowe".takeIf { before.procedural != after.procedural }, "zakresy świadczeń".takeIf { before.scopes != after.scopes }, "uwagi".takeIf { before.notes != after.notes },
    )
    return (values + if (fields.isEmpty()) emptyList() else listOf("Zmieniono: " + fields.joinToString(", "))).joinToString("\n")
}

private fun headline(snapshot: Snapshot?): Long? = snapshot?.values?.find { it.measure == HOSPITALIZATION }?.amount
