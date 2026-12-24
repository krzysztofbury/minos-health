package pl.minoshealth.reference

import org.json.JSONArray
import org.json.JSONObject

internal class Selector(val lists: List<String>, private val members: List<Set<String>>, private val families: List<String>) {
    fun lists(code: String): Boolean = members.any { code in it }
    fun inFamily(code: String): Boolean = families.any { code == it || code.startsWith("$it.") }

    /** For an explanation; codes are named only when no list names them. */
    fun source(): Source =
        Source(lists, if (lists.isEmpty()) members.flatten().distinct().sorted() else emptyList(), families)

    fun all(): Sequence<String> = members.asSequence().flatten()
}

internal class Node(val id: Int, val proposed: Boolean, val rule: Rule)

/** A condition whose lists make its group worth evaluating. */
internal class Lead(val diagnosis: Boolean, val principal: Boolean, val selector: Selector)

internal class GroupRules(
    val catalog: String,
    val code: String,
    val roots: List<Int>,
    val nodes: Map<Int, Node>,
    val selectors: Map<Int, Selector>,
    val leads: List<Lead>,
)

/** One sheet of attachment 9, decoded once per bundle. */
internal class Sheet(private val database: Database, private val release: String, private val catalog: String) {
    private val scope = arrayOf<Pair<String, Any?>>("release" to release, "catalog" to catalog)
    private val members = database.rows("SELECT list_id, code FROM directional_member WHERE $SCOPE", *scope) { it.int(0) to it.getText(1) }
        .groupBy({ it.first }, { it.second }).mapValues { (_, codes) -> codes.toHashSet() as Set<String> }
    private val labels = database.rows("SELECT id, label FROM directional_list WHERE $SCOPE", *scope) { it.int(0) to it.getText(1) }.toMap()
    private val bodies = database.rows("SELECT id, payload_json FROM condition_selector WHERE $SCOPE", *scope) {
        it.int(0) to JSONObject(it.getText(1)).getJSONObject("body")
    }.toMap()
    private val selectors = bodies.keys.associateWith(::selector)
    val groups: List<GroupRules> = read()

    private fun selector(id: Int): Selector {
        val lists = sortedSetOf<Int>()
        val codes = HashSet<String>()
        val families = sortedSetOf<String>()
        val pending = arrayListOf(id)
        var left = 64
        while (pending.isNotEmpty()) {
            if (left-- == 0) throw BundleException("selector is too deep")
            val body = bodies[pending.removeAt(pending.lastIndex)] ?: throw BundleException("selector is unresolved")
            when {
                body.has("list_ids") -> lists += body.getJSONArray("list_ids").integers()
                body.has("codes") -> body.getJSONArray("codes").let { all -> repeat(all.length()) { codes += all.getString(it) } }
                body.has("selector_ids") -> pending += body.getJSONArray("selector_ids").integers()
                else -> families += body.getString("category")
            }
        }
        val sets = lists.mapNotNull(members::get) + if (codes.isEmpty()) emptyList() else listOf(codes)
        return Selector(lists.map { labels[it].orEmpty() }, sets, families.toList())
    }

    private class Stored(val node: Node, val kind: String?, val payload: JSONObject)

    private fun read(): List<GroupRules> {
        val stored = database.rows("SELECT group_code, payload_json FROM group_condition WHERE $SCOPE", *scope) { row ->
            val json = JSONObject(row.getText(1))
            val kind = if (json.isNull("kind")) null else json.getString("kind")
            val payload = json.getJSONObject("payload")
            row.getText(0) to Stored(Node(json.getInt("identity"), json.getString("status") == "proposed", rule(kind, payload)), kind, payload)
        }
        val negated = negated(stored.map { it.second })
        val owned = stored.groupBy({ it.first }, { it.second })
        return database.rows("SELECT code, roots_json FROM characteristics_group WHERE $SCOPE ORDER BY code", *scope) { row ->
            val code = row.getText(0)
            val nodes = owned[code].orEmpty().sortedBy { it.node.id }
            val used = HashMap<Int, Selector>()
            val leads = ArrayList<Lead>()
            for (item in nodes) {
                val named = named(item.payload)
                named.forEach { used[it] = selectors.getValue(it) }
                // Why: a condition with no reading still names its lists, so its group stays a candidate.
                if (item.kind != null && item.node.id !in negated) named.forEach {
                    leads += Lead(item.kind.startsWith("diagnosis"), item.payload.optString("role") == "principal", selectors.getValue(it))
                }
            }
            GroupRules(catalog, code, JSONArray(row.getText(1)).integers(), nodes.associate { it.node.id to it.node }, used, leads)
        }
    }

    private fun named(payload: JSONObject): List<Int> = when {
        payload.has("selector_id") -> listOf(payload.getInt("selector_id"))
        payload.has("selector_ids") -> payload.getJSONArray("selector_ids").integers()
        payload.has("occurrence_sets") -> payload.getJSONArray("occurrence_sets").let { sets -> List(sets.length()) { sets.getJSONArray(it).integers() }.flatten() }
        else -> emptyList()
    }

    /** Conditions under a "not": their lists never make a candidate. */
    private fun negated(nodes: List<Stored>): Set<Int> {
        val children = nodes.associate { it.node.id to (it.payload.optJSONArray("children")?.integers().orEmpty()) }
        val seen = HashSet<Int>()
        val pending = nodes.filter { it.kind == "not" }.flatMapTo(ArrayList()) { children.getValue(it.node.id) }
        while (pending.isNotEmpty()) pending.removeAt(pending.lastIndex).let { if (seen.add(it)) pending += children[it].orEmpty() }
        return seen
    }

    private fun rule(kind: String?, payload: JSONObject): Rule = when (kind) {
        "diagnosis_presence" -> Rule.Diagnosis(payload.getInt("selector_id"), when (payload.optString("role")) {
            "principal" -> Role.PRINCIPAL
            "secondary" -> Role.SECONDARY
            else -> Role.ANY
        })
        "procedure_presence" -> Rule.Procedure(payload.getInt("selector_id"))
        "procedure_count" -> Rule.Count(
            payload.getInt("selector_id"),
            payload.getInt("required_count"),
            payload.getString("counting_policy") == "repeat_occurrences",
            payload.getJSONArray("included_node_ids").length() > 0,
        )
        "patient_age" -> Rule.Age(comparison(payload), payload.getInt("threshold"), payload.getString("unit") == "completed_years")
        "episode_duration" -> Rule.Duration(payload.getJSONArray("bounds").let { all ->
            List(all.length(), all::getJSONObject).map { Bound(comparison(it), it.getInt("days")) }
        })
        "discharge_mode" -> Rule.Discharge(payload.getJSONArray("allowed_reported_codes").integers())
        "all" -> Rule.All(payload.getJSONArray("children").integers())
        "any" -> Rule.Any(payload.getJSONArray("children").integers())
        else -> Rule.Unread(kind)
    }

    private fun comparison(from: JSONObject) = Comparison.valueOf(from.getString("comparison").uppercase())

    private companion object {
        const val SCOPE = "release_id=:release AND catalog=:catalog"
    }
}

internal fun JSONArray.integers(): List<Int> = List(length(), ::getInt)
