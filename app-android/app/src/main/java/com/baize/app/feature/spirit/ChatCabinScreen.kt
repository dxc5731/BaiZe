package com.baize.app.feature.spirit

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.speech.RecognizerIntent
import android.speech.tts.TextToSpeech
import android.widget.Toast
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.AddPhotoAlternate
import androidx.compose.material.icons.filled.ArrowBack
import androidx.compose.material.icons.filled.ArrowUpward
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.Call
import androidx.compose.material.icons.filled.CameraAlt
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.MoreHoriz
import androidx.compose.material.icons.filled.PhotoLibrary
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.VolumeOff
import androidx.compose.material.icons.filled.VolumeUp
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import com.baize.app.R
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.BaizeRealtimeClient
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.core.util.MediaCaptureHelper
import com.baize.app.data.model.ActionCardDto
import com.baize.app.data.model.ChatConversationMetaDto
import com.baize.app.data.model.MessageUi
import com.baize.app.data.model.StarDto
import com.baize.app.data.model.TcmGuidanceItemDto
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.ui.components.BaizeHeadAvatar
import com.baize.app.ui.components.UriBitmapImage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.UUID
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin
import kotlin.random.Random

// 极简肃静聊天色谱（纯白画布 + 墨灰层级 + 雾蓝灰点缀，零大绿/刺眼红/杂色标签）
private object MinimalChatPalette {
    val CanvasWhite = Color(0xFFFFFFFF)
    val InkPrimary = Color(0xFF1F2329)
    val InkSecondary = Color(0xFF525B68)
    val InkMuted = Color(0xFF8A94A3)
    val Hairline = Color(0xFFECEFF3)
    val UserBubbleBg = Color(0xFFF3F5F8)
    val ComposerBg = Color(0xFFF4F6F9)
    val ComposerBorder = Color(0xFFE6EAF0)
    val AccentTeal = Color(0xFF475B70)
    val HazeIndigo = Color(0xFF3E5266)
    val HazeIndigoSoft = Color(0xFFEEF2F6)
    val WarmAmber = Color(0xFF525B68)
    val WarmAmberSoft = Color(0xFFF3F5F8)
    val WarmGoldDot = Color(0xFF475B70)
    val SoftCardCool = Color(0xFFF6F7FA)
    val SoftCardWarm = Color(0xFFF6F7FA)
    val PillNeutral = Color(0xFFF1F3F7)
    val DrawerSelectedBg = Color(0xFFEEF2F6)
    val SendDark = Color(0xFF2B3440)
    val SendDisabled = Color(0xFFDCE2E8)
    val QuietCardBg = Color(0xFFF6F7FA)
    val SafetyBg = Color(0xFFF8F6F4)
    val SafetyBorder = Color(0xFFE8DFD9)
    val SafetyInk = Color(0xFF5E4B44)
    val GoldSpark = Color(0xFFE5C17B)
}

/**
 * 专属全屏全模态对话舱（对标 ChatGPT / DeepSeek / 豆包 多会话历史侧栏 + 对话驱动中医三栏建议面板）：
 * - 隐藏式左侧历史对话抽屉（292.dp，支持左边缘右滑与双击左边缘展开、开启新对话、搜索、按时间分组、重命名、删除、点击旧会话续聊）；
 * - 顶栏与气泡白泽圆形头部头像（BaizeHeadAvatar），随最新回复 expression 实时联动；
 * - 对话驱动「中医」三栏极简弹层（动作推荐 / 饮品推荐 / 中医科普 + 五音伴眠与养生资讯入口 + 无框非绿 👍有用/👎没用 反馈）。
 */
