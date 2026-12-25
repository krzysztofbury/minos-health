package pl.minoshealth.app.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilterChip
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
import androidx.compose.runtime.derivedStateOf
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
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt
import kotlinx.coroutines.launch
import pl.minoshealth.app.R
import pl.minoshealth.reference.Checked
import pl.minoshealth.reference.DISCLAIMER
import pl.minoshealth.reference.Grouping
import pl.minoshealth.reference.Judged
import pl.minoshealth.reference.LIMITATIONS
import pl.minoshealth.reference.Modifier as PointsModifier
import pl.minoshealth.reference.NEAR_MISS_NOTICE
import pl.minoshealth.reference.Outcome
import pl.minoshealth.reference.Status
import pl.minoshealth.reference.TARIFF_NOTICE
import pl.minoshealth.reference.Verdict
import pl.minoshealth.reference.WARD_NOTICE
import pl.minoshealth.reference.WardListing
import pl.minoshealth.reference.explanation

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

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun GrouperScreen(model: GrouperModel, lookup: Lookup, onOpen: (Place) -> Unit) {
    var asking by remember { mutableStateOf<Asking?>(null) }
    val scroll = rememberScrollState()
    var resultTop by remember { mutableIntStateOf(0) }
    val atResult by remember { derivedStateOf { resultTop > 0 && scroll.value >= minOf(resultTop, scroll.maxValue) } }
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    val case = model.case

    // Why: the age keyboard would otherwise come back over the case once a picker closes.
    LaunchedEffect(asking) { if (asking != null) focus.clearFocus() }

    Column(Modifier.fillMaxSize().imePadding()) {
        TitleBand("Gruper JGP", action = {
            if (case != Case()) TextButton(onClick = model::clear) { Text("Wyczyść", color = Tokens.surface) }
            else if (model.cleared != null) TextButton(onClick = model::restore) { Text("Cofnij czyszczenie", color = Tokens.surface) }
        })
        Column(Modifier.weight(1f).verticalScroll(scroll).padding(16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            CaseForm(model) { asking = it }
            Text(
                "Nie wpisuj danych pacjenta. Przypadek zostaje w pamięci telefonu tylko do zamknięcia aplikacji.",
                style = MaterialTheme.typography.bodySmall,
                color = Tokens.muted,
            )
            Column(Modifier.onGloballyPositioned { resultTop = it.positionInParent().y.roundToInt() }) {
                Assessment(model, onOpen)
            }
            WebLink("Kilka oddziałów lub produkty do rozliczenia", "/gruper")
        }
        // Why: above the keyboard, a list of what is missing would cover the field being filled in.
        if (model.answer != Answer.Waiting || !WindowInsets.isImeVisible) {
            ResultBar(model, atResult) {
                focus.clearFocus()
                scope.launch { scroll.animateScrollTo(if (atResult) 0 else resultTop) }
            }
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
        val dates: @Composable (Modifier) -> Unit = { width ->
            Choice("Przyjęcie", case.admitted?.let(::polish), width) { ask(Asking.Admitted) }
            Choice("Wypis", case.discharged?.let(::polish), width) { ask(Asking.Discharged) }
        }
        if (largeLetters()) dates(Modifier) else Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) { dates(Modifier.weight(1f)) }
        case.days?.toInt()?.let { days ->
            val sameDay = if (days == 0) " (przyjęcie i wypis tego samego dnia)" else ""
            Text("Pobyt: $days ${plural(days, "dzień", "dni", "dni")}$sameDay", style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
        }
        OutlinedTextField(
            case.age,
            { text -> model.change(case.copy(age = text.filter(Char::isDigit).take(3))) },
            Modifier.fillMaxWidth(),
            label = { Text("Wiek w latach") },
            singleLine = true,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Done),
            keyboardActions = androidx.compose.foundation.text.KeyboardActions(onDone = { focus.clearFocus() }),
            shape = MaterialTheme.shapes.medium,
        )
        Choice("Oddział", case.ward?.let { "${it.name} (${it.code})" }) { ask(Asking.WardChoice) }
        if (largeLetters()) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Mode.entries.forEach { mode -> FilterChip(case.mode == mode, { model.change(case.copy(mode = mode)) }, { Text(mode.label) }) }
        } else SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
            Mode.entries.forEachIndexed { index, mode ->
                SegmentedButton(
                    selected = case.mode == mode,
                    onClick = { model.change(case.copy(mode = mode)) },
                    shape = SegmentedButtonDefaults.itemShape(index, Mode.entries.size),
                    icon = {},
                    label = { SegmentName(mode.label) },
                )
            }
        }
        Choice("Tryb wypisu (opcjonalnie)", case.dischargeMode?.let { "${it.code}: ${it.name}" }) { ask(Asking.Discharge) }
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
            val below = largeLetters()
            if (!below) CodeChip(item.code)
            Column(Modifier.padding(start = if (below) 0.dp else 10.dp)) {
                if (below) CodeChip(item.code)
                Text(item.label, style = MaterialTheme.typography.bodyMedium)
                Text(note, style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
            }
        }
        IconButton(onClick = onRemove) { Icon(painterResource(R.drawable.ic_close), "Usuń ${item.code}") }
    }
}

