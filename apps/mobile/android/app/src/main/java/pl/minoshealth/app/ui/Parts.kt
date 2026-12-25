package pl.minoshealth.app.ui

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.collectIsDraggedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.text.TextAutoSize
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.io.IOException
import java.time.LocalDate
import pl.minoshealth.app.BuildConfig
import pl.minoshealth.app.R
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.reference.Reference

/** Shows what [read] finds; a bundle that cannot be read says so and never looks like an empty answer. */
@Composable
fun <T> Reading(engine: EngineHost, vararg keys: Any?, read: (Reference) -> T, content: @Composable (T) -> Unit) {
    var found by remember(*keys) { mutableStateOf<Result<T>?>(null) }
    LaunchedEffect(*keys) {
        found = try {
            Result.success(engine.ask(read))
        } catch (error: IOException) {
            Result.failure(error)
        }
    }
    found?.fold({ content(it) }) { Notice("Nie udało się odczytać danych. To nie oznacza, że kodu lub grupy nie ma.") }
}

@Composable
fun Small(text: String, modifier: Modifier = Modifier, color: Color = Tokens.muted) =
    Text(text, modifier, style = MaterialTheme.typography.bodySmall, color = color)

/** The top of every screen: the product's colour from the status bar down, with the screen's one main control in it. */
@Composable
fun Band(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) =
    Column(modifier.fillMaxWidth().background(Tokens.accentStrong), content = content)

/** A phone on its side has room for a control or for its decoration, not for both. */
@Composable
fun low(): Boolean = LocalConfiguration.current.screenHeightDp < 480

/** Letters so large that a name and its points no longer fit side by side. */
@Composable
fun largeLetters(): Boolean = LocalDensity.current.fontScale >= 1.5f

/** The name of a segment: it shrinks before it breaks or loses its end. */
@Composable
fun SegmentName(name: String) {
    val style = MaterialTheme.typography.labelMedium
    Text(name, autoSize = TextAutoSize.StepBased(7.sp, style.fontSize), style = style, softWrap = false, maxLines = 1)
}

