package pl.minoshealth.reference

import androidx.sqlite.SQLiteStatement
import org.json.JSONArray

private const val MAX_CHILDREN = 400
private const val MAX_UNPLACED = 400
private const val MAX_NOTES = 500
private const val MAX_BLOCK_CODES = 1200
private const val MAX_DEPTH = 8
private const val MAX_OWNER_DEPTH = 64
private const val MAX_PATH = 32

/** One line of a dictionary: a code, or a titled part of it that carries no code. */
data class Entry(val node: Int?, val code: String?, val label: String, val opens: Boolean = false, val canonical: Boolean = true)

/** What one level of a dictionary lists; [unplaced] are codes its published hierarchy leaves out. */
data class Listing(val entries: List<Entry>, val cut: Boolean, val unplaced: List<Entry> = emptyList(), val unplacedCut: Boolean = false)

enum class NoteKind { INCLUDES, EXCLUDES, TERM, MODIFIER, NOTE }

data class Note(val kind: NoteKind, val code: String?, val text: String)

data class Attribute(val key: String, val name: String, val value: String)

/** A child of a code, with the members of a titled block that has no page of its own. */
data class Branch(val entry: Entry, val members: List<Branch>, val cut: Boolean)

data class Details(
    val entry: Entry,
    val attributes: List<Attribute>,
    val notes: List<Note>,
    val path: List<Entry>,
    val children: List<Branch>,
    val cut: Boolean,
    val siblings: List<Entry>,
)

/** One dictionary's published hierarchy, read level by level; a port of the site's `store/tree.py`. */
internal class Tree(private val database: Database, private val release: String, supporting: String?) {
    private class Line(val parent: Int, val node: Int, val kind: String, source: String, val text: String, lookup: String?) {
        val code: String? = lookup ?: source.ifEmpty { null }
        val source: String = source

        /** An untitled container is a detail of the source file; its lines belong to the level above. */
        val anonymous: Boolean get() = kind == "container" && text.isBlank()
        val listed: Boolean get() = listed(kind, text)
    }

    private val hierarchy = supporting ?: release
    val supported = supporting != null
    private val roots: Listing by lazy(LazyThreadSafetyMode.NONE, ::readRoots)

    private fun line(row: SQLiteStatement) = Line(row.int(0), row.int(1), row.getText(2), row.getText(3), row.getText(4), row.textOrNull(5))

    private fun numbers(values: Collection<Int>) = JSONArray(values.sorted()).toString()

    private fun children(parents: Collection<Int>, limit: Int = MAX_CHILDREN * 4): List<Line> = database.rows(
        Resources.sql("tree_children"), "release_id" to hierarchy, "parents" to numbers(parents), "row_limit" to limit, read = ::line,
    )

    private fun flatten(first: List<Line>): List<Line> {
        val found = ArrayList<Line>()
        var frontier = first
        for (depth in 0 until MAX_DEPTH) {
            found += frontier.filter(Line::listed)
            val containers = frontier.filter(Line::anonymous).map(Line::node)
            if (containers.isEmpty() || found.size >= MAX_CHILDREN) break
            frontier = children(containers)
        }
        return found.sortedBy(Line::node).take(MAX_CHILDREN)
    }

    /** The official names of the given codes, where the hierarchy comes from another document. */
    private fun canonical(codes: Collection<String>): Map<String, Pair<Int, String>> {
        if (!supported || codes.isEmpty()) return emptyMap()
        return database.rows(
            Resources.sql("tree_canonical"),
            "release_id" to release, "codes" to JSONArray(codes.toSortedSet()).toString(), "row_limit" to MAX_BLOCK_CODES + MAX_CHILDREN,
        ) { it.getText(0) to (it.int(1) to it.getText(2)) }.toMap()
    }

    private fun entries(lines: List<Line>): List<Entry> {
        val opening = owners(lines.map(Line::node))
        val names = canonical(lines.mapNotNull(Line::code))
        return lines.map { Entry(it.node, it.code, names[it.code]?.second ?: it.text, it.node in opening, !supported || it.code in names) }
    }

    fun list(node: Int?): Listing {
        if (node == null) return roots
        val lines = flatten(children(listOf(node)))
        return Listing(entries(lines), lines.size >= MAX_CHILDREN)
    }

    private fun readRoots(): Listing {
        val lines = flatten(database.rows(Resources.sql("tree_roots"), "release_id" to hierarchy, "row_limit" to MAX_CHILDREN, read = ::line))
        val unplaced = if (!supported) emptyList() else database.rows(
            Resources.sql("tree_unplaced"), "release_id" to release, "hierarchy_release_id" to hierarchy, "row_limit" to MAX_UNPLACED + 1,
        ) { Entry(null, it.getText(1), it.getText(2)) }
        return Listing(entries(lines), lines.size >= MAX_CHILDREN, unplaced.take(MAX_UNPLACED), unplaced.size > MAX_UNPLACED)
    }