@Composable
fun ChatCabinScreen(
    onBackKeepDraft: () -> Unit,
    onCondenseSuccess: (StarDto) -> Unit,
    onOpenFiveToneSheet: () -> Unit = {},
    onOpenWellnessArticles: () -> Unit = {}
) {
    val context = LocalContext.current
    val clipboard = LocalClipboardManager.current
    val scope = rememberCoroutineScope()
    val repo = remember { ConversationRepository() }
    val listState = rememberLazyListState()

    val messages = remember { mutableStateListOf<MessageUi>() }
    var currentConvId by remember { mutableStateOf("conv-${UUID.randomUUID().toString().take(8)}") }
    val conversations = remember { mutableStateListOf<ChatConversationMetaDto>() }
    var sessionId by remember { mutableStateOf("local-draft-session") }
    var input by remember { mutableStateOf("") }
    val pendingImageUris = remember { mutableStateListOf<String>() }

    val drawerState = rememberDrawerState(initialValue = DrawerValue.Closed)
    var drawerSearchQuery by remember { mutableStateOf("") }
    var renamingConvMeta by remember { mutableStateOf<ChatConversationMetaDto?>(null) }
    var renameInputText by remember { mutableStateOf("") }
    var deletingConvMeta by remember { mutableStateOf<ChatConversationMetaDto?>(null) }

    var streaming by remember { mutableStateOf(false) }
    var streamJob by remember { mutableStateOf<Job?>(null) }
    var showCondenseConfirm by remember { mutableStateOf(false) }
    var condensing by remember { mutableStateOf(false) }
    var celebratingStar by remember { mutableStateOf<StarDto?>(null) }

    val continueStar = remember { mutableStateOf(LocalCacheStore.getActiveContinueStar()) }
    val chatBgMode = TokenManager.chatBgModeFlow.collectAsState()

    // 图片大图预览、添加图片极简双选动作面板、中医三栏建议弹层、无系统语音服务友好面板
    var lightboxImageUri by remember { mutableStateOf<String?>(null) }
    var showImageSourceMenu by remember { mutableStateOf(false) }
    var showTcmSheet by remember { mutableStateOf(false) }
    var tcmVoteTick by remember { mutableStateOf(0) }
    var showVoiceFallbackDialog by remember { mutableStateOf(false) }

    var tempCameraUri by remember { mutableStateOf<Uri?>(null) }
    var cameraTargetMode by remember { mutableStateOf("attach") }

    val latestReply = messages.lastOrNull()?.takeIf { it.role == "assistant" && it.sendStatus == "sent" }
    val tcmGuidanceList = remember(currentConvId, latestReply, tcmVoteTick) {
        if (latestReply != null) repo.buildDynamicTcmGuidance(messages, currentConvId) else emptyList()
    }

    // 真 TTS 语音播报引擎（销毁时安全 shutdown）
    var ttsEnabled by remember { mutableStateOf(false) }
    var ttsReady by remember { mutableStateOf(false) }
    var ttsEngine by remember { mutableStateOf<TextToSpeech?>(null) }

    DisposableEffect(context) {
        var instance: TextToSpeech? = null
        instance = TextToSpeech(context) { status ->
            if (status == TextToSpeech.SUCCESS) {
                val res = instance?.setLanguage(Locale.CHINA)
                instance?.setSpeechRate(0.96f)
                instance?.setPitch(1.03f)
                ttsReady = res != TextToSpeech.LANG_MISSING_DATA && res != TextToSpeech.LANG_NOT_SUPPORTED
            }
        }
        ttsEngine = instance
        onDispose {
            runCatching {
                instance.stop()
                instance.shutdown()
            }
            ttsEngine = null
        }
    }

    // 顶栏白泽头像随最新一条 assistant 消息实时神态联动
    val latestExpr = remember(messages.size, messages.lastOrNull()?.expression) {
        messages.lastOrNull { it.role == "assistant" }?.expression ?: "calm"
    }

    fun refreshConversationsList() {
        val latest = LocalCacheStore.loadConversations()
            .filterNot { it.title.contains("Today_is_a_bit_busy", ignoreCase = true) || it.preview.contains("Today_is_a_bit_busy", ignoreCase = true) }
            .sortedByDescending { it.updatedAt }
        conversations.clear()
        conversations.addAll(latest)
    }

    fun sanitizeConversationMessages(raw: List<MessageUi>, convId: String): List<MessageUi> {
        return raw.filter { m ->
            m.role != "user_preset" &&
                !m.content.contains("Today_is_a_bit_busy_and_tiring", ignoreCase = true)
        }.map { it.copy(sessionId = convId) }
    }

    fun persistCurrentConversation(
        isCondensedOverride: Boolean? = null,
        condensedStar: StarDto? = null
    ) {
        val validMsgs = messages.filter {
            (it.role == "user" || it.role == "assistant") && (it.content.isNotBlank() || it.imageUris.isNotEmpty())
        }
        if (validMsgs.isEmpty()) return

        val existing = conversations.firstOrNull { it.id == currentConvId }
            ?: LocalCacheStore.loadConversations().firstOrNull { it.id == currentConvId }

        val firstUserClean = validMsgs.firstOrNull { it.role == "user" }
            ?.content
            ?.replace(Regex("^［[^］]*］\\s*"), "")
            ?.replace(Regex("[\\r\\n]+"), " ")
            ?.trim()
            .orEmpty()
        val autoTitle = firstUserClean.take(14).ifBlank { "与白泽的倾谈" }
        val resolvedTitle = existing?.title?.takeIf { it.isNotBlank() && it != "新对话" } ?: autoTitle
        val previewText = validMsgs.lastOrNull()?.content.orEmpty().replace(Regex("[\\r\\n]+"), " ").trim().take(40)
        val now = repo.nowIso()

        val meta = ChatConversationMetaDto(
            id = currentConvId,
            remoteSessionId = sessionId.takeIf { it.isNotBlank() && it != "local-draft-session" } ?: existing?.remoteSessionId,
            title = resolvedTitle,
            preview = previewText,
            createdAt = existing?.createdAt ?: validMsgs.first().createdAt.ifBlank { now },
            updatedAt = now,
            isCondensed = isCondensedOverride ?: existing?.isCondensed ?: false,
            starId = condensedStar?.id ?: existing?.starId,
            starHost = condensedStar?.starHost ?: existing?.starHost
        )
        val normalizedMsgs = validMsgs.map { it.copy(sessionId = currentConvId) }
        LocalCacheStore.saveConversationMessages(currentConvId, normalizedMsgs)
        LocalCacheStore.upsertConversation(meta)
        LocalCacheStore.setActiveConversationId(currentConvId)
        refreshConversationsList()
    }

    fun startNewConversation() {
        streamJob?.cancel()
        streaming = false
        runCatching { ttsEngine?.stop() }
        persistCurrentConversation()
        LocalCacheStore.setActiveContinueStar(null)
        continueStar.value = null
        val freshId = "conv-${UUID.randomUUID().toString().take(8)}"
        currentConvId = freshId
        LocalCacheStore.setActiveConversationId(freshId)
        messages.clear()
        input = ""
        pendingImageUris.clear()
        showImageSourceMenu = false
        sessionId = "local-draft-session"
        scope.launch {
            sessionId = repo.openFreshRemoteSession()
        }
    }

    fun switchToConversation(meta: ChatConversationMetaDto) {
        streamJob?.cancel()
        streaming = false
        runCatching { ttsEngine?.stop() }
        if (meta.id != currentConvId) {
            persistCurrentConversation()
        }
        LocalCacheStore.setActiveContinueStar(null)
        continueStar.value = null
        currentConvId = meta.id
        LocalCacheStore.setActiveConversationId(meta.id)
        input = ""
        pendingImageUris.clear()
        showImageSourceMenu = false
        scope.launch {
            val loaded = sanitizeConversationMessages(repo.loadMessagesForConversation(meta), meta.id)
            val finalMsgs = if (loaded.isNotEmpty()) {
                loaded
            } else {
                val starTurns = meta.starId?.let { sid ->
                    LocalCacheStore.loadStars().firstOrNull { it.id == sid }?.transcript
                }.orEmpty()
                starTurns.mapIndexed { idx, t ->
                    MessageUi(
                        id = "${meta.id}-turn-$idx",
                        sessionId = meta.id,
                        role = t.role,
                        content = t.text,
                        createdAt = meta.createdAt,
                        imageUris = t.imageUris.orEmpty(),
                        sendStatus = "sent"
                    )
                }
            }
            messages.clear()
            messages.addAll(finalMsgs)
            if (finalMsgs.isNotEmpty()) {
                LocalCacheStore.saveConversationMessages(meta.id, finalMsgs)
                runCatching { listState.scrollToItem(messages.lastIndex) }
            }
            sessionId = if (!meta.remoteSessionId.isNullOrBlank() && meta.remoteSessionId != "local-draft-session") {
                repo.ensureBackendDraftSessionForConversation(meta.remoteSessionId)
            } else {
                repo.openFreshRemoteSession()
            }
        }
    }

    BackHandler {
        if (celebratingStar != null) return@BackHandler
        if (drawerState.isOpen) {
            scope.launch { drawerState.close() }
            return@BackHandler
        }
        streamJob?.cancel()
        streaming = false
        runCatching { ttsEngine?.stop() }
        persistCurrentConversation()
        onBackKeepDraft()
    }

    fun speakIfEnabled(replyText: String) {
        if (!ttsEnabled || replyText.isBlank()) return
        val clean = replyText.replace(Regex("[#*`>\\[\\]]"), "").trim()
        if (clean.isNotEmpty() && ttsReady) {
            runCatching {
                ttsEngine?.speak(clean, TextToSpeech.QUEUE_FLUSH, null, "baize_tts_${System.currentTimeMillis()}")
            }
        }
    }

    fun sendOrRetry(
        text: String,
        attachedLocalUris: List<String> = emptyList(),
        triggerSource: String = "normal",
        existingFailedUserIndex: Int? = null
    ) {
        val clean = text.trim().ifBlank {
            if (attachedLocalUris.isNotEmpty()) {
                if (triggerSource == "hd_capture") "［镜头补拍］请帮我看看这张画面"
                else "发来 ${attachedLocalUris.size} 张图片，一起看看吧"
            } else ""
        }
        if (clean.isEmpty() || streaming) return

        val effectiveUris: List<String>
        val userIndex: Int
        if (existingFailedUserIndex != null && existingFailedUserIndex in messages.indices) {
            userIndex = existingFailedUserIndex
            effectiveUris = messages[userIndex].imageUris
            messages[userIndex] = messages[userIndex].copy(sendStatus = "sending")
        } else {
            effectiveUris = attachedLocalUris.take(3)
            messages.add(
                MessageUi(
                    id = UUID.randomUUID().toString(),
                    sessionId = currentConvId,
                    role = "user",
                    content = clean,
                    createdAt = repo.nowIso(),
                    imageUris = effectiveUris,
                    sendStatus = "sending"
                )
            )
            userIndex = messages.lastIndex
        }

        // 每发一条用户消息立即持久化会话标题（首条前 14 字）与历史列表
        persistCurrentConversation()

        val assistantId = UUID.randomUUID().toString()
        messages.add(
            MessageUi(
                id = assistantId,
                sessionId = currentConvId,
                role = "assistant",
                content = "",
                createdAt = repo.nowIso(),
                sendStatus = "sending"
            )
        )
        val aiIndex = messages.lastIndex
        streaming = true

        streamJob = scope.launch {
            if (messages.isNotEmpty()) runCatching { listState.animateScrollToItem(messages.lastIndex) }

            if (sessionId == "local-draft-session" && !TokenManager.get().isNullOrBlank()) {
                val existingRemote = conversations.firstOrNull { it.id == currentConvId }?.remoteSessionId
                sessionId = if (!existingRemote.isNullOrBlank()) {
                    repo.ensureBackendDraftSessionForConversation(existingRemote)
                } else {
                    repo.openFreshRemoteSession()
                }
            }

            // 先将本地附图上传至 /api/v1/uploads 获取远程 URL 列表
            val uploadedUrls = if (effectiveUris.isNotEmpty()) {
                effectiveUris.map { localStr ->
                    runCatching {
                        repo.uploadUriMedia(context, Uri.parse(localStr), "image")
                    }.getOrDefault(localStr)
                }
            } else {
                emptyList()
            }

            var offlineFailed = false
            repo.streamChatReply(
                sessionId = sessionId,
                userText = clean,
                uploadedImageUrls = uploadedUrls,
                triggerSource = triggerSource
            ).collect { chunk ->
                if (chunk.isOfflineQueued) {
                    offlineFailed = true
                    if (userIndex in messages.indices) {
                        messages[userIndex] = messages[userIndex].copy(sendStatus = "failed_offline")
                    }
                    if (aiIndex in messages.indices) {
                        messages.removeAt(aiIndex)
                    }
                    Toast.makeText(context, chunk.errorMessage ?: "当前离线，消息已暂存本地", Toast.LENGTH_SHORT).show()
                    return@collect
                }
                if (userIndex in messages.indices && messages[userIndex].sendStatus != "sent") {
                    messages[userIndex] = messages[userIndex].copy(sendStatus = "sent")
                }
                if (aiIndex in messages.indices) {
                    val old = messages[aiIndex]
                    val nextContent = when {
                        chunk.errorMessage != null && old.content.isBlank() -> chunk.errorMessage
                        else -> old.content + chunk.deltaText
                    }
                    messages[aiIndex] = old.copy(
                        id = chunk.assistantMessageId ?: old.id,
                        content = nextContent,
                        expression = chunk.expression,
                        actionCard = chunk.actionCard ?: old.actionCard,
                        isSafetyAlert = chunk.isSafetyAlert || old.isSafetyAlert,
                        sendStatus = when {
                            chunk.errorMessage != null -> "failed_stream"
                            chunk.done -> "sent"
                            else -> "sending"
                        }
                    )
                    if (chunk.done && !chunk.fiveToneCode.isNullOrBlank()) {
                        val rawCode = chunk.fiveToneCode.lowercase(Locale.ROOT)
                        when {
                            rawCode.contains("stop") || chunk.fiveToneCode.contains("停止") -> {
                                com.baize.app.core.util.FiveToneAudioEngine.stop()
                            }
                            else -> {
                                val mapped = when {
                                    rawCode.contains("gong") || chunk.fiveToneCode.contains("宫") -> "gong" to "宫音 · 秋湖月夜"
                                    rawCode.contains("shang") || chunk.fiveToneCode.contains("商") -> "shang" to "商音 · 空山新雨"
                                    rawCode.contains("jiao") || chunk.fiveToneCode.contains("角") -> "jiao" to "角音 · 清风竹林"
                                    rawCode.contains("zhi") || chunk.fiveToneCode.contains("徵") -> "zhi" to "徵音 · 暖阳晴川"
                                    else -> "yu" to "羽音 · 梅花三弄"
                                }
                                com.baize.app.core.util.FiveToneAudioEngine.start(mapped.first, mapped.second, "phone", 30)
                                Toast.makeText(context, "已开启五音伴眠：${mapped.second}", Toast.LENGTH_SHORT).show()
                            }
                        }
                    }
                    runCatching { listState.scrollToItem(messages.lastIndex) }
                }
            }
            if (!offlineFailed && aiIndex in messages.indices) {
                val finalMsg = messages[aiIndex]
                if (finalMsg.content.isBlank()) {
                    messages.removeAt(aiIndex)
                } else {
                    speakIfEnabled(finalMsg.content)
                }
            }
            streaming = false
            persistCurrentConversation()
        }
    }

    // 相册多选（最多补齐至 3 张）
    val pickImagesLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.PickMultipleVisualMedia(3)
    ) { uris ->
        if (uris.isNotEmpty()) {
            scope.launch {
                val slots = (3 - pendingImageUris.size).coerceAtLeast(0)
                val persisted = withContext(Dispatchers.IO) {
                    uris.take(slots).map { u -> persistChatImageUri(context, u) }
                }
                pendingImageUris.addAll(persisted)
                showImageSourceMenu = false
            }
        }
    }

    // 系统相机实拍回调（拍完直接进入待发缩略图栏）
    val takePictureLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.TakePicture()
    ) { ok ->
        val raw = tempCameraUri
        if (ok && raw != null) {
            scope.launch {
                val persisted = withContext(Dispatchers.IO) { persistChatImageUri(context, raw) }
                if (pendingImageUris.size < 3) {
                    pendingImageUris.add(persisted)
                }
                showImageSourceMenu = false
            }
        }
    }

    val cameraPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            val (_, uri) = MediaCaptureHelper.createTempMediaUri(context, "chat_cam", "jpg")
            tempCameraUri = uri
            runCatching { takePictureLauncher.launch(uri) }
                .onFailure { Toast.makeText(context, "当前设备暂无法调起系统相机", Toast.LENGTH_SHORT).show() }
        } else {
            Toast.makeText(context, "需要相机权限以拍摄画面", Toast.LENGTH_SHORT).show()
        }
    }

    fun launchCameraFor(mode: String) {
        cameraTargetMode = mode
        val hasPerm = ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
        if (hasPerm) {
            val (_, uri) = MediaCaptureHelper.createTempMediaUri(context, "chat_cam", "jpg")
            tempCameraUri = uri
            runCatching { takePictureLauncher.launch(uri) }
                .onFailure { Toast.makeText(context, "当前设备暂无法调起系统相机", Toast.LENGTH_SHORT).show() }
        } else {
            cameraPermissionLauncher.launch(Manifest.permission.CAMERA)
        }
    }

    // 系统语音识别面板（兼容全部真机与带语音服务的模拟器，无服务友好提示）
    val speechRecognizerLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.StartActivityForResult()
    ) { res ->
        if (res.resultCode == Activity.RESULT_OK) {
            val spoken = res.data?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)?.firstOrNull()
            if (!spoken.isNullOrBlank()) {
                input = if (input.isBlank()) spoken else "$input $spoken"
            }
        }
    }

    fun startSystemSpeechInput() {
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN")
            putExtra(RecognizerIntent.EXTRA_PROMPT, "请对白泽说出你的心里话…")
        }
        runCatching {
            speechRecognizerLauncher.launch(intent)
        }.onFailure {
            showVoiceFallbackDialog = true
        }
    }

    val micPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            startSystemSpeechInput()
        } else {
            Toast.makeText(context, "需要麦克风权限以开启语音转写输入", Toast.LENGTH_SHORT).show()
        }
    }

    LaunchedEffect(Unit) {
        val rawDrafts = LocalCacheStore.loadDraftMessages()
        val preset = rawDrafts.firstOrNull { it.role == "user_preset" }
        if (preset != null) {
            LocalCacheStore.saveConversationMessages(preset.sessionId, emptyList())
        }
        refreshConversationsList()

        val openMode = LocalCacheStore.consumePendingChatOpenMode()
        val mountedStar = continueStar.value

        if (openMode == "new" && mountedStar == null) {
            val freshId = "conv-${UUID.randomUUID().toString().take(8)}"
            currentConvId = freshId
            LocalCacheStore.setActiveConversationId(freshId)
            messages.clear()
            sessionId = repo.openFreshRemoteSession()
        } else if (mountedStar != null) {
            val starConv = conversations.firstOrNull { it.starId == mountedStar.id }
            if (starConv != null) {
                currentConvId = starConv.id
                LocalCacheStore.setActiveConversationId(starConv.id)
                val loaded = sanitizeConversationMessages(repo.loadMessagesForConversation(starConv), starConv.id)
                messages.clear()
                messages.addAll(loaded)
                sessionId = if (!starConv.remoteSessionId.isNullOrBlank() && starConv.remoteSessionId != "local-draft-session") {
                    repo.ensureBackendDraftSessionForConversation(starConv.remoteSessionId)
                } else {
                    repo.openFreshRemoteSession()
                }
            } else {
                val freshId = "conv-${UUID.randomUUID().toString().take(8)}"
                currentConvId = freshId
                LocalCacheStore.setActiveConversationId(freshId)
                messages.clear()
                val turns = mountedStar.transcript.orEmpty()
                if (turns.isNotEmpty()) {
                    messages.addAll(
                        turns.mapIndexed { idx, t ->
                            MessageUi(
                                id = "$freshId-star-$idx",
                                sessionId = freshId,
                                role = t.role,
                                content = t.text,
                                createdAt = mountedStar.createdAt,
                                imageUris = t.imageUris.orEmpty(),
                                sendStatus = "sent"
                            )
                        }
                    )
                }
                sessionId = repo.openFreshRemoteSession()
            }
        } else {
            // openMode == "resume"：恢复最近一次活跃会话
            val activeId = LocalCacheStore.getActiveConversationId()
            val target = conversations.firstOrNull { it.id == activeId } ?: conversations.firstOrNull()
            if (target != null) {
                currentConvId = target.id
                LocalCacheStore.setActiveConversationId(target.id)
                val loaded = sanitizeConversationMessages(repo.loadMessagesForConversation(target), target.id)
                messages.clear()
                messages.addAll(loaded)
                sessionId = if (!target.remoteSessionId.isNullOrBlank() && target.remoteSessionId != "local-draft-session") {
                    repo.ensureBackendDraftSessionForConversation(target.remoteSessionId)
                } else {
                    repo.openFreshRemoteSession()
                }
            } else {
                val freshId = "conv-${UUID.randomUUID().toString().take(8)}"
                currentConvId = freshId
                LocalCacheStore.setActiveConversationId(freshId)
                messages.clear()
                sessionId = repo.openFreshRemoteSession()
            }
        }

        if (messages.isNotEmpty()) {
            runCatching { listState.scrollToItem(messages.lastIndex) }
        }
        if (preset != null && preset.content.isNotBlank()) {
            sendOrRetry(preset.content)
        }
    }

    // 断网恢复后自动尝试补发最早一条未发草稿
    LaunchedEffect(Unit) {
        BaizeRealtimeClient.networkRestoredEvents.collect {
            if (!streaming) {
                val failedIdx = messages.indexOfFirst { it.role == "user" && it.sendStatus == "failed_offline" }
                if (failedIdx >= 0) {
                    val existingRemote = conversations.firstOrNull { it.id == currentConvId }?.remoteSessionId
                    sessionId = if (!existingRemote.isNullOrBlank()) {
                        repo.ensureBackendDraftSessionForConversation(existingRemote)
                    } else {
                        repo.openFreshRemoteSession()
                    }
                    sendOrRetry(
                        text = messages[failedIdx].content,
                        attachedLocalUris = messages[failedIdx].imageUris,
                        existingFailedUserIndex = failedIdx
                    )
                }
            }
        }
    }

    val hasUserTurns = messages.any { it.role == "user" }

    ModalNavigationDrawer(
        drawerState = drawerState,
        gesturesEnabled = celebratingStar == null,
        scrimColor = Color(0x42111827),
        drawerContent = {
            ConversationHistoryDrawerSheet(
                conversations = conversations,
                activeConvId = currentConvId,
                searchQuery = drawerSearchQuery,
                onSearchQueryChange = { drawerSearchQuery = it },
                isWatercolorMode = chatBgMode.value == "subtle_watercolor",
                onNewChat = {
                    scope.launch { drawerState.close() }
                    startNewConversation()
                },
                onSelectConversation = { meta ->
                    scope.launch { drawerState.close() }
                    switchToConversation(meta)
                },
                onRequestRename = { meta ->
                    renamingConvMeta = meta
                    renameInputText = meta.title
                },
                onRequestDelete = { meta ->
                    deletingConvMeta = meta
                }
            )
        }
    ) {
        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(MinimalChatPalette.CanvasWhite)
        ) {
            if (chatBgMode.value == "subtle_watercolor") {
                Image(
                    painter = painterResource(id = R.drawable.bg_lingjing),
                    contentDescription = null,
                    contentScale = ContentScale.Crop,
                    modifier = Modifier
                        .fillMaxSize()
                        .alpha(0.14f)
                )
            }

            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .statusBarsPadding()
                    .imePadding()
            ) {
                // 1. 极简防误触顶栏（最左仅放返回键 ← | 弹性留白彻底隔开 | 右侧仅留：中医 + 播报 + 凝星）
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(54.dp)
                        .padding(start = 8.dp, end = 6.dp)
                ) {
                    IconButton(
                        onClick = {
                            streamJob?.cancel()
                            streaming = false
                            runCatching { ttsEngine?.stop() }
                            persistCurrentConversation()
                            onBackKeepDraft()
                        },
                        modifier = Modifier.size(38.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.ArrowBack,
                            contentDescription = "返回伴聊",
                            tint = MinimalChatPalette.InkPrimary,
                            modifier = Modifier.size(21.dp)
                        )
                    }

                    Spacer(Modifier.weight(1f))

                    // 对话驱动「中医」极简无色胶囊入口
                    val hasDynamicTcm = tcmGuidanceList.isNotEmpty()
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .background(MinimalChatPalette.SoftCardCool)
                            .clickable { showTcmSheet = true }
                            .padding(horizontal = 10.dp, vertical = 5.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                text = "中医",
                                color = if (hasDynamicTcm) MinimalChatPalette.InkPrimary else MinimalChatPalette.InkSecondary,
                                fontFamily = FontFamily.SansSerif,
                                fontWeight = if (hasDynamicTcm) FontWeight.Medium else FontWeight.Normal,
                                fontSize = 12.5.sp,
                                maxLines = 1
                            )
                            if (hasDynamicTcm) {
                                Spacer(Modifier.width(4.dp))
                                Box(
                                    modifier = Modifier
                                        .size(4.5.dp)
                                        .clip(CircleShape)
                                        .background(MinimalChatPalette.InkPrimary.copy(alpha = 0.65f))
                                )
                            }
                        }
                    }

                    Spacer(Modifier.width(2.dp))

                    // 🔈 TTS 温柔语音播报开关
                    IconButton(
                        onClick = {
                            val next = !ttsEnabled
                            ttsEnabled = next
                            if (!next) {
                                runCatching { ttsEngine?.stop() }
                                Toast.makeText(context, "已关闭语音播报", Toast.LENGTH_SHORT).show()
                            } else {
                                Toast.makeText(context, "已开启语音播报", Toast.LENGTH_SHORT).show()
                                val lastAi = messages.lastOrNull { it.role == "assistant" && it.content.isNotBlank() }
                                if (lastAi != null && !streaming) {
                                    speakIfEnabled(lastAi.content)
                                }
                            }
                        },
                        modifier = Modifier.size(36.dp)
                    ) {
                        Icon(
                            imageVector = if (ttsEnabled) Icons.Default.VolumeUp else Icons.Default.VolumeOff,
                            contentDescription = if (ttsEnabled) "关闭播报" else "开启播报",
                            tint = if (ttsEnabled) MinimalChatPalette.HazeIndigo else MinimalChatPalette.InkMuted,
                            modifier = Modifier.size(19.dp)
                        )
                    }

                    TextButton(
                        onClick = { showCondenseConfirm = true },
                        enabled = hasUserTurns && !streaming && !condensing && celebratingStar == null,
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp)
                    ) {
                        Text(
                            text = if (condensing) "凝星中" else "凝星",
                            color = if (hasUserTurns && !streaming) MinimalChatPalette.HazeIndigo else MinimalChatPalette.InkMuted.copy(alpha = 0.45f),
                            fontFamily = FontFamily.SansSerif,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 13.5.sp,
                            maxLines = 1
                        )
                    }
                }

                Divider(color = MinimalChatPalette.Hairline, thickness = 0.6.dp)

                // 续谈话题单行提示条
                continueStar.value?.let { star ->
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .background(MinimalChatPalette.SoftCardCool)
                            .padding(horizontal = 16.dp, vertical = 8.dp)
                    ) {
                        Text(
                            text = "续谈话题 · ${star.title}",
                            color = MinimalChatPalette.HazeIndigo,
                            fontFamily = FontFamily.SansSerif,
                            fontSize = 12.5.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f)
                        )
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "取消挂载",
                            tint = MinimalChatPalette.InkMuted,
                            modifier = Modifier
                                .size(16.dp)
                                .clickable {
                                    LocalCacheStore.setActiveContinueStar(null)
                                    continueStar.value = null
                                }
                        )
                    }
                    Divider(color = MinimalChatPalette.Hairline, thickness = 0.5.dp)
                }

                // 2. 消息主画布 + 左侧边缘 28.dp 透明双击唤出侧栏热区（与左缘右滑抽屉 100% 兼容）
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth()
                ) {
                    if (messages.isEmpty()) {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .padding(horizontal = 16.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                                BaizeHeadAvatar(
                                    expression = latestExpr,
                                    size = 58.dp
                                )
                                Spacer(Modifier.height(14.dp))
                                Text(
                                    text = if (continueStar.value != null) "顺着「${continueStar.value!!.title}」聊聊吧" else "今天想聊些什么？",
                                    color = MinimalChatPalette.InkPrimary,
                                    fontFamily = FontFamily.SansSerif,
                                    fontWeight = FontWeight.Medium,
                                    fontSize = 19.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    text = "左缘右滑或双击查看历史 · 聊完可点「凝星」",
                                    color = MinimalChatPalette.InkMuted,
                                    fontFamily = FontFamily.SansSerif,
                                    fontSize = 12.sp,
                                    maxLines = 1,
                                    softWrap = false,
                                    overflow = TextOverflow.Ellipsis,
                                    textAlign = TextAlign.Center,
                                    modifier = Modifier.fillMaxWidth()
                                )
                            }
                        }
                    } else {
                        LazyColumn(
                            state = listState,
                            contentPadding = PaddingValues(horizontal = 18.dp, vertical = 18.dp),
                            verticalArrangement = Arrangement.spacedBy(20.dp),
                            modifier = Modifier.fillMaxSize()
                        ) {
                            itemsIndexed(messages, key = { _, m -> m.id }) { index, msg ->
                                if (msg.role == "user") {
                                    MinimalUserMessageItem(
                                        message = msg,
                                        onPreviewImage = { uriStr -> lightboxImageUri = uriStr },
                                        onRetry = {
                                            if (!streaming) {
                                                sendOrRetry(
                                                    text = msg.content,
                                                    attachedLocalUris = msg.imageUris,
                                                    existingFailedUserIndex = index
                                                )
                                            }
                                        }
                                    )
                                } else {
                                    MinimalAssistantMessageItem(
                                        message = msg,
                                        isStreamingThis = streaming && index == messages.lastIndex,
                                        onCopy = {
                                            clipboard.setText(AnnotatedString(msg.content))
                                            Toast.makeText(context, "已复制回复", Toast.LENGTH_SHORT).show()
                                        },
                                        onDial = { phoneNumber ->
                                            val intent = Intent(Intent.ACTION_DIAL, Uri.parse("tel:$phoneNumber"))
                                            runCatching { context.startActivity(intent) }
                                        },
                                        onActionFeedback = { card, nextResult ->
                                            val toggled = if (msg.feedbackState == nextResult) null else nextResult
                                            messages[index] = msg.copy(feedbackState = toggled)
                                            persistCurrentConversation()
                                            if (toggled != null) {
                                                scope.launch { repo.submitFeedback(card.id, toggled) }
                                            }
                                        }
                                    )
                                }
                            }
                        }
                    }

                    if (celebratingStar == null) {
                        Box(
                            modifier = Modifier
                                .align(Alignment.CenterStart)
                                .fillMaxHeight()
                                .width(28.dp)
                                .pointerInput(drawerState.isClosed) {
                                    detectTapGestures(
                                        onDoubleTap = {
                                            scope.launch { drawerState.open() }
                                        }
                                    )
                                }
                        )
                    }
                }

            // 3. 底部悬浮全模态输入区（含思考轻提示 + 待发图片预览条 + 极简传图与语音转写）
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .navigationBarsPadding()
                    .padding(start = 14.dp, end = 14.dp, top = 4.dp, bottom = 10.dp),
                horizontalAlignment = Alignment.CenterHorizontally
            ) {
                AnimatedVisibility(visible = streaming) {
                    Text(
                        text = "思考中…",
                        color = MinimalChatPalette.InkMuted,
                        fontFamily = FontFamily.SansSerif,
                        fontSize = 11.5.sp,
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(start = 6.dp, bottom = 6.dp)
                    )
                }
                // 待发图片缩略图预览条（1~3 张，无框轻量）
                AnimatedVisibility(visible = pendingImageUris.isNotEmpty()) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(bottom = 8.dp)
                            .clip(RoundedCornerShape(14.dp))
                            .background(MinimalChatPalette.QuietCardBg)
                            .horizontalScroll(rememberScrollState())
                            .padding(horizontal = 12.dp, vertical = 8.dp)
                    ) {
                        pendingImageUris.forEach { uriStr ->
                            Box(
                                modifier = Modifier
                                    .size(56.dp)
                                    .clip(RoundedCornerShape(10.dp))
                                    .clickable { lightboxImageUri = uriStr }
                            ) {
                                UriBitmapImage(
                                    uriString = uriStr,
                                    contentDescription = "待发附图",
                                    modifier = Modifier.fillMaxSize()
                                )
                                Box(
                                    modifier = Modifier
                                        .align(Alignment.TopEnd)
                                        .padding(3.dp)
                                        .size(17.dp)
                                        .clip(CircleShape)
                                        .background(Color(0xAD1F2329))
                                        .clickable { pendingImageUris.remove(uriStr) },
                                    contentAlignment = Alignment.Center
                                ) {
                                    Icon(
                                        imageVector = Icons.Default.Close,
                                        contentDescription = "移除图片",
                                        tint = Color.White,
                                        modifier = Modifier.size(10.dp)
                                    )
                                }
                            }
                        }
                        Text(
                            text = "已选 ${pendingImageUris.size}/3 张",
                            color = MinimalChatPalette.InkMuted,
                            fontFamily = FontFamily.SansSerif,
                            fontSize = 12.sp
                        )
                    }
                }

                Row(
                    verticalAlignment = Alignment.Bottom,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(24.dp))
                        .background(MinimalChatPalette.ComposerBg)
                        .padding(start = 14.dp, end = 7.dp, top = 6.dp, bottom = 6.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .defaultMinSize(minHeight = 36.dp)
                            .padding(vertical = 6.dp, horizontal = 2.dp),
                        contentAlignment = Alignment.CenterStart
                    ) {
                        if (input.isEmpty()) {
                            Text(
                                text = if (pendingImageUris.isNotEmpty()) "补充一句说明，或直接发送图片…" else "给白泽发消息",
                                color = MinimalChatPalette.InkMuted,
                                fontFamily = FontFamily.SansSerif,
                                fontSize = 15.sp
                            )
                        }
                        BasicTextField(
                            value = input,
                            onValueChange = { input = it },
                            maxLines = 5,
                            cursorBrush = SolidColor(MinimalChatPalette.AccentTeal),
                            textStyle = TextStyle(
                                color = MinimalChatPalette.InkPrimary,
                                fontFamily = FontFamily.SansSerif,
                                fontSize = 15.5.sp,
                                lineHeight = 23.sp
                            ),
                            modifier = Modifier.fillMaxWidth()
                        )
                    }

                    Spacer(Modifier.width(2.dp))

                    // 1~3 张传图按钮（点击弹出大厂极简「相机拍摄 / 从相册选择」底部双选面板）
                    IconButton(
                        onClick = { showImageSourceMenu = true },
                        modifier = Modifier.size(34.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.AddPhotoAlternate,
                            contentDescription = "添加图片",
                            tint = if (pendingImageUris.isNotEmpty() || showImageSourceMenu) MinimalChatPalette.AccentTeal else MinimalChatPalette.InkSecondary,
                            modifier = Modifier.size(20.dp)
                        )
                    }

                    // 真语音输入
                    IconButton(
                        onClick = {
                            val hasMic = ContextCompat.checkSelfPermission(
                                context,
                                Manifest.permission.RECORD_AUDIO
                            ) == PackageManager.PERMISSION_GRANTED
                            if (hasMic) {
                                startSystemSpeechInput()
                            } else {
                                micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                            }
                        },
                        modifier = Modifier.size(34.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.Mic,
                            contentDescription = "语音输入",
                            tint = MinimalChatPalette.InkSecondary,
                            modifier = Modifier.size(20.dp)
                        )
                    }

                    Spacer(Modifier.width(4.dp))

                    val canSend = (input.isNotBlank() || pendingImageUris.isNotEmpty()) && !streaming
                    Box(
                        modifier = Modifier
                            .size(36.dp)
                            .clip(CircleShape)
                            .background(
                                when {
                                    streaming -> MinimalChatPalette.SendDark
                                    canSend -> MinimalChatPalette.SendDark
                                    else -> MinimalChatPalette.SendDisabled
                                }
                            )
                            .clickable(enabled = streaming || canSend) {
                                if (streaming) {
                                    streamJob?.cancel()
                                    streaming = false
                                    persistCurrentConversation()
                                } else {
                                    val txt = input.trim()
                                    val imgs = pendingImageUris.toList()
                                    input = ""
                                    pendingImageUris.clear()
                                    showImageSourceMenu = false
                                    sendOrRetry(text = txt, attachedLocalUris = imgs, triggerSource = "normal")
                                }
                            },
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            imageVector = if (streaming) Icons.Default.Stop else Icons.Default.ArrowUpward,
                            contentDescription = if (streaming) "停止生成" else "发送",
                            tint = Color.White,
                            modifier = Modifier.size(18.dp)
                        )
                    }
                }
            }
            }

            // 6. 凝星飞星过渡动效（~650ms 金色星尘向中心汇聚闪烁）
            celebratingStar?.let { star ->
                CondenseStardustCelebrationOverlay(
                    star = star,
                    onAnimationFinished = {
                        val finished = star
                        celebratingStar = null
                        onCondenseSuccess(finished)
                    }
                )
            }
        }
    }

    // 对话驱动的「中医调养建议」三栏极简半屏弹层（动作推荐 / 饮品推荐 / 中医科普 + 👍有用/👎没用 反馈）
    if (showTcmSheet) {
        TcmGuidanceBottomSheet(
            items = tcmGuidanceList,
            waitingForReply = streaming,
            onDismiss = { showTcmSheet = false },
            onVote = { item, targetVote ->
                val nextVote = if (item.feedbackVote == targetVote) null else targetVote
                LocalCacheStore.setTcmFeedbackVote(item.id, nextVote)
                tcmVoteTick++
                scope.launch {
                    runCatching { repo.voteTcmGuidance(item, nextVote) }
                }
            },
            onOpenFiveTone = {
                showTcmSheet = false
                onOpenFiveToneSheet()
            },
            onOpenWellnessArticles = {
                showTcmSheet = false
                onOpenWellnessArticles()
            }
        )
    }

    // 大厂同款纯白圆角底部极简双选动作面板（仅「相机拍摄」与「从相册选择」）
    if (showImageSourceMenu) {
        Dialog(
            onDismissRequest = { showImageSourceMenu = false },
            properties = DialogProperties(usePlatformDefaultWidth = false)
        ) {
            Box(modifier = Modifier.fillMaxSize()) {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .background(Color(0x40111827))
                        .clickable { showImageSourceMenu = false }
                )

                Surface(
                    color = Color.White,
                    tonalElevation = 0.dp,
                    shape = RoundedCornerShape(topStart = 22.dp, topEnd = 22.dp),
                    modifier = Modifier
                        .align(Alignment.BottomCenter)
                        .fillMaxWidth()
                ) {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .navigationBarsPadding()
                            .padding(top = 8.dp, bottom = 6.dp)
                    ) {
                        Box(
                            modifier = Modifier
                                .align(Alignment.CenterHorizontally)
                                .width(32.dp)
                                .height(3.5.dp)
                                .clip(RoundedCornerShape(999.dp))
                                .background(Color(0xFFE5E8EE))
                        )

                        Spacer(Modifier.height(6.dp))

                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.Center,
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(54.dp)
                                .clickable {
                                    showImageSourceMenu = false
                                    if (pendingImageUris.size >= 3) {
                                        Toast.makeText(context, "单次最多附带 3 张图片", Toast.LENGTH_SHORT).show()
                                    } else {
                                        launchCameraFor("attach")
                                    }
                                }
                        ) {
                            Icon(
                                imageVector = Icons.Default.CameraAlt,
                                contentDescription = null,
                                tint = MinimalChatPalette.InkPrimary,
                                modifier = Modifier.size(19.dp)
                            )
                            Spacer(Modifier.width(9.dp))
                            Text(
                                text = "相机拍摄",
                                fontFamily = FontFamily.SansSerif,
                                fontSize = 15.5.sp,
                                color = MinimalChatPalette.InkPrimary
                            )
                        }

                        Divider(
                            color = MinimalChatPalette.Hairline,
                            thickness = 0.6.dp,
                            modifier = Modifier.padding(horizontal = 20.dp)
                        )

                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.Center,
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(54.dp)
                                .clickable {
                                    showImageSourceMenu = false
                                    if (pendingImageUris.size >= 3) {
                                        Toast.makeText(context, "单次最多附带 3 张图片", Toast.LENGTH_SHORT).show()
                                    } else {
                                        pickImagesLauncher.launch(
                                            PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)
                                        )
                                    }
                                }
                        ) {
                            Icon(
                                imageVector = Icons.Default.PhotoLibrary,
                                contentDescription = null,
                                tint = MinimalChatPalette.InkPrimary,
                                modifier = Modifier.size(19.dp)
                            )
                            Spacer(Modifier.width(9.dp))
                            Text(
                                text = "从相册选择",
                                fontFamily = FontFamily.SansSerif,
                                fontSize = 15.5.sp,
                                color = MinimalChatPalette.InkPrimary
                            )
                        }

                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(6.dp)
                                .background(MinimalChatPalette.ComposerBg)
                        )

                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(50.dp)
                                .clickable { showImageSourceMenu = false }
                        ) {
                            Text(
                                text = "取消",
                                fontFamily = FontFamily.SansSerif,
                                fontSize = 15.sp,
                                color = MinimalChatPalette.InkSecondary
                            )
                        }
                    }
                }
            }
        }
    }

    // 快捷语音短句面板
    if (showVoiceFallbackDialog) {
        AlertDialog(
            onDismissRequest = { showVoiceFallbackDialog = false },
            containerColor = Color.White,
            title = {
                Text("快捷语音输入", fontWeight = FontWeight.SemiBold, fontSize = 16.sp, color = MinimalChatPalette.InkPrimary)
            },
            text = {
                Column {
                    Text(
                        "当前设备未安装语音识别服务，可直接点击下方常用短句填入输入框：",
                        fontSize = 13.5.sp,
                        lineHeight = 20.sp,
                        color = MinimalChatPalette.InkSecondary
                    )
                    Spacer(Modifier.height(10.dp))
                    listOf(
                        "白泽，最近赶项目有点熬夜，肩膀发紧睡不踏实",
                        "今天顺利把核心模块调通了，特别有成就感！",
                        "午后有点犯困胸闷，有什么两分钟能做的小动作吗？"
                    ).forEach { phrase ->
                        Surface(
                            color = MinimalChatPalette.ComposerBg,
                            shape = RoundedCornerShape(10.dp),
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(vertical = 4.dp)
                                .clickable {
                                    input = phrase
                                    showVoiceFallbackDialog = false
                                }
                        ) {
                            Text(
                                text = "🎙️ 「$phrase」",
                                fontSize = 12.5.sp,
                                color = MinimalChatPalette.InkPrimary,
                                modifier = Modifier.padding(10.dp)
                            )
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = { showVoiceFallbackDialog = false }) {
                    Text("知道了", color = MinimalChatPalette.AccentTeal)
                }
            }
        )
    }

    // 大图全屏预览弹窗
    lightboxImageUri?.let { uriStr ->
        Dialog(
            onDismissRequest = { lightboxImageUri = null },
            properties = DialogProperties(usePlatformDefaultWidth = false)
        ) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(Color(0xE8101620))
                    .clickable { lightboxImageUri = null }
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
                    onClick = { lightboxImageUri = null },
                    modifier = Modifier
                        .align(Alignment.TopEnd)
                        .statusBarsPadding()
                        .clip(CircleShape)
                        .background(Color(0x55FFFFFF))
                ) {
                    Icon(Icons.Default.Close, contentDescription = "关闭大图", tint = Color.White)
                }
            }
        }
    }

    // 侧边栏会话重命名弹窗
    renamingConvMeta?.let { targetMeta ->
        AlertDialog(
            onDismissRequest = { renamingConvMeta = null },
            containerColor = Color.White,
            title = {
                Text(
                    text = "重命名对话",
                    fontFamily = FontFamily.SansSerif,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 16.5.sp,
                    color = MinimalChatPalette.InkPrimary
                )
            },
            text = {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(12.dp))
                        .background(MinimalChatPalette.SoftCardCool)
                        .padding(horizontal = 14.dp, vertical = 12.dp)
                ) {
                    if (renameInputText.isEmpty()) {
                        Text(
                            text = "输入新的会话标题…",
                            color = MinimalChatPalette.InkMuted,
                            fontSize = 14.sp
                        )
                    }
                    BasicTextField(
                        value = renameInputText,
                        onValueChange = { renameInputText = it.take(28) },
                        singleLine = true,
                        cursorBrush = SolidColor(MinimalChatPalette.HazeIndigo),
                        textStyle = TextStyle(
                            color = MinimalChatPalette.InkPrimary,
                            fontFamily = FontFamily.SansSerif,
                            fontSize = 14.5.sp
                        ),
                        modifier = Modifier.fillMaxWidth()
                    )
                }
            },
            dismissButton = {
                TextButton(onClick = { renamingConvMeta = null }) {
                    Text("取消", color = MinimalChatPalette.InkSecondary)
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        val nextTitle = renameInputText.trim()
                        if (nextTitle.isNotEmpty()) {
                            LocalCacheStore.renameConversation(targetMeta.id, nextTitle)
                            refreshConversationsList()
                        }
                        renamingConvMeta = null
                    },
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = MinimalChatPalette.HazeIndigo)
                ) {
                    Text("保存", color = Color.White)
                }
            }
        )
    }

    // 侧边栏删除会话确认弹窗
    deletingConvMeta?.let { targetMeta ->
        AlertDialog(
            onDismissRequest = { deletingConvMeta = null },
            containerColor = Color.White,
            title = {
                Text(
                    text = "删除这段对话？",
                    fontFamily = FontFamily.SansSerif,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 16.5.sp,
                    color = MinimalChatPalette.InkPrimary
                )
            },
            text = {
                Text(
                    text = "将从本地对话历史中移除「${targetMeta.title}」${if (targetMeta.isCondensed) "（已凝结在星野中的星辰不受影响）" else ""}。",
                    fontFamily = FontFamily.SansSerif,
                    fontSize = 13.5.sp,
                    lineHeight = 21.sp,
                    color = MinimalChatPalette.InkSecondary
                )
            },
            dismissButton = {
                TextButton(onClick = { deletingConvMeta = null }) {
                    Text("保留", color = MinimalChatPalette.InkSecondary)
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        val deletingCurrent = targetMeta.id == currentConvId
                        LocalCacheStore.deleteConversation(targetMeta.id)
                        refreshConversationsList()
                        deletingConvMeta = null
                        if (deletingCurrent) {
                            val freshId = "conv-${UUID.randomUUID().toString().take(8)}"
                            currentConvId = freshId
                            LocalCacheStore.setActiveConversationId(freshId)
                            messages.clear()
                            input = ""
                            pendingImageUris.clear()
                            scope.launch { sessionId = repo.openFreshRemoteSession() }
                        }
                    },
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = MinimalChatPalette.SafetyInk)
                ) {
                    Text("删除", color = Color.White)
                }
            }
        )
    }

    // 手动凝星二次确认弹窗
    if (showCondenseConfirm) {
        AlertDialog(
            onDismissRequest = { if (!condensing) showCondenseConfirm = false },
            containerColor = Color.White,
            titleContentColor = MinimalChatPalette.InkPrimary,
            textContentColor = MinimalChatPalette.InkSecondary,
            title = {
                Text(
                    text = "完成凝星",
                    fontFamily = FontFamily.SansSerif,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 17.sp
                )
            },
            text = {
                Text(
                    text = "本次对话将归档为一颗星辰存入星野，并保留在左侧历史对话中供随时回看或续聊。",
                    fontFamily = FontFamily.SansSerif,
                    fontSize = 14.sp,
                    lineHeight = 22.sp
                )
            },
            dismissButton = {
                TextButton(
                    onClick = { showCondenseConfirm = false },
                    enabled = !condensing
                ) {
                    Text("继续聊", color = MinimalChatPalette.InkSecondary)
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        condensing = true
                        runCatching { ttsEngine?.stop() }
                        scope.launch {
                            // 备份各历史会话消息以防 closeAndCondenseStar 内部 clearAllSync 误清多会话记录
                            val currentSnap = messages.toList()
                            val historyBackup = conversations.associate { c ->
                                c.id to LocalCacheStore.loadConversationMessages(c.id)
                            }
                            val star = repo.closeAndCondenseStar(sessionId, currentSnap)
                            historyBackup.forEach { (cid, list) ->
                                if (cid != currentConvId && list.isNotEmpty()) {
                                    LocalCacheStore.saveConversationMessages(cid, list)
                                }
                            }
                            persistCurrentConversation(isCondensedOverride = true, condensedStar = star)
                            LocalCacheStore.setActiveConversationId(null)
                            condensing = false
                            showCondenseConfirm = false
                            if (star != null && !star.starHost.isNullOrBlank() && star.summary.isNotBlank()) {
                                celebratingStar = star
                            } else {
                                Toast.makeText(context, "对话已保存", Toast.LENGTH_SHORT).show()
                                onBackKeepDraft()
                            }
                        }
                    },
                    enabled = !condensing,
                    shape = RoundedCornerShape(10.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = MinimalChatPalette.HazeIndigo)
                ) {
                    Text(if (condensing) "凝星中…" else "完成凝星", color = Color.White)
                }
            }
        )
    }
}

