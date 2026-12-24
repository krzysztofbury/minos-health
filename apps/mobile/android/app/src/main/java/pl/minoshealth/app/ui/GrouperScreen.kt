package pl.minoshealth.app.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Checkbox
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.SegmentedButton
import androidx.compose.material3.SegmentedButtonDefaults
import androidx.compose.material3.SingleChoiceSegmentedButtonRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInParent
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt
import kotlinx.coroutines.launch
import org.json.JSONObject
import pl.minoshealth.app.R

private sealed interface Asking {
    data object Principal : Asking
    data object Secondary : Asking
    data object Procedure : Asking
    data object WardChoice : Asking
    data object Discharge : Asking
    data object Admitted : Asking
    data object Discharged : Asking
    data class ProcedureDay(val index: Int) : Asking
}

@Composable
fun GrouperScreen(model: GrouperModel, lookup: Lookup, onOpen: (String) -> Unit) {
    var asking by remember { mutableStateOf<Asking?>(null) }
    val scroll = rememberScrollState()
    var resultTop by remember { mutableIntStateOf(0) }
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    val case = model.case

    // Why: the age keyboard would otherwise come back over the case once a picker closes.
    LaunchedEffect(asking) { if (asking != null) focus.clearFocus() }

    Column(Modifier.fillMaxSize().imePadding()) {
        Column(Modifier.weight(1f).verticalScroll(scroll).padding(16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Gruper JGP", Modifier.weight(1f).semantics { heading() }, style = MaterialTheme.typography.headlineMedium)
                if (case != Case()) TextButton(onClick = model::clear) { Text("Wyczyść") }
            }
            CaseForm(model) { asking = it }
            Text(
                "Nie wpisuj danych pacjenta. Przypadek zostaje w pamięci telefonu tylko do zamknięcia aplikacji.",
                style = MaterialTheme.typography.bodySmall,
                color = Tokens.muted,
            )
            Column(Modifier.onGloballyPositioned { resultTop = it.positionInParent().y.roundToInt() }) {
                Outcome(model, onOpen)
            }
            TextButton(onClick = { onOpen("/gruper") }) { Text("Kilka oddziałów, produkty lub inna data świadczenia") }
        }
        ResultBar(model) {
            focus.clearFocus()
            scope.launch { scroll.animateScrollTo(resultTop) }
        }
    }

    val close = { asking = null }
    fun put(next: Case) {
        model.change(next)
        asking = null
    }
    when (val now = asking) {
        null -> Unit
        Asking.Principal -> CodePicker(lookup, Source.ICD10, { put(case.copy(principal = it)) }, close)
        Asking.Secondary -> CodePicker(lookup, Source.ICD10, { put(case.copy(secondary = (case.secondary + it).distinctBy(Coded::code))) }, close)
        Asking.Procedure -> CodePicker(lookup, Source.ICD9, { put(case.copy(procedures = case.procedures + it)) }, close)
        Asking.WardChoice -> WardPicker(model.wards, { put(case.copy(ward = it)) }, close)
        Asking.Discharge -> DischargePicker(model.dischargeModes, { put(case.copy(dischargeMode = it)) }, close)
        Asking.Admitted -> DayPicker(case.admitted, case.discharged, false, { put(case.copy(admitted = it)) }, close)
        Asking.Discharged -> DayPicker(case.discharged, case.admitted, false, { put(case.copy(discharged = it)) }, close)
        is Asking.ProcedureDay -> DayPicker(case.procedures.getOrNull(now.index)?.performedOn, case.admitted, true, { day ->
            put(case.copy(procedures = case.procedures.mapIndexed { at, item -> if (at == now.index) item.copy(performedOn = day) else item }))
        }, close)
    }
}

