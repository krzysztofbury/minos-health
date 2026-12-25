package pl.minoshealth.app.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.TextAutoSize
import androidx.compose.foundation.text.input.InputTransformation
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.clearText
import androidx.compose.foundation.text.input.maxLengthTrim
import androidx.compose.foundation.text.input.setTextAndPlaceCursorAtEnd
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.SuggestionChip
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import pl.minoshealth.app.R
import pl.minoshealth.app.Tab

const val SETTLE_MS = 40L
private const val FIRST = 4
private const val ALL = 40
private val EXAMPLES = listOf("kolonoskopia", "przepuklina", "endoproteza", "J18")

/** What a search looks through; everything but ICD-11, which settles nothing yet. */
enum class Reach(val label: String, val sources: List<Source>) {
    ALL("Wszystko", listOf(Source.JGP, Source.ICD9, Source.ICD10)),
    GROUPS("Grupy JGP", listOf(Source.JGP)),
    PROCEDURES("Procedury", listOf(Source.ICD9)),
    DIAGNOSES("Rozpoznania", listOf(Source.ICD10)),
    ICD11("ICD-11", listOf(Source.ICD11)),
}

private fun alone(source: Source): Reach = Reach.entries.first { it.sources == listOf(source) }

/** The search as the user left it, in memory only: neither queries nor opened codes are ever stored. */
class Searching {
    // Why: the field owns its text, so fast typing never races with a search that redraws the screen.
    val typed = TextFieldState()
    var query: String
        get() = typed.text.toString()
        set(value) = typed.setTextAndPlaceCursorAtEnd(value)
    var reach by mutableStateOf(Reach.ALL)
    var found by mutableStateOf<Answered?>(null)
    var recent by mutableStateOf(emptyList<Hit>())
        private set

    /** The start screen's facts and the bundle they come from. */
    var home by mutableStateOf<Pair<String, Home>?>(null)

    /** Counts the times the user asked for the field itself, by its tab or a launcher shortcut. */
    var wanted by mutableStateOf(0)

    fun remember(hit: Hit) {
        recent = (listOf(hit.copy(note = null)) + recent.filter { it.source != hit.source || it.code != hit.code }).take(4)
    }

    fun forget() {
        recent = emptyList()
    }
}

@Composable
fun SearchScreen(lookup: Lookup, dataset: String?, searching: Searching, go: (Tab, Source?) -> Unit, onOpen: (Hit) -> Unit) {
    val focusManager = LocalFocusManager.current
    val field = remember { FocusRequester() }
    val list = rememberReadingList()
    val query = searching.query
    var asked by remember { mutableStateOf(query to searching.reach) }

    LaunchedEffect(searching.wanted) {
        if (searching.wanted > 0) {
            field.requestFocus()
            searching.wanted = 0
        }
    }
    LaunchedEffect(dataset) {
        if (dataset != null && searching.home?.first != dataset) searching.home = lookup.home()?.let { dataset to it }
    }
    LaunchedEffect(query, searching.reach, dataset) {
        if (dataset == null || !searchable(query)) {
            searching.found = null
            return@LaunchedEffect
        }
        if (searching.found != null) delay(SETTLE_MS)
        searching.found = lookup.find(query, searching.reach.sources, if (searching.reach == Reach.ALL) FIRST else ALL)
        if (asked != query to searching.reach) {
            asked = query to searching.reach
            list.scrollToItem(0)
        }
    }
    BackHandler(enabled = query.isNotEmpty()) { searching.query = "" }

    Column(Modifier.fillMaxSize()) {
        Band {
            val low = low()
            if (!low) Brand(Modifier.padding(16.dp, 10.dp, 16.dp, 0.dp))
            SearchField(searching.typed, "Nazwa albo kod", field, if (low) Modifier.padding(16.dp, 4.dp) else Modifier.padding(16.dp, 10.dp, 16.dp, 14.dp)) {
                Icon(painterResource(R.drawable.ic_search), null)
            }
        }
        Reaches(searching.reach) { searching.reach = it }
        HorizontalDivider(color = Tokens.line)
        LazyColumn(Modifier.fillMaxSize().imePadding(), list, PaddingValues(bottom = 24.dp)) {
            val open: (Hit) -> Unit = { focusManager.clearFocus(); searching.remember(it); onOpen(it) }
            val found = searching.found
            if (found == null) start(searching, query, go, open) else results(found, searching, open)
        }
    }
}

