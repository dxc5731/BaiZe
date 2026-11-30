package com.baize.app.navigation

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import com.baize.app.feature.profile.ProfileScreen
import com.baize.app.feature.settings.SettingsScreen
import com.baize.app.feature.spirit.SpiritScreen
import com.baize.app.feature.starfield.StarfieldScreen

@Composable
fun AppNavigation() {
    var route by remember { mutableStateOf("spirit") }

    Scaffold(
        bottomBar = {
            NavigationBar {
                NavigationBarItem(
                    selected = route == "spirit",
                    onClick = { route = "spirit" },
                    icon = { Text("灵") },
                    label = { Text("灵境") },
                )
                NavigationBarItem(
                    selected = route == "starfield",
                    onClick = { route = "starfield" },
                    icon = { Text("星") },
                    label = { Text("星野") },
                )
                NavigationBarItem(
                    selected = route == "profile",
                    onClick = { route = "profile" },
                    icon = { Text("识") },
                    label = { Text("识人卷") },
                )
                NavigationBarItem(
                    selected = route == "settings",
                    onClick = { route = "settings" },
                    icon = { Text("洞") },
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
            else -> Box(
                modifier = Modifier.fillMaxSize(),
                contentAlignment = Alignment.Center
            ) {
                Text("页面待构建")
            }
        }
    }
}