@Composable
private fun CaseForm(model: GrouperModel, ask: (Asking) -> Unit) {
    val case = model.case
    val focus = LocalFocusManager.current
    Panel("Rozpoznanie") {
        val principal = case.principal
        if (principal == null) Choice("Zasadnicze", null) { ask(Asking.Principal) }
        else CodeRow(principal, "zasadnicze", { ask(Asking.Principal) }) { model.change(case.copy(principal = null)) }
        case.secondary.forEach { item ->
            CodeRow(item, "współistniejące", null) { model.change(case.copy(secondary = case.secondary - item)) }
        }
        TextButton(onClick = { ask(Asking.Secondary) }) { Text("Dodaj współistniejące") }
    }
    Panel("Procedury") {
        case.procedures.forEachIndexed { index, item ->
            CodeRow(item, item.performedOn?.let { "wykonano " + polish(it) } ?: "dodaj datę (opcjonalnie)", { ask(Asking.ProcedureDay(index)) }) {
                model.change(case.copy(procedures = case.procedures.filterIndexed { at, _ -> at != index }))
            }
        }
        TextButton(onClick = { ask(Asking.Procedure) }) { Text("Dodaj procedurę") }
    }
    Panel("Pobyt") {
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Choice("Przyjęcie", case.admitted?.let(::polish), Modifier.weight(1f)) { ask(Asking.Admitted) }
            Choice("Wypis", case.discharged?.let(::polish), Modifier.weight(1f)) { ask(Asking.Discharged) }
        }
        case.days?.toInt()?.let { days ->
            val sameDay = if (days == 0) " (przyjęcie i wypis tego samego dnia)" else ""
            Text("Pobyt: $days ${plural(days, "dzień", "dni", "dni")}$sameDay", style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
        }
        OutlinedTextField(
            case.age,
            { text -> model.change(case.copy(age = text.filter(Char::isDigit).take(3))) },
            Modifier.fillMaxWidth(),
            label = { Text("Wiek w ukończonych latach") },
            singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Done),
            keyboardActions = androidx.compose.foundation.text.KeyboardActions(onDone = { focus.clearFocus() }),
            shape = MaterialTheme.shapes.medium,
        )
        Choice("Oddział", case.ward?.let { "${it.name} (${it.code})" }) { ask(Asking.WardChoice) }
        SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
            Mode.entries.forEachIndexed { index, mode ->
                SegmentedButton(
                    selected = case.mode == mode,
                    onClick = { model.change(case.copy(mode = mode)) },
                    shape = SegmentedButtonDefaults.itemShape(index, Mode.entries.size),
                    icon = {},
                    label = { Text(mode.label, style = MaterialTheme.typography.labelMedium, maxLines = 1) },
                )
            }
        }
        Choice("Tryb wypisu (opcjonalnie)", case.dischargeMode?.let { "${it.code}: ${it.name}" }) { ask(Asking.Discharge) }
    }
}

@Composable
private fun Panel(title: String, content: @Composable ColumnScope.() -> Unit) {
    Surface(shape = MaterialTheme.shapes.large, color = Tokens.surface, border = BorderStroke(1.dp, Tokens.line)) {
        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text(title, Modifier.semantics { heading() }, style = MaterialTheme.typography.titleMedium)
            content()
        }
    }
}

@Composable
private fun Choice(label: String, value: String?, modifier: Modifier = Modifier, onClick: () -> Unit) {
    Surface(onClick, modifier.fillMaxWidth(), shape = MaterialTheme.shapes.medium, border = BorderStroke(1.dp, Tokens.lineStrong)) {
        Column(Modifier.defaultMinSize(minHeight = 56.dp).padding(14.dp, 9.dp), verticalArrangement = Arrangement.Center) {
            Text(label, style = MaterialTheme.typography.labelSmall, color = Tokens.muted)
            Text(
                value ?: "Wybierz",
                style = MaterialTheme.typography.bodyMedium,
                color = if (value == null) Tokens.muted else Tokens.ink,
                maxLines = 2,
            )
        }
    }
}

@Composable
private fun CodeRow(item: Coded, note: String, onClick: (() -> Unit)?, onRemove: () -> Unit) {
    val open = if (onClick == null) Modifier else Modifier.clickable(onClick = onClick)
    Row(verticalAlignment = Alignment.CenterVertically) {
        Row(Modifier.weight(1f).then(open).padding(vertical = 6.dp), verticalAlignment = Alignment.Top) {
            CodeChip(item.code)
            Column(Modifier.padding(start = 10.dp)) {
                Text(item.label, style = MaterialTheme.typography.bodyMedium)
                Text(note, style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
            }
        }
        IconButton(onClick = onRemove) { Icon(painterResource(R.drawable.ic_close), "Usuń ${item.code}") }
    }
}

@Composable
private fun ResultBar(model: GrouperModel, onShow: () -> Unit) {
    val missing = model.case.missing()
    val verdict = model.verdict
    val text = when (verdict) {
        Verdict.Waiting -> "Brakuje: " + missing.first() +
            if (missing.size > 1) " i jeszcze ${missing.size - 1}" else ""
        Verdict.Working -> "Sprawdzam warunki grup"
        is Verdict.Failed -> "Brak wyniku"
        is Verdict.Ready -> {
            val top = if (verdict.answer.getString("status") == "evaluated") Rules.ranked(verdict.answer).firstOrNull() else null
            top?.let { it.getString("group") + " · " + points(Rules.total(it)) } ?: "Żadna grupa nie spełnia warunków"
        }
    }
    val ready = verdict is Verdict.Ready
    Surface(color = if (ready) Tokens.accentStrong else Tokens.surface, contentColor = if (ready) Tokens.surface else Tokens.ink) {
        Column(Modifier.clickable(enabled = ready || verdict is Verdict.Failed, onClick = onShow)) {
            if (verdict == Verdict.Working) LinearProgressIndicator(Modifier.fillMaxWidth()) else HorizontalDivider(color = Tokens.line)
            Row(Modifier.fillMaxWidth().padding(16.dp, 14.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text,
                    Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite },
                    style = MaterialTheme.typography.titleMedium,
                )
                if (ready) Text("Pokaż", style = MaterialTheme.typography.labelLarge)
            }
        }
    }
}

