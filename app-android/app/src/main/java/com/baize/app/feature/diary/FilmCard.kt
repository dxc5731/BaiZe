package com.baize.app.feature.diary

import android.net.Uri
import android.app.Application
import android.media.AudioAttributes
import android.media.AudioManager
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.findViewTreeViewModelStoreOwner
import androidx.lifecycle.viewModelScope
import android.media.MediaMetadataRetriever
import android.graphics.Bitmap
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.material.icons.outlined.ArrowBack
import androidx.compose.material.icons.outlined.Info
import androidx.compose.material.icons.outlined.DeleteOutline
import androidx.compose.material.icons.outlined.PlayCircle
import androidx.compose.material.icons.outlined.VolumeOff
import androidx.compose.material.icons.outlined.VolumeUp
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import android.widget.MediaController
import android.widget.VideoView
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Movie
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import com.baize.app.core.auth.TokenManager
import com.baize.app.data.model.DiaryEntryDto
import com.baize.app.ui.components.BaizeToast
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.FileNotFoundException
import java.io.InterruptedIOException

internal class FilmSession(application: Application) : AndroidViewModel(application) {
    private val context = application.applicationContext
    val client = FilmClient(context)
    var progress by mutableStateOf<String?>(null)
        private set
    var failure by mutableStateOf<String?>(null)
        private set
    var latest by mutableStateOf<SavedFilm?>(null)
        private set

    fun create(mode: String, picks: List<Uri>, diaries: List<DiaryEntryDto>, photos: List<AlbumPhoto>) {
        if (progress != null) return
        progress = "正在整理素材…"
        failure = null
        viewModelScope.launch {
            try {
                val items = withContext(Dispatchers.IO) {
                    if (mode == "custom") picks.map { pickedFilmInput(context, it) }
                    else filmSelection(diaries, photos, if (mode == "week") 7 else 30)
                }
                latest = client.generate(mode, items) { progress = "正在剪辑 ${items.size} 份素材，完成后会自动存入「我的影片」。" }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                failure = when (error) {
                    is FileNotFoundException, is SecurityException -> "素材已移动或无法读取，请重新选择。"
                    is InterruptedIOException -> "等待成片超时，请减少素材后再试。"
                    is IllegalArgumentException -> error.message ?: "请重新选择素材。"
                    else -> "未能生成影片，请检查网络和后端连接后重试。"
                }
            } finally {
                progress = null
            }
        }
    }
}

@Composable
private fun filmSession(): FilmSession {
    val view = LocalView.current
    val owner = TokenManager.userId()
    val session = remember(view, owner) {
        ViewModelProvider(checkNotNull(view.findViewTreeViewModelStoreOwner()))["film-$owner", FilmSession::class.java]
    }
    if (session.progress != null) DisposableEffect(view) {
        val previous = view.keepScreenOn
        view.keepScreenOn = true
        onDispose { view.keepScreenOn = previous }
    }
    return session
}

