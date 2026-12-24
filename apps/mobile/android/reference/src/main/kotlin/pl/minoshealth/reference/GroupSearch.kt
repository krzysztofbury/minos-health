package pl.minoshealth.reference

import java.time.LocalDate
import kotlin.math.ln1p
import kotlin.math.pow
import org.json.JSONObject

private const val CANDIDATES = 30
private const val DIAGNOSIS_WEIGHT = 0.5
private const val RANK_DECAY = 0.97
private const val INHERITED_WEIGHT = 0.9
private const val LEAD_SHARE = 0.6
private const val INHERITED_LEAD_SHARE = 0.9
private const val MAX_INHERITED = 30
private const val NON_HOSPITAL_MARGIN = 0.8
private const val FULL_COVERAGE_WINDOW = 5
private const val MAX_OPTIONS = 64
private const val FIRST_NON_OPERATIVE = 87
private const val STRICT = 20
private val CHILD_WORDS = listOf("dzieck", "dzieci", "pediatr", "noworod", "niemowl", "pz")
private val PROCEDURE_KINDS = setOf(
    "procedure_presence", "procedure_all_members", "procedure_list_coverage",
    "procedure_date_relation", "procedure_duration", "procedure_laterality",
)

private class Group(val code: String, val name: String, val from: String, val to: String?, val procedural: Boolean, val points: Long?, analyzer: Words) {
    val words = tokens(normalize(name)).toSet()
    val lemmas = words.flatMapTo(HashSet(), analyzer::variants)
    val folded = lemmas.mapTo(HashSet(), ::fold)
}

/** Codes to the groups whose lists name them, for one attachment 9 release. */
private class Lists(database: Database, release: String) {
    val procedures: Map<String, Set<String>>
    val diagnoses: Map<String, Set<String>>
    /** Procedures whose list alone meets a group's procedure requirement. */
    val defining = HashMap<String, MutableSet<String>>()
    val under18: Set<String>
    private val listed: List<String>
    private val definingListed: List<String>

    init {
        val catalogs = sortedSetOf<String>()
        val byProcedure = HashMap<String, MutableSet<String>>()
        val byDiagnosis = HashMap<String, MutableSet<String>>()
        database.rows("SELECT catalog, system, code, group_code FROM search_jgp_member WHERE release_id=:release", "release" to release) {
            catalogs += it.getText(0)
            (if (it.getText(1) == "icd9-pl") byProcedure else byDiagnosis).getOrPut(it.getText(2)) { HashSet(4) } += it.getText(3)
        }
        procedures = byProcedure
        diagnoses = byDiagnosis
        catalogs.forEach { define(database, release, it) }
        under18 = database.rows(
            """SELECT group_code, json_extract(payload_json,'$.payload.comparison'), json_extract(payload_json,'$.payload.threshold')
            FROM group_condition WHERE release_id=:release AND kind='patient_age'""",
            "release" to release,
        ) { row -> row.getText(0).takeIf { (row.textOrNull(1) == "lt" && row.int(2) <= 18) || (row.textOrNull(1) == "le" && row.int(2) <= 17) } }
            .filterNotNullTo(HashSet())
        listed = procedures.keys.sorted()
        definingListed = defining.keys.sorted()
    }

    private class Node(val kind: String, val body: JSONObject)

    private fun define(database: Database, release: String, catalog: String) {
        val scope = arrayOf<Pair<String, Any?>>("release" to release, "catalog" to catalog)
        val nodes = HashMap<Int, Node>()
        val groups = LinkedHashMap<String, MutableList<Int>>()
        val below = HashSet<Int>()
        database.rows("SELECT group_code, payload_json FROM group_condition WHERE release_id=:release AND catalog=:catalog AND kind IS NOT NULL", *scope) {
            val payload = JSONObject(it.getText(1))
            val body = payload.optJSONObject("payload") ?: JSONObject()
            val identity = payload.getInt("identity")
            nodes[identity] = Node(payload.getString("kind"), body)
            groups.getOrPut(it.getText(0), ::ArrayList) += identity
            below += body.integers("children")
        }
        val selectors = database.rows("SELECT id, payload_json FROM condition_selector WHERE release_id=:release AND catalog=:catalog", *scope) {
            it.int(0) to JSONObject(it.getText(1)).getJSONObject("body")
        }.filter { it.second.optString("system") == "icd9-pl" }.associate { it.first to it.second.integers("list_ids") }
        val members = database.rows("SELECT list_id, code FROM directional_member WHERE release_id=:release AND catalog=:catalog AND system='icd9-pl'", *scope) {
            it.int(0) to it.getText(1)
        }.groupBy({ it.first }, { it.second })
        for ((group, identities) in groups) for (root in identities) if (root !in below) {
            for (option in options(nodes, root, 0)) {
                val selector = option.singleOrNull() ?: continue
                selectors[selector].orEmpty().forEach { list -> members[list].orEmpty().forEach { defining.getOrPut(it) { HashSet(4) } += group } }
            }
        }
    }

