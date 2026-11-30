package com.baize.app.feature.starfield

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

@Composable
fun StarfieldScreen(modifier: Modifier = Modifier) {
    Column(
        modifier = modifier.fillMaxSize().padding(16.dp),
        horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally
    ) {
        Text("星野", fontSize = 24.sp)
        Text("四象·二十八星宿记忆图（特色页，WebView 承载）", modifier = Modifier.padding(top = 8.dp))
        Button(onClick = { /* TODO: 跳转星图 WebView */ }, modifier = Modifier.padding(top = 16.dp)) {
            Text("查看星图（待补）")
        }
    }
}