@Composable
fun TitleBand(title: String, action: @Composable () -> Unit = {}, content: @Composable ColumnScope.() -> Unit = {}) = Band {
    val low = low()
    Row(Modifier.fillMaxWidth().defaultMinSize(minHeight = if (low) 48.dp else 64.dp).padding(start = 16.dp, end = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(title, Modifier.weight(1f).semantics { heading() }, style = if (low) MaterialTheme.typography.titleMedium else MaterialTheme.typography.headlineMedium, color = Tokens.surface)
        action()
    }
    content()
}

/** Stays above every screen while a test bundle is open: its names look real enough to be taken for errors. */
@Composable
fun InventedData() = Text(
    "Dane próbne: nazwy, kody i punkty są zmyślone.",
    Modifier.fillMaxWidth().background(Tokens.warnBackground).padding(16.dp, 8.dp),
    style = MaterialTheme.typography.labelMedium, color = Tokens.warn,
)

/** The one number a page is opened for. */
@Composable
fun Points(amount: String, note: String, modifier: Modifier = Modifier) {
    Surface(modifier.fillMaxWidth(), shape = MaterialTheme.shapes.large, color = Tokens.accentTint) {
        Column(Modifier.padding(16.dp, 12.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(amount, style = MaterialTheme.typography.headlineLarge, color = Tokens.accentStrong)
            Text(note, style = MaterialTheme.typography.bodyMedium, color = Tokens.inkSoft)
        }
    }
}

/** Where a menu's row leads, with a line on what is there. */
@Composable
fun MenuRow(title: String, note: String?, last: Boolean = false, onClick: () -> Unit) {
    Column(Modifier.clickable(onClick = onClick)) {
        Row(Modifier.fillMaxWidth().defaultMinSize(minHeight = 56.dp).padding(16.dp, 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(title, style = MaterialTheme.typography.titleSmall)
                note?.let { Small(it) }
            }
            Icon(painterResource(R.drawable.ic_chevron), null, tint = Tokens.accent)
        }
        if (!last) HorizontalDivider(color = Tokens.line)
    }
}

/** Rows that belong together, on one card. */
@Composable
fun Menu(modifier: Modifier = Modifier, rows: @Composable ColumnScope.() -> Unit) =
    Surface(modifier, shape = MaterialTheme.shapes.large, color = Tokens.surface, border = BorderStroke(1.dp, Tokens.line)) { Column(content = rows) }

@Composable
fun Heading(text: String, modifier: Modifier = Modifier) =
    Text(text, modifier.semantics { heading() }, style = MaterialTheme.typography.titleMedium)

@Composable
fun Panel(title: String?, modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Surface(modifier, shape = MaterialTheme.shapes.large, color = Tokens.surface, border = BorderStroke(1.dp, Tokens.line)) {
        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            title?.let { Heading(it) }
            content()
        }
    }
}

@Composable
fun Folded(title: String, open: Boolean, content: @Composable ColumnScope.() -> Unit) {
    var shown by rememberSaveable(title) { mutableStateOf(open) }
    Column {
        TextButton(onClick = { shown = !shown }) { Text(if (shown) "Ukryj: $title" else title) }
        AnimatedVisibility(shown) {
            Column(Modifier.padding(horizontal = 12.dp), verticalArrangement = Arrangement.spacedBy(6.dp), content = content)
        }
    }
}

/** Which parts of a long page are unfolded, kept while the page is on the way back. */
class Folds(private val open: Set<String>, private val change: (Set<String>) -> Unit) {
    operator fun contains(key: String) = key in open
    fun toggle(key: String) = change(if (key in open) open - key else open + key)
}

@Composable
fun rememberFolds(vararg open: String): Folds {
    var keys by rememberSaveable { mutableStateOf(open.toList()) }
    return Folds(keys.toSet()) { keys = it.toList() }
}

/** A titled part of a lazy page; its rows are composed only while it is open and on screen. */
fun LazyListScope.part(folds: Folds, key: String, title: String, rows: LazyListScope.() -> Unit) {
    item(key = "part-$key") { FoldRow(title, key in folds) { folds.toggle(key) } }
    if (key in folds) rows()
}

@Composable
fun FoldRow(title: String, open: Boolean, count: Int? = null, onClick: () -> Unit) {
    Column(Modifier.background(Tokens.surface).clickable(onClick = onClick).semantics { stateDescription = if (open) "rozwinięte" else "zwinięte" }) {
        Row(Modifier.fillMaxWidth().defaultMinSize(minHeight = 52.dp).padding(16.dp, 12.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(title, Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.titleSmall)
            count?.let { Small(it.toString(), Modifier.padding(horizontal = 8.dp)) }
            Icon(painterResource(R.drawable.ic_chevron), null, Modifier.rotate(if (open) 90f else 0f), tint = Tokens.accent)
        }
        HorizontalDivider(color = Tokens.line)
    }
}

/** A code or a titled part of a dictionary that opens another page. */
@Composable
fun LinkRow(code: String?, label: String, note: String? = null, indent: Int = 0, value: String? = null, onClick: (() -> Unit)?) {
    val open = if (onClick == null) Modifier else Modifier.clickable(onClick = onClick)
    val below = largeLetters()
    val worth: @Composable (Modifier) -> Unit = { place -> value?.let { Text(it, place, style = MaterialTheme.typography.titleSmall, color = Tokens.accentStrong) } }
    Column(Modifier.background(Tokens.surface).then(open)) {
        Row(Modifier.fillMaxWidth().defaultMinSize(minHeight = 48.dp).padding((16 + indent * 14).dp, 11.dp, 16.dp, 11.dp), verticalAlignment = Alignment.Top) {
            code?.let { CodeChip(it) }
            Column(Modifier.weight(1f).padding(start = if (code == null) 0.dp else 12.dp, top = 2.dp)) {
                Text(label, style = if (code == null) MaterialTheme.typography.titleSmall else MaterialTheme.typography.bodyMedium)
                note?.let { Small(it) }
                if (below) worth(Modifier.padding(top = 4.dp))
            }
            if (!below) worth(Modifier.padding(start = 12.dp, top = 2.dp))
        }
        HorizontalDivider(color = Tokens.line)
    }
}

/** A list under a text field: a finger on it wants to read, and the keyboard covers half. */
@Composable
fun rememberReadingList(): LazyListState {
    val list = rememberLazyListState()
    val focus = LocalFocusManager.current
    val dragged by list.interactionSource.collectIsDraggedAsState()
    LaunchedEffect(dragged) { if (dragged) focus.clearFocus() }
    return list
}

@Composable
fun FactRow(name: String, value: String) {
    Column(Modifier.background(Tokens.surface)) {
        Column(Modifier.fillMaxWidth().padding(16.dp, 10.dp)) {
            Small(name)
            Text(value, style = MaterialTheme.typography.bodyMedium)
        }
        HorizontalDivider(color = Tokens.line)
    }
}

@Composable
fun Badge(text: String) = Text(
    text,
    Modifier.background(Tokens.warnBackground, MaterialTheme.shapes.small).padding(10.dp, 6.dp),
    style = MaterialTheme.typography.bodySmall,
    color = Tokens.warn,
)

/** The day an answer holds for, always in view and one tap from another day. */
@Composable
fun DayRow(label: String, day: LocalDate, modifier: Modifier = Modifier, onDay: (LocalDate) -> Unit) {
    var asking by remember { mutableStateOf(false) }
    Row(modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text("$label ${polish(day)}", Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        if (day != today()) TextButton(onClick = { onDay(today()) }) { Text("Dziś") }
        TextButton(onClick = { asking = true }) { Text("Zmień dzień") }
    }
    if (asking) DayPicker(day, null, false, { chosen -> asking = false; chosen?.let(onDay) }) { asking = false }
}

fun open(context: Context, url: String) {
    try {
        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (error: ActivityNotFoundException) {
        android.widget.Toast.makeText(context, "Brak przeglądarki. Adres: $url", android.widget.Toast.LENGTH_LONG).show()
    }
}

/** Something only the website has; it says that it needs the internet. */
@Composable
fun WebLink(text: String, path: String) {
    val context = LocalContext.current
    TextButton(onClick = { open(context, BuildConfig.SITE + path) }) { Text("$text (strona, wymaga internetu)") }
}
