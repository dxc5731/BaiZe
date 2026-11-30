package com.baize.app.feature.spirit

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.weight
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.baize.app.data.model.MessageUi
import com.baize.app.data.repository.ConversationRepository
import kotlinx.coroutines.launch
import java.util.UUID

@Composable
fun SpiritScreen(modifier: Modifier = Modifier) {
    val repository = remember { ConversationRepository() }
    val scope = rememberCoroutineScope()
    val messages = remember { mutableStateListOf<MessageUi>() }
    var input by remember { mutableStateOf("") }

    Column(modifier = modifier.fillMaxSize().padding(12.dp)) {
        Text("灵境 · 与小苓倾谈", fontWeight = FontWeight.Bold)
        Text("桌搭未在线时可继续在手机对话（骨架）", modifier = Modifier.padding(top = 4.dp))

        LazyColumn(modifier = Modifier.weight(1f).fillMaxWidth().padding(vertical = 8.dp)) {
            items(messages) { msg ->
                Column(modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                    Text(
                        text = if (msg.role == "user") "你" else "小苓",
                        fontWeight = FontWeight.SemiBold
                    )
                    Text(msg.content)
                }
            }
        }

        Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
            OutlinedTextField(
                value = input,
                onValueChange = { input = it },
                modifier = Modifier.weight(1f),
                placeholder = { Text("想跟小苓说点什么？") }
            )
            Button(
                onClick = {
                    val text = input.trim()
                    if (text.isEmpty()) return@Button
                    input = ""
                    messages.add(
                        MessageUi(
                            id = UUID.randomUUID().toString(),
                            sessionId = "local",
                            role = "user",
                            content = text,
                            createdAt = System.currentTimeMillis()
                        )
                    )
                    val reply = "我听到了：$text。这些感觉很真实，你想再跟我说说看吗？"
                    messages.add(
                        MessageUi(
                            id = UUID.randomUUID().toString(),
                            sessionId = "local",
                            role = "assistant",
                            content = "",
                            createdAt = System.currentTimeMillis()
                        )
                    )
                    val assistantIndex = messages.lastIndex
                    scope.launch {
                        repository.streamMockReply(reply).collect { chunk ->
                            val current = messages[assistantIndex]
                            messages[assistantIndex] = current.copy(content = current.content + chunk)
                        }
                    }
                },
                modifier = Modifier.padding(start = 8.dp)
            ) { Text("发送") }
        }
    }
}