@Composable
private fun ResultBar(model: GrouperModel, atResult: Boolean, onShow: () -> Unit) {
    val missing = model.case.missing()
    val answer = model.answer
    val text = when (answer) {
        Answer.Waiting -> "Brakuje: " + missing.first() +
            if (missing.size > 1) " i jeszcze ${missing.size - 1}" else ""
        Answer.Working -> "Sprawdzam warunki grup"
        is Answer.Failed -> "Brak wyniku"
        is Answer.Ready -> answer.grouping.ranking.firstOrNull()?.let { it.code + " · " + points(it.total) } ?: "Żadna grupa nie spełnia warunków"
    }
    val ready = answer is Answer.Ready
    Surface(color = if (ready) Tokens.accentStrong else Tokens.surface, contentColor = if (ready) Tokens.surface else Tokens.ink) {
        Column(Modifier.clickable(enabled = ready || answer is Answer.Failed, onClick = onShow)) {
            if (answer == Answer.Working) LinearProgressIndicator(Modifier.fillMaxWidth()) else HorizontalDivider(color = Tokens.line)
            Row(Modifier.fillMaxWidth().padding(16.dp, 14.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text,
                    Modifier.weight(1f).semantics { liveRegion = LiveRegionMode.Polite },
                    style = MaterialTheme.typography.titleMedium,
                )
                if (ready) Text(if (atResult) "Popraw" else "Pokaż", style = MaterialTheme.typography.labelLarge)
            }
        }
    }
}

@Composable
private fun Assessment(model: GrouperModel, onOpen: (Place) -> Unit) {
    when (val answer = model.answer) {
        Answer.Waiting, Answer.Working -> Unit
        is Answer.Failed -> Panel("Brak wyniku") {
            Text(answer.message, style = MaterialTheme.typography.bodyMedium)
            TextButton(onClick = model::evaluate) { Text("Spróbuj ponownie") }
        }
        is Answer.Ready -> Result(model, answer.grouping, onOpen)
    }
}

@Composable
private fun Result(model: GrouperModel, grouping: Grouping, onOpen: (Place) -> Unit) {
    val ranked = grouping.ranking
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        if (ranked.isEmpty()) {
            Panel("Żadna grupa nie spełnia obsługiwanych warunków") {
                Text("Brak grupy w tej ocenie nie dowodzi braku możliwej grupy. Sprawdź kandydatów poniżej.", style = MaterialTheme.typography.bodyMedium)
            }
        } else {
            val note = if (ranked.size > 1) "Najwyższa wartość z ${ranked.size} spełniających grup; wybór należy do świadczeniodawcy."
            else "Jedyna grupa, której obsługiwane warunki są spełnione."
            Text(note, style = MaterialTheme.typography.bodySmall, color = Tokens.muted)
            if (!grouping.tariffBound) Badge(TARIFF_NOTICE)
        }
        ranked.forEachIndexed { index, group ->
            GroupCard(model, group, index == 0) { onOpen(Place.Group(group.code, grouping.day)) }
        }
        NearMisses(grouping)
        Candidates(grouping.groups.filter { it.status != Status.VALID }, open = ranked.isEmpty())
        Folded("Zakres oceny i założenia", false) { LIMITATIONS.forEach { Small(it) } }
        Small(DISCLAIMER)
    }
}

