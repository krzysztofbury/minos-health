package pl.minoshealth.app

import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.os.Bundle
import android.view.ViewGroup
import android.webkit.WebView
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import java.util.Locale
import java.util.concurrent.Executors
import pl.minoshealth.app.engine.EngineHost
import pl.minoshealth.app.ui.DataScreen
import pl.minoshealth.app.ui.GrouperModel
import pl.minoshealth.app.ui.GrouperScreen
import pl.minoshealth.app.ui.Lookup
import pl.minoshealth.app.ui.MinosPage
import pl.minoshealth.app.ui.MinosTheme
import pl.minoshealth.app.ui.ORIGIN
import pl.minoshealth.app.ui.SearchScreen
import pl.minoshealth.app.ui.Tokens

enum class Tab(val label: String, val icon: Int, val page: String?) {
    SEARCH("Szukaj", R.drawable.ic_search, null),
    GROUPER("Gruper", R.drawable.ic_grouper, null),
    DICTIONARIES("Słowniki", R.drawable.ic_book, "/slowniki"),
    GROUPS("JGP", R.drawable.ic_layers, "/jgp"),
    DATA("Dane", R.drawable.ic_data, null),
}

/** Screen state for one task; a query or a case lives here and nowhere else. */
class Screen : ViewModel() {
    var tab by mutableStateOf(Tab.SEARCH)
    var query by mutableStateOf("")
    var page by mutableStateOf<String?>(null)
    private var grouping: GrouperModel? = null

    fun grouper(engine: EngineHost): GrouperModel = grouping ?: GrouperModel(engine, viewModelScope).also { grouping = it }

    fun look(text: String) {
        query = text.trim().replace(Regex("\\s+"), " ").take(256)
        show(Tab.SEARCH)
    }

    fun show(next: Tab) {
        tab = next
        page = null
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
        val bars = SystemBarStyle.light(android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT)
        enableEdgeToEdge(bars, bars)
        if (savedInstanceState == null) accept(intent)
        setContent { MinosTheme { Shell(application as MinosApp, screen) } }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        accept(intent)
    }

    private fun accept(intent: Intent) {
        when (intent.action) {
            Intent.ACTION_PROCESS_TEXT -> intent.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT)?.let { screen.look(it.toString()) }
            "pl.minoshealth.app.SEARCH" -> screen.look("")
            "pl.minoshealth.app.GROUPER" -> screen.show(Tab.GROUPER)
        }
    }
}

@Composable
private fun Shell(app: MinosApp, screen: Screen) {
    val engine by app.engine.state.collectAsStateWithLifecycle()
    val lookup = remember { Lookup(app.engine) }
    val grouper = screen.grouper(app.engine)
    val ready = engine as? EngineHost.State.Ready

    LaunchedEffect(ready?.datasetId) {
        if (ready != null) {
            grouper.loadDictionaries()
            grouper.evaluate()
        }
    }
    val updates by app.updates.state.collectAsStateWithLifecycle()
    var empty by remember { mutableStateOf(false) }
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
    BackHandler(enabled = screen.tab != Tab.SEARCH && screen.page == null) { screen.show(Tab.SEARCH) }

    Scaffold(
        containerColor = Tokens.canvas,
        bottomBar = {
            NavigationBar(containerColor = Tokens.surface) {
                Tab.entries.forEach { tab ->
                    NavigationBarItem(
                        selected = screen.tab == tab,
                        onClick = { screen.show(tab) },
                        icon = { Icon(painterResource(tab.icon), null) },
                        label = { Text(tab.label, style = MaterialTheme.typography.labelSmall) },
                        enabled = ready != null || tab == Tab.DATA,
                    )
                }
            }
        },
    ) { inside ->
        Box(Modifier.fillMaxSize().padding(inside)) {
            val page = screen.page ?: screen.tab.page
            when {
                screen.tab == Tab.DATA && screen.page == null -> DataScreen(app, engine) { screen.page = it }
                page != null && (ready != null || screen.tab == Tab.DATA) -> Page(app, page, ready?.datasetId, screen)
                ready == null -> Column(Modifier.align(Alignment.Center), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    CircularProgressIndicator()
                    Text("Otwieram dane", color = Tokens.muted)
                }
                screen.tab == Tab.GROUPER -> GrouperScreen(grouper, lookup) { screen.page = it }
                else -> SearchScreen(lookup, screen.query, screen.query.isEmpty(), { screen.query = it }) { screen.page = it }
            }
        }
    }
}

/** A page of the site, with the system's back gesture and share sheet. */
@Composable
private fun Page(app: MinosApp, path: String, datasetId: String?, screen: Screen) {
    val context = LocalContext.current
    val root = screen.page == null
    var moves by remember { mutableIntStateOf(0) }
    var attempt by remember { mutableIntStateOf(0) }
    var lost by remember(path, datasetId, attempt) { mutableStateOf(false) }
    val executor = remember { Executors.newSingleThreadExecutor() }
    // Why: a new bundle must not leave a page of the old one on screen.
    val view = remember(path, datasetId, attempt) {
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
        MinosPage(context, app.engine, executor, { target, fragment ->
            if (target == "/gruper") screen.show(Tab.GROUPER)
            else screen.look(fragment?.let { android.net.Uri.parse("$ORIGIN/?$it").getQueryParameter("q") }.orEmpty())
        }, { moves += 1 }, { lost = true }).also { it.open(path) }
    }
    DisposableEffect(view) { onDispose { view.destroy() } }
    DisposableEffect(Unit) { onDispose { executor.shutdown() } }
    val within = moves >= 0 && !lost && view.canGoBack()
    val back = { if (within) view.goBack() else screen.page = null }
    BackHandler(enabled = within || !root, onBack = back)

    Column(Modifier.fillMaxSize().imePadding()) {
        if (within || !root) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = back) { Icon(painterResource(R.drawable.ic_back), "Wróć") }
                val title = view.title.orEmpty().substringBefore(" | ").substringBefore(" – ").takeIf { !it.startsWith("http") && !it.startsWith("minoshealth.pl") }
                Text(title.orEmpty(), Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
                IconButton(onClick = {
                    val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, view.url)
                    context.startActivity(Intent.createChooser(send, null))
                }) { Icon(painterResource(R.drawable.ic_share), "Udostępnij") }
            }
        }
        if (lost) {
            Column(Modifier.fillMaxSize().padding(24.dp), Arrangement.spacedBy(14.dp, Alignment.CenterVertically), Alignment.CenterHorizontally) {
                Text("System zamknął tę stronę. Wyszukiwanie i Gruper działają dalej.", textAlign = TextAlign.Center)
                TextButton(onClick = { attempt += 1 }) { Text("Otwórz ponownie") }
            }
        } else AndroidView(
            factory = { android.widget.FrameLayout(it) },
            modifier = Modifier.fillMaxSize(),
            update = { frame ->
                if (view.parent !== frame) {
                    (view.parent as? ViewGroup)?.removeView(view)
                    frame.removeAllViews()
                    frame.addView(view, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
                }
            },
        )
    }
}