/**
 * 约 650ms 优雅金色星尘向中心汇聚闪烁庆祝过渡层
 */
@Composable
private fun CondenseStardustCelebrationOverlay(
    star: StarDto,
    onAnimationFinished: () -> Unit
) {
    val progress = remember { Animatable(0f) }
    val motes = remember {
        List(28) { idx ->
            val angle = (idx.toDouble() / 28.0) * 2.0 * PI + Random.nextDouble(-0.18, 0.18)
            val radiusFactor = 0.36f + Random.nextFloat() * 0.48f
            val sizeDp = 3.5f + Random.nextFloat() * 4.5f
            val isGold = idx % 3 != 0
            StardustMote(angle.toFloat(), radiusFactor, sizeDp, isGold)
        }
    }

    LaunchedEffect(star.id) {
        progress.animateTo(1f, animationSpec = tween(durationMillis = 660, easing = FastOutSlowInEasing))
        delay(60L)
        onAnimationFinished()
    }

    val p = progress.value

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xD90E1D2E).copy(alpha = (0.35f + p * 0.58f).coerceIn(0f, 0.92f))),
        contentAlignment = Alignment.Center
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val cx = size.width * 0.5f
            val cy = size.height * 0.46f
            val maxR = size.minDimension * 0.58f

            // 外围向中心旋转汇聚的金色与碧青星尘
            motes.forEach { mote ->
                val remain = (1f - p).coerceIn(0f, 1f)
                val swirlAngle = mote.angle + p * 1.45f
                val dist = maxR * mote.radiusFactor * remain
                val x = cx + cos(swirlAngle) * dist
                val y = cy + sin(swirlAngle) * dist
                val alpha = sin(p * PI).toFloat().coerceIn(0.18f, 1f)
                val dotColor = if (mote.isGold) MinimalChatPalette.GoldSpark else Color(0xFF7CE2F5)
                drawCircle(
                    color = dotColor.copy(alpha = alpha * 0.35f),
                    radius = mote.sizeDp.dp.toPx() * 1.8f,
                    center = Offset(x, y)
                )
                drawCircle(
                    color = dotColor.copy(alpha = alpha),
                    radius = mote.sizeDp.dp.toPx() * 0.72f,
                    center = Offset(x, y)
                )
            }

            // 中心凝星耀斑与十字星芒
            val coreScale = if (p < 0.7f) (p / 0.7f) else (1f + (p - 0.7f) * 0.9f)
            val coreRadius = 38.dp.toPx() * coreScale
            drawCircle(
                brush = Brush.radialGradient(
                    colors = listOf(
                        Color(0xFFFFF4D2).copy(alpha = (0.35f + p * 0.65f).coerceAtMost(1f)),
                        MinimalChatPalette.GoldSpark.copy(alpha = 0.48f * p),
                        Color.Transparent
                    ),
                    center = Offset(cx, cy),
                    radius = (coreRadius * 2.6f).coerceAtLeast(8f)
                ),
                radius = (coreRadius * 2.6f).coerceAtLeast(8f),
                center = Offset(cx, cy)
            )
            drawCelebrationStar(
                center = Offset(cx, cy),
                radius = (22.dp.toPx() * (0.45f + p * 0.85f)),
                color = Color(0xFFFFF8E6)
            )
        }

        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            modifier = Modifier.padding(top = 136.dp)
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(
                    imageVector = Icons.Default.AutoAwesome,
                    contentDescription = null,
                    tint = MinimalChatPalette.GoldSpark,
                    modifier = Modifier.size(18.dp)
                )
                Spacer(Modifier.width(6.dp))
                Text(
                    text = "已凝入${star.starHost ?: "心宿"}",
                    color = Color(0xFFFFF6DE),
                    fontFamily = FontFamily.Serif,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 16.sp,
                    letterSpacing = 0.10.em
                )
            }
            Spacer(Modifier.height(4.dp))
            Text(
                text = "「${star.title}」",
                color = Color(0xFFD6EAFA),
                fontFamily = FontFamily.Serif,
                fontSize = 13.sp
            )
        }
    }
}