@Composable
private fun GroupCard(model: GrouperModel, group: Judged, first: Boolean, onOpen: () -> Unit) {
    val case = model.case
    val border = if (first) BorderStroke(2.dp, Tokens.accent) else BorderStroke(1.dp, Tokens.line)
    Surface(shape = MaterialTheme.shapes.large, color = Tokens.surface, border = border) {
        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(points(group.total), style = if (first) MaterialTheme.typography.headlineMedium else MaterialTheme.typography.titleLarge)
            Small(Rules.basis(group, case.declared.isNotEmpty()))
            Column(Modifier.clickable(onClick = onOpen).padding(vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
                    CodeChip(group.code)
                    Icon(painterResource(R.drawable.ic_chevron), "Karta grupy", tint = Tokens.accent)
                }
                Text(group.title, style = if (largeLetters()) MaterialTheme.typography.titleSmall else MaterialTheme.typography.titleMedium)
            }
            Small("Katalog ${group.catalog}" + group.product?.let { ", produkt $it" }.orEmpty())
            if (group.ward == WardListing.NOT_LISTED) Badge(WARD_NOTICE)
            group.final?.notes.orEmpty().forEach { Small(it) }
            val offered = group.final?.modifiers.orEmpty().filter { it.outcome != Outcome.REJECTED }
            if (offered.isNotEmpty()) {
                HorizontalDivider(color = Tokens.line)
                Small("Zaznacz modyfikator tylko, jeśli dokumentacja i umowa potwierdzają wszystkie warunki.")
                offered.forEach { ModifierRow(model, it) }
            }
            Folded("Dlaczego ta grupa?", false) { Trace(group) }
        }
    }
}

@Composable
private fun ModifierRow(model: GrouperModel, modifier: PointsModifier) {
    val symbol = modifier.symbol
    val case = model.case
    fun toggle() = model.change(case.copy(declared = if (symbol in case.declared) case.declared - symbol else case.declared + symbol))
    Row(Modifier.fillMaxWidth().clickable { toggle() }, verticalAlignment = Alignment.CenterVertically) {
        Checkbox(symbol in case.declared, onCheckedChange = { toggle() })
        Column {
            Text("Potwierdzam warunki: " + Rules.modifierName(modifier), style = MaterialTheme.typography.bodyMedium)
            Small(if (modifier.outcome == Outcome.APPLIED) "zastosowano" else "wartość +" + points(modifier.wouldAdd))
        }
    }
}

@Composable
private fun Trace(group: Judged) {
    val lines = Rules.tree(group)
    if (lines.isEmpty()) Text("Brak warunków do oceny w źródle.", style = MaterialTheme.typography.bodySmall)
    lines.forEach { line ->
        val (mark, color, spoken) = when (line.verdict) {
            Verdict.MET -> Triple("✓", Tokens.ok, "spełniony")
            Verdict.NOT_MET -> Triple("✗", Tokens.bad, "niespełniony")
            Verdict.UNDETERMINED -> Triple("?", Tokens.warn, "nierozstrzygnięty")
        }
        Row(Modifier.padding(start = (line.depth.coerceAtMost(5) * 14).dp)) {
            Text(mark, Modifier.semantics { contentDescription = spoken }, color = color, fontWeight = FontWeight.Bold)
            Column(Modifier.padding(start = 8.dp)) {
                Text(line.text, style = MaterialTheme.typography.bodySmall)
                if (line.detail.isNotEmpty()) Small(line.detail)
            }
        }
    }
    val row = group.row?.let { " Katalog ${group.catalog}, wiersz $it." }.orEmpty()
    Small("Punkty bazowe: ${points(group.base.total)}. ${explanation(group.base.reason)}$row")
}

@Composable
private fun NearMisses(grouping: Grouping) {
    if (grouping.nearMisses.isEmpty()) return
    Panel("Do sprawdzenia w dokumentacji") {
        Small(NEAR_MISS_NOTICE)
        grouping.nearMisses.forEach { miss ->
            val group = grouping.groups.find { it.code == miss.group && it.catalog == miss.catalog }
            val rule: Checked? = group?.trace?.find { it.node == miss.node }
            val seen = rule?.let(Rules::observed).orEmpty()
            val condition = rule?.let { " Warunek grupy: " + Rules.describe(it) + (if (seen.isEmpty()) "" else "; $seen") + "." }.orEmpty()
            val title = group?.let { " (${it.title})" }.orEmpty()
            Text("${miss.group}$title: sprawdź ${Rules.facts[miss.fact]}.$condition", style = MaterialTheme.typography.bodySmall)
        }
    }
}

@Composable
private fun Candidates(rest: List<Judged>, open: Boolean) {
    if (rest.isEmpty()) return
    Folded("Pozostali kandydaci (${rest.size})", open) {
        listOf(Status.INVALID to "Nie spełniają warunków", Status.UNDETERMINED to "Nierozstrzygnięte").forEach { (status, title) ->
            val part = rest.filter { it.status == status }
            if (part.isNotEmpty()) Text("$title (${part.size})", style = MaterialTheme.typography.titleSmall)
            part.forEach { group ->
                Row(Modifier.padding(vertical = 4.dp)) {
                    CodeChip(group.code)
                    Column(Modifier.padding(start = 10.dp)) {
                        Text(group.title, style = MaterialTheme.typography.bodyMedium)
                        Small(Rules.firstReason(group))
                    }
                }
            }
        }
    }
}
