package pl.minoshealth.reference

import java.time.LocalDate
import org.json.JSONArray
import org.json.JSONObject

/** The act whose rules cover a service day, as published by the day the bundle was reviewed. */
internal class Window(val release: String, val from: String, val published: String, val supersedes: String?) {
    companion object {
        /** Null when no release, or more than one, governs the day. */
        fun governing(windows: List<Window>, day: String, known: String): String? {
            val candidates = windows.filter { it.from <= day && it.published <= known }
            val replaced = candidates.mapNotNullTo(HashSet(), Window::supersedes)
            return candidates.filter { it.release !in replaced }.singleOrNull()?.release
        }
    }
}

/** Attachment 9 in force on a day: which dictionary releases its lists name. */
internal class Conditions(val release: String, val icd10: String, val icd9: String, val catalogRelease: String, val catalogs: List<String>) {
    companion object {
        fun on(database: Database, day: LocalDate): Conditions? {
            val known = database.rows("SELECT as_of FROM characteristics_knowledge") { it.getText(0) }.firstOrNull() ?: return null
            val manifests = database.rows("SELECT manifest_json FROM characteristics_release ORDER BY id") { JSONObject(it.getText(0)) }
            val text = { from: JSONObject, name: String -> if (from.isNull(name)) null else from.getString(name) }
            val chosen = Window.governing(
                manifests.map { Window(it.getString("release_id"), it.getString("valid_from"), it.getString("published_on"), text(it, "supersedes")) },
                day.toString(), known,
            ) ?: return null
            val manifest = manifests.single { it.getString("release_id") == chosen }
            if (text(manifest, "valid_to")?.let { day.toString() > it } == true) return null
            val sheets = manifest.getJSONObject("sheets")
            return Conditions(chosen, manifest.getString("icd10_release_id"), manifest.getString("icd9_release_id"), manifest.getString("catalog_release_id"), listOf("1a", "1ae").filter(sheets::has))
        }
    }

    /** How many groups list each code of a dictionary release. */
    fun counts(database: Database, system: String, dictionary: String): Map<String, Int> {
        if (dictionary != if (system == "icd10-pl") icd10 else icd9) return emptyMap()
        return database.rows(
            """SELECT code, sum(group_count) FROM search_jgp_count
            WHERE release_id=:release AND catalog IN (SELECT value FROM json_each(:catalogs)) AND system=:system GROUP BY code""",
            "release" to release, "catalogs" to JSONArray(catalogs).toString(), "system" to system,
        ) { it.getText(0) to it.int(1) }.toMap()
    }
}

/** Which acts govern a day, answered once per day asked. */
internal class Knowledge(private val database: Database) {
    private val conditions = HashMap<LocalDate, Conditions?>()
    private val windows = database.rows("SELECT id, service_from, published_on, supersedes FROM catalog_release") {
        Window(it.getText(0), it.getText(1), it.getText(2), it.textOrNull(3))
    }
    private val known = database.rows("SELECT as_of FROM catalog_knowledge") { it.getText(0) }.firstOrNull()

    fun conditions(day: LocalDate): Conditions? {
        if (day !in conditions && conditions.size > 64) conditions.clear()
        return conditions.getOrPut(day) { Conditions.on(database, day) }
    }

    fun catalog(day: LocalDate): String? = known?.let { Window.governing(windows, day.toString(), it) }
}
