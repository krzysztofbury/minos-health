package pl.minoshealth.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import java.time.LocalDate
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.reference.Branch
import pl.minoshealth.reference.CodePage
import pl.minoshealth.reference.Entry
import pl.minoshealth.reference.Membership
import pl.minoshealth.reference.NoteKind
import pl.minoshealth.reference.Rank
import pl.minoshealth.reference.Worth

private const val OPEN_GROUPS = 6
private val NOTES = mapOf(
    NoteKind.INCLUDES to "Obejmuje", NoteKind.EXCLUDES to "Nie obejmuje", NoteKind.TERM to "Terminy w źródle",
    NoteKind.MODIFIER to "Podział dodatkowy", NoteKind.NOTE to "Uwagi",
)
private val TABLES = mapOf(
    "10to11_one" to "ICD-10 do ICD-11, jedna kategoria", "10to11_many" to "ICD-10 do ICD-11, wiele kategorii",
    "11to10_one" to "ICD-11 do ICD-10, jedna kategoria",
)
private val CREDITS = mapOf(
    Source.ICD10 to "Treść i układ: Rejestr Systemów Kodowania (RSK) i Biuro Światowej Organizacji Zdrowia w Polsce, licencja CC BY-NC-SA 3.0 IGO. " +
        "Tłumaczenie polskie nie pochodzi od WHO.",
    Source.ICD9 to "Nazwa, status i daty: Centralne Zasoby Słownikowe NFZ. Miejsce w hierarchii i uwagi oznaczone jako skoroszyt: skoroszyt ICD-9 PL NFZ tej samej wersji.",
    Source.ICD11 to "Treść: polska wersja językowa ICD-11 (MMS) z Rejestru Systemów Kodowania (RSK), wersja przedostateczna, licencja CC BY-ND 4.0. " +
        "Tłumaczenie nie zostało dokonane przez WHO i WHO nie ponosi za nie odpowiedzialności; wiążąca jest oryginalna wersja angielska (https://icd.who.int). " +
        "ICD-11 nie obowiązuje jeszcze w Polsce i nie służy do rozliczeń NFZ.",
)

/** One code: which JGP groups list it and for how much, then everything the dictionary says. */
@Composable
fun CodeScreen(engine: EngineHost, place: Place.Code, dataset: String, onDay: (LocalDate) -> Unit, onOpen: (Place) -> Unit, onGroup: (Coded) -> Unit) {
    val day = place.day ?: today()
    Reading(engine, "Strona kodu", place, day, dataset, read = { it.page(place.source.system, place.code, day) }) { page ->
        if (page == null) Notice("Nie ma kodu ${place.code} w słowniku ${place.source.label} obowiązującym ${polish(day)}.")
        else Page(page, place, day, onDay, onOpen, onGroup)
    }
}

