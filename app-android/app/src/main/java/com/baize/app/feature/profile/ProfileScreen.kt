package com.baize.app.feature.profile

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

@Composable
fun ProfileScreen(modifier: Modifier = Modifier) {
    Column(modifier = modifier.fillMaxSize().padding(16.dp)) {
        Text("识人卷", style = androidx.compose.material3.MaterialTheme.typography.headlineMedium)
        Text("中医体质与情志图谱（骨架，识人卷特色页待补）", modifier = Modifier.padding(top = 8.dp))
    }
}