@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
internal fun FilmCard(diaries: List<DiaryEntryDto>, photos: List<AlbumPhoto>, onFilms: () -> Unit) {
    val session = filmSession()
    val progress = session.progress
    val failure = session.failure
    var films by remember(session) { mutableStateOf(emptyList<SavedFilm>()) }
    var playing by remember(session) { mutableStateOf<SavedFilm?>(null) }
    var seen by remember(session) { mutableStateOf(session.latest) }
    LaunchedEffect(session, session.latest) {
        val latest = session.latest
        films = withContext(Dispatchers.IO) { session.client.history() }
        if (latest != seen && playing == null) playing = latest
        seen = latest
    }
    var help by remember { mutableStateOf(false) }
    var pending by remember(session) { mutableStateOf<String?>(null) }
    var picks by remember(session) { mutableStateOf(emptyList<Uri>()) }
    val card = remember { BringIntoViewRequester() }
    LaunchedEffect(progress, failure) {
        if (progress != null || failure != null) {
            withFrameNanos { }
            card.bringIntoView()
        }
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(12)) { uris ->
        if (uris.isNotEmpty()) {
            picks = uris
            pending = "custom"
        }
    }
    pending?.let { mode ->
        val label = when (mode) {
            "week" -> "本周的周记"
            "month" -> "这个月的月记"
            else -> "自选短片"
        }
        val source = when (mode) {
            "week" -> "近 7 天的照片、视频和随记节选"
            "month" -> "近 30 天的照片、视频和随记节选"
            else -> "选中的 ${picks.size} 份素材"
        }
        fun dismiss() { pending = null; picks = emptyList() }
        AlertDialog(onDismissRequest = { dismiss() }, containerColor = Color(0xFFF6FAFF),
            title = { Text("生成${label}吗？", color = Color(0xFF243E58)) },
            text = { Text("确认后将上传${source}，由 AI 编排成片。预计需要 3–6 分钟，素材较多时会更久。\n\n保持应用运行，等待时可以去「我的影片」看看往期作品。") },
            dismissButton = { TextButton(onClick = { dismiss() }) { Text("取消") } },
            confirmButton = { Button(onClick = {
                session.create(mode, picks, diaries, photos)
                dismiss()
            }, enabled = progress == null) { Text("确定生成") } })
    }
    val jade = Color(0xFF344E77)
    val muted = Color(0xFF455970)
    Column(Modifier.fillMaxWidth().bringIntoViewRequester(card).padding(horizontal = 18.dp, vertical = 8.dp)
        .background(Brush.linearGradient(listOf(Color(0xFFE2F3FF), Color(0xFFFFF9E8), Color(0xFFFFEBEF))), RoundedCornerShape(20.dp)).padding(15.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Outlined.Movie, null, Modifier.size(23.dp), tint = jade)
            Text("流光成册", Modifier.padding(start = 8.dp), fontWeight = FontWeight.Bold,
                fontSize = 20.sp, color = jade, fontFamily = FontFamily.Serif)
            Spacer(Modifier.weight(1f))
            IconButton(onClick = { help = true }) { Icon(Icons.Outlined.Info, "制作与保存说明", tint = muted) }
        }
        Text("选一段时光，拍成自己的电影，你永远是生活的主角，也是导演。", fontSize = 14.sp, lineHeight = 21.sp, color = muted)
        Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), horizontalArrangement = Arrangement.spacedBy(7.dp)) {
            listOf("周记", "月记", "自行上传").forEach { label ->
                Button(onClick = {
                    when (label) {
                        "周记" -> pending = "week"
                        "月记" -> pending = "month"
                        else -> picker.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo))
                    }
                }, enabled = progress == null, modifier = Modifier.weight(if (label == "自行上传") 1.32f else 1f).heightIn(min = 48.dp),
                    contentPadding = PaddingValues(horizontal = 4.dp, vertical = 8.dp), shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = when (label) {
                        "周记" -> Color(0xFFBADFFF)
                        "月记" -> Color(0xFFFFE797)
                        else -> Color(0xFFFFCEDB)
                    }, contentColor = Color(0xFF293858))) {
                    Text(label, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                }
            }
        }
        progress?.let {
            LinearProgressIndicator(Modifier.fillMaxWidth().padding(vertical = 9.dp), color = jade)
            Text(it, color = jade, fontSize = 13.sp)
        }
        failure?.let { Text(it, Modifier.padding(top = 8.dp), color = Color(0xFF943827), fontSize = 14.sp) }
            Row(Modifier.fillMaxWidth().clickable(onClick = onFilms).heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Outlined.PlayCircle, null, tint = jade)
                Text("我的影片", Modifier.weight(1f).padding(start = 8.dp), color = jade, fontWeight = FontWeight.SemiBold)
                Text("${films.size} 部  ›", color = muted, fontSize = 14.sp)
            }
    }
    if (help) AlertDialog(onDismissRequest = { help = false }, title = { Text("拍一部自己的电影") },
        text = { Text("周记从近 7 天每天选一份，月记从近 30 天选取，优先用随记里的原话。自选素材没有日期时用导入日。每次最多 12 份，共 48 MB。\n\n素材会上传到白泽，缩图、视频抽帧和关联随记节选会交给 KKSJ 编排故事和绘图，情节可能含联想。\n\n影片保存在当前设备，换机、卸载或清除数据前请先另存。") },
        confirmButton = { TextButton(onClick = { help = false }) { Text("知道了") } })
    playing?.let { FilmPlayer(it) { playing = null } }
}