    private fun JSONObject.integers(name: String): List<Int> = optJSONArray(name)?.let { list -> List(list.length(), list::getInt) }.orEmpty()

    /** Sets of procedure selectors that satisfy a condition; null is a need one code cannot meet. */
    private fun options(nodes: Map<Int, Node>, identity: Int, depth: Int): Set<Set<Int?>> {
        if (depth > 32) throw BundleException("group condition is too deep")
        val node = nodes.getValue(identity)
        val children = node.body.integers("children").filter(nodes::containsKey)
        val none = setOf(emptySet<Int?>())
        val found: Set<Set<Int?>> = when (node.kind) {
            in PROCEDURE_KINDS -> setOf(setOf(if (node.body.isNull("selector_id")) null else node.body.getInt("selector_id")))
            "procedure_count" -> setOf(setOf(null))
            "all" -> children.fold(none) { sofar, child ->
                val next = options(nodes, child, depth + 1)
                sofar.flatMapTo(LinkedHashSet()) { left -> next.map { left + it } }
            }
            "any" -> children.flatMapTo(LinkedHashSet<Set<Int?>>()) { options(nodes, it, depth + 1) }.ifEmpty { none }
            else -> none
        }
        if (found.size > MAX_OPTIONS) throw BundleException("group condition has too many options")
        return found
    }

    /** Listed codes below a code in the hierarchy (45.23 above 45.231). */
    private fun below(codes: List<String>, code: String): List<String> {
        val start = codes.binarySearch(code).let { if (it < 0) -it - 1 else it }
        return codes.subList(start, codes.size).asSequence().takeWhile { it.startsWith(code) }
            .filter { it != code && ("." in code || it[code.length] == '.') }.toList()
    }

    /** A code's own groups, else those of the listed codes below it (inherited). */
    fun groups(code: String): Pair<Set<String>, Boolean> {
        procedures[code]?.let { return it to false }
        val inherited = HashSet<String>()
        for (other in below(listed, code)) {
            inherited += procedures.getValue(other)
            if (inherited.size > MAX_INHERITED) return emptySet<String>() to true
        }
        return inherited to true
    }

    fun defines(code: String, hospital: Set<String>): Boolean =
        (below(definingListed, code) + code).any { other -> defining[other]?.any(hospital::contains) == true }
}