/** The one field every search is typed into. */
@Composable
fun SearchField(state: TextFieldState, hint: String, focus: FocusRequester, modifier: Modifier = Modifier, icon: @Composable (() -> Unit)? = null) {
    val focusManager = LocalFocusManager.current
    OutlinedTextField(
        state = state,
        modifier = modifier.fillMaxWidth().focusRequester(focus),
        // Why: with the largest letters the hint shrinks rather than lose its end.
        placeholder = { Text(hint, autoSize = TextAutoSize.StepBased(10.sp, MaterialTheme.typography.bodyLarge.fontSize), maxLines = 1) },
        leadingIcon = icon,
        trailingIcon = {
            // Why: a button that comes and goes would shift the text beside it.
            IconButton(onClick = { state.clearText(); focus.requestFocus() }, enabled = state.text.isNotEmpty()) {
                if (state.text.isNotEmpty()) Icon(painterResource(R.drawable.ic_close), "Wyczyść")
            }
        },
        inputTransformation = InputTransformation.maxLengthTrim(256),
        lineLimits = TextFieldLineLimits.SingleLine,
        shape = MaterialTheme.shapes.medium,
        keyboardOptions = KeyboardOptions(KeyboardCapitalization.None, autoCorrectEnabled = false, imeAction = ImeAction.Search),
        onKeyboardAction = { focusManager.clearFocus() },
        colors = OutlinedTextFieldDefaults.colors(focusedContainerColor = Tokens.surface, unfocusedContainerColor = Tokens.surface),
    )
}

