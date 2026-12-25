package pl.minoshealth.app

import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import java.util.Locale
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import pl.minoshealth.app.data.Shown
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.app.ui.CatalogChoice
import pl.minoshealth.app.ui.Case
import pl.minoshealth.app.ui.CatalogScreen
import pl.minoshealth.app.ui.ChangesScreen
import pl.minoshealth.app.ui.CodeScreen
import pl.minoshealth.app.ui.CodesScreen
import pl.minoshealth.app.ui.DataScreen
import pl.minoshealth.app.ui.DictionaryScreen
import pl.minoshealth.app.ui.DocumentsScreen
import pl.minoshealth.app.ui.GrouperModel
import pl.minoshealth.app.ui.GrouperScreen
import pl.minoshealth.app.ui.GroupScreen
import pl.minoshealth.app.ui.InventedData
import pl.minoshealth.app.ui.LevelScreen
import pl.minoshealth.app.ui.Lookup
import pl.minoshealth.app.ui.MinosTheme
import pl.minoshealth.app.ui.Place
import pl.minoshealth.app.ui.SearchScreen
import pl.minoshealth.app.ui.Searching
import pl.minoshealth.app.ui.Source
import pl.minoshealth.app.ui.Tokens
import pl.minoshealth.app.ui.low
import pl.minoshealth.app.ui.today

enum class Tab(val label: String, val icon: Int) {
    SEARCH("Szukaj", R.drawable.ic_search),
    GROUPER("Gruper", R.drawable.ic_grouper),
    DICTIONARIES("Słowniki", R.drawable.ic_book),
    GROUPS("JGP", R.drawable.ic_layers),
    DATA("Dane", R.drawable.ic_data),
}

/** Screen state for one task; a query or a case lives here and nowhere else. */
class Screen : ViewModel() {
    var tab by mutableStateOf(Tab.SEARCH)
    val searching = Searching()
    var dictionary by mutableStateOf(Source.ICD10)
    var catalog by mutableStateOf(CatalogChoice())
    val filter = TextFieldState()

    /** The pages opened over the current tab, the shown one last. */
    val pages = mutableStateListOf<Place>()
    private var grouping: GrouperModel? = null

    /** The screen counted last, so that turning the phone does not count it again. */
    var counted: String? = null

    fun grouper(engine: EngineHost): GrouperModel = grouping ?: GrouperModel(engine, viewModelScope).also { grouping = it }

    val caseOpen: Boolean get() = grouping?.let { it.case != Case() } == true

    fun look(text: String) {
        searching.query = text.trim().replace(Regex("\\s+"), " ").take(256)
        show(Tab.SEARCH)
    }

    fun show(next: Tab) {
        tab = next
        pages.clear()
    }
}

class MainActivity : ComponentActivity() {
    private val screen: Screen by viewModels()

    /** The product speaks Polish whatever the phone's language, including system date pickers. */
    override fun attachBaseContext(base: Context) {
        val configuration = Configuration(base.resources.configuration)
        configuration.setLocale(Locale.forLanguageTag("pl-PL"))
        super.attachBaseContext(base.createConfigurationContext(configuration))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val clear = android.graphics.Color.TRANSPARENT
        enableEdgeToEdge(SystemBarStyle.dark(clear), SystemBarStyle.light(clear, clear))
        if (savedInstanceState == null) accept(intent)
        setContent { MinosTheme { Shell(application as MinosApp, screen) } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        accept(intent)
    }

    override fun onStart() {
        super.onStart()
        (application as MinosApp).opened()
    }

    override fun onStop() {
        super.onStop()
        if (!isChangingConfigurations) (application as MinosApp).left(!isFinishing && screen.caseOpen)
    }

    private fun accept(intent: Intent) {
        when (intent.action) {
            Intent.ACTION_PROCESS_TEXT -> intent.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT)?.let { screen.look(it.toString()) }
            "pl.minoshealth.app.SEARCH" -> {
                screen.look("")
                screen.searching.wanted++
            }
            "pl.minoshealth.app.GROUPER" -> screen.show(Tab.GROUPER)
        }
    }
}