private data class StardustMote(
    val angle: Float,
    val radiusFactor: Float,
    val sizeDp: Float,
    val isGold: Boolean
)

private fun DrawScope.drawCelebrationStar(center: Offset, radius: Float, color: Color) {
    val inner = radius * 0.24f
    val path = Path().apply {
        moveTo(center.x, center.y - radius)
        quadraticBezierTo(center.x + inner, center.y - inner, center.x + radius, center.y)
        quadraticBezierTo(center.x + inner, center.y + inner, center.x, center.y + radius)
        quadraticBezierTo(center.x - inner, center.y + inner, center.x - radius, center.y)
        quadraticBezierTo(center.x - inner, center.y - inner, center.x, center.y - radius)
        close()
    }
    drawPath(path, color = color)
}

@Composable
private fun MinimalUserMessageItem(
    message: MessageUi,
    onPreviewImage: (String) -> Unit,
    onRetry: () -> Unit
) {
    Column(
        modifier = Modifier.fillMaxWidth(),
        horizontalAlignment = Alignment.End
    ) {
        // 用户气泡上方渲染 1~3 张附图缩略图（点击放大预览）
        if (message.imageUris.isNotEmpty()) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.padding(bottom = 6.dp)
            ) {
                message.imageUris.take(3).forEach { uriStr ->
                    UriBitmapImage(
                        uriString = uriStr,
                        contentDescription = "用户发送的图片",
                        modifier = Modifier
                            .size(if (message.imageUris.size == 1) 136.dp else 88.dp)
                            .clip(RoundedCornerShape(14.dp))
                            .border(1.dp, MinimalChatPalette.ComposerBorder, RoundedCornerShape(14.dp))
                            .clickable { onPreviewImage(uriStr) }
                    )
                }
            }
        }

        Box(
            modifier = Modifier
                .widthIn(max = 292.dp)
                .clip(RoundedCornerShape(20.dp))
                .background(MinimalChatPalette.UserBubbleBg)
                .padding(horizontal = 16.dp, vertical = 11.dp)
        ) {
            Text(
                text = message.content,
                color = MinimalChatPalette.InkPrimary,
                fontFamily = FontFamily.SansSerif,
                fontSize = 15.5.sp,
                lineHeight = 24.sp
            )
        }
        if (message.sendStatus == "failed_offline") {
            Spacer(Modifier.height(5.dp))
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .clip(RoundedCornerShape(8.dp))
                    .clickable(onClick = onRetry)
                    .padding(horizontal = 6.dp, vertical = 2.dp)
            ) {
                Icon(
                    imageVector = Icons.Default.Refresh,
                    contentDescription = "重试",
                    tint = MinimalChatPalette.SafetyInk,
                    modifier = Modifier.size(13.dp)
                )
                Spacer(Modifier.width(4.dp))
                Text(
                    text = "离线未发送 · 点击重试",
                    color = MinimalChatPalette.SafetyInk,
                    fontFamily = FontFamily.SansSerif,
                    fontSize = 11.5.sp
                )
            }
        }
    }
}