private val filmCovers = android.util.LruCache<String, Bitmap>(12)

@Composable
internal fun FilmLibraryScreen(onBack: () -> Unit) {
    val session = filmSession()
    val scope = rememberCoroutineScope()
    val client = session.client
    var films by remember(client) { mutableStateOf(emptyList<SavedFilm>()) }
    var loaded by remember(client) { mutableStateOf(false) }
    var removing by remember(client) { mutableStateOf<SavedFilm?>(null) }
    var playing by remember(client) { mutableStateOf<SavedFilm?>(null) }
    LaunchedEffect(client, session.latest) {
        films = withContext(Dispatchers.IO) { client.history() }
        loaded = true
    }
    val jade = Color(0xFF243E58)
    val muted = Color(0xFF506A82)
    Column(Modifier.fillMaxSize().background(Brush.verticalGradient(listOf(Color(0xFFE6F4FF), Color(0xFFF8FBFF), Color.White))).safeDrawingPadding()) {
        Row(Modifier.fillMaxWidth().padding(start = 4.dp, end = 20.dp, top = 6.dp, bottom = 12.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(Icons.Outlined.ArrowBack, "返回执笔随记", tint = jade) }
            Text("我的影片", Modifier.weight(1f), color = jade, fontSize = 23.sp, fontWeight = FontWeight.Bold)
            if (loaded) Text("共 ${films.size} 部", color = muted, fontSize = 14.sp)
        }
        session.progress?.let {
            LinearProgressIndicator(Modifier.fillMaxWidth(), color = jade)
            Text(it, Modifier.padding(16.dp), color = muted, fontSize = 14.sp)
        }
        session.failure?.let { Text(it, Modifier.padding(16.dp), color = Color(0xFF943827)) }
        if (loaded && films.isEmpty()) {
            Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text("在流光成册制作的影片，会收藏在这里。", Modifier.padding(24.dp), color = muted)
            }
        }
        LazyVerticalGrid(columns = GridCells.Adaptive(148.dp), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 24.dp),
            horizontalArrangement = Arrangement.spacedBy(14.dp), verticalArrangement = Arrangement.spacedBy(18.dp)) {
                items(films, key = { it.file.name }) { film ->
                    val cover by produceState<Bitmap?>(filmCovers.get(film.file.path), film.file) {
                        if (value != null) return@produceState
                        value = withContext(Dispatchers.IO) {
                            runCatching {
                                val decoder = MediaMetadataRetriever()
                                try {
                                    decoder.setDataSource(film.file.absolutePath)
                                    val duration = decoder.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 6000L
                                    decoder.getScaledFrameAtTime(duration * 340, MediaMetadataRetriever.OPTION_CLOSEST, 360, 640)
                                        ?.also { filmCovers.put(film.file.path, it) }
                                } finally { decoder.release() }
                            }.getOrNull()
                        }
                    }
                    Column(Modifier.fillMaxWidth()) {
                        Box(Modifier.fillMaxWidth().aspectRatio(.76f).clip(RoundedCornerShape(16.dp)).background(Color(0xFFDDEAF7)).clickable { playing = film }) {
                            cover?.let { Image(it.asImageBitmap(), null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop) }
                            Icon(Icons.Outlined.PlayCircle, "播放${film.title}", Modifier.align(Alignment.BottomStart).padding(10.dp).size(29.dp)
                                .background(Color(0x660D2542), RoundedCornerShape(50)), tint = Color.White)
                        }
                        Row(Modifier.fillMaxWidth().padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f).clickable { playing = film }) {
                                Text(film.title, color = jade, fontWeight = FontWeight.SemiBold, fontSize = 15.sp, lineHeight = 19.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                Text(film.date, color = muted, fontSize = 11.sp, lineHeight = 16.sp)
                            }
                            IconButton(onClick = { removing = film }) {
                                Icon(Icons.Outlined.DeleteOutline, "删除${film.title}", Modifier.size(20.dp), tint = muted)
                            }
                        }
                    }
                }
        }
    }
    removing?.let { film ->
        AlertDialog(onDismissRequest = { removing = null }, title = { Text("删除这部影片？") },
            text = { Text("《${film.title}》\n${film.date}\n\n删除后无法恢复。原始照片、视频、随记和另存的副本都会保留。") },
            dismissButton = { TextButton(onClick = { removing = null }) { Text("取消") } },
            confirmButton = { TextButton(onClick = {
                removing = null
                scope.launch {
                    if (withContext(Dispatchers.IO) { client.delete(film) }) {
                        filmCovers.remove(film.file.path)
                        films = films.filterNot { it.file == film.file }
                        BaizeToast.show("影片已删除")
                    } else BaizeToast.show("删除失败，请稍后重试")
                }
            }) { Text("确认删除", color = Color(0xFFAB3535)) } })
    }
    playing?.let { FilmPlayer(it) { playing = null } }
}