@Composable
private fun Page(page: CodePage, place: Place.Code, day: LocalDate, onDay: (LocalDate) -> Unit, onOpen: (Place) -> Unit, onGroup: (Coded) -> Unit) {
    val details = page.details
    val groups = page.groups.orEmpty()
    val source = place.source
    // Why: with no group to show, the dictionary's own text is the answer, so it starts open.
    val folds = rememberFolds(*(if (groups.isEmpty()) arrayOf("notes", "children", "maps") else emptyArray()))
    // Why: with several groups their points must compare at a glance, before any conditions.
    val cards = rememberFolds(*(groups.singleOrNull()?.let { arrayOf(it.catalog + it.code) } ?: emptyArray()))
    fun code(target: Source, code: String) = onOpen(Place.Code(target, code, place.day))

    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 32.dp)) {
        item(key = "head") { Head(page, source) }
        // Why: a chapter is no diagnosis or procedure, so saying that no group lists it would only confuse.
        if (page.groups != null && (groups.isNotEmpty() || details.children.isEmpty())) {
            item(key = "lead") {
                Column(Modifier.padding(horizontal = 16.dp)) {
                    val worth = groups.mapNotNull(::headline).let { Worth(groups.size, it.minOrNull(), it.maxOrNull()) }
                    span(worth)?.let { Text(it, style = MaterialTheme.typography.headlineMedium) }
                    Text(lead(source, groups, day), style = MaterialTheme.typography.bodyLarge)
                    if (source == Source.ICD10) {
                        Small("Grupy zabiegowe często nie wymieniają rozpoznania. Sprawdź także stronę wykonanej procedury ICD-9.", Modifier.padding(top = 6.dp))
                    }
                }
            }
        }
        if (source != Source.ICD11 && (page.groups == null || groups.isNotEmpty() || details.children.isEmpty())) {
            item(key = "day") {
                Column(Modifier.padding(start = 16.dp, end = 4.dp)) {
                    if (page.groups == null) Text("Brak zweryfikowanej charakterystyki JGP dla tego dnia.", style = MaterialTheme.typography.bodyMedium)
                    DayRow("Grupy na dzień", day, onDay = onDay)
                }
            }
        }
        if (source != Source.ICD11 && details.children.isEmpty()) {
            item(key = "group") {
                FilledTonalButton({ onGroup(Coded(place.code, details.entry.label.trim())) }, Modifier.fillMaxWidth().padding(16.dp, 4.dp, 16.dp, 12.dp)) {
                    Text("Policz przypadek w Gruperze")
                }
            }
        }
        for ((title, wanted) in listOf("Grupy zabiegowe" to true, "Grupy zachowawcze" to false, "Bez wiersza katalogu na ten dzień" to null)) {
            val chosen = groups.filter { it.procedural == wanted }
            if (chosen.isEmpty()) continue
            if (groups.size > OPEN_GROUPS) item(key = title) { Heading("$title (${chosen.size})", Modifier.padding(16.dp, 14.dp, 16.dp, 4.dp)) }
            items(chosen, key = { it.catalog + it.code }) { group ->
                GroupRow(group, group.catalog + group.code in cards, { cards.toggle(group.catalog + group.code) }) { onOpen(Place.Group(group.code, place.day)) }
            }
        }
        if (details.notes.isNotEmpty()) {
            part(folds, "notes", "Opis i uwagi" + if (page.supported) " (skoroszyt NFZ)" else "") {
                for (kind in NoteKind.entries) {
                    val own = details.notes.filter { it.kind == kind }
                    if (own.isEmpty()) continue
                    item { Small(NOTES.getValue(kind), Modifier.padding(16.dp, 10.dp, 16.dp, 2.dp)) }
                    items(own) { LinkRow(it.code, it.text, onClick = null) }
                }
            }
        }
        if (details.children.isNotEmpty()) {
            part(folds, "children", "Kody podrzędne (${details.children.size}${if (details.cut) "+" else ""})") {
                branches(details.children, 0) { code(source, it) }
                if (details.cut) item { Notice("Pokazano pierwsze pozycje. Użyj wyszukiwania, aby znaleźć pozostałe.") }
            }
        }
        if (page.counterparts.isNotEmpty()) {
            val target = if (source == Source.ICD11) Source.ICD10 else Source.ICD11
            part(folds, "maps", "Odpowiedniki w ${target.label}") {
                for ((table, rows) in page.counterparts.groupBy { it.table }) {
                    item { Small("Tabela WHO: ${TABLES[table] ?: table}", Modifier.padding(16.dp, 10.dp, 16.dp, 2.dp)) }
                    items(rows) { row -> LinkRow(row.code, row.title, onClick = row.code?.takeIf { row.known }?.let { { code(target, it) } }) }
                }
                item {
                    Small(
                        "Wiersze tabel WHO bez zmian. Strona ICD-10 tabel to ICD-10 WHO 2019, nie polskie wydanie 2008. Tabele nie określają rodzaju odpowiedniości i nie służą do rozliczeń NFZ.",
                        Modifier.padding(16.dp, 10.dp),
                    )
                }
            }
        }
        if (page.shared.isNotEmpty()) {
            part(folds, "shared", "Procedury w tych samych grupach") {
                item { Small("Wspólna obecność na listach załącznika 9, nie typowe leczenie ani kwalifikacja hospitalizacji.", Modifier.padding(16.dp, 10.dp)) }
                items(page.shared) { item ->
                    val more = if (item.groups.size > 20) " i ${item.groups.size - 20} innych" else ""
                    LinkRow(item.code, item.label, "Wspólne grupy (${item.catalog}): ${item.groups.take(20).joinToString(", ")}$more") { code(Source.ICD9, item.code) }
                }
            }
        }
        facts(page, folds)
        page.rank?.let { rank -> rank(rank, folds) }
        val around = details.path + details.siblings
        if (around.isNotEmpty()) {
            part(folds, "place", "Miejsce w słowniku") {
                items(details.path) { entry -> Neighbour(source, entry, null, onOpen, place.day) }
                items(details.siblings) { entry -> Neighbour(source, entry, "sąsiedni kod", onOpen, place.day) }
            }
        }
        item(key = "credit") { Small(CREDITS.getValue(source), Modifier.padding(16.dp, 14.dp)) }
    }
}