@Composable
private fun MinimalAssistantMessageItem(
    message: MessageUi,
    isStreamingThis: Boolean,
    onCopy: () -> Unit,
    onDial: (String) -> Unit,
    onActionFeedback: (ActionCardDto, String) -> Unit
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .padding(end = 8.dp),
        horizontalAlignment = Alignment.Start
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            BaizeHeadAvatar(
                expression = message.expression,
                size = 34.dp
            )
            Spacer(Modifier.width(9.dp))
            Text(
                text = "白泽",
                color = MinimalChatPalette.InkSecondary,
                fontFamily = FontFamily.SansSerif,
                fontWeight = FontWeight.Medium,
                fontSize = 13.sp
            )
        }

        Spacer(Modifier.height(8.dp))

        if (message.isSafetyAlert) {
            Surface(
                color = MinimalChatPalette.SafetyBg,
                shape = RoundedCornerShape(14.dp),
                border = BorderStroke(1.dp, MinimalChatPalette.SafetyBorder),
                modifier = Modifier.fillMaxWidth()
            ) {
                Column(modifier = Modifier.padding(14.dp)) {
                    Text(
                        text = "安全关怀提示",
                        color = MinimalChatPalette.SafetyInk,
                        fontFamily = FontFamily.SansSerif,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 13.sp
                    )
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = message.content
                            .replace("（", " ")
                            .replace("）", "")
                            .replace("(", " ")
                            .replace(")", "")
                            .ifEmpty { "正在为你连接安全援助信息…" },
                        color = MinimalChatPalette.InkPrimary,
                        fontFamily = FontFamily.SansSerif,
                        fontSize = 15.sp,
                        lineHeight = 24.sp
                    )
                    Spacer(Modifier.height(12.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                        SafetyDialButton("12356 心理援助", "12356", onDial, Modifier.weight(1f))
                        SafetyDialButton("120 急诊急救", "120", onDial, Modifier.weight(1f))
                    }
                    Spacer(Modifier.height(8.dp))
                    SafetyDialButton(
                        label = "400-161-9995 24小时热线",
                        phone = "400-161-9995",
                        onDial = onDial,
                        modifier = Modifier.fillMaxWidth()
                    )
                }
            }
        } else {
            Text(
                text = if (message.content.isEmpty() && isStreamingThis) "正在思考…" else message.content,
                color = if (message.content.isEmpty() && isStreamingThis) MinimalChatPalette.InkMuted else MinimalChatPalette.InkPrimary,
                fontFamily = FontFamily.SansSerif,
                fontSize = 15.5.sp,
                lineHeight = 25.5.sp,
                letterSpacing = 0.01.em
            )

            AnimatedVisibility(visible = !isStreamingThis && message.content.isNotBlank(), enter = fadeIn(), exit = fadeOut()) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.padding(top = 6.dp)
                ) {
                    Icon(
                        imageVector = Icons.Default.ContentCopy,
                        contentDescription = "复制",
                        tint = MinimalChatPalette.InkMuted,
                        modifier = Modifier
                            .size(16.dp)
                            .clickable(onClick = onCopy)
                    )
                }
            }

            message.actionCard?.let { card ->
                Spacer(Modifier.height(10.dp))
                MinimalActionCard(
                    card = card,
                    selectedFeedback = message.feedbackState,
                    onFeedback = { result -> onActionFeedback(card, result) }
                )
            }
        }
    }
}