@Composable
private fun Outcome(model: GrouperModel, onOpen: (String) -> Unit) {
    when (val verdict = model.verdict) {
        Verdict.Waiting, Verdict.Working -> Unit
        is Verdict.Failed -> Panel("Brak wyniku") {
            Text(verdict.message, style = MaterialTheme.typography.bodyMedium)
            TextButton(onClick = model::evaluate) { Text("Spróbuj ponownie") }
        }
        is Verdict.Ready -> Result(model, verdict.answer, onOpen)
    }
}

@Composable
private fun Result(model: GrouperModel, answer: JSONObject, onOpen: (String) -> Unit) {
    if (answer.getString("status") != "evaluated") {
        Panel("Brak oceny") { Text("Zestaw reguł nie pozwala ocenić tego raportu produktów.", style = MaterialTheme.typography.bodyMedium) }
        return
    }
    val ranked = Rules.ranked(answer)
    val groups = answer.getJSONArray("groups").objects()
    val date = answer.getString("service_date")
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (ranked.isEmpty()) {
            Panel("Żadna grupa nie spełnia obsługiwanych warunków") {
                Text("Brak grupy w tej ocenie nie dowodzi braku możliwej grupy. Sprawdź kandydatów poniżej.", style = MaterialTheme.typography.bodyMedium)
            }
        } else {
            val note = if (ranked.size > 1) "Najwyższa wartość z ${ranked.size} spełniających grup; wybór należy do świadczeniodawcy."
            else "Jedyna grupa, której obsługiwane warunki są spełnione."
            Text(note, style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
        }
        ranked.forEachIndexed { index, group ->
            GroupCard(model, group, index == 0) { onOpen("/jgp/$date/${group.getString("group")}") }
        }
        NearMisses(answer, groups)
        Candidates(groups.filter { it.getString("status") != "valid" }, open = ranked.isEmpty())
        Folded("Zakres oceny i założenia", false) {
            answer.getJSONArray("limitations").strings().forEach {
                Text(it, style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
            }
        }
        Text(answer.getString("disclaimer"), style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
    }
}

@Composable
private fun GroupCard(model: GrouperModel, group: JSONObject, first: Boolean, onOpen: () -> Unit) {
    val case = model.case
    val border = if (first) BorderStroke(2.dp, Tokens.accent) else BorderStroke(1.dp, Tokens.line)
    Surface(shape = MaterialTheme.shapes.large, color = Tokens.surface, border = border) {
        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(points(Rules.total(group)), style = if (first) MaterialTheme.typography.headlineMedium else MaterialTheme.typography.titleLarge)
            Text(Rules.basis(group, case.declared.isNotEmpty()), style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
            Row(Modifier.clickable(onClick = onOpen).padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                CodeChip(group.getString("group"))
                Text(group.getString("title"), Modifier.weight(1f).padding(horizontal = 10.dp), style = MaterialTheme.typography.titleMedium)
                Icon(painterResource(R.drawable.ic_chevron), "Karta grupy", tint = Tokens.accent)
            }
            val product = group.text("product_code")?.let { ", produkt $it" }.orEmpty()
            Text("Katalog ${group.getString("catalog")}$product", style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
            val final = group.optJSONObject("final_points")
            final?.optJSONArray("notes")?.strings().orEmpty().forEach { Text(it, style = MaterialTheme.typography.bodySmall, color = Tokens.muted) }
            val offered = final?.optJSONArray("modifiers")?.objects().orEmpty().filter { it.getString("outcome") in setOf("possible", "applied") }
            if (offered.isNotEmpty()) {
                HorizontalDivider(color = Tokens.line)
                Text(
                    "Zaznacz modyfikator tylko, jeśli dokumentacja i umowa potwierdzają wszystkie warunki.",
                    style = MaterialTheme.typography.bodySmall,
                    color = Tokens.muted,
                )
                offered.forEach { ModifierRow(model, it) }
            }
            Folded("Dlaczego ta grupa?", false) { Trace(group) }
        }
    }
}

@Composable
private fun ModifierRow(model: GrouperModel, modifier: JSONObject) {
    val symbol = modifier.getString("symbol")
    val applied = modifier.getString("outcome") == "applied"
    val case = model.case
    fun toggle() = model.change(case.copy(declared = if (symbol in case.declared) case.declared - symbol else case.declared + symbol))
    Row(Modifier.fillMaxWidth().clickable { toggle() }, verticalAlignment = Alignment.CenterVertically) {
        Checkbox(symbol in case.declared, onCheckedChange = { toggle() })
        Column {
            Text("Potwierdzam warunki: " + Rules.modifierName(modifier), style = MaterialTheme.typography.bodyMedium)
            Text(
                if (applied) "zastosowano" else "wartość +" + points(modifier.long("would_add_hundredths")),
                style = MaterialTheme.typography.bodySmall,
                color = Tokens.muted,
            )
        }
    }
}

@Composable
private fun Trace(group: JSONObject) {
    val marks = mapOf("met" to ("✓" to Tokens.ok), "not_met" to ("✗" to Tokens.bad), "undetermined" to ("?" to Tokens.warn))
    val spoken = mapOf("met" to "spełniony", "not_met" to "niespełniony", "undetermined" to "nierozstrzygnięty")
    val lines = Rules.tree(group)
    if (lines.isEmpty()) Text("Brak warunków do oceny w źródle.", style = MaterialTheme.typography.bodySmall)
    lines.forEach { line ->
        val (mark, color) = marks[line.verdict] ?: ("?" to Tokens.warn)
        Row(Modifier.padding(start = (line.depth.coerceAtMost(5) * 14).dp)) {
            Text(mark, Modifier.semantics { contentDescription = spoken[line.verdict] ?: "nierozstrzygnięty" }, color = color, fontWeight = FontWeight.Bold)
            Column(Modifier.padding(start = 8.dp)) {
                Text(line.text, style = MaterialTheme.typography.bodySmall)
                if (line.detail.isNotEmpty()) Text(line.detail, style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
            }
        }
    }
    val base = group.getJSONObject("base_points")
    val row = group.long("catalog_row")?.let { " Katalog ${group.getString("catalog")}, wiersz $it." }.orEmpty()
    Text(
        "Punkty bazowe: ${points(base.long("total_hundredths"))}. ${base.getString("explanation")}$row",
        style = MaterialTheme.typography.bodySmall,
        color = Tokens.muted,
    )
}

@Composable
private fun NearMisses(answer: JSONObject, groups: List<JSONObject>) {
    val misses = answer.getJSONArray("near_misses").objects()
    if (misses.isEmpty()) return
    Panel("Do sprawdzenia w dokumentacji") {
        Text(misses.first().getString("explanation"), style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
        misses.forEach { miss ->
            val group = groups.find { it.getString("group") == miss.getString("group") && it.getString("catalog") == miss.getString("catalog") }
            val rule = group?.getJSONArray("trace")?.objects()?.find { it.getInt("node") == miss.getInt("node") }
            val seen = rule?.let(Rules::observed).orEmpty()
            val condition = rule?.let { " Warunek grupy: " + Rules.describe(it) + (if (seen.isEmpty()) "" else "; $seen") + "." }.orEmpty()
            val title = group?.let { " (${it.getString("title")})" }.orEmpty()
            Text(
                "${miss.getString("group")}$title: sprawdź ${Rules.facts[miss.getString("fact")]}.$condition",
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

@Composable
private fun Candidates(rest: List<JSONObject>, open: Boolean) {
    if (rest.isEmpty()) return
    Folded("Pozostali kandydaci (${rest.size})", open) {
        listOf("invalid" to "Nie spełniają warunków", "undetermined" to "Nierozstrzygnięte").forEach { (status, title) ->
            val part = rest.filter { it.getString("status") == status }
            if (part.isNotEmpty()) Text("$title (${part.size})", style = MaterialTheme.typography.titleSmall)
            part.forEach { group ->
                Row(Modifier.padding(vertical = 4.dp)) {
                    CodeChip(group.getString("group"))
                    Column(Modifier.padding(start = 10.dp)) {
                        Text(group.getString("title"), style = MaterialTheme.typography.bodyMedium)
                        Text(Rules.firstReason(group), style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
                    }
                }
            }
        }
    }
}

@Composable
private fun Folded(title: String, open: Boolean, content: @Composable ColumnScope.() -> Unit) {
    var shown by remember(title) { mutableStateOf(open) }
    Column {
        TextButton(onClick = { shown = !shown }) { Text(if (shown) "Ukryj: $title" else title) }
        AnimatedVisibility(shown) {
            Column(Modifier.padding(horizontal = 12.dp), verticalArrangement = Arrangement.spacedBy(6.dp), content = content)
        }
    }
}
