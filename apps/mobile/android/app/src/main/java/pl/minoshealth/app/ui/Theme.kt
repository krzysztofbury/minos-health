package pl.minoshealth.app.ui

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import pl.minoshealth.app.R

/** The website's tokens (apps/web/site.css), so both read as one product. */
object Tokens {
    val canvas = Color(0xFFF3F5F7)
    val surface = Color(0xFFFFFFFF)
    val ink = Color(0xFF16202A)
    val inkSoft = Color(0xFF364250)
    val muted = Color(0xFF56616D)
    val line = Color(0xFFD6DCE3)
    val lineStrong = Color(0xFFA9B4C0)
    val accent = Color(0xFF0A5C6E)
    val accentStrong = Color(0xFF06414E)
    val accentTint = Color(0xFFE5F0F2)
    val codeBackground = Color(0xFFEAF1F4)
    val ok = Color(0xFF1B6942)
    val okBackground = Color(0xFFEDF6F0)
    val warn = Color(0xFF7F4D00)
    val warnBackground = Color(0xFFFFF3D6)
    val bad = Color(0xFF9F2A1D)
}

val Sans = FontFamily(
    Font(R.font.atkinson_next_400, FontWeight.Normal),
    Font(R.font.atkinson_next_600, FontWeight.SemiBold),
    Font(R.font.atkinson_next_700, FontWeight.Bold),
)
val Mono = FontFamily(Font(R.font.atkinson_mono_600, FontWeight.SemiBold))

private fun style(size: Int, line: Int, weight: FontWeight = FontWeight.Normal) =
    TextStyle(fontFamily = Sans, fontSize = size.sp, lineHeight = line.sp, fontWeight = weight)

private val type = Typography(
    headlineLarge = style(28, 34, FontWeight.Bold),
    headlineMedium = style(26, 32, FontWeight.Bold),
    titleLarge = style(21, 27, FontWeight.Bold),
    titleMedium = style(17, 23, FontWeight.SemiBold),
    titleSmall = style(15, 20, FontWeight.SemiBold),
    bodyLarge = style(17, 24),
    bodyMedium = style(16, 22),
    bodySmall = style(14, 19),
    labelLarge = style(16, 20, FontWeight.SemiBold),
    labelMedium = style(13, 16, FontWeight.SemiBold),
    labelSmall = style(12, 16, FontWeight.SemiBold),
)

private val colors = lightColorScheme(
    primary = Tokens.accent,
    onPrimary = Color.White,
    primaryContainer = Tokens.accentTint,
    onPrimaryContainer = Tokens.accentStrong,
    secondary = Tokens.accent,
    secondaryContainer = Tokens.accentTint,
    onSecondaryContainer = Tokens.accentStrong,
    background = Tokens.canvas,
    onBackground = Tokens.ink,
    surface = Tokens.surface,
    onSurface = Tokens.ink,
    onSurfaceVariant = Tokens.muted,
    surfaceContainer = Tokens.surface,
    surfaceContainerLow = Tokens.surface,
    surfaceContainerHigh = Tokens.surface,
    surfaceContainerHighest = Tokens.canvas,
    outline = Tokens.lineStrong,
    outlineVariant = Tokens.line,
    error = Tokens.bad,
)

@Composable
fun MinosTheme(content: @Composable () -> Unit) = MaterialTheme(
    colorScheme = colors,
    typography = type,
    shapes = Shapes(small = RoundedCornerShape(8.dp), medium = RoundedCornerShape(10.dp), large = RoundedCornerShape(14.dp)),
    content = content,
)
