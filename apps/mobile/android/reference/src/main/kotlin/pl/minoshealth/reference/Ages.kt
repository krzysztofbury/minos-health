package pl.minoshealth.reference

import org.json.JSONArray
import org.json.JSONObject

/** Why 939: 18 years are at least 6574 days, so 939 whole weeks (6573 days) are still below 18. */
private val EIGHTEEN_YEARS = mapOf("completed_years" to 18, "calendar_months" to 18 * 12, "elapsed_weeks" to 939)
private val CHILDREN_SECTIONS = setOf("P", "PZ")
private const val NEWBORN = "noworod"

/**
 * Groups of a characteristics release for patients below 18, as `minos/store/jgp_age.py` reads them: every way
 * into the group needs such an age, or one does and NFZ lists the group for children or names a newborn.
 */
internal fun groupsUnder18(database: Database, release: String): Set<String> {
    val marked = HashSet<String>()
    val bounded = HashSet<Pair<String, Int>>()
    // Why: a sheet stores every child before its parent, so one pass settles the tree.
    database.rows(
        """SELECT condition.catalog, condition.group_code, title.section, title.source_text, condition.id, condition.kind,
            json_extract(condition.payload_json,'$.payload')
        FROM group_condition AS condition
        JOIN characteristics_group AS owner ON owner.release_id=condition.release_id
            AND owner.catalog=condition.catalog AND owner.code=condition.group_code
        JOIN characteristics_evidence AS title ON title.release_id=owner.release_id
            AND title.catalog=owner.catalog AND title.row=owner.title_row
        WHERE condition.release_id=:release
        ORDER BY condition.catalog, condition.source_order""",
        "release" to release,
    ) {
        val catalog = it.getText(0)
        val kind = it.textOrNull(5)
        val payload = JSONObject(it.getText(6))
        val needs = if (kind == "patient_age") below18(payload) else needsBelow18(kind, payload) { child -> (catalog to child) in bounded }
        if (needs) {
            bounded += catalog to it.int(4)
            if (kind == "patient_age" && (it.getText(2) in CHILDREN_SECTIONS || NEWBORN in it.getText(3).lowercase())) marked += it.getText(1)
        }
    }
    database.rows("SELECT catalog, code, roots_json FROM characteristics_group WHERE release_id=:release", "release" to release) {
        val ways = JSONArray(it.getText(2)).ints()
        if (ways.isNotEmpty() && ways.all { way -> (it.getText(0) to way) in bounded }) marked += it.getText(1)
    }
    return marked
}

private fun below18(age: JSONObject): Boolean {
    val limit = EIGHTEEN_YEARS.getValue(age.getString("unit"))
    val threshold = age.getInt("threshold")
    return when (age.getString("comparison")) {
        "lt" -> threshold <= limit
        "le" -> threshold < limit
        else -> false
    }
}

/** Whether an expression cannot hold without one of its age conditions below 18. */
private fun needsBelow18(kind: String?, payload: JSONObject, bounded: (Int) -> Boolean): Boolean = when (kind) {
    "any" -> payload.getJSONArray("children").ints().all(bounded)
    "all" -> payload.getJSONArray("children").ints().any(bounded)
    // Why: the fragments of an unread row are its stated requirements, so an age among them binds the row.
    else -> payload.optJSONArray("fragments")?.ints().orEmpty().any(bounded)
}

private fun JSONArray.ints(): List<Int> = List(length(), ::getInt)
