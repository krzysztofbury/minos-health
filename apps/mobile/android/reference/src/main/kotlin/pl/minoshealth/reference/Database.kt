package pl.minoshealth.reference

import androidx.sqlite.SQLiteConnection
import androidx.sqlite.SQLiteException
import androidx.sqlite.SQLiteStatement
import androidx.sqlite.driver.bundled.BundledSQLiteDriver
import java.io.File
import java.io.IOException

private const val READ_ONLY = 0x01
private const val URI = 0x40
private const val NO_MUTEX = 0x8000
private val NAME = Regex(":([a-z][a-z0-9_]*)")

/** The bundle is damaged or of a format this app does not read. */
class BundleException(message: String) : IOException(message)

/** One read-only database; its statements are prepared once and used by one thread at a time. */
class Database(file: File) : AutoCloseable {
    private class Prepared(val statement: SQLiteStatement, val names: List<String>)

    private val connection: SQLiteConnection
    private val prepared = HashMap<String, Prepared>()

    init {
        val uri = "file:" + file.absolutePath.replace("%", "%25").replace("?", "%3f").replace("#", "%23") + "?mode=ro&immutable=1"
        connection = try {
            BundledSQLiteDriver().open(uri, READ_ONLY or URI or NO_MUTEX)
        } catch (error: SQLiteException) {
            throw BundleException("database cannot be opened")
        }
    }

    fun <T> rows(sql: String, vararg values: Pair<String, Any?>, read: (SQLiteStatement) -> T): List<T> =
        rows(sql, values.toMap(), read)

    fun <T> rows(sql: String, values: Map<String, Any?>, read: (SQLiteStatement) -> T): List<T> {
        val found = ArrayList<T>()
        try {
            val query = prepared.getOrPut(sql) { prepare(sql) }
            val statement = query.statement
            try {
                query.names.forEachIndexed { position, name -> bind(statement, position + 1, values.getValue(name)) }
                while (statement.step()) found += read(statement)
            } finally {
                statement.reset()
                statement.clearBindings()
            }
        } catch (error: SQLiteException) {
            throw BundleException("database read failed")
        }
        return found
    }

    /** Named parameters become numbered ones, because the driver binds by position only. */
    private fun prepare(sql: String): Prepared {
        val names = ArrayList<String>()
        val numbered = NAME.replace(sql) { match ->
            val name = match.groupValues[1]
            if (name !in names) names += name
            "?" + (names.indexOf(name) + 1)
        }
        return Prepared(connection.prepare(numbered), names)
    }

    private fun bind(statement: SQLiteStatement, position: Int, value: Any?) = when (value) {
        null -> statement.bindNull(position)
        is String -> statement.bindText(position, value)
        is Int -> statement.bindLong(position, value.toLong())
        is Long -> statement.bindLong(position, value)
        else -> throw IllegalArgumentException("unsupported parameter")
    }

    override fun close() {
        prepared.values.forEach { it.statement.close() }
        prepared.clear()
        connection.close()
    }
}

internal fun SQLiteStatement.int(column: Int): Int = getLong(column).toInt()
internal fun SQLiteStatement.textOrNull(column: Int): String? = if (isNull(column)) null else getText(column)

internal fun SQLiteStatement.longOrNull(column: Int): Long? = if (isNull(column)) null else getLong(column)
internal fun SQLiteStatement.day(column: Int): java.time.LocalDate = java.time.LocalDate.parse(getText(column))

internal object Resources {
    private val sql = java.util.concurrent.ConcurrentHashMap<String, String>()

    fun sql(name: String): String = sql.getOrPut(name) { text("sql/$name.sql") }

    fun text(path: String): String =
        (Resources::class.java.getResourceAsStream("/minos/$path") ?: throw BundleException("$path is not packed"))
            .use { it.readBytes().toString(Charsets.UTF_8) }
}
