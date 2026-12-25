package pl.minoshealth.reference

/**
 * The catalog's "Zakresy świadczeń" columns of each everyday ward; a port of `ward_listing` in the
 * site's `domain/wards.py`. The table in `wards.tsv` is checked against the site's.
 */
internal object WardScopes {
    class Everyday(val code: String, val name: String, val scopes: Map<String, String>)

    val wards: List<Everyday> by lazy {
        Resources.text("wards.tsv").lines().filter(String::isNotEmpty).map { line ->
            val fields = line.split('\t')
            Everyday(fields[0], fields[1], fields.drop(2).associate { it.substringAfter(' ') to it.substringBefore(' ') })
        }
    }
    private val labels by lazy { wards.flatMapTo(HashSet()) { it.scopes.keys } }

    /** `NOT_LISTED` needs the ward and every mark to be in the table, so a gap in it is no statement of the catalog. */
    fun listing(department: String, marks: List<Marked>): WardListing {
        val ward = wards.find { it.code == department }
        return when {
            ward == null -> WardListing.UNKNOWN
            marks.any { mark -> ward.scopes[mark.label]?.contains(mark.marker.toString()) == true } -> WardListing.LISTED
            marks.isEmpty() || marks.any { it.label !in labels } -> WardListing.UNKNOWN
            else -> WardListing.NOT_LISTED
        }
    }
}
