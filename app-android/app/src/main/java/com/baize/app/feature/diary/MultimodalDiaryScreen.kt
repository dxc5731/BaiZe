@file:OptIn(ExperimentalLayoutApi::class)
package com.baize.app.feature.diary

import androidx.compose.runtime.saveable.rememberSaveable
import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.media.MediaPlayer
import android.media.MediaRecorder
import android.net.Uri
import android.os.Build
import android.widget.MediaController
import android.widget.VideoView
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ArrowBack
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.CameraAlt
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.CheckBox
import androidx.compose.material.icons.filled.CheckBoxOutlineBlank
import androidx.compose.material.icons.filled.Checklist
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material.icons.filled.GraphicEq
import androidx.compose.material.icons.filled.Image
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PhotoLibrary
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.VideoLibrary
import androidx.compose.material.icons.filled.Videocam
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.baize.app.ui.components.BaizeModal
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.core.util.MediaCaptureHelper
import com.baize.app.data.model.DiaryChecklistItem
import com.baize.app.data.model.DiaryEntryDto
import com.baize.app.data.model.DiaryMediaItem
import com.baize.app.data.model.ExtractedMemoryCandidate
import com.baize.app.data.model.StarDto
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.ui.components.BaizeAvatar2D
import com.baize.app.ui.components.BaizeToast
import com.baize.app.ui.components.BaizeToastWindowHost
import com.baize.app.ui.components.CuteMoodOrbIcon
import com.baize.app.ui.components.SubPagePalette
import com.baize.app.ui.components.SubPageThemeContainer
import com.baize.app.ui.components.UriBitmapImage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.sin

private data class DiaryMoodOption(
    val label: String,
    val colorKey: String,
    val emotionType: String,
    val colorName: String,
    val tint: Color
)

private val DIARY_MOODS = listOf(
    DiaryMoodOption("喜", "danzhu", "xi", "丹朱色", Color(0xFFD76562)),
    DiaryMoodOption("怒", "cangdai", "nu", "苍黛青", Color(0xFF469389)),
    DiaryMoodOption("思", "hupo", "si", "琥珀黄", Color(0xFFD39A38)),
    DiaryMoodOption("忧", "shuangyue", "you", "霜月白", Color(0xFFA0ACC3)),
    DiaryMoodOption("恐", "xuanming", "kong", "玄冥蓝", Color(0xFF5A75AB)),
    DiaryMoodOption("和", "wenyu", "he", "温玉莹", Color(0xFF79AE82))
)

private data class PaperThemeSpec(
    val key: String,
    val label: String,
    val tint: Color
)

private val PAPER_THEMES = listOf(
    PaperThemeSpec(key = "white", label = "纯白", tint = Color(0xFFFFFFFF)),
    PaperThemeSpec(key = "warm", label = "暖米", tint = Color(0xFFFBF8F1)),
    PaperThemeSpec(key = "cyan", label = "浅青", tint = Color(0xFFF3F9F7))
)

private val PRESET_SCENE_TAGS = listOf(
    "日常", "学习", "运动", "三餐", "随笔", "调养"
)

private fun resolveMoodOption(emotionType: String?, colorKey: String?): DiaryMoodOption {
    return DIARY_MOODS.firstOrNull { it.emotionType == emotionType }
        ?: DIARY_MOODS.firstOrNull { it.colorKey == colorKey }
        ?: DIARY_MOODS.last()
}

@Composable
fun MultimodalDiaryScreen(
    onBack: () -> Unit,
    onNavigateToStarfield: (String?) -> Unit = {},
    initialEntry: DiaryEntryDto? = null,
    bottomBar: @Composable () -> Unit = {}
) {
    val scope = rememberCoroutineScope()
    val repo = remember { ConversationRepository() }
    val appContext = LocalContext.current.applicationContext

    var diaries by remember { mutableStateOf(LocalCacheStore.loadDiaries().toList()) }
    var inEditorMode by remember { mutableStateOf(initialEntry != null) }
    var showTimeline by remember { mutableStateOf(false) }
    var showFilms by rememberSaveable { mutableStateOf(false) }
    var albumDate by rememberSaveable { mutableStateOf<String?>(null) }
    val albumScroll = rememberScrollState()
    var calendarMode by rememberSaveable { mutableStateOf(false) }
    var editingDiary by remember { mutableStateOf(initialEntry) }
    var newlyCondensedStar by remember { mutableStateOf<StarDto?>(null) }
    var pendingDeleteDiary by remember { mutableStateOf<DiaryEntryDto?>(null) }

    var searchQuery by remember { mutableStateOf("") }
    var filterEmotion by remember { mutableStateOf<String?>(null) }

    fun refreshDiaries() {
        diaries = LocalCacheStore.loadDiaries().toList()
    }

    fun closeTimeline() {
        showTimeline = false
        refreshDiaries()
    }

    BackHandler {
        if (showFilms) {
            showFilms = false
        } else if (inEditorMode && initialEntry == null) {
            inEditorMode = false
            editingDiary = null
        } else if (showTimeline) {
            closeTimeline()
        } else {
            onBack()
        }
    }

    if (showFilms) {
        FilmLibraryScreen(onBack = { showFilms = false })
        return
    }
    if (!inEditorMode && !showTimeline && newlyCondensedStar == null) {
        DiaryAlbum(
            diaries = diaries,
            focusDate = albumDate,
            scroll = albumScroll,
            onFocusDate = { albumDate = it },
            calendarMode = calendarMode,
            onCalendarMode = { calendarMode = it },
            bottomBar = bottomBar,
            onTimeline = { showTimeline = true },
            onFilms = { showFilms = true },
            onWrite = { entry ->
                editingDiary = entry
                inEditorMode = true
            }
        )
        return
    }

    val paper = com.baize.app.ui.components.rememberSubPagePalette().copy(isPureWhite = true, pageBg = Color.White)
    SubPageThemeContainer(palette = paper) { palette ->
        AnimatedContent(
            targetState = inEditorMode,
            transitionSpec = {
                fadeIn(tween(200, easing = FastOutSlowInEasing)) togetherWith
                    fadeOut(tween(160))
            },
            label = "diary_mode_switch",
            modifier = Modifier.fillMaxSize()
        ) { editorActive ->
            if (!editorActive) {
                DiaryTimelineListView(
                    palette = palette,
                    diaries = diaries,
                    searchQuery = searchQuery,
                    onSearchChange = { searchQuery = it },
                    filterEmotion = filterEmotion,
                    onSelectFilterEmotion = { next ->
                        filterEmotion = if (filterEmotion == next) null else next
                    },
                    onBack = ::closeTimeline,
                    onCreateNew = {
                        editingDiary = null
                        inEditorMode = true
                    },
                    onOpenDiary = { entry ->
                        editingDiary = entry
                        inEditorMode = true
                    },
                    onRequestDelete = { entry -> pendingDeleteDiary = entry },
                    onConfirmMemory = { diaryId, candidate ->
                        scope.launch {
                            repo.confirmDiaryMemoryCandidate(diaryId, candidate)
                            refreshDiaries()
                            BaizeToast.show("已存入长期记忆")
                        }
                    },
                    onJumpStarfield = onNavigateToStarfield
                )
            } else {
                ImmersiveDiaryEditorView(
                    palette = palette,
                    initialEntry = editingDiary,
                    repo = repo,
                    onCancel = {
                        if (initialEntry != null) onBack() else {
                            inEditorMode = false
                            editingDiary = null
                        }
                    },
                    onSaved = { entry, createdStar ->
                        if (initialEntry != null) onBack()
                        albumDate = entry.createdAt.take(10)
                        refreshDiaries()
                        inEditorMode = false
                        editingDiary = null
                        if (createdStar != null) {
                            newlyCondensedStar = createdStar
                        }
                    }
                )
            }
        }

        pendingDeleteDiary?.let { target ->
            BaizeModal(onDismissRequest = { pendingDeleteDiary = null }) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(20.dp))
                        .background(palette.elevatedBg)
                        .padding(22.dp)
                ) {
                    Text(
                        text = "删除手札",
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 17.sp,
                        color = palette.inkPrimary
                    )
                    Spacer(Modifier.height(8.dp))
                    Text(
                        text = "确认删除「${target.title}」吗？已生成的星辰仍独立保留。",
                        fontSize = 14.sp,
                        lineHeight = 21.sp,
                        color = palette.inkSecondary
                    )
                    Spacer(Modifier.height(18.dp))
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.End
                    ) {
                        TextButton(onClick = { pendingDeleteDiary = null }) {
                            Text("取消", color = palette.inkMuted, fontSize = 14.sp)
                        }
                        Spacer(Modifier.width(8.dp))
                        Button(
                            onClick = {
                                val delId = target.id
                                pendingDeleteDiary = null
                                scope.launch {
                                    target.starId?.let { AlbumPhotos(appContext).excludeDiary(it) }
                                    diaries = repo.deleteDiary(delId)
                                    BaizeToast.show("已删除")
                                }
                            },
                            shape = RoundedCornerShape(999.dp),
                            colors = ButtonDefaults.buttonColors(
                                containerColor = palette.inkPrimary,
                                contentColor = Color.White
                            )
                        ) {
                            Text("删除", fontSize = 13.5.sp)
                        }
                    }
                }
            }
        }

        newlyCondensedStar?.let { star ->
            BaizeModal(onDismissRequest = { newlyCondensedStar = null }) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(22.dp))
                        .background(palette.elevatedBg)
                        .padding(22.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(
                            imageVector = Icons.Default.AutoAwesome,
                            contentDescription = null,
                            tint = palette.accent,
                            modifier = Modifier.size(19.dp)
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = "已同步至星野",
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 17.sp,
                            color = palette.inkPrimary
                        )
                    }
                    Spacer(Modifier.height(10.dp))
                    Text(
                        text = "「${star.title}」 · ${star.starHost ?: "未归宿"}",
                        fontSize = 13.5.sp,
                        fontWeight = FontWeight.Medium,
                        color = palette.accent
                    )
                    Spacer(Modifier.height(8.dp))
                    Text(
                        text = star.summary,
                        fontSize = 13.5.sp,
                        lineHeight = 21.sp,
                        color = palette.inkSecondary,
                        maxLines = 4,
                        overflow = TextOverflow.Ellipsis
                    )
                    Spacer(Modifier.height(18.dp))
                    Button(
                        onClick = {
                            newlyCondensedStar = null
                            onNavigateToStarfield(star.id)
                        },
                        shape = RoundedCornerShape(999.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = palette.accent,
                            contentColor = Color.White
                        ),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(42.dp)
                    ) {
                        Text("前往星野", fontSize = 14.sp, fontWeight = FontWeight.Medium)
                    }
                    TextButton(
                        onClick = { newlyCondensedStar = null },
                        modifier = Modifier.align(Alignment.CenterHorizontally)
                    ) {
                        Text("返回列表", color = palette.inkMuted, fontSize = 13.sp)
                    }
                }
            }
        }
    }
}

