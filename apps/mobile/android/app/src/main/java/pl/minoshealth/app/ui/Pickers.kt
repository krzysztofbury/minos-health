package pl.minoshealth.app.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.core.view.WindowCompat
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import kotlinx.coroutines.delay
import pl.minoshealth.app.R
import pl.minoshealth.reference.Scope
import pl.minoshealth.reference.Ward

private val CODE = Regex("(?=.*\\d)[A-Z0-9][A-Z0-9.\\-]{0,15}")

/** A dialog window does not inherit the activity's dark status-bar icons. */
@Composable
private fun DarkIcons() {
    val view = LocalView.current
    SideEffect {
        val window = (view.parent as? DialogWindowProvider)?.window ?: return@SideEffect
        WindowCompat.getInsetsController(window, view).run {
            isAppearanceLightStatusBars = true
            isAppearanceLightNavigationBars = true
        }
    }
}

/** A full screen for one choice: the field on top, answers right under it, the keyboard below. */
@Composable
private fun PickerPage(
    hint: String,
    query: String,
    onQuery: (String) -> Unit,
    onClose: () -> Unit,
    content: @Composable () -> Unit,
) {
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        DarkIcons()
        BackHandler(onBack = onClose)
        val field = remember { FocusRequester() }
        LaunchedEffect(Unit) { field.requestFocus() }
        Column(Modifier.fillMaxSize().background(Tokens.canvas).safeDrawingPadding().imePadding()) {
            Row(Modifier.fillMaxWidth().padding(4.dp, 8.dp, 16.dp, 8.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onClose) { Icon(painterResource(R.drawable.ic_back), "Wróć") }
                OutlinedTextField(
                    query,
                    { if (it.length <= 256) onQuery(it) },
                    Modifier.weight(1f).focusRequester(field),
                    placeholder = { Text(hint) },
                    singleLine = true,
                    shape = MaterialTheme.shapes.medium,
                    colors = OutlinedTextFieldDefaults.colors(focusedContainerColor = Tokens.surface, unfocusedContainerColor = Tokens.surface),
                )
            }
            content()
        }
    }
}

@Composable
fun CodePicker(lookup: Lookup, source: Source, onPick: (Coded) -> Unit, onClose: () -> Unit) {
    var query by remember { mutableStateOf("") }
    var hits by remember { mutableStateOf<Hits?>(null) }
    LaunchedEffect(query) {
        if (!searchable(query)) {
            hits = null
            return@LaunchedEffect
        }
        delay(60)
        hits = lookup.search(source, query.trim(), 20)
    }
    val hint = if (source == Source.ICD10) "Rozpoznanie: kod lub nazwa" else "Procedura: kod lub nazwa"
    PickerPage(hint, query, { query = it }, onClose) {
        val shown = hits
        val typed = query.trim().uppercase()
        val exact = shown != null && CODE.matches(typed) && shown.items.none { it.code == typed }
        if (shown != null && shown.items.isEmpty() && !exact) {
            Notice(if (shown.failed) "Nie udało się przeszukać słownika." else "Brak wyników. Sprawdź pisownię.")
        }
        shown?.note?.let { Notice(it) }
        LazyColumn {
            // Why: as on the website, a coder may enter a valid code the dictionary in force does not list.
            if (exact) item { HitRow(Hit(source, typed, "Użyj wpisanego kodu", "Brak go w słowniku.")) { onPick(Coded(typed, "Kod spoza słownika")) } }
            items(shown?.items.orEmpty(), key = { it.code }) { hit -> HitRow(hit) { onPick(Coded(hit.code, hit.label)) } }
        }
    }
}

@Composable
fun WardPicker(wards: List<Ward>, onPick: (Ward) -> Unit, onClose: () -> Unit) {
    var query by remember { mutableStateOf("") }
    val words = fold(query).split(' ').filter { it.isNotEmpty() }
    val shown = wards.filter { ward ->
        val text = fold("${ward.code} ${ward.name} ${ward.official}")
        words.all { it in text }
    }.take(60)
    PickerPage("Oddział: nazwa lub kod", query, { query = it }, onClose) {
        if (shown.isEmpty()) Notice("Brak oddziału o takiej nazwie lub kodzie.")
        LazyColumn {
            items(shown) { ward ->
                Column(Modifier.background(Tokens.surface).clickable { onPick(ward) }) {
                    Row(Modifier.fillMaxWidth().padding(16.dp, 12.dp)) {
                        CodeChip(ward.code)
                        Column(Modifier.padding(start = 12.dp)) {
                            Text(ward.name, style = MaterialTheme.typography.bodyMedium)
                            if (ward.official != ward.name) {
                                Text(ward.official, style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
                            }
                        }
                    }
                    HorizontalDivider(color = Tokens.line)
                }
            }
        }
    }
}

@Composable
fun ScopePicker(scopes: List<Scope>, onPick: (Scope) -> Unit, onClose: () -> Unit) {
    var query by remember { mutableStateOf("") }
    val words = fold(query).split(' ').filter { it.isNotEmpty() }
    PickerPage("Zakres świadczeń", query, { query = it }, onClose) {
        LazyColumn {
            items(scopes.filter { scope -> fold(scope.label).let { text -> words.all(text::contains) } }) { scope -> LinkRow(null, scope.label) { onPick(scope) } }
        }
    }
}

@Composable
fun DischargePicker(modes: List<Named>, onPick: (Named?) -> Unit, onClose: () -> Unit) {
    PickerList("Tryb wypisu", listOf<Named?>(null) + modes, onClose) { mode ->
        Row(Modifier.fillMaxWidth().clickable { onPick(mode) }.padding(16.dp, 14.dp)) {
            Text(mode?.let { "${it.code}: ${it.name}" } ?: "Nie podano", style = MaterialTheme.typography.bodyMedium)
        }
    }
}

@Composable
private fun <T> PickerList(title: String, entries: List<T>, onClose: () -> Unit, row: @Composable (T) -> Unit) {
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        DarkIcons()
        Column(Modifier.fillMaxSize().background(Tokens.surface).safeDrawingPadding()) {
            Row(Modifier.fillMaxWidth().padding(4.dp, 8.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onClose) { Icon(painterResource(R.drawable.ic_back), "Wróć") }
                Text(title, style = MaterialTheme.typography.titleLarge)
            }
            LazyColumn {
                items(entries) { entry ->
                    row(entry)
                    HorizontalDivider(color = Tokens.line)
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DayPicker(value: LocalDate?, near: LocalDate?, clearable: Boolean, onPick: (LocalDate?) -> Unit, onClose: () -> Unit) {
    fun millis(date: LocalDate) = date.atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()
    val state = rememberDatePickerState(value?.let(::millis), millis(value ?: near ?: today()))
    DatePickerDialog(
        onDismissRequest = onClose,
        confirmButton = {
            TextButton(
                onClick = { state.selectedDateMillis?.let { onPick(Instant.ofEpochMilli(it).atZone(ZoneOffset.UTC).toLocalDate()) } },
                enabled = state.selectedDateMillis != null,
            ) { Text("Ustaw datę") }
        },
        dismissButton = {
            if (clearable && value != null) TextButton(onClick = { onPick(null) }) { Text("Usuń datę") }
            TextButton(onClick = onClose) { Text("Anuluj") }
        },
    ) { DatePicker(state) }
}
