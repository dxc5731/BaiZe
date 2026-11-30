package com.baize.app.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

private val LightColors = lightColorScheme(
    primary = Color(0xFF6D4C41),
    secondary = Color(0xFF8D6E63),
    background = Color(0xFFFAF8F6),
    surface = Color(0xFFFAF8F6)
)

@Composable
fun BaiZeTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = LightColors, content = content)
}