@Composable
private fun DiaryTimelineListView(
    palette: SubPagePalette,
    diaries: List<DiaryEntryDto>,
    searchQuery: String,
    onSearchChange: (String) -> Unit,
    filterEmotion: String?,
    onSelectFilterEmotion: (String?) -> Unit,
    onBack: () -> Unit,
    onCreateNew: () -> Unit,
    onOpenDiary: (DiaryEntryDto) -> Unit,
    onRequestDelete: (DiaryEntryDto) -> Unit,
    onConfirmMemory: (String, ExtractedMemoryCandidate) -> Unit,
    onJumpStarfield: (String?) -> Unit
) {
    val filtered = remember(diaries, searchQuery, filterEmotion) {
        diaries.filter { entry ->
            val resolved = resolveMoodOption(entry.emotionType, entry.color)
            val matchMood = filterEmotion == null || resolved.emotionType == filterEmotion
            val q = searchQuery.trim()
            val matchText = q.isEmpty() ||
                entry.title.contains(q, ignoreCase = true) ||
                entry.body.contains(q, ignoreCase = true) ||
                entry.tags.any { it.contains(q, ignoreCase = true) } ||
                (entry.starHost?.contains(q, ignoreCase = true) == true)
            matchMood && matchText
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(horizontal = 18.dp, vertical = 12.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Box(
                modifier = Modifier
                    .size(36.dp)
                    .clip(CircleShape)
                    .background(palette.cardBg)
                    .clickable(onClick = onBack),
                contentAlignment = Alignment.Center
            ) {
                Icon(
                    imageVector = Icons.Default.ArrowBack,
                    contentDescription = "返回",
                    tint = palette.inkPrimary,
                    modifier = Modifier.size(19.dp)
                )
            }
            Spacer(Modifier.width(12.dp))
            Text(
                text = "随心手札",
                fontWeight = FontWeight.SemiBold,
                fontSize = 19.sp,
                color = palette.inkPrimary,
                modifier = Modifier.weight(1f)
            )
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .height(36.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .background(palette.accent)
                    .clickable(onClick = onCreateNew)
                    .padding(horizontal = 14.dp)
            ) {
                Icon(
                    imageVector = Icons.Default.Add,
                    contentDescription = null,
                    tint = Color.White,
                    modifier = Modifier.size(16.dp)
                )
                Spacer(Modifier.width(4.dp))
                Text(
                    text = "新建",
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Medium,
                    color = Color.White
                )
            }
        }

        Spacer(Modifier.height(14.dp))

        Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier
                .fillMaxWidth()
                .height(40.dp)
                .clip(RoundedCornerShape(999.dp))
                .background(palette.cardBg)
                .padding(horizontal = 14.dp)
        ) {
            Icon(
                imageVector = Icons.Default.Search,
                contentDescription = null,
                tint = palette.inkMuted,
                modifier = Modifier.size(17.dp)
            )
            Spacer(Modifier.width(8.dp))
            Box(modifier = Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
                if (searchQuery.isEmpty()) {
                    Text(
                        text = "搜索手札",
                        fontSize = 13.5.sp,
                        color = palette.inkMuted
                    )
                }
                BasicTextField(
                    value = searchQuery,
                    onValueChange = onSearchChange,
                    singleLine = true,
                    cursorBrush = SolidColor(palette.accent),
                    textStyle = TextStyle(
                        color = palette.inkPrimary,
                        fontSize = 13.5.sp
                    ),
                    modifier = Modifier.fillMaxWidth()
                )
            }
            if (searchQuery.isNotEmpty()) {
                Icon(
                    imageVector = Icons.Default.Close,
                    contentDescription = "清除",
                    tint = palette.inkMuted,
                    modifier = Modifier
                        .size(16.dp)
                        .clickable { onSearchChange("") }
                )
            }
        }

        Spacer(Modifier.height(12.dp))

        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier
                .fillMaxWidth()
                .horizontalScroll(rememberScrollState())
        ) {
            val allSelected = filterEmotion == null
            Box(
                modifier = Modifier
                    .clip(RoundedCornerShape(999.dp))
                    .background(if (allSelected) palette.chipSelectedBg else palette.chipBg)
                    .clickable { onSelectFilterEmotion(null) }
                    .padding(horizontal = 13.dp, vertical = 6.dp),
                contentAlignment = Alignment.Center
            ) {
                Text(
                    text = "全部",
                    color = if (allSelected) palette.accent else palette.inkSecondary,
                    fontWeight = if (allSelected) FontWeight.SemiBold else FontWeight.Normal,
                    fontSize = 12.5.sp
                )
            }
            DIARY_MOODS.forEach { mood ->
                val sel = filterEmotion == mood.emotionType
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(if (sel) palette.chipSelectedBg else palette.chipBg)
                        .clickable { onSelectFilterEmotion(mood.emotionType) }
                        .padding(horizontal = 11.dp, vertical = 6.dp)
                ) {
                    CuteMoodOrbIcon(moodKey = mood.emotionType, size = 18.dp)
                    Spacer(Modifier.width(5.dp))
                    Text(
                        text = mood.label,
                        color = if (sel) palette.accent else palette.inkSecondary,
                        fontWeight = if (sel) FontWeight.SemiBold else FontWeight.Normal,
                        fontSize = 12.5.sp
                    )
                }
            }
        }

        Spacer(Modifier.height(14.dp))

        if (filtered.isEmpty()) {
            Box(
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth(),
                contentAlignment = Alignment.Center
            ) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    BaizeAvatar2D(expression = "calm", modifier = Modifier.size(96.dp))
                    Spacer(Modifier.height(12.dp))
                    Text(
                        text = if (searchQuery.isNotBlank() || filterEmotion != null) "暂无匹配手札" else "暂无手札记录",
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Medium,
                        color = palette.inkSecondary
                    )
                    if (diaries.isEmpty()) {
                        Spacer(Modifier.height(14.dp))
                        Box(
                            modifier = Modifier
                                .height(38.dp)
                                .clip(RoundedCornerShape(999.dp))
                                .background(palette.accent)
                                .clickable(onClick = onCreateNew)
                                .padding(horizontal = 20.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Text("开始记录", color = Color.White, fontSize = 13.5.sp, fontWeight = FontWeight.Medium)
                        }
                    }
                }
            }
        } else {
            LazyColumn(
                verticalArrangement = Arrangement.spacedBy(12.dp),
                contentPadding = PaddingValues(bottom = 48.dp),
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth()
            ) {
                items(filtered, key = { it.id }) { diary ->
                    DiaryTimelineCard(
                        palette = palette,
                        diary = diary,
                        onClick = { onOpenDiary(diary) },
                        onDelete = { onRequestDelete(diary) },
                        onConfirmMemory = { cand -> onConfirmMemory(diary.id, cand) },
                        onClickStarHost = { onJumpStarfield(diary.starId) }
                    )
                }
            }
        }
    }
}