@Composable
private fun Reaches(chosen: Reach, onChoose: (Reach) -> Unit) {
    Row(
        Modifier.horizontalScroll(rememberScrollState()).padding(16.dp, 4.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Reach.entries.forEach { reach -> FilterChip(reach == chosen, { onChoose(reach) }, { Text(reach.label) }) }
    }
}

/** The website's mark and name. */
@Composable
private fun Brand(modifier: Modifier = Modifier) {
    Row(modifier.semantics(mergeDescendants = true) { heading() }, horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(painterResource(R.drawable.ic_mark), null, Modifier.size(32.dp), tint = Color.Unspecified)
        Text(
            buildAnnotatedString {
                append("Minos ")
                withStyle(SpanStyle(fontWeight = FontWeight.Normal)) { append("Health") }
            },
            style = MaterialTheme.typography.titleLarge,
            color = Tokens.surface,
        )
    }
}

private fun LazyListScope.start(searching: Searching, query: String, go: (Tab, Source?) -> Unit, onOpen: (Hit) -> Unit) {
    if (query.isNotBlank()) {
        item { Notice(if (searchable(query)) "Szukam…" else "Wpisz jeszcze znak, aby zobaczyć wyniki.") }
        return
    }
    val home = searching.home?.second
    if (searching.recent.isNotEmpty()) {
        item(key = "recent") { Titled("Ostatnio otwarte") { TextButton(onClick = searching::forget) { Text("Wyczyść listę") } } }
        items(searching.recent, key = { it.source.name + it.code }) { hit -> HitRow(hit, sourced = true) { onOpen(hit) } }
    } else {
        item(key = "examples") { Words(EXAMPLES, Modifier.padding(top = 10.dp)) { searching.query = it } }
    }
    item(key = "shortcuts") { Shortcuts(home, go) }
    home?.catalog?.takeIf { it.frequent.isNotEmpty() }?.let { catalog ->
        item(key = "frequent") {
            Column {
                Titled("Najczęściej rozliczane grupy")
                Small("Hospitalizacje w raportach NFZ, ${polishText(catalog.from.orEmpty())}–${polishText(catalog.to.orEmpty())}. Punkty bazowe.", Modifier.padding(16.dp, 0.dp, 16.dp, 8.dp))
            }
        }
        items(catalog.frequent, key = { "frequent-" + it.code }) { group ->
            val hit = Hit(Source.JGP, group.code, group.name, points = group.points)
            HitRow(hit) { onOpen(hit) }
        }
        item(key = "all") { TextButton({ go(Tab.GROUPS, null) }, Modifier.padding(start = 4.dp)) { Text("Cały katalog JGP") } }
    }
    item(key = "note") { Small("Działa bez internetu. Nie wpisuj danych pacjentów.", Modifier.padding(16.dp, 12.dp)) }
}

@Composable
private fun Titled(title: String, action: @Composable () -> Unit = {}) {
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(start = 16.dp, end = 4.dp, top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        Heading(title, Modifier.weight(1f))
        action()
    }
}

@Composable
private fun Shortcuts(home: Home?, go: (Tab, Source?) -> Unit) {
    fun version(source: Source) = home?.versions?.get(source)?.let { ", wersja $it" }.orEmpty()
    val groups = home?.catalog?.groups
    val tiles: List<@Composable (Modifier) -> Unit> = listOf(
        { Tile(R.drawable.ic_grouper, "Policz przypadek", "Grupa i punkty za pobyt", it) { go(Tab.GROUPER, null) } },
        { Tile(R.drawable.ic_layers, "Katalog JGP", groups?.let { count -> "$count ${plural(count, "grupa", "grupy", "grup")} z punktami" } ?: "Grupy z punktami", it) { go(Tab.GROUPS, null) } },
        { Tile(R.drawable.ic_book, "Słownik ICD-10", "Rozpoznania" + version(Source.ICD10), it) { go(Tab.DICTIONARIES, Source.ICD10) } },
        { Tile(R.drawable.ic_book, "Słownik ICD-9", "Procedury" + version(Source.ICD9), it) { go(Tab.DICTIONARIES, Source.ICD9) } },
    )
    Column(Modifier.padding(16.dp, 14.dp, 16.dp, 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        tiles.chunked(if (largeLetters()) 1 else 2).forEach { row ->
            Row(Modifier.height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                row.forEach { tile -> tile(Modifier.weight(1f)) }
            }
        }
    }
}

@Composable
private fun Tile(icon: Int, title: String, note: String, modifier: Modifier, onClick: () -> Unit) {
    Surface(onClick, modifier.fillMaxHeight(), shape = MaterialTheme.shapes.large, color = Tokens.surface, border = BorderStroke(1.dp, Tokens.line)) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Icon(painterResource(icon), null, Modifier.background(Tokens.accentTint, RoundedCornerShape(10.dp)).padding(8.dp), tint = Tokens.accent)
            Text(title, Modifier.padding(top = 6.dp), style = MaterialTheme.typography.titleSmall)
            Small(note)
        }
    }
}

@Composable
private fun Words(words: List<String>, modifier: Modifier = Modifier, onChoose: (String) -> Unit) {
    Row(modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        words.forEach { word -> SuggestionChip({ onChoose(word) }, { Text(word, style = MaterialTheme.typography.bodyMedium) }) }
    }
}

