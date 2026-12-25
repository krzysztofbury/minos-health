package pl.minoshealth.app.ui

import java.time.LocalDate
import pl.minoshealth.app.BuildConfig

/** A page of the app. A null day means today, also after midnight. */
sealed interface Place {
    val title: String

    /** The same page on the website, for sharing; null when it has none. */
    val address: String? get() = null

    data class Code(val source: Source, val code: String, val day: LocalDate? = null) : Place {
        override val title get() = "${source.label} $code"
        override val address get() = "${BuildConfig.SITE}/slowniki/${source.label.lowercase()}/$code" + day?.let { "/jgp/$it" }.orEmpty()
    }

    /** A titled part of a dictionary without a code of its own. */
    data class Level(val source: Source, val node: Int, override val title: String) : Place

    data class Group(val code: String, val day: LocalDate? = null) : Place {
        override val title get() = "Grupa $code"
        override val address get() = "${BuildConfig.SITE}/jgp/" + day?.let { "$it/" }.orEmpty() + code
    }

    /** A list of attachment 9, as the source prints it. */
    data class Codes(val catalog: String, val id: Int, val label: String, val day: LocalDate) : Place {
        override val title get() = "Lista $label"
    }

    data class Changes(val day: LocalDate) : Place {
        override val title get() = "Zmiany w katalogu"
    }

    data object Documents : Place {
        override val title get() = "Źródła"
    }
}
