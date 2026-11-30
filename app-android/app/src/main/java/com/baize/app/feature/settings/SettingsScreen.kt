package com.baize.app.feature.settings

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

@Composable
fun SettingsScreen(modifier: Modifier = Modifier) {
    Column(modifier = modifier.fillMaxSize().padding(16.dp)) {
        Text("洞天", style = androidx.compose.material3.MaterialTheme.typography.headlineMedium)
        Text("设备绑定、人格模板、勿扰设置（骨架，细节待补）", modifier = Modifier.padding(top = 8.dp))
    }
}