    /** The given nodes that have something listed under them, directly or through untitled containers. */
    private fun owners(nodes: List<Int>): Set<Int> {
        val found = HashSet<Int>()
        var pending: Map<Int, Set<Int>> = nodes.associateWith(::setOf)
        for (depth in 0 until MAX_OWNER_DEPTH) {
            if (pending.isEmpty()) break
            val edges = database.rows(Resources.sql("tree_owner_edges"), "release_id" to hierarchy, "ordinals" to numbers(pending.keys)) { it.int(0) to it.int(1) }
            val kinds = database.rows(
                Resources.sql("tree_owner_nodes"), "release_id" to hierarchy, "ordinals" to numbers(edges.map { it.second }.distinct()),
            ) { it.int(0) to (it.getText(1) to it.getText(2)) }.toMap()
            val following = HashMap<Int, MutableSet<Int>>()
            for ((parent, child) in edges) {
                val (kind, text) = kinds[child] ?: continue
                if (listed(kind, text)) found += pending.getValue(parent)
                else if (kind == "container") following.getOrPut(child, ::HashSet) += pending.getValue(parent)
            }
            pending = following.mapValues { it.value - found }.filterValues { it.isNotEmpty() }
        }
        return found
    }

    fun find(code: String): Int? =
        database.rows(Resources.sql("tree_find_code"), "release_id" to hierarchy, "code" to code) { it.int(0) }.firstOrNull()

    /** Everything the dictionary says about a code; null when it has no such code. */
    fun details(code: String): Details? {
        val node = find(code)
        val line = node?.let { database.rows(Resources.sql("tree_node"), "release_id" to hierarchy, "ordinal" to it) { row ->
            Line(0, row.int(0), row.getText(1), row.getText(2), row.getText(3), row.textOrNull(4))
        }.firstOrNull() } ?: return outside(code)
        val known = canonical(listOfNotNull(line.code))[line.code]
        val attributes = if (known != null) attributes(release, listOf(known.first))[known.first] else attributes(hierarchy, listOf(line.node))[line.node]
        val listing = list(line.node)
        val told = attributes.orEmpty().mapNotNullTo(HashSet()) { ATTRIBUTE_NOTES[it.key] }
        val path = path(line.node)
        val (children, cut) = branches(listing.entries)
        return Details(
            Entry(line.node, line.code, known?.second ?: line.text, canonical = !supported || known != null),
            attributes.orEmpty(),
            // Why: the official text wins; the workbook's copy fills only what it leaves out.
            notes(line.node).filter { !supported || it.kind !in told },
            path,
            children,
            listing.cut || cut,
            path.lastOrNull()?.node?.let { neighbours(it, line.node) }.orEmpty(),
        )
    }

    private fun outside(code: String): Details? {
        if (!supported) return null
        val (node, label) = canonical(listOf(code))[code] ?: return null
        return Details(Entry(null, code, label), attributes(release, listOf(node))[node].orEmpty(), emptyList(), emptyList(), emptyList(), false, emptyList())
    }

    private fun neighbours(parent: Int, node: Int): List<Entry> {
        val coded = flatten(children(listOf(parent))).filter { it.code != null }
        val at = coded.indexOfFirst { it.node == node }
        if (at < 0) return emptyList()
        val near = listOfNotNull(coded.getOrNull(at - 1), coded.getOrNull(at + 1))
        val names = canonical(near.mapNotNull(Line::code))
        return near.map { Entry(it.node, it.code, names[it.code]?.second ?: it.text) }
    }

    /** The children, with what each uncoded block lists, nested blocks included. */
    private fun branches(children: List<Entry>): Pair<List<Branch>, Boolean> {
        val blocks = children.filter { it.code == null }.mapNotNull(Entry::node)
        val members = HashMap<Int, MutableList<Entry>>()
        val cut = HashSet<Int>()
        val unread = ArrayList<Int>()
        val under = blocks.associateWithTo(HashMap()) { it }
        var frontier = blocks
        var coded = 0
        for (depth in 0 until MAX_DEPTH) {
            if (frontier.isEmpty()) break
            var lines = children(frontier)
            if (lines.size == MAX_CHILDREN * 4) {
                // Why: lines are in document order, so nodes from the last one on may miss some.
                val last = lines.last().node
                lines = lines.dropLast(1)
                unread += frontier.filter { it >= last }
            }
            val names = canonical(lines.filter(Line::listed).mapNotNull(Line::code))
            val following = ArrayList<Int>()
            for (line in lines) {
                val block = under.getValue(line.parent)
                if (line.anonymous) {
                    under[line.node] = block
                    following += line.node
                    continue
                }
                if (!line.listed) continue
                if (line.code == null) {
                    under[line.node] = line.node
                    following += line.node
                } else if (coded == MAX_BLOCK_CODES) {
                    cut += block
                    continue
                } else {
                    coded += 1
                }
                members.getOrPut(block, ::ArrayList) += Entry(line.node, line.code, names[line.code]?.second ?: line.text)
            }
            frontier = following
        }
        cut += owners(unread + frontier).map(under::getValue)
        fun branch(entry: Entry): Branch = Branch(entry, if (entry.code != null) emptyList() else members[entry.node].orEmpty().map(::branch), entry.node in cut)
        return children.map(::branch) to cut.isNotEmpty()
    }

