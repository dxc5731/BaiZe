package com.baize.app.feature.diary

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Add
import androidx.compose.material.icons.outlined.ChevronRight
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.baize.app.data.model.DiaryEntryDto
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private val coverColors = listOf(0xFFBDEBD8, 0xFFFFDFAC, 0xFFBFDFFA, 0xFFFAD2D4, 0xFFDCD4FB, 0xFFE3EDAD)

@Composable
internal fun JournalShelf(
    diaries: List<DiaryEntryDto>, store: AlbumPhotos,
    onTimeline: () -> Unit, onWrite: (DiaryEntryDto?) -> Unit
) {
    val books = remember(diaries) {
        listOf(null) + diaries.sortedByDescending { it.updatedAt.ifBlank { it.createdAt } }.take(5)
    }
    Row(Modifier.fillMaxWidth().padding(start = 21.dp, end = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Text("手账", Modifier.weight(1f), fontSize = 20.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.SansSerif)
        TextButton(onClick = onTimeline, colors = ButtonDefaults.textButtonColors(contentColor = Color(0xFF526162))) {
            Text("全部")
            Icon(Icons.Outlined.ChevronRight, null, Modifier.size(18.dp))
        }
    }
    for (row in books.chunked(3)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp)) {
            Row(Modifier.fillMaxWidth()) {
                for (entry in row) {
                    Box(Modifier.weight(1f).padding(horizontal = 10.dp)) {
                        JournalCover(entry, store) { onWrite(entry) }
                    }
                }
                repeat(3 - row.size) { Spacer(Modifier.weight(1f)) }
            }
            Row(Modifier.fillMaxWidth().padding(top = 9.dp)) {
                row.forEach { entry ->
                    Column(Modifier.weight(1f).clickable { onWrite(entry) }.padding(horizontal = 10.dp)) {
                        Text(entry?.title ?: "新建", maxLines = 2, overflow = TextOverflow.Ellipsis, fontFamily = FontFamily.SansSerif,
                            fontSize = 14.sp, lineHeight = 19.sp, fontWeight = FontWeight.Medium)
                        if (entry != null) Text(entry.createdAt.take(10).drop(5).replace('-', '/'),
                            color = Color(0xFF687375), fontSize = 12.sp)
                    }
                }
                repeat(3 - row.size) { Spacer(Modifier.weight(1f)) }
            }
        }
    }
}

@Composable
private fun JournalCover(entry: DiaryEntryDto?, store: AlbumPhotos, onClick: () -> Unit) {
    val image by produceState<android.graphics.Bitmap?>(null, entry) {
        value = null
        val item = entry?.mediaItems?.firstOrNull { it.kind == "image" } ?: return@produceState
        value = withContext(Dispatchers.IO) {
            store.load(AlbumPhoto(entry.createdAt.take(10), item.localUri.ifBlank { item.remoteUrl.orEmpty() },
                "随记", fallback = item.remoteUrl), 400)
        }
    }
    val shape = RoundedCornerShape(8.dp)
    val tint = if (entry == null) Color.White else Color(coverColors[Math.floorMod(entry.id.hashCode(), coverColors.size)])
    Box(Modifier.fillMaxWidth().aspectRatio(0.76f).clip(shape).background(tint)
        .border(1.dp, if (entry == null) Color(0xFFD1E1DD) else Color(0x0F203832), shape)
        .clickable(onClick = onClick), contentAlignment = Alignment.Center) {
        val cover = image
        when {
            entry == null -> Icon(Icons.Outlined.Add, "新建手账", Modifier.size(34.dp), tint = Color(0xFF82918D))
            cover != null -> Image(cover.asImageBitmap(), entry.title, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
            else -> {
                val title = entry.title.ifBlank { entry.body }
                val isLong = title.length > 16
                Text(title, Modifier.padding(horizontal = 10.dp, vertical = 8.dp),
                    fontSize = if (isLong) 14.sp else 17.sp, fontFamily = FontFamily.SansSerif,
                    lineHeight = if (isLong) 19.sp else 23.sp, fontWeight = FontWeight.Bold, maxLines = 4,
                    overflow = TextOverflow.Ellipsis, color = Color(0xFF253338))
            }
        }
    }
}