@Composable
private fun SafetyDialButton(
    label: String,
    phone: String,
    onDial: (String) -> Unit,
    modifier: Modifier = Modifier
) {
    Button(
        onClick = { onDial(phone) },
        shape = RoundedCornerShape(10.dp),
        colors = ButtonDefaults.buttonColors(containerColor = MinimalChatPalette.SafetyInk, contentColor = Color.White),
        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 8.dp),
        modifier = modifier.height(38.dp)
    ) {
        Icon(Icons.Default.Call, contentDescription = null, modifier = Modifier.size(14.dp))
        Spacer(Modifier.width(5.dp))
        Text(label, fontSize = 12.sp, fontFamily = FontFamily.SansSerif, maxLines = 1)
    }
}

/**
 * 气泡下方内嵌的极简无色无框小卡（纯素墨灰层级 + 小巧反馈字钮）
 */
@Composable
private fun MinimalActionCard(
    card: ActionCardDto,
    selectedFeedback: String?,
    onFeedback: (String) -> Unit
) {
    val normalizedVote = when (selectedFeedback) {
        "better", "up" -> "up"
        "skipped", "down" -> "down"
        else -> null
    }

    Box(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(14.dp))
            .background(MinimalChatPalette.SoftCardCool)
            .padding(horizontal = 14.dp, vertical = 12.dp)
    ) {
        Column {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    text = card.title.substringBefore("（").substringBefore("(").ifBlank { card.code },
                    color = MinimalChatPalette.InkPrimary,
                    fontFamily = FontFamily.SansSerif,
                    fontWeight = FontWeight.Medium,
                    fontSize = 14.sp,
                    modifier = Modifier.weight(1f)
                )
                Text(
                    text = card.duration ?: "2 分钟",
                    color = MinimalChatPalette.InkMuted,
                    fontFamily = FontFamily.SansSerif,
                    fontSize = 11.5.sp
                )
            }
            Spacer(Modifier.height(6.dp))
            Text(
                text = card.method,
                color = MinimalChatPalette.InkSecondary,
                fontFamily = FontFamily.SansSerif,
                fontSize = 13.sp,
                lineHeight = 20.5.sp
            )
            if (!card.contraindication.isNullOrBlank()) {
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "注意：${card.contraindication}",
                    color = MinimalChatPalette.InkMuted,
                    fontFamily = FontFamily.SansSerif,
                    fontSize = 11.sp
                )
            }
            if (!card.sourceRef.isNullOrBlank()) {
                Text(
                    text = "出处：${card.sourceRef}",
                    color = MinimalChatPalette.InkMuted,
                    fontFamily = FontFamily.SansSerif,
                    fontSize = 11.sp
                )
            }
            Spacer(Modifier.height(6.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End,
                verticalAlignment = Alignment.CenterVertically
            ) {
                TcmVoteButtonsRow(
                    currentVote = normalizedVote,
                    chipIdleBg = Color.Transparent,
                    onVoteUp = { onFeedback("better") },
                    onVoteDown = { onFeedback("skipped") }
                )
            }
        }
    }
}

/**
 * 1:1 对标 ChatGPT / Gemini / 豆包 / DeepSeek 的左侧隐藏滑出式历史对话边栏（292.dp 无框纯净质感）
 */