    private fun notes(node: Int): List<Note> {
        val lines = ArrayList<Line>()
        var frontier = children(listOf(node))
        for (depth in 0 until MAX_DEPTH) {
            lines += frontier.filter { it.kind in NOTED && it.text.isNotBlank() }
            val inner = frontier.filter { it.kind in NOTED || it.anonymous }.map(Line::node)
            if (inner.isEmpty() || lines.size >= MAX_NOTES || depth == MAX_DEPTH - 1) break
            frontier = children(inner)
        }
        val kept = lines.sortedBy(Line::node).take(MAX_NOTES)
        val attributes = attributes(hierarchy, kept.map(Line::node))
        return kept.mapNotNull { line ->
            val said = attributes[line.node]?.lastOrNull { it.key == "evidence_kind" }?.value.orEmpty().trim().trimEnd(':').trim()
            if (said == "conflicting_title_or_code_form") return@mapNotNull null
            Note(if (line.kind == "modifier") NoteKind.MODIFIER else NOTES[said] ?: NoteKind.TERM, line.source.ifEmpty { null }, line.text)
        }
    }

    private fun path(node: Int): List<Entry> {
        val depths = LinkedHashMap<Int, Int>()
        var frontier = listOf(node)
        for (depth in 1..MAX_PATH + 1) {
            frontier = database.rows(
                Resources.sql("hierarchy_parents"), "release_id" to hierarchy, "ordinals" to numbers(frontier), "relation_type" to "contains",
            ) { it.int(0) }
            if (frontier.isEmpty()) break
            frontier.forEach { depths.putIfAbsent(it, depth) }
        }
        if (depths.isEmpty()) return emptyList()
        if (depths.size > MAX_PATH) throw LimitReached()
        val nodes = numbers(depths.keys)
        val codes = database.rows(Resources.sql("tree_codes"), "ordinals" to nodes, "release_id" to hierarchy) { it.int(0) to it.getText(1) }.toMap()
        val lines = database.rows(Resources.sql("hierarchy_nodes"), "release_id" to hierarchy, "ordinals" to nodes, "row_limit" to MAX_PATH + 1) {
            Line(0, it.int(0), it.getText(3), it.getText(1), it.getText(2), codes[it.int(0)])
        }.filter(Line::listed).sortedByDescending { depths.getValue(it.node) }
        val names = canonical(lines.mapNotNull(Line::code))
        return lines.map { Entry(it.node, it.code, names[it.code]?.second ?: it.text, opens = true) }
    }

    private fun attributes(release: String, nodes: List<Int>): Map<Int, List<Attribute>> {
        if (nodes.isEmpty()) return emptyMap()
        return database.rows(Resources.sql("tree_attributes"), "release_id" to release, "ordinals" to numbers(nodes), "row_limit" to 16 * nodes.size) {
            val key = it.getText(1)
            ATTRIBUTES[key]?.let { name -> it.int(0) to Attribute(key, name, it.getText(2)) }
        }.filterNotNull().groupBy({ it.first }, { it.second })
    }

    private companion object {
        val NOTED = setOf("text", "modifier")
        val NOTES = mapOf("Obejmuje" to NoteKind.INCLUDES, "Nie obejmuje" to NoteKind.EXCLUDES, "note" to NoteKind.NOTE)
        val ATTRIBUTE_NOTES = mapOf("wlaczenia" to NoteKind.INCLUDES, "wylaczenia" to NoteKind.EXCLUDES)
        val ATTRIBUTES = mapOf(
            "EN" to "Nazwa angielska", "status" to "Status w źródle", "data_od" to "Obowiązuje od", "data_do" to "Obowiązuje do",
            "wlaczenia" to "Obejmuje", "wylaczenia" to "Nie obejmuje", "opis" to "Opis", "uri" to "Identyfikator WHO (URI)",
            "annotationPL" to "Uwaga", "evidence_kind" to "Rodzaj w źródle",
        )

        fun listed(kind: String, text: String) = kind == "range" || kind == "classification" || (kind == "container" && text.isNotBlank())
    }
}