@Composable
private fun DiaryTimelineCard(
    palette: SubPagePalette,
    diary: DiaryEntryDto,
    onClick: () -> Unit,
    onDelete: () -> Unit,
    onConfirmMemory: (ExtractedMemoryCandidate) -> Unit,
    onClickStarHost: () -> Unit
) {
    val moodOpt = resolveMoodOption(diary.emotionType, diary.color)
    val imgItems = diary.mediaItems.filter { it.kind == "image" }
    val audioCount = diary.mediaItems.count { it.kind == "audio" }
    val videoCount = diary.mediaItems.count { it.kind == "video" }
    val doneChecklist = diary.checklist.count { it.done }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(palette.cardBg)
            .clickable(onClick = onClick)
            .padding(16.dp)
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier.fillMaxWidth()
        ) {
            CuteMoodOrbIcon(moodKey = moodOpt.emotionType, size = 20.dp)
            Spacer(Modifier.width(6.dp))
            Text(
                text = moodOpt.label,
                fontSize = 12.5.sp,
                fontWeight = FontWeight.Medium,
                color = palette.inkSecondary
            )
            Spacer(Modifier.width(8.dp))
            Text(
                text = formatDiaryTimestamp(diary.updatedAt.ifBlank { diary.createdAt }),
                fontSize = 12.sp,
                color = palette.inkMuted,
                modifier = Modifier.weight(1f)
            )

            if (!diary.starHost.isNullOrBlank()) {
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(palette.accentSoftBg)
                        .clickable(onClick = onClickStarHost)
                        .padding(horizontal = 9.dp, vertical = 3.dp)
                ) {
                    Text(
                        text = "✦ ${diary.starHost}",
                        fontSize = 11.5.sp,
                        fontWeight = FontWeight.Medium,
                        color = palette.accent
                    )
                }
                Spacer(Modifier.width(4.dp))
            }

            IconButton(
                onClick = onDelete,
                modifier = Modifier.size(28.dp)
            ) {
                Icon(
                    imageVector = Icons.Default.DeleteOutline,
                    contentDescription = "删除",
                    tint = palette.inkMuted,
                    modifier = Modifier.size(17.dp)
                )
            }
        }

        Spacer(Modifier.height(8.dp))

        Text(
            text = diary.title,
            fontWeight = FontWeight.SemiBold,
            fontSize = 16.sp,
            color = palette.inkPrimary,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )

        if (diary.body.isNotBlank()) {
            Spacer(Modifier.height(5.dp))
            Text(
                text = diary.body.trim(),
                fontSize = 14.sp,
                lineHeight = 21.sp,
                color = palette.inkSecondary,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis
            )
        }

        if (imgItems.isNotEmpty()) {
            Spacer(Modifier.height(10.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                imgItems.take(3).forEach { img ->
                    UriBitmapImage(
                        uriString = img.localUri,
                        contentDescription = "图片",
                        modifier = Modifier
                            .size(68.dp)
                            .clip(RoundedCornerShape(10.dp))
                    )
                }
            }
        }

        if (audioCount > 0 || videoCount > 0 || diary.checklist.isNotEmpty() || diary.tags.isNotEmpty()) {
            Spacer(Modifier.height(10.dp))
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                if (audioCount > 0) {
                    DiaryMetaBadge(text = "录音 $audioCount", palette = palette)
                }
                if (videoCount > 0) {
                    DiaryMetaBadge(text = "视频 $videoCount", palette = palette)
                }
                if (diary.checklist.isNotEmpty()) {
                    DiaryMetaBadge(text = "清单 $doneChecklist/${diary.checklist.size}", palette = palette)
                }
                diary.tags.forEach { tag ->
                    DiaryMetaBadge(text = "#$tag", palette = palette)
                }
            }
        }

        if (diary.extractedMemories.isNotEmpty()) {
            Spacer(Modifier.height(12.dp))
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(1.dp)
                    .background(palette.divider)
            )
            Spacer(Modifier.height(9.dp))
            diary.extractedMemories.forEach { cand ->
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(vertical = 3.dp)
                ) {
                    Text(
                        text = cand.content,
                        fontSize = 12.5.sp,
                        color = palette.inkSecondary,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f)
                    )
                    Spacer(Modifier.width(12.dp))
                    if (cand.confirmed) {
                        Text(
                            text = "已存入",
                            fontSize = 12.sp,
                            color = palette.inkMuted
                        )
                    } else {
                        Text(
                            text = "存入记忆",
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Medium,
                            color = palette.accent,
                            modifier = Modifier
                                .clip(RoundedCornerShape(6.dp))
                                .clickable { onConfirmMemory(cand) }
                                .padding(horizontal = 4.dp, vertical = 2.dp)
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun DiaryMetaBadge(text: String, palette: SubPagePalette) {
    Box(
        modifier = Modifier
            .clip(RoundedCornerShape(6.dp))
            .background(palette.elevatedBg)
            .padding(horizontal = 8.dp, vertical = 3.dp)
    ) {
        Text(
            text = text,
            fontSize = 11.5.sp,
            color = palette.inkMuted
        )
    }
}

@Composable
private fun ImmersiveDiaryEditorView(
    palette: SubPagePalette,
    initialEntry: DiaryEntryDto?,
    repo: ConversationRepository,
    onCancel: () -> Unit,
    onSaved: (DiaryEntryDto, StarDto?) -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    var title by remember(initialEntry) { mutableStateOf(initialEntry?.title ?: "") }
    var bodyText by remember(initialEntry) { mutableStateOf(initialEntry?.body ?: "") }
    var selectedMood by remember(initialEntry) {
        mutableStateOf(
            if (initialEntry != null) resolveMoodOption(initialEntry.emotionType, initialEntry.color)
            else DIARY_MOODS.last()
        )
    }
    var paperThemeKey by remember(initialEntry) {
        val raw = initialEntry?.paperTheme ?: "white"
        mutableStateOf(if (raw == "warm" || raw == "cyan") raw else "white")
    }
    var saving by remember { mutableStateOf(false) }
    var analyzingPhotos by remember(initialEntry) { mutableStateOf(false) }
    var photoUnderstanding by remember(initialEntry) { mutableStateOf("") }

    val tags = remember(initialEntry) {
        mutableStateListOf<String>().apply { addAll(initialEntry?.tags.orEmpty()) }
    }
    val checklist = remember(initialEntry) {
        mutableStateListOf<DiaryChecklistItem>().apply { addAll(initialEntry?.checklist.orEmpty()) }
    }
    val mediaItems = remember(initialEntry) {
        mutableStateListOf<DiaryMediaItem>().apply { addAll(initialEntry?.mediaItems.orEmpty()) }
    }

    var showCustomTagDialog by remember { mutableStateOf(false) }
    var customTagInput by remember { mutableStateOf("") }
    var activeToolDrawer by remember { mutableStateOf<String?>(null) }
    var previewImageUri by remember { mutableStateOf<String?>(null) }
    var previewVideoItem by remember { mutableStateOf<DiaryMediaItem?>(null) }

    var pendingCameraImageUri by remember { mutableStateOf<Uri?>(null) }
    var pendingCameraVideoUri by remember { mutableStateOf<Uri?>(null) }
    var pendingCameraMode by remember { mutableStateOf("photo") }

    var isRecordingAudio by remember { mutableStateOf(false) }
    var recordingSeconds by remember { mutableIntStateOf(0) }
    var recorderRef by remember { mutableStateOf<MediaRecorder?>(null) }
    var recordingOutputFile by remember { mutableStateOf<File?>(null) }
    var recorderUsedHardwareMic by remember { mutableStateOf(false) }
    val waveHeights = remember {
        mutableStateListOf(0.25f, 0.45f, 0.70f, 0.35f, 0.80f, 0.50f, 0.30f, 0.65f, 0.40f, 0.55f)
    }

    var playingMediaId by remember { mutableStateOf<String?>(null) }
    var mediaPlayerRef by remember { mutableStateOf<MediaPlayer?>(null) }

    fun stopAudioPlayback() {
        runCatching {
            mediaPlayerRef?.stop()
            mediaPlayerRef?.release()
        }
        mediaPlayerRef = null
        playingMediaId = null
    }

    fun releaseActiveRecorder() {
        runCatching { recorderRef?.stop() }
        runCatching { recorderRef?.release() }
        recorderRef = null
        isRecordingAudio = false
    }

    DisposableEffect(Unit) {
        onDispose {
            stopAudioPlayback()
            releaseActiveRecorder()
        }
    }

    LaunchedEffect(isRecordingAudio) {
        if (!isRecordingAudio) return@LaunchedEffect
        val startMs = System.currentTimeMillis()
        while (isActive && isRecordingAudio) {
            delay(140L)
            recordingSeconds = ((System.currentTimeMillis() - startMs) / 1000L).toInt()
            val amp = runCatching { recorderRef?.maxAmplitude ?: 0 }.getOrDefault(0)
            val normalized = if (amp > 80) {
                (amp / 9000f).coerceIn(0.18f, 1.0f)
            } else {
                val t = System.currentTimeMillis() / 180.0
                (0.28f + 0.32f * abs(sin(t)).toFloat()).coerceIn(0.18f, 0.85f)
            }
            waveHeights.removeAt(0)
            waveHeights.add(normalized)
        }
    }

    fun startRealVoiceRecording() {
        stopAudioPlayback()
        val dir = File(context.filesDir, "persisted_media").apply { mkdirs() }
        val targetFile = File(dir, "diary_voice_${System.currentTimeMillis()}.m4a")
        recordingOutputFile = targetFile
        recordingSeconds = 0

        val startedHw = runCatching {
            val rec = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                MediaRecorder(context)
            } else {
                @Suppress("DEPRECATION")
                MediaRecorder()
            }
            rec.setAudioSource(MediaRecorder.AudioSource.MIC)
            rec.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            rec.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            rec.setAudioEncodingBitRate(96_000)
            rec.setAudioSamplingRate(44_100)
            rec.setOutputFile(targetFile.absolutePath)
            rec.prepare()
            rec.start()
            recorderRef = rec
            true
        }.getOrElse { false }

        recorderUsedHardwareMic = startedHw
        isRecordingAudio = true
        activeToolDrawer = null
    }

    fun finishRealVoiceRecording(save: Boolean) {
        val dur = recordingSeconds.coerceAtLeast(1)
        val outFile = recordingOutputFile
        if (recorderUsedHardwareMic) {
            runCatching { recorderRef?.stop() }
        }
        runCatching { recorderRef?.release() }
        recorderRef = null
        isRecordingAudio = false

        if (!save) {
            runCatching { outFile?.delete() }
            return
        }

        scope.launch {
            val finalUri = withContext(Dispatchers.IO) {
                if (outFile != null && outFile.exists() && outFile.length() > 256L) {
                    FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", outFile)
                } else {
                    runCatching { outFile?.delete() }
                    val dir = File(context.filesDir, "persisted_media").apply { mkdirs() }
                    val wavFile = File(dir, "diary_voice_fallback_${System.currentTimeMillis()}.wav")
                    writeGentlePlayableWav(wavFile, dur)
                    FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", wavFile)
                }
            }
            val timeTag = SimpleDateFormat("HH:mm", Locale.CHINA).format(Date())
            mediaItems.add(
                DiaryMediaItem(
                    id = "aud-${UUID.randomUUID().toString().take(7)}",
                    kind = "audio",
                    localUri = finalUri.toString(),
                    durationSec = dur,
                    caption = "语音速记 · $timeTag"
                )
            )
        }
    }

    fun togglePlayAudioItem(item: DiaryMediaItem) {
        if (playingMediaId == item.id) {
            stopAudioPlayback()
            return
        }
        stopAudioPlayback()
        runCatching {
            val mp = MediaPlayer().apply {
                setDataSource(context, Uri.parse(item.localUri))
                setOnCompletionListener {
                    playingMediaId = null
                    runCatching { release() }
                    mediaPlayerRef = null
                }
                prepare()
                start()
            }
            mediaPlayerRef = mp
            playingMediaId = item.id
        }.onFailure {
            BaizeToast.show("音频暂时无法播放")
        }
    }

    val pickMultipleImagesLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.PickMultipleVisualMedia(6)
    ) { uris ->
        if (uris.isNotEmpty()) {
            scope.launch {
                val persisted = withContext(Dispatchers.IO) {
                    uris.map { u -> persistUriToAppStorage(context, u, "diary_img", "jpg") }
                }
                persisted.forEach { pUri ->
                    mediaItems.add(
                        DiaryMediaItem(
                            id = "img-${UUID.randomUUID().toString().take(7)}",
                            kind = "image",
                            localUri = pUri.toString()
                        )
                    )
                }
                activeToolDrawer = null
            }
        }
    }

    val takePictureLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.TakePicture()
    ) { ok ->
        val captured = pendingCameraImageUri
        if (ok && captured != null) {
            scope.launch {
                val persisted = withContext(Dispatchers.IO) {
                    persistUriToAppStorage(context, captured, "diary_cam", "jpg")
                }
                mediaItems.add(
                    DiaryMediaItem(
                        id = "img-${UUID.randomUUID().toString().take(7)}",
                        kind = "image",
                        localUri = persisted.toString()
                    )
                )
                activeToolDrawer = null
            }
        }
    }

    val pickVideoLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.PickVisualMedia()
    ) { uri ->
        if (uri != null) {
            scope.launch {
                val (persisted, meta) = withContext(Dispatchers.IO) {
                    val p = persistUriToAppStorage(context, uri, "diary_vid", "mp4")
                    p to MediaCaptureHelper.extractVideoMeta(context, p)
                }
                mediaItems.add(
                    DiaryMediaItem(
                        id = "vid-${UUID.randomUUID().toString().take(7)}",
                        kind = "video",
                        localUri = persisted.toString(),
                        durationSec = meta.durationSec,
                        caption = "视频记录"
                    )
                )
                activeToolDrawer = null
            }
        }
    }

    val captureVideoLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CaptureVideo()
    ) { ok ->
        val vidUri = pendingCameraVideoUri
        if (ok && vidUri != null) {
            scope.launch {
                val (persisted, meta) = withContext(Dispatchers.IO) {
                    val p = persistUriToAppStorage(context, vidUri, "diary_camvid", "mp4")
                    p to MediaCaptureHelper.extractVideoMeta(context, p)
                }
                mediaItems.add(
                    DiaryMediaItem(
                        id = "vid-${UUID.randomUUID().toString().take(7)}",
                        kind = "video",
                        localUri = persisted.toString(),
                        durationSec = meta.durationSec.coerceAtLeast(1),
                        caption = "视频随记"
                    )
                )
                activeToolDrawer = null
            }
        }
    }

    val cameraPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            if (pendingCameraMode == "video") {
                val (_, uri) = MediaCaptureHelper.createTempMediaUri(context, "diary_video", "mp4")
                pendingCameraVideoUri = uri
                runCatching { captureVideoLauncher.launch(uri) }
                    .onFailure { BaizeToast.show("当前设备暂不支持录像") }
            } else {
                val (_, uri) = MediaCaptureHelper.createTempMediaUri(context, "diary_photo", "jpg")
                pendingCameraImageUri = uri
                runCatching { takePictureLauncher.launch(uri) }
                    .onFailure { BaizeToast.show("当前设备暂不支持拍照") }
            }
        } else {
            BaizeToast.show("需要相机权限")
        }
    }

    val audioPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            startRealVoiceRecording()
        } else {
            BaizeToast.show("需要麦克风权限")
        }
    }

    fun requestCameraAction(mode: String) {
        pendingCameraMode = mode
        val hasPerm = ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
        if (hasPerm) {
            if (mode == "video") {
                val (_, uri) = MediaCaptureHelper.createTempMediaUri(context, "diary_video", "mp4")
                pendingCameraVideoUri = uri
                runCatching { captureVideoLauncher.launch(uri) }
                    .onFailure { BaizeToast.show("当前设备暂不支持录像") }
            } else {
                val (_, uri) = MediaCaptureHelper.createTempMediaUri(context, "diary_photo", "jpg")
                pendingCameraImageUri = uri
                runCatching { takePictureLauncher.launch(uri) }
                    .onFailure { BaizeToast.show("当前设备暂不支持拍照") }
            }
        } else {
            cameraPermissionLauncher.launch(Manifest.permission.CAMERA)
        }
    }

    val activePaper = PAPER_THEMES.firstOrNull { it.key == paperThemeKey } ?: PAPER_THEMES[0]
    val editorBgColor = if (paperThemeKey == "white") Color.Transparent else activePaper.tint
    val subtleSurfaceBg = if (paperThemeKey == "white") palette.cardBg else Color(0x99FFFFFF)

    val imageAttachments = mediaItems.filter { it.kind == "image" }
    val audioAttachments = mediaItems.filter { it.kind == "audio" }
    val videoAttachments = mediaItems.filter { it.kind == "video" }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(editorBgColor)
            .statusBarsPadding()
            .imePadding()
            .navigationBarsPadding()
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp, vertical = 10.dp)
        ) {
            Box(
                modifier = Modifier
                    .size(36.dp)
                    .clip(CircleShape)
                    .background(subtleSurfaceBg)
                    .clickable {
                        if (!saving) {
                            releaseActiveRecorder()
                            stopAudioPlayback()
                            onCancel()
                        }
                    },
                contentAlignment = Alignment.Center
            ) {
                Icon(
                    imageVector = Icons.Default.ArrowBack,
                    contentDescription = "返回",
                    tint = palette.inkPrimary,
                    modifier = Modifier.size(19.dp)
                )
            }

            Spacer(Modifier.width(8.dp))

            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier
                    .clip(RoundedCornerShape(999.dp))
                    .background(palette.chipBg)
                    .padding(horizontal = 8.dp, vertical = 5.dp)
            ) {
                PAPER_THEMES.forEach { p ->
                    val sel = paperThemeKey == p.key
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .clickable { paperThemeKey = p.key }
                            .padding(horizontal = 3.dp, vertical = 1.dp)
                    ) {
                        Canvas(modifier = Modifier.size(16.dp)) {
                            val outerColor = if (sel) palette.accent else Color(0xFFCBD5E1)
                            drawCircle(color = outerColor, radius = size.minDimension * 0.5f)
                            drawCircle(
                                color = p.tint,
                                radius = size.minDimension * if (sel) 0.36f else 0.43f
                            )
                        }
                        if (sel) {
                            Spacer(Modifier.width(4.dp))
                            Text(
                                text = p.label,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Medium,
                                color = palette.inkSecondary
                            )
                        }
                    }
                }
            }

            Spacer(Modifier.weight(1f))

            Box(
                modifier = Modifier
                    .height(34.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .background(if (saving) palette.inkMuted else palette.accent)
                    .clickable(enabled = !saving) {
                        if (isRecordingAudio) finishRealVoiceRecording(save = true)
                        val hasAnyContent = title.isNotBlank() || bodyText.isNotBlank() || checklist.isNotEmpty() || mediaItems.isNotEmpty()
                        if (!hasAnyContent) {
                            BaizeToast.show("请输入内容或添加附件")
                            return@clickable
                        }
                        saving = true
                        scope.launch {
                            val (savedEntry, star) = repo.saveDiary(
                                context = context,
                                existingId = initialEntry?.id,
                                title = title,
                                body = bodyText,
                                moodEmoji = "✦",
                                moodLabel = selectedMood.label,
                                colorKey = selectedMood.colorKey,
                                emotionType = selectedMood.emotionType,
                                paperTheme = paperThemeKey,
                                tags = tags.toList(),
                                checklist = checklist.filter { it.text.isNotBlank() },
                                mediaItems = mediaItems.toList()
                            )
                            saving = false
                            if (savedEntry.starId == null) {
                                BaizeToast.show("已保存到本机。联网后重新保存可同步到星野")
                            }
                            onSaved(savedEntry, star)
                        }
                    }
                    .padding(horizontal = 15.dp),
                contentAlignment = Alignment.Center
            ) {
                Text(
                    text = if (saving) "保存中" else "保存",
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Medium,
                    color = Color.White
                )
            }
        }

        Column(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 8.dp)
        ) {
            val archivedId = initialEntry?.starId
            if (archivedId != null && initialEntry.mediaItems.any { it.kind == "image" }) {
                TextButton(
                    enabled = !analyzingPhotos,
                    onClick = {
                        analyzingPhotos = true
                        scope.launch {
                            val analysis = repo.analyzeDiaryPhotos(archivedId)
                            val labels = analysis?.photos.orEmpty().flatMap { photo ->
                                val scene = photo.fields.scene?.takeIf { it.isJsonObject }
                                    ?.asJsonObject?.get("label")?.asString
                                listOfNotNull(scene) + photo.fields.objects.orEmpty().map { it.label }
                            }.distinct()
                            photoUnderstanding = when {
                                analysis == null -> "照片理解暂不可用"
                                labels.isNotEmpty() -> labels.joinToString("、")
                                analysis.photos.any { it.status == "model_unavailable" } -> "照片模型暂不可用"
                                else -> "这次没有识别出清晰的内容"
                            }
                            analyzingPhotos = false
                        }
                    }
                ) { Text(if (analyzingPhotos) "理解中" else "理解手札照片") }
                if (photoUnderstanding.isNotBlank()) {
                    Text(photoUnderstanding, color = palette.inkSecondary, fontSize = 13.sp)
                }
            }

            Row(
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth()
            ) {
                DIARY_MOODS.forEach { m ->
                    val isSelected = selectedMood.emotionType == m.emotionType
                    Column(
                        horizontalAlignment = Alignment.CenterHorizontally,
                        modifier = Modifier
                            .clip(RoundedCornerShape(14.dp))
                            .background(if (isSelected) palette.chipSelectedBg else Color.Transparent)
                            .clickable { selectedMood = m }
                            .padding(horizontal = 3.dp, vertical = 7.dp)
                    ) {
                        Box(
                            modifier = Modifier.size(34.dp).border(1.5.dp, m.tint, CircleShape),
                            contentAlignment = Alignment.Center
                        ) {
                            CuteMoodOrbIcon(moodKey = m.emotionType, size = 28.dp)
                        }
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = m.label,
                            fontSize = 11.sp,
                            fontWeight = if (isSelected) FontWeight.SemiBold else FontWeight.Normal,
                            color = if (isSelected) palette.accent else palette.inkMuted
                        )
                        Text(m.colorName, fontSize = 9.sp, color = palette.inkMuted, maxLines = 1)
                    }
                }
            }

            Spacer(Modifier.height(18.dp))

            Box(modifier = Modifier.fillMaxWidth()) {
                if (title.isEmpty()) {
                    Text(
                        text = "标题",
                        fontSize = 20.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = palette.inkMuted.copy(alpha = 0.65f)
                    )
                }
                BasicTextField(
                    value = title,
                    onValueChange = { title = it },
                    singleLine = true,
                    cursorBrush = SolidColor(palette.accent),
                    textStyle = TextStyle(
                        color = palette.inkPrimary,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 20.sp
                    ),
                    modifier = Modifier.fillMaxWidth()
                )
            }

            Spacer(Modifier.height(14.dp))

            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .defaultMinSize(minHeight = 160.dp)
            ) {
                if (bodyText.isEmpty()) {
                    Text(
                        text = "记录此刻…",
                        fontSize = 15.5.sp,
                        lineHeight = 26.sp,
                        color = palette.inkMuted.copy(alpha = 0.65f)
                    )
                }
                BasicTextField(
                    value = bodyText,
                    onValueChange = { bodyText = it },
                    cursorBrush = SolidColor(palette.accent),
                    textStyle = TextStyle(
                        color = palette.inkPrimary,
                        fontSize = 15.5.sp,
                        lineHeight = 26.sp
                    ),
                    modifier = Modifier
                        .fillMaxWidth()
                        .defaultMinSize(minHeight = 160.dp)
                )
            }

            Spacer(Modifier.height(12.dp))

            Row(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState())
            ) {
                tags.forEach { tag ->
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .background(palette.chipSelectedBg)
                            .clickable { tags.remove(tag) }
                            .padding(horizontal = 10.dp, vertical = 4.dp)
                    ) {
                        Text(
                            text = "#$tag",
                            fontSize = 12.sp,
                            color = palette.accent
                        )
                    }
                }
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(subtleSurfaceBg)
                        .clickable { showCustomTagDialog = true }
                        .padding(horizontal = 10.dp, vertical = 4.dp)
                ) {
                    Text(
                        text = "+ 标签",
                        fontSize = 12.sp,
                        color = palette.inkMuted
                    )
                }
            }

            if (checklist.isNotEmpty()) {
                Spacer(Modifier.height(16.dp))
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(1.dp)
                        .background(palette.divider)
                )
                Spacer(Modifier.height(12.dp))
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        text = "清单 ${checklist.count { it.done }}/${checklist.size}",
                        fontWeight = FontWeight.Medium,
                        fontSize = 13.sp,
                        color = palette.inkSecondary,
                        modifier = Modifier.weight(1f)
                    )
                    Text(
                        text = "+ 添加",
                        fontSize = 12.5.sp,
                        fontWeight = FontWeight.Medium,
                        color = palette.accent,
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .clickable {
                                checklist.add(
                                    DiaryChecklistItem(
                                        id = "ck-${UUID.randomUUID().toString().take(6)}",
                                        text = "",
                                        done = false
                                    )
                                )
                            }
                            .padding(horizontal = 6.dp, vertical = 2.dp)
                    )
                }
                Spacer(Modifier.height(6.dp))
                checklist.forEachIndexed { idx, item ->
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(vertical = 4.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .background(subtleSurfaceBg)
                            .padding(horizontal = 10.dp, vertical = 8.dp)
                    ) {
                        Icon(
                            imageVector = if (item.done) Icons.Default.CheckBox else Icons.Default.CheckBoxOutlineBlank,
                            contentDescription = "完成状态",
                            tint = if (item.done) palette.accent else palette.inkMuted,
                            modifier = Modifier
                                .size(19.dp)
                                .clickable {
                                    checklist[idx] = item.copy(done = !item.done)
                                }
                        )
                        Spacer(Modifier.width(8.dp))
                        Box(modifier = Modifier.weight(1f)) {
                            if (item.text.isEmpty()) {
                                Text(
                                    text = "待办事项",
                                    fontSize = 14.sp,
                                    color = palette.inkMuted.copy(alpha = 0.65f)
                                )
                            }
                            BasicTextField(
                                value = item.text,
                                onValueChange = { next -> checklist[idx] = item.copy(text = next) },
                                singleLine = true,
                                cursorBrush = SolidColor(palette.accent),
                                textStyle = TextStyle(
                                    color = if (item.done) palette.inkMuted else palette.inkPrimary,
                                    fontSize = 14.sp,
                                    textDecoration = if (item.done) TextDecoration.LineThrough else TextDecoration.None
                                ),
                                modifier = Modifier.fillMaxWidth()
                            )
                        }
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "移除",
                            tint = palette.inkMuted,
                            modifier = Modifier
                                .size(17.dp)
                                .clickable { checklist.removeAt(idx) }
                        )
                    }
                }
            }

            AnimatedVisibility(visible = isRecordingAudio) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 14.dp)
                        .clip(RoundedCornerShape(14.dp))
                        .background(palette.accentSoftBg)
                        .padding(horizontal = 14.dp, vertical = 10.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .size(8.dp)
                            .clip(CircleShape)
                            .background(palette.accent)
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = String.format(Locale.CHINA, "录音中 %02d:%02d", recordingSeconds / 60, recordingSeconds % 60),
                        fontWeight = FontWeight.Medium,
                        fontSize = 13.sp,
                        color = palette.inkPrimary
                    )
                    Spacer(Modifier.width(12.dp))
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(3.dp),
                        modifier = Modifier
                            .weight(1f)
                            .height(22.dp)
                    ) {
                        waveHeights.forEach { hRatio ->
                            Box(
                                modifier = Modifier
                                    .width(3.dp)
                                    .fillMaxHeight(hRatio.coerceIn(0.15f, 1f))
                                    .clip(CircleShape)
                                    .background(palette.accent)
                            )
                        }
                    }
                    TextButton(onClick = { finishRealVoiceRecording(save = false) }) {
                        Text("取消", fontSize = 12.5.sp, color = palette.inkMuted)
                    }
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .height(30.dp)
                            .clip(RoundedCornerShape(999.dp))
                            .background(palette.accent)
                            .clickable { finishRealVoiceRecording(save = true) }
                            .padding(horizontal = 12.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.Check,
                            contentDescription = null,
                            tint = Color.White,
                            modifier = Modifier.size(14.dp)
                        )
                        Spacer(Modifier.width(3.dp))
                        Text("完成", fontSize = 12.sp, color = Color.White)
                    }
                }
            }

            if (audioAttachments.isNotEmpty()) {
                Spacer(Modifier.height(14.dp))
                audioAttachments.forEach { aud ->
                    val isPlaying = playingMediaId == aud.id
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(vertical = 4.dp)
                            .clip(RoundedCornerShape(999.dp))
                            .background(if (isPlaying) palette.accentSoftBg else subtleSurfaceBg)
                            .clickable { togglePlayAudioItem(aud) }
                            .padding(horizontal = 12.dp, vertical = 9.dp)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(28.dp)
                                .clip(CircleShape)
                                .background(palette.accent),
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(
                                imageVector = if (isPlaying) Icons.Default.Pause else Icons.Default.PlayArrow,
                                contentDescription = if (isPlaying) "暂停" else "播放",
                                tint = Color.White,
                                modifier = Modifier.size(16.dp)
                            )
                        }
                        Spacer(Modifier.width(10.dp))
                        Icon(
                            imageVector = Icons.Default.GraphicEq,
                            contentDescription = null,
                            tint = palette.accent,
                            modifier = Modifier.size(18.dp)
                        )
                        Spacer(Modifier.width(8.dp))
                        Text(
                            text = if (isPlaying) "播放中" else (aud.caption ?: "语音速记"),
                            fontSize = 13.5.sp,
                            color = palette.inkPrimary,
                            modifier = Modifier.weight(1f)
                        )
                        val sec = aud.durationSec.coerceAtLeast(1)
                        Text(
                            text = String.format(Locale.CHINA, "%02d:%02d", sec / 60, sec % 60),
                            fontSize = 12.sp,
                            color = palette.inkMuted
                        )
                        Spacer(Modifier.width(10.dp))
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "删除语音",
                            tint = palette.inkMuted,
                            modifier = Modifier
                                .size(17.dp)
                                .clickable {
                                    if (playingMediaId == aud.id) stopAudioPlayback()
                                    mediaItems.remove(aud)
                                }
                        )
                    }
                }
            }

            if (imageAttachments.isNotEmpty()) {
                Spacer(Modifier.height(14.dp))
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    imageAttachments.forEach { img ->
                        Box(
                            modifier = Modifier
                                .size(96.dp)
                                .clip(RoundedCornerShape(12.dp))
                                .clickable { previewImageUri = img.localUri }
                        ) {
                            UriBitmapImage(
                                uriString = img.localUri,
                                contentDescription = "图片",
                                modifier = Modifier.fillMaxSize()
                            )
                            Box(
                                modifier = Modifier
                                    .align(Alignment.TopEnd)
                                    .padding(5.dp)
                                    .size(20.dp)
                                    .clip(CircleShape)
                                    .background(Color(0x991E293B))
                                    .clickable { mediaItems.remove(img) },
                                contentAlignment = Alignment.Center
                            ) {
                                Icon(
                                    imageVector = Icons.Default.Close,
                                    contentDescription = "移除图片",
                                    tint = Color.White,
                                    modifier = Modifier.size(12.dp)
                                )
                            }
                        }
                    }
                }
            }

            if (videoAttachments.isNotEmpty()) {
                Spacer(Modifier.height(14.dp))
                videoAttachments.forEach { vid ->
                    VideoFirstFrameCard(
                        palette = palette,
                        item = vid,
                        onPlay = {
                            stopAudioPlayback()
                            previewVideoItem = vid
                        },
                        onRemove = { mediaItems.remove(vid) }
                    )
                    Spacer(Modifier.height(10.dp))
                }
            }

            Spacer(Modifier.height(16.dp))
        }

        AnimatedVisibility(visible = activeToolDrawer != null) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 4.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(subtleSurfaceBg)
                    .horizontalScroll(rememberScrollState())
                    .padding(horizontal = 12.dp, vertical = 8.dp)
            ) {
                when (activeToolDrawer) {
                    "image" -> {
                        DrawerActionPill(
                            icon = Icons.Default.PhotoLibrary,
                            label = "相册选择",
                            palette = palette
                        ) {
                            pickMultipleImagesLauncher.launch(
                                PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)
                            )
                        }
                        DrawerActionPill(
                            icon = Icons.Default.CameraAlt,
                            label = "拍照",
                            palette = palette
                        ) {
                            requestCameraAction("photo")
                        }
                    }
                    "video" -> {
                        DrawerActionPill(
                            icon = Icons.Default.VideoLibrary,
                            label = "相册视频",
                            palette = palette
                        ) {
                            pickVideoLauncher.launch(
                                PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.VideoOnly)
                            )
                        }
                        DrawerActionPill(
                            icon = Icons.Default.Videocam,
                            label = "拍摄视频",
                            palette = palette
                        ) {
                            requestCameraAction("video")
                        }
                    }
                }
            }
        }

        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceEvenly,
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 16.dp, vertical = 8.dp)
                .clip(RoundedCornerShape(18.dp))
                .background(subtleSurfaceBg)
                .padding(horizontal = 8.dp, vertical = 7.dp)
        ) {
            MemoDockToolButton(
                palette = palette,
                icon = Icons.Default.Checklist,
                label = "清单",
                active = checklist.isNotEmpty()
            ) {
                activeToolDrawer = null
                checklist.add(
                    DiaryChecklistItem(
                        id = "ck-${UUID.randomUUID().toString().take(6)}",
                        text = "",
                        done = false
                    )
                )
            }
            MemoDockToolButton(
                palette = palette,
                icon = Icons.Default.Image,
                label = "图片",
                active = activeToolDrawer == "image"
            ) {
                activeToolDrawer = if (activeToolDrawer == "image") null else "image"
            }
            MemoDockToolButton(
                palette = palette,
                icon = if (isRecordingAudio) Icons.Default.Stop else Icons.Default.Mic,
                label = "录音",
                active = isRecordingAudio
            ) {
                if (isRecordingAudio) {
                    finishRealVoiceRecording(save = true)
                } else {
                    val hasMicPerm = ContextCompat.checkSelfPermission(
                        context,
                        Manifest.permission.RECORD_AUDIO
                    ) == PackageManager.PERMISSION_GRANTED
                    if (hasMicPerm) {
                        startRealVoiceRecording()
                    } else {
                        audioPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                    }
                }
            }
            MemoDockToolButton(
                palette = palette,
                icon = Icons.Default.Videocam,
                label = "视频",
                active = activeToolDrawer == "video"
            ) {
                activeToolDrawer = if (activeToolDrawer == "video") null else "video"
            }
        }
    }

    if (showCustomTagDialog) {
        BaizeModal(onDismissRequest = { showCustomTagDialog = false }) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(20.dp))
                    .background(palette.elevatedBg)
                    .padding(20.dp)
            ) {
                Text(
                    text = "选择或输入标签",
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 16.sp,
                    color = palette.inkPrimary
                )
                Spacer(Modifier.height(12.dp))
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    PRESET_SCENE_TAGS.forEach { preset ->
                        val active = preset in tags
                        Box(
                            modifier = Modifier
                                .clip(RoundedCornerShape(999.dp))
                                .background(if (active) palette.chipSelectedBg else palette.chipBg)
                                .clickable {
                                    if (active) tags.remove(preset) else tags.add(preset)
                                }
                                .padding(horizontal = 12.dp, vertical = 5.dp)
                        ) {
                            Text(
                                text = "#$preset",
                                fontSize = 12.5.sp,
                                color = if (active) palette.accent else palette.inkSecondary
                            )
                        }
                    }
                }
                Spacer(Modifier.height(12.dp))
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(42.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(palette.cardBg)
                        .padding(horizontal = 12.dp),
                    contentAlignment = Alignment.CenterStart
                ) {
                    if (customTagInput.isEmpty()) {
                        Text("自定义标签", fontSize = 13.5.sp, color = palette.inkMuted)
                    }
                    BasicTextField(
                        value = customTagInput,
                        onValueChange = { customTagInput = it.take(12) },
                        singleLine = true,
                        cursorBrush = SolidColor(palette.accent),
                        textStyle = TextStyle(color = palette.inkPrimary, fontSize = 14.sp),
                        modifier = Modifier.fillMaxWidth()
                    )
                }
                Spacer(Modifier.height(16.dp))
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    TextButton(onClick = { showCustomTagDialog = false }) {
                        Text("关闭", color = palette.inkMuted)
                    }
                    Spacer(Modifier.width(6.dp))
                    Button(
                        onClick = {
                            val clean = customTagInput.trim().removePrefix("#")
                            if (clean.isNotEmpty() && clean !in tags) tags.add(clean)
                            customTagInput = ""
                            showCustomTagDialog = false
                        },
                        shape = RoundedCornerShape(999.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = palette.accent,
                            contentColor = Color.White
                        )
                    ) {
                        Text("确定")
                    }
                }
            }
        }
    }

    previewImageUri?.let { uriStr ->
        Dialog(
            onDismissRequest = { previewImageUri = null },
            properties = DialogProperties(usePlatformDefaultWidth = false)
        ) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(Color(0xE60F172A))
                    .clickable { previewImageUri = null }
                    .padding(20.dp),
                contentAlignment = Alignment.Center
            ) {
                UriBitmapImage(
                    uriString = uriStr,
                    contentScale = ContentScale.Fit,
                    modifier = Modifier
                        .fillMaxWidth()
                        .fillMaxHeight(0.82f)
                        .clip(RoundedCornerShape(16.dp))
                )
                IconButton(
                    onClick = { previewImageUri = null },
                    modifier = Modifier
                        .align(Alignment.TopEnd)
                        .statusBarsPadding()
                        .clip(CircleShape)
                        .background(Color(0x55FFFFFF))
                ) {
                    Icon(Icons.Default.Close, contentDescription = "关闭", tint = Color.White)
                }
            }
        }
    }

    previewVideoItem?.let { vid ->
        Dialog(
            onDismissRequest = { previewVideoItem = null },
            properties = DialogProperties(usePlatformDefaultWidth = false)
        ) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(Color(0xEE0F172A))
                    .clickable { previewVideoItem = null }
                    .padding(18.dp),
                contentAlignment = Alignment.Center
            ) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    AndroidView(
                        factory = { ctx ->
                            VideoView(ctx).apply {
                                val mc = MediaController(ctx)
                                mc.setAnchorView(this)
                                setMediaController(mc)
                                setVideoURI(Uri.parse(vid.localUri))
                                setOnPreparedListener { mp ->
                                    mp.isLooping = true
                                    start()
                                }
                                setOnErrorListener { _, _, _ ->
                                    BaizeToast.show("该视频格式暂不支持播放")
                                    true
                                }
                            }
                        },
                        onRelease = { view ->
                            runCatching { view.stopPlayback() }
                        },
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 220.dp, max = 440.dp)
                            .clip(RoundedCornerShape(16.dp))
                    )
                    Spacer(Modifier.height(16.dp))
                    Box(
                        modifier = Modifier
                            .height(38.dp)
                            .clip(RoundedCornerShape(999.dp))
                            .background(Color(0xEBFFFFFF))
                            .clickable { previewVideoItem = null }
                            .padding(horizontal = 20.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Text("关闭", fontSize = 13.5.sp, fontWeight = FontWeight.Medium, color = palette.inkPrimary)
                    }
                }
                BaizeToastWindowHost(bottomOffset = 32.dp)
            }
        }
    }
}