private fun LazyListScope.results(found: Answered, searching: Searching, onOpen: (Hit) -> Unit) {
    if (found.completions.isNotEmpty()) {
        item(key = "words") { Words(found.completions, Modifier.padding(top = 6.dp)) { searching.query = complete(searching.query, it) } }
    }
    if (found.empty) {
        item(key = "none") {
            Column {
                Notice("Brak wyników dla „${found.query.trim()}”. Sprawdź pisownię albo wpisz samo pierwsze słowo.")
                if (searching.reach != Reach.ALL) TextButton({ searching.reach = Reach.ALL }, Modifier.padding(start = 4.dp)) { Text("Szukaj wszędzie") }
                else TextButton({ searching.reach = Reach.ICD11 }, Modifier.padding(start = 4.dp)) { Text("Szukaj w ICD-11") }
            }
        }
    }
    found.sure.forEach { hits -> section(hits, found.query, searching, onOpen) }
    if (found.loose.isNotEmpty()) {
        item(key = "loose") {
            Column(Modifier.padding(16.dp, 18.dp, 16.dp, 0.dp)) {
                Small("Mniej pewne dopasowania")
                found.loose.forEach { hits ->
                    TextButton({ searching.reach = alone(hits.source) }, contentPadding = PaddingValues(0.dp, 10.dp)) { Text("Zobacz w: ${alone(hits.source).label}") }
                }
            }
        }
    }
}

private fun LazyListScope.section(hits: Hits, query: String, searching: Searching, onOpen: (Hit) -> Unit) {
    val name = hits.source.name
    item(key = name) {
        Column(Modifier.padding(16.dp, 14.dp, 16.dp, 6.dp)) {
            Text(alone(hits.source).label, Modifier.semantics { heading() }, style = MaterialTheme.typography.titleSmall, color = Tokens.inkSoft)
            hits.note?.let { Small(it) }
            if (hits.failed) Small("Nie udało się przeszukać tego słownika.", color = Tokens.bad)
        }
    }
    items(hits.items, key = { name + it.code }) { hit -> HitRow(hit, query) { onOpen(hit) } }
    if (hits.more) {
        item(key = "$name-more") {
            if (searching.reach == Reach.ALL) TextButton({ searching.reach = alone(hits.source) }, Modifier.padding(start = 4.dp)) { Text("Więcej: ${alone(hits.source).label}") }
            else Small("To pierwsze ${hits.items.size} wyników. Dopisz kolejne słowo, aby zawęzić.", Modifier.padding(16.dp, 12.dp))
        }
    }
}

/** One result: what it is on the left, what it is worth on the right. */
@Composable
fun HitRow(hit: Hit, query: String = "", sourced: Boolean = false, onClick: () -> Unit) {
    val below = largeLetters()
    Column(Modifier.background(Tokens.surface).clickable(onClick = onClick)) {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 60.dp).padding(16.dp, 10.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(marked(hit.label.trimEnd(' ', '*'), query), style = MaterialTheme.typography.bodyMedium)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    CodeChip(hit.code)
                    listOfNotNull(hit.source.label.takeIf { sourced }, hit.note).joinToString(" · ").takeIf(String::isNotEmpty)?.let { Small(it) }
                }
                if (below) Worthy(hit, Alignment.Start)
            }
            if (!below) Worthy(hit, Alignment.End)
        }
        HorizontalDivider(color = Tokens.line)
    }
}

@Composable
private fun Worthy(hit: Hit, side: Alignment.Horizontal) {
    val amount = hit.points?.let(::points) ?: hit.worth?.let(::span)
    val count = hit.worth?.let { groupCount(it.groups) }
    if (amount == null && count == null) return
    Column(horizontalAlignment = side) {
        amount?.let { Text(it, style = MaterialTheme.typography.titleMedium, color = Tokens.accentStrong, textAlign = TextAlign.End) }
        count?.let { Small(it) }
    }
}

private fun marked(label: String, query: String) = buildAnnotatedString {
    append(label)
    marks(label, query).forEach { addStyle(SpanStyle(fontWeight = FontWeight.Bold), it.first, it.last + 1) }
}

@Composable
fun CodeChip(code: String) = Text(
    code,
    Modifier.background(Tokens.codeBackground, RoundedCornerShape(6.dp)).padding(8.dp, 3.dp),
    style = MaterialTheme.typography.titleSmall.copy(fontFamily = Mono),
    color = Tokens.accentStrong,
)

@Composable
fun Notice(text: String, modifier: Modifier = Modifier) {
    Text(text, modifier.padding(16.dp), style = MaterialTheme.typography.bodyMedium, color = Tokens.inkSoft)
    Spacer(Modifier.height(4.dp))
}