@Composable
private fun Shell(app: MinosApp, screen: Screen) {
    val engine by app.engine.state.collectAsStateWithLifecycle()
    val lookup = remember { Lookup(app.engine) }
    val grouper = screen.grouper(app.engine)
    val kept = rememberSaveableStateHolder()
    val ready = engine as? EngineHost.State.Ready

    LaunchedEffect(ready?.datasetId) {
        if (ready != null) {
            grouper.loadDictionaries()
            grouper.evaluate()
        }
    }
    val updates by app.updates.state.collectAsStateWithLifecycle()
    var empty by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(engine, updates.pending) {
        when (engine) {
            EngineHost.State.NoData, EngineHost.State.Failed -> {
                empty = true
                // Why: with nothing open, a new bundle cannot change a result on screen, so it needs no confirmation.
                if (updates.pending != null) app.engine.start() else screen.show(Tab.DATA)
            }
            is EngineHost.State.Ready -> if (empty) {
                empty = false
                screen.show(Tab.SEARCH)
            }
            EngineHost.State.Starting -> Unit
        }
    }
    LaunchedEffect(screen.tab, screen.pages.size) {
        val shown = shown(screen.tab, screen.pages.lastOrNull())
        val key = "${screen.pages.size}$shown"
        if (screen.counted != key) {
            screen.counted = key
            withContext(Dispatchers.IO) { app.reports.shown(shown) }
        }
    }
    BackHandler(enabled = screen.tab != Tab.SEARCH && screen.pages.isEmpty()) { screen.show(Tab.SEARCH) }

    val low = low()
    val choose: (Tab) -> Unit = { tab ->
        // Why: the search tab tapped again asks for the field, as in other apps.
        if (tab == Tab.SEARCH && screen.tab == tab && screen.pages.isEmpty()) screen.searching.wanted++
        screen.show(tab)
    }
    Scaffold(
        containerColor = Tokens.canvas,
        bottomBar = {
            if (!low) NavigationBar(containerColor = Tokens.surface) {
                Tab.entries.forEach { tab ->
                    NavigationBarItem(screen.tab == tab, { choose(tab) }, { Icon(painterResource(tab.icon), null) }, label = { TabName(tab) }, enabled = ready != null || tab == Tab.DATA)
                }
            }
        },
    ) { inside ->
        // Why: the keyboard covers the tab bar, so only the rest of its height may shorten a screen.
        Column(Modifier.fillMaxSize().background(Tokens.accentStrong).padding(inside).consumeWindowInsets(inside).background(Tokens.canvas)) {
            if (ready?.invented == true) InventedData()
            Row(Modifier.weight(1f).fillMaxWidth()) {
                // Why: on its side the phone has width to spare and no height.
                if (low) NavigationRail(Modifier.fillMaxHeight().background(Tokens.surface).verticalScroll(rememberScrollState()), containerColor = Tokens.surface, windowInsets = WindowInsets(0)) {
                    Tab.entries.forEach { tab ->
                        NavigationRailItem(screen.tab == tab, { choose(tab) }, { Icon(painterResource(tab.icon), null) }, label = { TabName(tab) }, enabled = ready != null || tab == Tab.DATA)
                    }
                }
                Box(Modifier.weight(1f).fillMaxHeight()) {
                    val page = screen.pages.lastOrNull()
                    val open: (Place) -> Unit = { screen.pages += it }
                    val dataset = ready?.datasetId
                    // Why: going back must return to the same row of the same list.
                    kept.SaveableStateProvider("${screen.tab}/${screen.pages.size}/$page") {
                        when {
                            page != null && dataset != null -> Page(app.engine, page, dataset, screen, open)
                            screen.tab == Tab.DATA -> DataScreen(app, engine, open)
                            // Why: typing need not wait for the data to open; the answer does.
                            dataset == null && (screen.tab != Tab.SEARCH || page != null) -> Column(Modifier.align(Alignment.Center), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp)) {
                                CircularProgressIndicator()
                                Text("Otwieram dane", color = Tokens.muted)
                            }
                            dataset != null && screen.tab == Tab.GROUPER -> GrouperScreen(grouper, lookup, open)
                            dataset != null && screen.tab == Tab.DICTIONARIES -> DictionaryScreen(app.engine, dataset, screen.dictionary, { screen.dictionary = it }, open)
                            dataset != null && screen.tab == Tab.GROUPS -> CatalogScreen(app.engine, dataset, screen.catalog, screen.filter, { screen.catalog = it }, open)
                            else -> SearchScreen(
                                lookup, dataset, screen.searching,
                                go = { next, dictionary ->
                                    dictionary?.let { screen.dictionary = it }
                                    screen.show(next)
                                },
                            ) { hit -> open(if (hit.source == Source.JGP) Place.Group(hit.code) else Place.Code(hit.source, hit.code)) }
                        }
                    }
                }
            }
        }
    }
}