@Composable
private fun FilmPlayer(film: SavedFilm, onClose: () -> Unit) {
    val context = LocalContext.current.applicationContext
    val audio = context.getSystemService(AudioManager::class.java)
    var muted by remember(film) { mutableStateOf(false) }
    var player by remember(film) { mutableStateOf<android.media.MediaPlayer?>(null) }
    var hasAudio by remember(film) { mutableStateOf(true) }
    fun checkVolume() {
        if (audio?.getStreamVolume(AudioManager.STREAM_MUSIC) == 0) {
            BaizeToast.show("系统媒体音量为零，请按音量加键。")
        }
    }
    val scope = rememberCoroutineScope()
    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("video/mp4")) { uri ->
        if (uri != null) scope.launch {
            val saved = withContext(Dispatchers.IO) {
                runCatching {
                    requireNotNull(context.contentResolver.openOutputStream(uri)).use { output ->
                        film.file.inputStream().use { it.copyTo(output) }
                    }
                }.isSuccess
            }
            BaizeToast.show(if (saved) "影片已保存" else "保存失败，请重新选择位置")
        }
    }
    Dialog(onDismissRequest = onClose) {
        Column(Modifier.background(Color.Black, RoundedCornerShape(16.dp)), horizontalAlignment = Alignment.CenterHorizontally) {
            AndroidView(modifier = Modifier.weight(1f, fill = false).aspectRatio(9f / 16f), factory = { activity ->
                VideoView(activity).apply {
                    if (android.os.Build.VERSION.SDK_INT >= 26) {
                        setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build())
                        setAudioFocusRequest(AudioManager.AUDIOFOCUS_GAIN)
                    }
                    setMediaController(MediaController(activity).also { it.setAnchorView(this) })
                    setOnPreparedListener { prepared ->
                        player = prepared
                        hasAudio = prepared.trackInfo.any { it.trackType == android.media.MediaPlayer.TrackInfo.MEDIA_TRACK_TYPE_AUDIO }
                        val gain = if (muted) 0f else 1f
                        prepared.setVolume(gain, gain)
                        if (hasAudio) checkVolume() else BaizeToast.show("这部影片没有音轨。")
                        start()
                    }
                    setOnErrorListener { _, _, _ ->
                        onClose()
                        BaizeToast.show("本机播放失败，请检查影片文件。")
                        true
                    }
                    setVideoPath(film.file.absolutePath)
                }
            }, onRelease = { player = null; it.stopPlayback() })
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(film.title, Modifier.weight(1f).padding(start = 12.dp), color = Color.White, fontSize = 13.sp,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                IconButton(enabled = hasAudio && player != null, onClick = {
                    muted = !muted
                    val gain = if (muted) 0f else 1f
                    player?.setVolume(gain, gain)
                    if (!muted) checkVolume()
                }) {
                    Icon(if (muted || !hasAudio) Icons.Outlined.VolumeOff else Icons.Outlined.VolumeUp,
                        if (!hasAudio) "无音轨" else if (muted) "恢复声音" else "静音", tint = Color.White)
                }
                TextButton(onClick = { save.launch(film.exportName) }) { Text("另存", color = Color.White) }
                TextButton(onClick = onClose) { Text("关闭", color = Color.White) }
            }
        }
    }
}
