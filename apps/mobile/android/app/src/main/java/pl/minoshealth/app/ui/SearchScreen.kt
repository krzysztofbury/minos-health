package pl.minoshealth.app.ui

import android.content.Context
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import java.io.IOException
import kotlinx.coroutines.delay
import org.json.JSONException
import pl.minoshealth.app.R
import pl.minoshealth.app.engine.LookupFailed

private const val SETTLE_MS = 180L
private const val FIRST = 5
private const val ALL = 20

/** Which dictionaries to search. The only search setting kept; queries never are. */
private class SourceChoice(context: Context) {
    private val preferences = context.getSharedPreferences("search", Context.MODE_PRIVATE)
    var selected by mutableStateOf(
        preferences.getStringSet("sources", null)?.mapNotNull { name -> Source.entries.find { it.name == name } }
            ?.toSet()?.takeIf { it.isNotEmpty() } ?: setOf(Source.ICD10, Source.ICD9, Source.JGP),
    )
        private set

    fun toggle(source: Source) {
        val next = if (source in selected) selected - source else selected + source
        if (next.isEmpty()) return
        selected = next
        preferences.edit().putStringSet("sources", next.map { it.name }.toSet()).apply()
    }
}

@Composable
fun SearchScreen(lookup: Lookup, query: String, focus: Boolean, onQuery: (String) -> Unit, onOpen: (String) -> Unit) {
    val context = LocalContext.current
    val choice = remember { SourceChoice(context) }
    val field = remember { FocusRequester() }
    val focusManager = LocalFocusManager.current
    var answers by remember { mutableStateOf<List<Hits>?>(null) }
    var working by remember { mutableStateOf(false) }
    var expanded by remember { mutableStateOf(emptySet<Source>()) }

    LaunchedEffect(focus) { if (focus) field.requestFocus() }
    LaunchedEffect(query) { expanded = emptySet() }
    LaunchedEffect(query, choice.selected, expanded) {
        if (!searchable(query)) {
            answers = null
            working = false
            return@LaunchedEffect
        }
        working = true
        delay(SETTLE_MS)
        val found = mutableListOf<Hits>()
        for (source in Source.entries.filter { it in choice.selected }) {
            found += try {
                lookup.search(source, query.trim(), if (source in expanded) ALL else FIRST)
            } catch (error: LookupFailed) {
                Hits(source, emptyList(), false, null, failed = true)
            } catch (error: IOException) {
                Hits(source, emptyList(), false, null, failed = true)
            } catch (error: JSONException) {
                Hits(source, emptyList(), false, null, failed = true)
            }
            answers = found.toList()
        }
        working = false
    }

    Column(Modifier.fillMaxSize().imePadding()) {
        OutlinedTextField(
            value = query,
            onValueChange = { if (it.length <= 256) onQuery(it) },
            modifier = Modifier.fillMaxWidth().padding(16.dp, 12.dp, 16.dp, 4.dp).focusRequester(field),
            placeholder = { Text("Kod lub nazwa, np. J18 albo cukrzyca") },
            leadingIcon = { Icon(painterResource(R.drawable.ic_search), null) },
            trailingIcon = {
                if (query.isNotEmpty()) {
                    IconButton(onClick = { onQuery(""); field.requestFocus() }) {
                        Icon(painterResource(R.drawable.ic_close), "Wyczyść")
                    }
                }
            },
            singleLine = true,
            shape = MaterialTheme.shapes.medium,
            keyboardOptions = KeyboardOptions(KeyboardCapitalization.None, autoCorrectEnabled = false, imeAction = ImeAction.Search),
            keyboardActions = KeyboardActions(onSearch = { focusManager.clearFocus() }),
            colors = OutlinedTextFieldDefaults.colors(focusedContainerColor = Tokens.surface, unfocusedContainerColor = Tokens.surface),
        )
        Row(
            Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Source.entries.forEach { source ->
                FilterChip(
                    selected = source in choice.selected,
                    onClick = { choice.toggle(source) },
                    label = { Text(source.label) },
                    modifier = Modifier.defaultMinSize(minHeight = 44.dp),
                )
            }
        }
        Box(Modifier.fillMaxWidth().height(4.dp)) { if (working) LinearProgressIndicator(Modifier.fillMaxWidth()) }
        val shown = answers
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 24.dp)) {
            if (shown == null) {
                item {
                    Text(
                        "Wyniki pojawiają się w trakcie pisania, także bez internetu. Nie wpisuj danych pacjentów.",
                        Modifier.padding(16.dp, 16.dp),
                        style = MaterialTheme.typography.bodyMedium,
                        color = Tokens.muted,
                    )
                }
            } else {
                if (!working && shown.all { it.items.isEmpty() && !it.failed }) {
                    item { Notice("Brak wyników. Sprawdź pisownię albo włącz inny słownik.") }
                }
                shown.filter { it.items.isNotEmpty() || it.failed }.forEach { hits ->
                    item(key = hits.source.name) { SectionHead(hits) }
                    items(hits.items, key = { it.source.name + it.path }) { hit -> HitRow(hit) { focusManager.clearFocus(); onOpen(hit.path) } }
                    if (hits.more && hits.source !in expanded) {
                        item(key = hits.source.name + "-more") {
                            TextButton(onClick = { expanded = expanded + hits.source }, Modifier.padding(start = 4.dp)) {
                                Text("Pokaż więcej: ${hits.source.label}")
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SectionHead(hits: Hits) {
    Column(Modifier.padding(16.dp, 18.dp, 16.dp, 6.dp)) {
        Text(
            "${hits.source.label} ${hits.source.detail}",
            Modifier.semantics { heading() },
            style = MaterialTheme.typography.titleSmall,
            color = Tokens.inkSoft,
        )
        hits.note?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = Tokens.muted) }
        AnimatedVisibility(hits.failed) {
            Text("Nie udało się przeszukać tego słownika.", style = MaterialTheme.typography.bodySmall, color = Tokens.bad)
        }
    }
}

@Composable
fun HitRow(hit: Hit, onClick: () -> Unit) {
    Column(Modifier.background(Tokens.surface).clickable(onClick = onClick)) {
        Row(Modifier.fillMaxWidth().padding(16.dp, 12.dp), verticalAlignment = Alignment.Top) {
            CodeChip(hit.code)
            Column(Modifier.weight(1f).padding(start = 12.dp, top = 2.dp)) {
                Text(hit.label, style = MaterialTheme.typography.bodyMedium)
                hit.note?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = Tokens.muted) }
                hit.points?.let {
                    Text(points(it) + " bazowych", style = MaterialTheme.typography.titleSmall, color = Tokens.inkSoft)
                }
            }
        }
        HorizontalDivider(color = Tokens.line)
    }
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