@Composable
private fun Head(page: CodePage, source: Source) {
    val entry = page.details.entry
    Column(Modifier.padding(16.dp, 8.dp, 16.dp, 14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        entry.code?.let { CodeChip(it) }
        Text(entry.label.trim(), Modifier.semantics { heading() }, style = MaterialTheme.typography.titleLarge)
        Small("${source.label}, wersja ${page.edition.version}" + page.rank?.let { " · " + summary(it) }.orEmpty())
        page.details.attributes.find { it.key == "status" }?.value?.takeIf { it != "A" }?.let { Badge("Status $it w CZS") }
        if (source == Source.ICD11) Badge("Wersja przedostateczna ICD-11: nie obowiązuje i nie służy do rozliczeń NFZ")
        if (!entry.canonical) Badge("Pozycja tylko w skoroszycie NFZ, bez odpowiednika w CZS")
    }
}

private fun summary(rank: Rank) = if (rank.rank == null) "Brak w wykazie rang SZP" else "Ranga ${rank.rank}"

fun lead(source: Source, groups: List<Membership>, day: LocalDate): String {
    if (groups.isEmpty()) return "Brak na jawnych listach grup JGP na ${polish(day)}. Nie jest to dowód wykluczenia."
    val noun = if (source == Source.ICD9) "Ta procedura" else "To rozpoznanie"
    val priced = groups.mapNotNull(::headline)
    val span = when {
        priced.isEmpty() || groups.size > 8 -> ""
        priced.min() == priced.max() -> points(priced.min())
        else -> "od ${points(priced.min())} do ${points(priced.max())}"
    }
    val part = if (span.isNotEmpty() && priced.size < groups.size) "w ${priced.size} z nich " else ""
    val worth = if (span.isEmpty()) "" else ": ${part}hospitalizacja $span bazowych"
    return "$noun występuje w ${groups.size} ${if (groups.size == 1) "grupie" else "grupach"} JGP$worth."
}

private fun headline(group: Membership): Long? = group.values.find { it.measure == HOSPITALIZATION }?.amount

@Composable
private fun GroupRow(group: Membership, open: Boolean, onToggle: () -> Unit, onOpen: () -> Unit) {
    val name = (group.name ?: group.title).removePrefix(group.code + " ").trimEnd(' ', '*')
    Column {
        LinkRow(
            group.code, name,
            listOfNotNull(
                "Katalog ${group.catalog}".takeIf { group.catalog != "1a" }, "brak wiersza katalogu".takeIf { group.name == null },
                "warunek jeszcze nie zinterpretowany".takeIf { !group.interpreted },
            ).joinToString(" · ").ifEmpty { null },
            value = headline(group)?.let(::points),
            onClick = onToggle,
        )
        if (open) {
            Column(Modifier.fillMaxWidth().padding(16.dp, 10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Terms(group.clauses)
                Values(group.values.filter { it.measure != HOSPITALIZATION })
                group.notes?.let { Small("Uwagi w katalogu: $it") }
                TextButton(onClick = onOpen) { Text("Otwórz grupę ${group.code}") }
            }
        }
    }
}

private fun LazyListScope.branches(rows: List<Branch>, depth: Int, onCode: (String) -> Unit) {
    for (row in rows) {
        item { LinkRow(row.entry.code, row.entry.label, "Lista skrócona".takeIf { row.cut }, depth, onClick = row.entry.code?.let { { onCode(it) } }) }
        branches(row.members, depth + 1, onCode)
    }
}

private fun LazyListScope.facts(page: CodePage, folds: Folds) {
    val shown = page.details.attributes.filter { it.key != "evidence_kind" && it.value.isNotBlank() && (it.key != "status" || it.value != "A") }
    if (shown.isEmpty()) return
    part(folds, "facts", "Dane ze słownika") {
        items(shown) { FactRow(it.name, if (it.key == "data_od" || it.key == "data_do") polishText(it.value) else it.value) }
    }
}

private fun LazyListScope.rank(rank: Rank, folds: Folds) = part(folds, "rank", summary(rank) + ": rola w JGP") {
    item {
        Column(Modifier.padding(16.dp, 10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (rank.rank == null) Small("Brak pozycji w wykazie rang nie oznacza rangi 0 ani braku znaczenia w grupowaniu.")
            else Small("Nazwa w wykazie rang: ${rank.title} (${rank.worksheet})")
            Small("Algorytm ${rank.version}. Ranga opisuje rolę w algorytmie, nie priorytet kliniczny ani możliwość rozliczenia.")
        }
    }
}

@Composable
private fun Neighbour(source: Source, entry: Entry, note: String?, onOpen: (Place) -> Unit, day: LocalDate?) {
    val code = entry.code
    val node = entry.node
    LinkRow(code, entry.label, note) {
        if (code != null) onOpen(Place.Code(source, code, day)) else if (node != null) onOpen(Place.Level(source, node, entry.label))
    }
}