@Composable
private fun ConversationHistoryDrawerSheet(
    conversations: List<ChatConversationMetaDto>,
    activeConvId: String,
    searchQuery: String,
    onSearchQueryChange: (String) -> Unit,
    isWatercolorMode: Boolean,
    onNewChat: () -> Unit,
    onSelectConversation: (ChatConversationMetaDto) -> Unit,
    onRequestRename: (ChatConversationMetaDto) -> Unit,
    onRequestDelete: (ChatConversationMetaDto) -> Unit
) {
    val filtered = remember(conversations.toList(), searchQuery) {
        val q = searchQuery.trim()
        if (q.isEmpty()) {
            conversations.toList()
        } else {
            conversations.filter {
                it.title.contains(q, ignoreCase = true) ||
                    it.preview.contains(q, ignoreCase = true) ||
                    (it.starHost?.contains(q, ignoreCase = true) == true)
            }
        }
    }

    val referenceDayMs = remember(conversations.toList()) {
        val nowDay = startOfDayMillis(System.currentTimeMillis())
        val maxConvDay = conversations.maxOfOrNull { parseIsoDayMillis(it.updatedAt) ?: 0L } ?: 0L
        maxOf(nowDay, maxConvDay)
    }
    val todayDayMs = remember { startOfDayMillis(System.currentTimeMillis()) }

    val grouped = remember(filtered, referenceDayMs) {
        val map = linkedMapOf(
            "今天" to mutableListOf<ChatConversationMetaDto>(),
            "近 7 天" to mutableListOf<ChatConversationMetaDto>(),
            "更早" to mutableListOf<ChatConversationMetaDto>()
        )
        filtered.forEach { item ->
            val itemDay = parseIsoDayMillis(item.updatedAt)
            val bucket = when {
                itemDay != null && itemDay == todayDayMs -> "今天"
                itemDay != null && ((referenceDayMs - itemDay) / 86_400_000L) in 0L..7L -> {
                    if (todayDayMs == referenceDayMs && itemDay == referenceDayMs) "今天" else "近 7 天"
                }
                else -> "更早"
            }
            map[bucket]?.add(item)
        }
        map.filterValues { it.isNotEmpty() }
    }

    ModalDrawerSheet(
        drawerContainerColor = if (isWatercolorMode) Color(0xFCFAFBFD) else Color.White,
        drawerTonalElevation = 0.dp,
        drawerShape = RoundedCornerShape(topEnd = 22.dp, bottomEnd = 22.dp),
        modifier = Modifier
            .width(292.dp)
            .fillMaxHeight()
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .padding(start = 14.dp, end = 14.dp, top = 18.dp, bottom = 12.dp)
        ) {
            // + 开启新对话 醒目清雅胶囊按钮（顶部直入，留足舒适呼吸间距）
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(44.dp)
                    .clip(RoundedCornerShape(14.dp))
                    .background(MinimalChatPalette.HazeIndigoSoft)
                    .clickable(onClick = onNewChat)
                    .padding(horizontal = 14.dp),
                contentAlignment = Alignment.CenterStart
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        imageVector = Icons.Default.Add,
                        contentDescription = "开启新对话",
                        tint = MinimalChatPalette.HazeIndigo,
                        modifier = Modifier.size(19.dp)
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = "开启新对话",
                        color = MinimalChatPalette.HazeIndigo,
                        fontFamily = FontFamily.SansSerif,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 14.sp
                    )
                }
            }

            Spacer(Modifier.height(10.dp))

            // 无框极简搜索框
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(38.dp)
                    .clip(RoundedCornerShape(12.dp))
                    .background(MinimalChatPalette.SoftCardCool)
                    .padding(horizontal = 11.dp)
            ) {
                Icon(
                    imageVector = Icons.Default.Search,
                    contentDescription = null,
                    tint = MinimalChatPalette.InkMuted,
                    modifier = Modifier.size(16.dp)
                )
                Spacer(Modifier.width(7.dp))
                Box(
                    modifier = Modifier.weight(1f),
                    contentAlignment = Alignment.CenterStart
                ) {
                    if (searchQuery.isEmpty()) {
                        Text(
                            text = "搜索历史对话…",
                            color = MinimalChatPalette.InkMuted,
                            fontFamily = FontFamily.SansSerif,
                            fontSize = 13.sp
                        )
                    }
                    BasicTextField(
                        value = searchQuery,
                        onValueChange = onSearchQueryChange,
                        singleLine = true,
                        cursorBrush = SolidColor(MinimalChatPalette.HazeIndigo),
                        textStyle = TextStyle(
                            color = MinimalChatPalette.InkPrimary,
                            fontFamily = FontFamily.SansSerif,
                            fontSize = 13.sp
                        ),
                        modifier = Modifier.fillMaxWidth()
                    )
                }
                if (searchQuery.isNotEmpty()) {
                    Icon(
                        imageVector = Icons.Default.Close,
                        contentDescription = "清空搜索",
                        tint = MinimalChatPalette.InkMuted,
                        modifier = Modifier
                            .size(15.dp)
                            .clickable { onSearchQueryChange("") }
                    )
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
                    Text(
                        text = if (searchQuery.isBlank()) "暂无历史对话\n和白泽说的每一句话都会留在这里" else "未找到匹配的对话记录",
                        color = MinimalChatPalette.InkMuted,
                        fontFamily = FontFamily.SansSerif,
                        fontSize = 12.5.sp,
                        lineHeight = 20.sp,
                        textAlign = TextAlign.Center
                    )
                }
            } else {
                LazyColumn(
                    verticalArrangement = Arrangement.spacedBy(3.dp),
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth()
                ) {
                    grouped.forEach { (groupTitle, list) ->
                        item(key = "hdr-$groupTitle") {
                            Text(
                                text = groupTitle,
                                color = MinimalChatPalette.InkMuted,
                                fontFamily = FontFamily.SansSerif,
                                fontWeight = FontWeight.Medium,
                                fontSize = 11.5.sp,
                                modifier = Modifier.padding(start = 8.dp, top = 8.dp, bottom = 4.dp)
                            )
                        }
                        itemsIndexed(list, key = { _, item -> item.id }) { _, meta ->
                            val isSelected = meta.id == activeConvId
                            var menuExpanded by remember { mutableStateOf(false) }

                            Box(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clip(RoundedCornerShape(12.dp))
                                    .background(if (isSelected) MinimalChatPalette.DrawerSelectedBg else Color.Transparent)
                                    .clickable { onSelectConversation(meta) }
                                    .padding(start = 11.dp, end = 4.dp, top = 9.dp, bottom = 9.dp)
                            ) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Column(modifier = Modifier.weight(1f)) {
                                        Row(verticalAlignment = Alignment.CenterVertically) {
                                            Text(
                                                text = meta.title,
                                                color = if (isSelected) MinimalChatPalette.HazeIndigo else MinimalChatPalette.InkPrimary,
                                                fontFamily = FontFamily.SansSerif,
                                                fontWeight = if (isSelected) FontWeight.SemiBold else FontWeight.Normal,
                                                fontSize = 13.8.sp,
                                                maxLines = 1,
                                                overflow = TextOverflow.Ellipsis,
                                                modifier = Modifier.weight(1f, fill = false)
                                            )
                                            if (meta.isCondensed) {
                                                Spacer(Modifier.width(5.dp))
                                                Box(
                                                    modifier = Modifier
                                                        .clip(RoundedCornerShape(999.dp))
                                                        .background(MinimalChatPalette.WarmAmberSoft)
                                                        .padding(horizontal = 6.dp, vertical = 1.5.dp)
                                                ) {
                                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                                        Icon(
                                                            imageVector = Icons.Default.AutoAwesome,
                                                            contentDescription = "已凝星",
                                                            tint = MinimalChatPalette.WarmAmber,
                                                            modifier = Modifier.size(10.dp)
                                                        )
                                                        if (!meta.starHost.isNullOrBlank()) {
                                                            Spacer(Modifier.width(2.dp))
                                                            Text(
                                                                text = meta.starHost,
                                                                color = MinimalChatPalette.WarmAmber,
                                                                fontSize = 9.5.sp,
                                                                fontWeight = FontWeight.Medium,
                                                                maxLines = 1
                                                            )
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                        Spacer(Modifier.height(2.dp))
                                        Text(
                                            text = buildString {
                                                append(formatShortConvTime(meta.updatedAt))
                                                if (meta.preview.isNotBlank()) {
                                                    append(" · ")
                                                    append(meta.preview)
                                                }
                                            },
                                            color = MinimalChatPalette.InkMuted,
                                            fontFamily = FontFamily.SansSerif,
                                            fontSize = 11.2.sp,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis
                                        )
                                    }

                                    Box {
                                        IconButton(
                                            onClick = { menuExpanded = true },
                                            modifier = Modifier.size(28.dp)
                                        ) {
                                            Icon(
                                                imageVector = Icons.Default.MoreHoriz,
                                                contentDescription = "管理会话",
                                                tint = MinimalChatPalette.InkMuted,
                                                modifier = Modifier.size(16.dp)
                                            )
                                        }
                                        DropdownMenu(
                                            expanded = menuExpanded,
                                            onDismissRequest = { menuExpanded = false },
                                            modifier = Modifier.background(Color.White)
                                        ) {
                                            DropdownMenuItem(
                                                text = {
                                                    Text("重命名标题", fontSize = 13.sp, color = MinimalChatPalette.InkPrimary)
                                                },
                                                leadingIcon = {
                                                    Icon(
                                                        imageVector = Icons.Default.Edit,
                                                        contentDescription = null,
                                                        tint = MinimalChatPalette.HazeIndigo,
                                                        modifier = Modifier.size(16.dp)
                                                    )
                                                },
                                                onClick = {
                                                    menuExpanded = false
                                                    onRequestRename(meta)
                                                }
                                            )
                                            DropdownMenuItem(
                                                text = {
                                                    Text("删除会话", fontSize = 13.sp, color = MinimalChatPalette.SafetyInk)
                                                },
                                                leadingIcon = {
                                                    Icon(
                                                        imageVector = Icons.Default.DeleteOutline,
                                                        contentDescription = null,
                                                        tint = MinimalChatPalette.SafetyInk,
                                                        modifier = Modifier.size(16.dp)
                                                    )
                                                },
                                                onClick = {
                                                    menuExpanded = false
                                                    onRequestDelete(meta)
                                                }
                                            )
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

/**
 * 对话驱动的「中医建议」极简肃静半屏弹层：
 * 去除三分类配色、图标与繁复药丸框，采用纯白画布 + 轻细下划线文字分栏 + 极细分隔线排版。
 */
@Composable
private fun TcmGuidanceBottomSheet(
    items: List<TcmGuidanceItemDto>,
    waitingForReply: Boolean,
    onDismiss: () -> Unit,
    onVote: (TcmGuidanceItemDto, String) -> Unit,
    onOpenFiveTone: () -> Unit,
    onOpenWellnessArticles: () -> Unit
) {
    var tabOverride by remember { mutableStateOf<String?>(null) }
    val selectedTab = tabOverride ?: items.firstOrNull()?.tabCategory ?: "action"
    val tabs = remember {
        listOf(
            "action" to "调养动作",
            "drink" to "日常饮品",
            "lore" to "中医科普"
        )
    }
    val tabItems = remember(items, selectedTab) {
        items.filter { it.tabCategory == selectedTab }
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(modifier = Modifier.fillMaxSize()) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(Color(0x40111827))
                    .clickable(onClick = onDismiss)
            )

            Surface(
                color = Color.White,
                tonalElevation = 0.dp,
                shape = RoundedCornerShape(topStart = 22.dp, topEnd = 22.dp),
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .fillMaxWidth()
                    .heightIn(min = 280.dp, max = 560.dp)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .navigationBarsPadding()
                        .padding(horizontal = 22.dp, vertical = 14.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .align(Alignment.CenterHorizontally)
                            .width(32.dp)
                            .height(3.5.dp)
                            .clip(RoundedCornerShape(999.dp))
                            .background(Color(0xFFE5E8EE))
                    )

                    Spacer(Modifier.height(14.dp))

                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Text(
                            text = "中医建议",
                            color = MinimalChatPalette.InkPrimary,
                            fontFamily = FontFamily.SansSerif,
                            fontWeight = FontWeight.Medium,
                            fontSize = 16.sp,
                            modifier = Modifier.weight(1f)
                        )
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "关闭",
                            tint = MinimalChatPalette.InkMuted,
                            modifier = Modifier
                                .size(18.dp)
                                .clickable(onClick = onDismiss)
                        )
                    }

                    Spacer(Modifier.height(14.dp))

                    run {
                        Row(
                            horizontalArrangement = Arrangement.spacedBy(24.dp),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            tabs.forEach { (tabKey, tabLabel) ->
                                val selected = selectedTab == tabKey
                                Column(
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    modifier = Modifier
                                        .clickable { tabOverride = tabKey }
                                        .padding(vertical = 4.dp)
                                ) {
                                    Text(
                                        text = tabLabel,
                                        color = if (selected) MinimalChatPalette.InkPrimary else MinimalChatPalette.InkMuted,
                                        fontFamily = FontFamily.SansSerif,
                                        fontWeight = if (selected) FontWeight.Medium else FontWeight.Normal,
                                        fontSize = 13.5.sp,
                                        maxLines = 1
                                    )
                                    Spacer(Modifier.height(6.dp))
                                    Box(
                                        modifier = Modifier
                                            .width(18.dp)
                                            .height(1.6.dp)
                                            .background(if (selected) MinimalChatPalette.InkPrimary else Color.Transparent)
                                    )
                                }
                            }
                        }
                        Divider(color = MinimalChatPalette.Hairline, thickness = 0.6.dp)

                        if (tabItems.isEmpty()) {
                            Text(
                                text = if (waitingForReply) "白泽正在回复…" else "这轮回复暂未提到这类内容",
                                color = MinimalChatPalette.InkMuted,
                                fontSize = 13.sp,
                                textAlign = TextAlign.Center,
                                modifier = Modifier.fillMaxWidth().padding(vertical = 26.dp)
                            )
                        }
                        LazyColumn(
                            contentPadding = PaddingValues(top = 4.dp, bottom = 8.dp),
                            modifier = Modifier
                                .fillMaxWidth()
                                .weight(1f, fill = false)
                        ) {
                            itemsIndexed(tabItems, key = { _, it -> it.id }) { idx, item ->
                                TcmGuidanceCard(
                                    item = item,
                                    onVoteUp = { onVote(item, "up") },
                                    onVoteDown = { onVote(item, "down") },
                                    onOpenFiveTone = onOpenFiveTone,
                                    onOpenWellnessArticles = onOpenWellnessArticles
                                )
                                if (idx < tabItems.lastIndex) {
                                    Divider(color = MinimalChatPalette.Hairline, thickness = 0.6.dp)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun TcmGuidanceCard(
    item: TcmGuidanceItemDto,
    onVoteUp: () -> Unit,
    onVoteDown: () -> Unit,
    onOpenFiveTone: () -> Unit,
    onOpenWellnessArticles: () -> Unit
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 14.dp)
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = item.title,
                color = MinimalChatPalette.InkPrimary,
                fontFamily = FontFamily.SansSerif,
                fontWeight = FontWeight.Medium,
                fontSize = 14.5.sp,
                modifier = Modifier.weight(1f)
            )
            if (item.tagText.isNotBlank()) {
                Spacer(Modifier.width(8.dp))
                Text(
                    text = item.tagText,
                    color = MinimalChatPalette.InkMuted,
                    fontFamily = FontFamily.SansSerif,
                    fontSize = 11.5.sp,
                    maxLines = 1
                )
            }
        }

        Spacer(Modifier.height(6.dp))

        Text(
            text = item.body,
            color = MinimalChatPalette.InkSecondary,
            fontFamily = FontFamily.SansSerif,
            fontSize = 13.5.sp,
            lineHeight = 21.5.sp
        )

        if (!item.noteText.isNullOrBlank()) {
            Spacer(Modifier.height(5.dp))
            Text(
                text = item.noteText,
                color = MinimalChatPalette.InkMuted,
                fontFamily = FontFamily.SansSerif,
                fontSize = 11.5.sp,
                lineHeight = 18.sp
            )
        }

        Spacer(Modifier.height(8.dp))

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                if (item.hasFiveToneEntry) {
                    Text(
                        text = "五音伴眠 ›",
                        color = MinimalChatPalette.InkSecondary,
                        fontFamily = FontFamily.SansSerif,
                        fontSize = 12.sp,
                        modifier = Modifier.clickable(onClick = onOpenFiveTone)
                    )
                }
                if (item.hasWellnessArticleEntry) {
                    Text(
                        text = "养生资讯 ›",
                        color = MinimalChatPalette.InkSecondary,
                        fontFamily = FontFamily.SansSerif,
                        fontSize = 12.sp,
                        modifier = Modifier.clickable(onClick = onOpenWellnessArticles)
                    )
                }
            }

            TcmVoteButtonsRow(
                currentVote = item.feedbackVote,
                chipIdleBg = Color.Transparent,
                onVoteUp = onVoteUp,
                onVoteDown = onVoteDown
            )
        }
    }
}

@Composable
private fun TcmVoteButtonsRow(
    currentVote: String?,
    chipIdleBg: Color,
    onVoteUp: () -> Unit,
    onVoteDown: () -> Unit
) {
    val isUp = currentVote == "up"
    val isDown = currentVote == "down"

    Row(
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Box(
            modifier = Modifier
                .size(28.dp)
                .clip(CircleShape)
                .background(if (isUp) Color(0xFFEEF2F6) else chipIdleBg)
                .clickable(onClick = onVoteUp),
            contentAlignment = Alignment.Center
        ) {
            TcmThumbVectorIcon(
                isUp = true,
                active = isUp,
                tint = if (isUp) Color(0xFF1F2329) else Color(0xFF8A94A3),
                size = 15.dp
            )
        }

        Box(
            modifier = Modifier
                .size(28.dp)
                .clip(CircleShape)
                .background(if (isDown) Color(0xFFEEF2F6) else chipIdleBg)
                .clickable(onClick = onVoteDown),
            contentAlignment = Alignment.Center
        ) {
            TcmThumbVectorIcon(
                isUp = false,
                active = isDown,
                tint = if (isDown) Color(0xFF1F2329) else Color(0xFF8A94A3),
                size = 15.dp
            )
        }
    }
}

/**
 * 中医三栏专属可爱矢量小图标：
 * - "action"：轻柔指腹与脉冲穴位点
 * - "drink"：冒着袅袅热气的圆润小茶盏
 * - "lore"：展开的古典竹帛小卷轴
 */
@Composable
private fun TcmCategoryVectorIcon(
    category: String,
    tint: Color,
    size: Dp = 18.dp
) {
    Canvas(modifier = Modifier.size(size)) {
        val w = this.size.width
        val h = this.size.height
        val sw = (w * 0.095f).coerceAtLeast(1.5f)
        val stroke = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)

        when (category) {
            "action" -> {
                // 穴位同心波纹 + 圆润小指尖轻点
                val cx = w * 0.56f
                val cy = h * 0.34f
                drawCircle(color = tint, radius = w * 0.09f, center = Offset(cx, cy))
                drawArc(
                    color = tint.copy(alpha = 0.72f),
                    startAngle = 195f,
                    sweepAngle = 150f,
                    useCenter = false,
                    topLeft = Offset(cx - w * 0.24f, cy - h * 0.22f),
                    size = Size(w * 0.48f, h * 0.44f),
                    style = stroke
                )
                val fingerPath = Path().apply {
                    moveTo(w * 0.22f, h * 0.84f)
                    quadraticBezierTo(w * 0.28f, h * 0.52f, w * 0.46f, h * 0.46f)
                    quadraticBezierTo(w * 0.58f, h * 0.44f, w * 0.60f, h * 0.57f)
                    quadraticBezierTo(w * 0.62f, h * 0.74f, w * 0.76f, h * 0.84f)
                }
                drawPath(fingerPath, color = tint, style = stroke)
            }
            "drink" -> {
                // 两缕袅袅热气
                val steam1 = Path().apply {
                    moveTo(w * 0.37f, h * 0.34f)
                    quadraticBezierTo(w * 0.31f, h * 0.23f, w * 0.39f, h * 0.13f)
                }
                val steam2 = Path().apply {
                    moveTo(w * 0.57f, h * 0.34f)
                    quadraticBezierTo(w * 0.51f, h * 0.23f, w * 0.59f, h * 0.13f)
                }
                drawPath(steam1, color = tint.copy(alpha = 0.85f), style = stroke)
                drawPath(steam2, color = tint.copy(alpha = 0.85f), style = stroke)

                // 圆润茶盏杯身 + 小杯耳 + 杯托
                val cupPath = Path().apply {
                    moveTo(w * 0.20f, h * 0.44f)
                    lineTo(w * 0.72f, h * 0.44f)
                    quadraticBezierTo(w * 0.70f, h * 0.78f, w * 0.46f, h * 0.78f)
                    quadraticBezierTo(w * 0.22f, h * 0.78f, w * 0.20f, h * 0.44f)
                    close()
                }
                drawPath(cupPath, color = tint, style = stroke)
                drawArc(
                    color = tint,
                    startAngle = -65f,
                    sweepAngle = 135f,
                    useCenter = false,
                    topLeft = Offset(w * 0.64f, h * 0.47f),
                    size = Size(w * 0.20f, h * 0.22f),
                    style = stroke
                )
                drawLine(
                    color = tint,
                    start = Offset(w * 0.24f, h * 0.87f),
                    end = Offset(w * 0.68f, h * 0.87f),
                    strokeWidth = sw,
                    cap = StrokeCap.Round
                )
            }
            else -> {
                // 古籍小卷轴（上下卷轴杆 + 展开书页 + 两行墨字）
                drawRoundRect(
                    color = tint,
                    topLeft = Offset(w * 0.14f, h * 0.16f),
                    size = Size(w * 0.72f, h * 0.13f),
                    cornerRadius = CornerRadius(w * 0.07f, w * 0.07f),
                    style = stroke
                )
                drawRoundRect(
                    color = tint,
                    topLeft = Offset(w * 0.14f, h * 0.71f),
                    size = Size(w * 0.72f, h * 0.13f),
                    cornerRadius = CornerRadius(w * 0.07f, w * 0.07f),
                    style = stroke
                )
                drawLine(tint, Offset(w * 0.22f, h * 0.29f), Offset(w * 0.22f, h * 0.71f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.78f, h * 0.29f), Offset(w * 0.78f, h * 0.71f), sw, StrokeCap.Round)
                drawLine(tint.copy(alpha = 0.85f), Offset(w * 0.34f, h * 0.44f), Offset(w * 0.66f, h * 0.44f), sw * 0.9f, StrokeCap.Round)
                drawLine(tint.copy(alpha = 0.85f), Offset(w * 0.34f, h * 0.57f), Offset(w * 0.58f, h * 0.57f), sw * 0.9f, StrokeCap.Round)
            }
        }
    }
}

/**
 * 小巧可爱的圆润点赞/点踩拇指矢量图标（支持描边与点亮填充态）
 */
@Composable
private fun TcmThumbVectorIcon(
    isUp: Boolean,
    active: Boolean,
    tint: Color,
    size: Dp = 13.dp
) {
    Canvas(modifier = Modifier.size(size)) {
        val w = this.size.width
        val h = this.size.height
        val sw = (w * 0.11f).coerceAtLeast(1.3f)
        val stroke = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)

        val thumbPath = Path().apply {
            if (isUp) {
                moveTo(w * 0.34f, h * 0.46f)
                lineTo(w * 0.49f, h * 0.16f)
                quadraticBezierTo(w * 0.61f, h * 0.14f, w * 0.60f, h * 0.30f)
                lineTo(w * 0.57f, h * 0.44f)
                lineTo(w * 0.82f, h * 0.44f)
                quadraticBezierTo(w * 0.90f, h * 0.46f, w * 0.87f, h * 0.58f)
                lineTo(w * 0.79f, h * 0.82f)
                quadraticBezierTo(w * 0.76f, h * 0.88f, w * 0.66f, h * 0.88f)
                lineTo(w * 0.34f, h * 0.88f)
                close()
            } else {
                moveTo(w * 0.34f, h * 0.54f)
                lineTo(w * 0.49f, h * 0.84f)
                quadraticBezierTo(w * 0.61f, h * 0.86f, w * 0.60f, h * 0.70f)
                lineTo(w * 0.57f, h * 0.56f)
                lineTo(w * 0.82f, h * 0.56f)
                quadraticBezierTo(w * 0.90f, h * 0.54f, w * 0.87f, h * 0.42f)
                lineTo(w * 0.79f, h * 0.18f)
                quadraticBezierTo(w * 0.76f, h * 0.12f, w * 0.66f, h * 0.12f)
                lineTo(w * 0.34f, h * 0.12f)
                close()
            }
        }

        val cuffTop = if (isUp) h * 0.46f else h * 0.12f
        if (active) {
            drawPath(thumbPath, color = tint.copy(alpha = 0.22f))
            drawRoundRect(
                color = tint.copy(alpha = 0.22f),
                topLeft = Offset(w * 0.13f, cuffTop),
                size = Size(w * 0.17f, h * 0.42f),
                cornerRadius = CornerRadius(w * 0.05f, w * 0.05f)
            )
        }
        drawPath(thumbPath, color = tint, style = stroke)

        drawRoundRect(
            color = tint,
            topLeft = Offset(w * 0.13f, cuffTop),
            size = Size(w * 0.17f, h * 0.42f),
            cornerRadius = CornerRadius(w * 0.05f, w * 0.05f),
            style = stroke
        )
    }
}

private fun startOfDayMillis(epochMs: Long): Long {
    val cal = Calendar.getInstance().apply {
        timeInMillis = epochMs
        set(Calendar.HOUR_OF_DAY, 0)
        set(Calendar.MINUTE, 0)
        set(Calendar.SECOND, 0)
        set(Calendar.MILLISECOND, 0)
    }
    return cal.timeInMillis
}

private fun parseIsoDayMillis(iso: String): Long? {
    val dayPart = iso.take(10)
    if (dayPart.length < 10) return null
    return runCatching {
        val sdf = SimpleDateFormat("yyyy-MM-dd", Locale.CHINA)
        val parsed: Date = sdf.parse(dayPart) ?: return null
        startOfDayMillis(parsed.time)
    }.getOrNull()
}

private fun formatShortConvTime(iso: String): String {
    if (iso.length >= 16 && iso.contains("T")) {
        val datePart = iso.substring(5, 10)
        val timePart = iso.substring(11, 16)
        val todayStr = SimpleDateFormat("MM-dd", Locale.CHINA).format(Date())
        return if (datePart == todayStr) timePart else datePart
    }
    return iso.take(10)
}

private fun persistChatImageUri(context: Context, sourceUri: Uri): String {
    return runCatching {
        val dir = File(context.filesDir, "persisted_media").apply { mkdirs() }
        val dest = File(dir, "chat_img_${System.currentTimeMillis()}_${UUID.randomUUID().toString().take(4)}.jpg")
        context.contentResolver.openInputStream(sourceUri)?.use { input ->
            FileOutputStream(dest).use { output -> input.copyTo(output) }
        }
        if (dest.exists() && dest.length() > 0L) {
            FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", dest).toString()
        } else {
            sourceUri.toString()
        }
    }.getOrElse { sourceUri.toString() }
}