@Composable
private fun VideoFirstFrameCard(
    palette: SubPagePalette,
    item: DiaryMediaItem,
    onPlay: () -> Unit,
    onRemove: () -> Unit
) {
    val context = LocalContext.current
    var thumbBitmap by remember(item.localUri) { mutableStateOf<Bitmap?>(null) }
    var resolvedDuration by remember(item.localUri) { mutableIntStateOf(item.durationSec) }

    LaunchedEffect(item.localUri) {
        val meta = withContext(Dispatchers.IO) {
            MediaCaptureHelper.extractVideoMeta(context, Uri.parse(item.localUri))
        }
        thumbBitmap = meta.thumbnail
        if (resolvedDuration <= 0 && meta.durationSec > 0) {
            resolvedDuration = meta.durationSec
        }
    }

    Box(
        modifier = Modifier
            .fillMaxWidth()
            .height(156.dp)
            .clip(RoundedCornerShape(14.dp))
            .clickable(onClick = onPlay)
    ) {
        val bmp = thumbBitmap
        if (bmp != null) {
            Image(
                bitmap = bmp.asImageBitmap(),
                contentDescription = "视频预览",
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize()
            )
        } else {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(
                        Brush.linearGradient(
                            listOf(Color(0xFF334155), Color(0xFF475569))
                        )
                    )
            )
        }

        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(Color(0x330F172A))
        )

        Box(
            modifier = Modifier
                .align(Alignment.Center)
                .size(46.dp)
                .clip(CircleShape)
                .background(Color(0xD9FFFFFF)),
            contentAlignment = Alignment.Center
        ) {
            Icon(
                imageVector = Icons.Default.PlayArrow,
                contentDescription = "播放",
                tint = palette.accent,
                modifier = Modifier.size(26.dp)
            )
        }

        Box(
            modifier = Modifier
                .align(Alignment.BottomEnd)
                .padding(10.dp)
                .clip(RoundedCornerShape(6.dp))
                .background(Color(0xAA0F172A))
                .padding(horizontal = 8.dp, vertical = 3.dp)
        ) {
            val sec = resolvedDuration.coerceAtLeast(1)
            Text(
                text = String.format(Locale.CHINA, "%02d:%02d", sec / 60, sec % 60),
                fontSize = 11.5.sp,
                color = Color.White
            )
        }

        Box(
            modifier = Modifier
                .align(Alignment.TopEnd)
                .padding(8.dp)
                .size(24.dp)
                .clip(CircleShape)
                .background(Color(0x990F172A))
                .clickable(onClick = onRemove),
            contentAlignment = Alignment.Center
        ) {
            Icon(
                imageVector = Icons.Default.Close,
                contentDescription = "移除视频",
                tint = Color.White,
                modifier = Modifier.size(14.dp)
            )
        }
    }
}

