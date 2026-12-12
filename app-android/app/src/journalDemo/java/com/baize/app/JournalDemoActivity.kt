package com.baize.app

import android.net.Uri
import android.util.Log
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.core.content.FileProvider
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.data.model.DiaryEntryDto
import com.baize.app.data.model.DiaryMediaItem
import com.baize.app.feature.diary.AlbumPhoto
import com.baize.app.feature.diary.AlbumPhotos
import com.baize.app.navigation.AppNavigation
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import java.io.File

class JournalDemoActivity : MainActivity() {
    @Composable
    override fun MainContent() {
        val ready by produceState<Boolean?>(null) {
            value = try {
                withContext(Dispatchers.IO) {
                    TokenManager.init(applicationContext)
                    if (!TokenManager.isLoggedInOrDemo()) TokenManager.enterDemoMode()
                    LocalCacheStore.init(applicationContext)
                    LocalCacheStore.seedDemoDiaries(::importJournal)
                }
                true
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                Log.e("JournalDemo", "Unable to load journal assets", error)
                false
            }
        }
        if (ready == true) {
            AppNavigation(initialRoute = "diary")
        } else {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                if (ready == null) CircularProgressIndicator() else Text("演示数据加载失败，请重启后重试")
            }
        }
    }

    private fun importJournal(): List<DiaryEntryDto> {
        val album = AlbumPhotos(applicationContext)
        val media = File(filesDir, "persisted_media")
        val rows = assets.open("journal/journal.json").bufferedReader().use { JSONArray(it.readText()) }
        val entries = mutableListOf<DiaryEntryDto>()
        for (index in 0 until rows.length()) {
            val row = rows.getJSONObject(index)
            val note = row.optJSONObject("note")
            val images = mutableListOf<DiaryMediaItem>()
            if (row.has("file")) {
                val name = row.getString("file")
                val dir = if (note == null) album.directory else media
                dir.mkdirs()
                val file = File(dir, name)
                assets.open("journal/$name").use { input ->
                    file.outputStream().use { output -> input.copyTo(output) }
                }
                val uri = if (note == null) Uri.fromFile(file) else {
                    FileProvider.getUriForFile(this, "$packageName.fileprovider", file)
                }
                val photo = AlbumPhoto(name.take(10), uri.toString(), if (note == null) "相册" else "随记")
                val caption = row.getString("caption")
                if (note == null) album.caption(photo, caption) else {
                    images.add(DiaryMediaItem("demo-$name", "image", photo.uri, caption = caption))
                }
                if (row.optBoolean("cover")) album.cover(photo)
            }
            if (note == null) continue
            val created = note.getString("created_at")
            entries.add(DiaryEntryDto(
                id = note.optString("id", "demo-$created"),
                title = note.getString("title"), body = note.getString("body"),
                moodEmoji = "✦", moodLabel = note.getString("mood_label"),
                color = note.getString("color"), emotionType = note.getString("emotion_type"),
                paperTheme = "white", tags = listOf("演示"), mediaItems = images,
                createdAt = created, updatedAt = created
            ))
        }
        album.automatic = true
        album.chat = true
        return entries.sortedByDescending { it.updatedAt }
    }
}
