package com.baize.app.feature.starfield

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowBack
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.baize.app.data.model.StarDto
import com.baize.app.feature.lingjing.RemoteOrUriBitmapImage
import com.baize.app.ui.components.SubPageThemeContainer

@Composable
internal fun StarDialogueHistoryScreen(star: StarDto, onBack: () -> Unit) {
    BackHandler(onBack = onBack)
    val diary = star.sourceChannel == "diary"
    val desk = star.sourceChannel == "desk_device"
    val turns = star.transcript.orEmpty()
    SubPageThemeContainer { palette ->
        Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding()) {
            Row(Modifier.fillMaxWidth().padding(end = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton(onClick = onBack) {
                    Icon(Icons.Filled.ArrowBack, "返回星野", tint = palette.inkPrimary)
                }
                Text(if (diary) "手札原文" else "对话原文", color = palette.inkPrimary, fontSize = 18.sp)
            }
            LazyColumn(
                contentPadding = PaddingValues(18.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
                modifier = Modifier.fillMaxSize()
            ) {
                item {
                    Text(star.title, color = palette.inkPrimary, fontSize = 19.sp, fontWeight = FontWeight.SemiBold)
                }
                if (turns.isEmpty()) {
                    item { Text("暂无原文", color = palette.inkMuted, fontSize = 14.sp) }
                }
                items(turns) { turn ->
                    val speaker = when {
                        turn.role == "assistant" -> "白泽"
                        desk -> "桌搭收音"
                        diary -> "手札记录"
                        else -> "我"
                    }
                    Surface(shape = RoundedCornerShape(14.dp), color = palette.elevatedBg) {
                        Column(Modifier.fillMaxWidth().padding(13.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text(listOf(speaker, turn.time).filter { it.isNotBlank() }.joinToString(" · "),
                                color = palette.accent, fontWeight = FontWeight.SemiBold, fontSize = 12.sp)
                            if (turn.text.isNotBlank()) Text(turn.text, color = palette.inkPrimary, fontSize = 14.sp, lineHeight = 23.sp)
                            if (!desk || !star.isDemo) {
                                turn.imageUris.orEmpty().forEach { image ->
                                    RemoteOrUriBitmapImage(image, "当时影像", modifier = Modifier.fillMaxWidth().height(165.dp)
                                        .clip(RoundedCornerShape(10.dp)))
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