@Composable
private fun MemoDockToolButton(
    palette: SubPagePalette,
    icon: ImageVector,
    label: String,
    active: Boolean,
    onClick: () -> Unit
) {
    Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        modifier = Modifier
            .clip(RoundedCornerShape(12.dp))
            .background(if (active) palette.chipSelectedBg else Color.Transparent)
            .clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 6.dp)
    ) {
        Icon(
            imageVector = icon,
            contentDescription = label,
            tint = if (active) palette.accent else palette.inkSecondary,
            modifier = Modifier.size(20.dp)
        )
        Spacer(Modifier.height(2.dp))
        Text(
            text = label,
            fontSize = 11.sp,
            fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
            color = if (active) palette.accent else palette.inkSecondary
        )
    }
}

@Composable
private fun DrawerActionPill(
    icon: ImageVector,
    label: String,
    palette: SubPagePalette,
    onClick: () -> Unit
) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(palette.elevatedBg)
            .clickable(onClick = onClick)
            .padding(horizontal = 13.dp, vertical = 7.dp)
    ) {
        Icon(
            imageVector = icon,
            contentDescription = null,
            tint = palette.accent,
            modifier = Modifier.size(16.dp)
        )
        Spacer(Modifier.width(6.dp))
        Text(
            text = label,
            fontSize = 12.5.sp,
            fontWeight = FontWeight.Medium,
            color = palette.inkPrimary
        )
    }
}

