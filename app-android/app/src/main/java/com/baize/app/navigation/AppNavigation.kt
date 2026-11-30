package com.baize.app.navigation

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.BottomNavigation
import androidx.compose.material3.BottomNavigationItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.baize.app.feature.profile.ProfileScreen
import com.baize.app.feature.settings.SettingsScreen
import com.baize.app.feature.spirit.SpiritScreen
import com.baize.app.feature.starfield.StarfieldScreen
import com.baize.app.ui.theme.BaiZeTheme

@Composable
fun AppNavigation() {
    var route by remember { mutableStateOf("spirit") }

    Scaffold(
        bottomBar = {
            BottomNavigation {
                BottomNavigationItem(
                    selected = route == "spirit",
                    onClick = { route = "spirit" },
                    icon = {},
                    label = { Text("灵境") },
                )
                BottomNavigationItem(
                    selected = route == "starfield",
                    onClick = { route = "starfield" },
                    icon = {},
                    label = { Text("星野") },
                )
                BottomNavigationItem(
                    selected = route == "profile",
                    onClick = { route = "profile" },
                    icon = {},
                    label = { Text("识人卷") },
                )
                BottomNavigationItem(
                    selected = route == "settings",
                    onClick = { route = "settings" },
                    icon = {},
                    label = { Text("洞天") },
                )
            }
        }
    ) { padding ->
        when (route) {
            "spirit" -> SpiritScreen(modifier = Modifier.padding(padding))
            "starfield" -> StarfieldScreen(modifier = Modifier.padding(padding))
            "profile" -> ProfileScreen(modifier = Modifier.padding(padding))
            "settings" -> SettingsScreen(modifier = Modifier.padding(padding))
            else -> Text("页面待构建", modifier = Modifier.align(Alignment.Center))
        }
    }
}