/** Names to JGP groups with their points; a port of the site's `store/name_search.py`. */
internal class GroupSearch(
    private val database: Database,
    private val analyzer: Words,
    private val synonyms: Synonyms,
    knowledge: Knowledge,
    private val dictionary: (String) -> Dictionary,
    day: LocalDate,
) {
    private class Evidence(val procedures: List<Candidate>, val corrections: List<Correction>, val scores: Map<String, Double>, val reached: Map<String, String>)

    private class Entry(val hit: Hit, val secondary: Boolean, val child: Boolean, val evidence: Boolean, val order: Double)

    private val release: String?
    val names: WordIndex?
    private val groups: List<Group>
    private val inForce: Map<String, Group>
    private val hospital: Set<String>
    private val conditions = knowledge.conditions(day)
    private val lists = conditions?.let { Lists(database, it.release) }
    private val settled = database.rows(
        "SELECT code, sum(coalesce(hospitalizations, 0)) FROM jgp_group_statistic WHERE age_months=0 GROUP BY code",
    ) { it.getText(0) to it.getLong(1) }.toMap()

    init {
        release = knowledge.catalog(day)
        names = release?.let { WordIndex.load(database, "catalog", it).first }
        groups = if (release == null) emptyList() else database.rows(
            """SELECT grouped.code, grouped.name, grouped.service_from, grouped.service_to, grouped.procedural,
                (SELECT value.amount FROM group_base_value AS value
                 WHERE value.release_id=grouped.release_id AND value.catalog=grouped.catalog
                   AND value.source_row=grouped.source_row AND value.measure='hospitalization')
            FROM group_definition AS grouped WHERE grouped.release_id=:release
            ORDER BY grouped.catalog, grouped.source_row""",
            "release" to release,
        ) { Group(it.getText(0), it.getText(1), it.getText(2), it.textOrNull(3), it.int(4) != 0, if (it.isNull(5)) null else it.getLong(5), analyzer) }
        if (names != null && names.size != groups.size) throw BundleException("damaged name index")
        val today = day.toString()
        inForce = groups.filter { it.from <= today && (it.to == null || today <= it.to) }.associateBy(Group::code)
        hospital = inForce.values.filter(Group::procedural).mapTo(HashSet(), Group::code)
    }

    /** Null on a day no catalog covers. */
    fun search(query: Query, limit: Int, unfinished: (String) -> Boolean): Results? {
        if (release == null || names == null) return null
        val strict = named(query)
        val none = Evidence(emptyList(), emptyList(), emptyMap(), emptyMap())
        val evidence = if (query.isCode) none else try {
            evidence(query, names, unfinished)
        } catch (limited: LimitReached) {
            none
        }
        val ordered = ordered(query, strict, evidence)
        return Results(ordered.take(limit), ordered.size > limit, searchedAs(query, evidence.corrections))
    }

    /** How many groups list a code and what they are worth, for a code the lists name. */
    fun worth(system: String, code: String): Worth? {
        val listed = (if (system == "icd9-pl") lists?.procedures else lists?.diagnoses)?.get(code) ?: return null
        val priced = listed.mapNotNull { inForce[it]?.points }
        return Worth(listed.size, priced.minOrNull(), priced.maxOrNull())
    }

    /** Groups whose own name or code holds everything typed. */
    private fun named(query: Query): List<Hit> {
        val variants = if (query.isCode) emptyList() else query.tokens.map(analyzer::variants)
        val rewrites = synonyms.rewrites("jgp-szp", release!!, query).map { (other, wording) ->
            Triple(other, other.tokens.map(analyzer::variants), wording)
        }
        val matches = ArrayList<Pair<Int, Hit>>()
        val fallback = ArrayList<Pair<Int, Hit>>()
        for (group in inForce.values) {
            val rank = rank(group, query, variants, true)
            if (rank != null) {
                (if (rank == 4) fallback else matches) += rank to Hit(group.code, group.name, KINDS[rank], null, group.points)
            } else {
                val wording = rewrites.firstOrNull { (other, forms, _) -> rank(group, other, forms, false) != null }?.third ?: continue
                matches += 5 to Hit(group.code, group.name, "related_tokens", wording, group.points)
            }
        }
        val direct = matches.count { it.first < 5 }
        return (if (direct < 5) matches + fallback else matches).sortedBy { it.first }.map { it.second }.take(STRICT)
    }

    private fun rank(group: Group, query: Query, variants: List<List<String>>, folding: Boolean): Int? = when {
        group.code == query.codeKey -> 0
        group.code.startsWith(query.codeKey) -> 1
        !query.isCode && query.tokens.all { token -> token in group.words || (usesPrefix(token) && group.words.any { it.startsWith(token) }) } -> 2
        variants.isNotEmpty() && variants.all { forms -> forms.any(group.lemmas::contains) } -> 3
        // Why: as in the dictionaries, typed diacritics are not broadened.
        folding && variants.isNotEmpty() && fold(query.effective) == query.effective && query.tokens.indices.all { at ->
            variants[at].any { fold(it) in group.folded } || (usesPrefix(query.tokens[at]) && group.folded.any { it.startsWith(query.tokens[at]) })
        } -> 4
        else -> null
    }

    private fun evidence(query: Query, names: WordIndex, unfinished: (String) -> Boolean): Evidence {
        val dictionaries = conditions?.let { listOf(dictionary(it.icd9), dictionary(it.icd10)) }.orEmpty()
        val words = NameQuery.of(query.tokens, analyzer, listOf(names) + dictionaries.map(Dictionary::words), unfinished)
        val ranked = dictionaries.map { it.rank(words, CANDIDATES) }
        val own = names.rank(words.slots, words.typed, 200)
        val corrections = (words.expansions + ranked.flatMap(Matches::corrections) + own.corrections).distinctBy { it.typed to it.used }
        val byName = HashMap<String, Double>()
        own.hits.forEach { hit -> groups[hit.position].code.let { if (it in inForce) byName.merge(it, hit.score, ::maxOf) } }
        val procedures = ranked.getOrNull(0)?.candidates.orEmpty()
        val diagnoses = ranked.getOrNull(1)?.candidates.orEmpty()
        if (lists == null) return Evidence(procedures, corrections, scores(emptyMap(), emptyMap(), byName), reached(emptyMap(), byName))
        if (outsideHospital(lists, procedures, words.slots.size)) return Evidence(procedures, corrections, emptyMap(), emptyMap())
        val through = HashMap<String, Double>()
        procedures.forEachIndexed { rank, item ->
            val (listed, inherited) = lists.groups(item.code)
            val weight = item.score * RANK_DECAY.pow(rank) * if (inherited) INHERITED_WEIGHT else 1.0
            listed.forEach { if (it in hospital) through.merge(it, weight, ::maxOf) }
        }
        val diagnosed = HashMap<String, Double>()
        diagnoses.forEachIndexed { rank, item ->
            val weight = item.score * RANK_DECAY.pow(rank)
            lists.diagnoses[item.code].orEmpty().forEach { if (it in hospital) diagnosed.merge(it, weight, ::maxOf) }
        }
        return Evidence(procedures, corrections, scores(through, diagnosed, byName), reached(through, byName))
    }

    /** The best explanation is a consultation, imaging or laboratory test, which opens no group. */
    private fun outsideHospital(lists: Lists, procedures: List<Candidate>, slots: Int): Boolean {
        val capable = { code: String -> operative(code) || lists.defines(code, hospital) }
        val best = procedures.firstOrNull() ?: return false
        if (best.matched * 3 <= slots || capable(best.code)) return false
        val full = procedures.take(FULL_COVERAGE_WINDOW).filter { it.matched >= slots }
        if (full.isNotEmpty() && full.none { capable(it.code) }) return true
        val runner = procedures.firstOrNull { lists.defines(it.code, hospital) }?.score ?: 0.0
        return runner < best.score * NON_HOSPITAL_MARGIN
    }

    private fun operative(code: String): Boolean = code.substringBefore('.').let { isNumber(it) && it.toInt() < FIRST_NON_OPERATIVE }

    private fun scores(through: Map<String, Double>, diagnosed: Map<String, Double>, byName: Map<String, Double>): Map<String, Double> {
        val ceiling = ln1p((settled.values.maxOrNull() ?: 0).toDouble())
        return (through.keys + byName.keys).associateWith { code ->
            val value = (through[code] ?: 0.0) + DIAGNOSIS_WEIGHT * (diagnosed[code] ?: 0.0) + (byName[code] ?: 0.0)
            if (ceiling != 0.0) value * (1 + ln1p((settled[code] ?: 0).toDouble()) / ceiling) else value
        }
    }

    private fun reached(through: Map<String, Double>, byName: Map<String, Double>): Map<String, String> =
        (through.keys + byName.keys).associateWith { if ((through[it] ?: 0.0) >= (byName[it] ?: 0.0)) "procedure_list" else "partial_tokens" }

    /** Typed codes, then groups the best procedures reach, then the rest; adults before children unless a child is named. */
    private fun ordered(query: Query, strict: List<Hit>, evidence: Evidence): List<Hit> {
        val children = query.tokens.any { token -> CHILD_WORDS.any(token::startsWith) }
        val leading = leading(evidence.procedures)
        val child = { code: String -> (lists != null && code in lists.under18) != children }
        val (first, others) = strict.partition { it.match == "exact_code" || (query.isCode && it.match == "prefix_tokens") }
        val taken = strict.mapTo(HashSet(), Hit::code)
        val entries = others.mapIndexed { position, hit -> Entry(hit, false, child(hit.code!!), false, position.toDouble()) } +
            evidence.scores.filterKeys { it !in taken }.map { (code, value) ->
                val group = inForce.getValue(code)
                Entry(Hit(code, group.name, evidence.reached.getValue(code), null, group.points), leading != null && code !in leading, child(code), true, -value)
            }
        return first + entries.sortedWith(compareBy({ it.secondary }, { it.child }, { it.evidence }, { it.order }, { it.hit.code })).map(Entry::hit)
    }

    /** Groups of the procedures that score near the best one; null when the day has no lists. */
    private fun leading(procedures: List<Candidate>): Set<String>? {
        if (lists == null) return null
        val best = procedures.maxOfOrNull(Candidate::score) ?: return emptySet()
        return procedures.flatMapTo(HashSet()) { item ->
            val (listed, inherited) = lists.groups(item.code)
            if (item.score >= (if (inherited) INHERITED_LEAD_SHARE else LEAD_SHARE) * best) listed else emptySet()
        }.apply { retainAll(hospital) }
    }

    private companion object {
        val KINDS = listOf("exact_code", "prefix_tokens", "prefix_tokens", "morphology_tokens", "folded_tokens")
    }
}