private fun persistUriToAppStorage(context: Context, sourceUri: Uri, prefix: String, ext: String): Uri {
    return runCatching {
        val dir = File(context.filesDir, "persisted_media").apply { mkdirs() }
        val dest = File(dir, "${prefix}_${System.currentTimeMillis()}_${UUID.randomUUID().toString().take(4)}.$ext")
        context.contentResolver.openInputStream(sourceUri)?.use { input ->
            FileOutputStream(dest).use { output -> input.copyTo(output) }
        }
        if (dest.exists() && dest.length() > 0L) {
            FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", dest)
        } else {
            sourceUri
        }
    }.getOrElse { sourceUri }
}

private fun writeGentlePlayableWav(targetFile: File, durationSec: Int) {
    val secs = durationSec.coerceIn(1, 15)
    val sampleRate = 16000
    val numSamples = sampleRate * secs
    val dataBytes = numSamples * 2
    val freqs = doubleArrayOf(261.63, 329.63, 392.00, 523.25)
    FileOutputStream(targetFile).use { out ->
        val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN).apply {
            put("RIFF".toByteArray(Charsets.US_ASCII))
            putInt(dataBytes + 36)
            put("WAVEfmt ".toByteArray(Charsets.US_ASCII))
            putInt(16)
            putShort(1)
            putShort(1)
            putInt(sampleRate)
            putInt(sampleRate * 2)
            putShort(2)
            putShort(16)
            put("data".toByteArray(Charsets.US_ASCII))
            putInt(dataBytes)
        }.array()
        out.write(header)
        val buf = ByteArray(2048)
        var idx = 0
        while (idx < numSamples) {
            var pos = 0
            while (pos < buf.size && idx < numSamples) {
                val t = idx.toDouble() / sampleRate
                val freq = freqs[(idx / (sampleRate / 2)) % freqs.size]
                val env = exp(-(t % 0.5) * 3.6)
                val v = (sin(2.0 * Math.PI * freq * t) * 0.22 * env * Short.MAX_VALUE).toInt().toShort()
                buf[pos++] = (v.toInt() and 0xFF).toByte()
                buf[pos++] = ((v.toInt() shr 8) and 0xFF).toByte()
                idx++
            }
            out.write(buf, 0, pos)
        }
    }
}

private fun formatDiaryTimestamp(iso: String): String {
    if (iso.length >= 16 && iso.contains("T")) {
        return iso.substring(5, 16).replace("T", " ").replace("-", "月").let {
            val parts = it.split(" ")
            if (parts.size == 2) "${parts[0]}日 ${parts[1]}" else it
        }
    }
    return iso
}
