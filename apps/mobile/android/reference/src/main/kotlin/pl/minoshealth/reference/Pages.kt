package pl.minoshealth.reference

/** The licence of the Polish analyzer or of its dictionary, whose answers the word table holds. */
fun notice(name: String): String = Resources.text("licenses/$name.txt")

data class Ward(val code: String, val name: String, val official: String)

/** One source document; [kind] is a dictionary system, or what the document rules or counts. */
data class Document(val kind: String, val version: String, val publisher: String, val license: String, val url: String, val notices: List<String>)

/** A procedure's role in the grouping algorithm; a null [rank] means the published list leaves it out, which is not rank 0. */
data class Rank(val rank: Int?, val title: String, val worksheet: String, val version: String, val url: String)

/** A row of the WHO tables between ICD-10 and ICD-11; [known] when this bundle can open the counterpart. */
data class Mapped(val table: String, val code: String?, val title: String, val known: Boolean)

data class CodePage(
    val edition: Edition,
    val details: Details,
    /** The hierarchy and notes come from the NFZ workbook, not from the official dictionary. */
    val supported: Boolean,
    val rank: Rank?,
    val counterparts: List<Mapped>,
    /** Null when no conditions cover the day, or the dictionary takes no part in grouping. */
    val groups: List<Membership>?,
    val shared: List<Shared>,
)