/** Five names share the width of the phone, so the largest letters are held back here, as Material does. */
@Composable
private fun TabName(tab: Tab) {
    val style = MaterialTheme.typography.labelSmall
    val scale = LocalDensity.current.fontScale
    val held = if (scale > MAX_TAB_SCALE) MAX_TAB_SCALE / scale else 1f
    Text(tab.label, softWrap = false, maxLines = 1, style = style.copy(fontSize = style.fontSize * held, lineHeight = style.lineHeight * held))
}

private const val MAX_TAB_SCALE = 1.2f

private fun shown(tab: Tab, page: Place?): Shown = when (page) {
    is Place.Code -> Shown.CODE
    is Place.Level -> Shown.LEVEL
    is Place.Group -> Shown.GROUP
    is Place.Codes -> Shown.CODES
    is Place.Changes -> Shown.CHANGES
    Place.Documents -> Shown.DOCUMENTS
    null -> when (tab) {
        Tab.SEARCH -> Shown.SEARCH
        Tab.GROUPER -> Shown.GROUPER
        Tab.DICTIONARIES -> Shown.DICTIONARIES
        Tab.GROUPS -> Shown.GROUPS
        Tab.DATA -> Shown.DATA
    }
}

/** A page over a tab, with the system's back gesture and share sheet. */
@Composable
private fun Page(engine: EngineHost, place: Place, dataset: String, screen: Screen, open: (Place) -> Unit) {
    val context = LocalContext.current
    val back: () -> Unit = { screen.pages.removeAt(screen.pages.lastIndex) }
    // Why: another day answers the same question again, so it replaces the page and adds no step to go back through.
    val replace: (Place) -> Unit = { screen.pages[screen.pages.lastIndex] = it }
    BackHandler(onBack = back)
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().background(Tokens.accentStrong).padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = back) { Icon(painterResource(R.drawable.ic_back), "Wróć", tint = Tokens.surface) }
            Text(place.title, Modifier.weight(1f), color = Tokens.surface, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleMedium)
            place.address?.let { address ->
                IconButton(onClick = {
                    val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, address)
                    context.startActivity(Intent.createChooser(send, null))
                }) { Icon(painterResource(R.drawable.ic_share), "Udostępnij", tint = Tokens.surface) }
            }
        }
        when (place) {
            is Place.Code -> CodeScreen(engine, place, dataset, { day -> replace(place.copy(day = day.takeIf { it != today() })) }, open) { code ->
                screen.grouper(engine).take(place.source, code)
                screen.show(Tab.GROUPER)
            }
            is Place.Level -> LevelScreen(engine, dataset, place, open)
            is Place.Group -> GroupScreen(engine, place, dataset, { day -> replace(place.copy(day = day.takeIf { it != today() })) }, open)
            is Place.Codes -> CodesScreen(engine, place, dataset, open)
            is Place.Changes -> ChangesScreen(engine, place, dataset, open)
            Place.Documents -> DocumentsScreen(engine, dataset)
        }
    }
}
