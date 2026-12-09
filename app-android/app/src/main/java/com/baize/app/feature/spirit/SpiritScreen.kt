@file:OptIn(ExperimentalMaterial3Api::class, ExperimentalFoundationApi::class)
package com.baize.app.feature.spirit

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.hardware.Sensor
import android.hardware.SensorManager
import android.net.Uri
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import com.baize.app.ui.components.BaizeGlassAlertDialog
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.snapping.rememberSnapFlingBehavior
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.AddPhotoAlternate
import androidx.compose.material.icons.filled.ArrowUpward
import androidx.compose.material.icons.filled.AutoAwesome
import androidx.compose.material.icons.filled.Call
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.OpenInFull
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.VolumeOff
import androidx.compose.material.icons.filled.VolumeUp
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.zIndex
import androidx.core.content.ContextCompat
import kotlin.math.abs
import kotlin.math.roundToInt
import com.baize.app.core.audio.BaizeTtsManager
import com.baize.app.core.audio.BaizeVoiceInputSheet
import com.baize.app.core.audio.BaizeVoiceTimbreSheet
import com.baize.app.core.audio.resolveVoiceOption
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.BaizeRealtimeClient
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.core.util.FiveToneAudioEngine
import com.baize.app.core.util.ShakeDetector
import com.baize.app.core.util.SolarTermCalculator
import com.baize.app.data.model.BreathingRecordDto
import com.baize.app.data.model.ChatConversationMetaDto
import com.baize.app.data.model.DailyLotDto
import com.baize.app.data.model.MessageUi
import com.baize.app.data.model.StarDto
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.ui.components.*
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.UUID

/**
 * 3.3 / 3.4 版面一：【伴聊】（五栏之首 · 极简清爽单屏舞台 + 小艺式渐进内联轻聊）：
 * - 左上角采用 Apple 人文流体质感展示动态问候「你好，某某」，搭配真实节气与设备微环境状态行；
 * - 底部内置真实可交互对话胶囊（麦克风语音转字 + 实时输入 + 发送），点击输入自动上移舞台展开流式轻聊；
 * - 对话完成至少一轮后温柔浮现「进入正式对话舱深聊」提示卡，无损交接当前会话与后端草稿 Session；
 * - 注册加速度计 ShakeDetector 支持晃动手机抽取同日锁定的真实白泽灵签；
 * - 接入 FiveToneAudioEngine 真五音合成伴眠倒计时与精确 4-7-8 正念共呼吸记录。
 */
@Composable
fun SpiritScreen(
    modifier: Modifier = Modifier,
    condensedToastStar: StarDto? = null,
    onDismissCondensedToast: () -> Unit = {},
    onOpenChat: () -> Unit = {},
    onResumeLatestChat: () -> Unit = onOpenChat,
    onOpenDiary: () -> Unit = {},
    onNavigateToLingjingDevices: () -> Unit = {},
    onStarCondensedToStarfield: (String) -> Unit = {},
    onInlineCondensed: (StarDto) -> Unit = {},
    onInlineChatActiveChanged: (Boolean) -> Unit = {}
) {
    val context = LocalContext.current
    val clipboard = LocalClipboardManager.current
    val focusManager = LocalFocusManager.current
    val density = LocalDensity.current
    val scope = rememberCoroutineScope()
    val repo = remember { ConversationRepository() }

    var baizeExpression by remember { mutableStateOf("calm") }
    var pokeBubble by remember { mutableStateOf<String?>(null) }
    var lastTouchZone by remember { mutableStateOf<String?>(null) }
    var autoStrokeSeq by remember { mutableIntStateOf(0) }
    var showBreathingModal by remember { mutableStateOf(false) }
    var showDailyLotModal by remember { mutableStateOf(false) }
    var showFiveToneModal by remember { mutableStateOf(false) }

    // 首页小艺式渐进内联轻聊 + 白泽灵音状态
    var inlineInput by remember { mutableStateOf("") }
    var inputFocused by remember { mutableStateOf(false) }
    val inlineMessages = remember { mutableStateListOf<MessageUi>() }
    var inlineConvId by remember { mutableStateOf<String?>(null) }
    var inlineRemoteSessionId by remember { mutableStateOf("local-draft-session") }
    var inlineStreaming by remember { mutableStateOf(false) }
    var inlineCondensing by remember { mutableStateOf(false) }
    var inlineStreamJob by remember { mutableStateOf<Job?>(null) }
    val inlineListState = rememberLazyListState()

    var showVoiceInputSheet by remember { mutableStateOf(false) }
    var showVoiceTimbreSheet by remember { mutableStateOf(false) }
    val ttsEnabled by TokenManager.ttsEnabledFlow.collectAsState()
    val voiceId by TokenManager.voiceIdFlow.collectAsState()
    val isSpeaking by BaizeTtsManager.isSpeaking.collectAsState()
    val speakingMsgId by BaizeTtsManager.speakingMessageId.collectAsState()

    val imeVisible = WindowInsets.ime.getBottom(density) > 0
    val inlineModeActive = inlineMessages.isNotEmpty() || inputFocused || imeVisible
    val completedTurns = inlineMessages.count {
        it.role == "assistant" && it.sendStatus == "sent" && it.content.isNotBlank()
    }

    LaunchedEffect(inlineModeActive) {
        onInlineChatActiveChanged(inlineModeActive)
    }

    DisposableEffect(Unit) {
        onDispose {
            inlineStreamJob?.cancel()
            BaizeTtsManager.stop()
            onInlineChatActiveChanged(false)
        }
    }

    var config by remember { mutableStateOf(LocalCacheStore.loadConfig()) }
    var devices by remember { mutableStateOf(LocalCacheStore.loadDevices()) }
    var diaryCount by remember { mutableIntStateOf(0) }

    val nickname by TokenManager.nicknameFlow.collectAsState()
    val rawNickname = nickname
    val displayNickname = if (rawNickname.isNullOrBlank()) {
        TokenManager.nickname().ifBlank { "旅人" }
    } else {
        rawNickname.toString().trim()
    }

    val appleGreetingFontFamily = remember {
        FontFamily(Typeface.create("sans-serif-medium", Typeface.NORMAL))
    }
    val greetingBrush = remember {
        Brush.linearGradient(
            colors = listOf(
                Color(0xFF1A3340),
                Color(0xFF235264),
                Color(0xFF2B6F82)
            )
        )
    }

    val telemetry by BaizeRealtimeClient.deviceTelemetry.collectAsState()
    val audioState by FiveToneAudioEngine.state.collectAsState()

    fun persistInlineConversation(star: StarDto? = null) {
        val convId = inlineConvId ?: return
        val validMsgs = inlineMessages.filter {
            (it.role == "user" || it.role == "assistant") && it.content.isNotBlank()
        }
        if (validMsgs.isEmpty()) return

        val existing = LocalCacheStore.loadConversations().firstOrNull { it.id == convId }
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
            id = convId,
            remoteSessionId = inlineRemoteSessionId.takeIf { it.isNotBlank() && it != "local-draft-session" }
                ?: existing?.remoteSessionId,
            title = resolvedTitle,
            preview = previewText,
            createdAt = existing?.createdAt ?: validMsgs.first().createdAt.ifBlank { now },
            updatedAt = now,
            isCondensed = star != null || existing?.isCondensed == true,
            starId = star?.id ?: existing?.starId,
            starHost = star?.starHost ?: existing?.starHost
        )
        val normalizedMsgs = validMsgs.map { msg ->
            msg.copy(
                sessionId = convId,
                sendStatus = if (msg.sendStatus == "sending") "sent" else msg.sendStatus
            )
        }
        LocalCacheStore.saveConversationMessages(convId, normalizedMsgs)
        LocalCacheStore.upsertConversation(meta)
        LocalCacheStore.setActiveConversationId(convId)
    }

    fun collapseInlineChat() {
        inlineStreamJob?.cancel()
        inlineStreaming = false
        BaizeTtsManager.stop()
        persistInlineConversation()
        focusManager.clearFocus()
        inlineMessages.clear()
        inlineConvId = null
        inlineRemoteSessionId = "local-draft-session"
        inlineInput = ""
        inputFocused = false
        baizeExpression = "calm"
        onInlineChatActiveChanged(false)
    }

    fun handoffToFormalChatCabin() {
        inlineStreamJob?.cancel()
        inlineStreaming = false
        BaizeTtsManager.stop()
        focusManager.clearFocus()
        if (inlineInput.isNotBlank()) {
            LocalCacheStore.setPendingChatDraftText(inlineInput.trim())
        }
        val convId = inlineConvId
        if (convId != null && inlineMessages.isNotEmpty()) {
            persistInlineConversation()
            LocalCacheStore.setActiveConversationId(convId)
            LocalCacheStore.setPendingChatOpenMode("resume")
            inlineMessages.clear()
            inlineConvId = null
            inlineRemoteSessionId = "local-draft-session"
            inlineInput = ""
            inputFocused = false
            baizeExpression = "calm"
            onInlineChatActiveChanged(false)
            onResumeLatestChat()
        } else {
            inlineInput = ""
            inputFocused = false
            onInlineChatActiveChanged(false)
            onOpenChat()
        }
    }

    fun saveConversation() {
        inlineCondensing = true
        BaizeTtsManager.stop()
        scope.launch {
            val result = repo.saveConversation(inlineRemoteSessionId, inlineMessages.toList())
            inlineCondensing = false
            if (result.isFailure) {
                persistInlineConversation()
                BaizeToast.show("对话已保留。请重试未发送的消息，或联网后再次保存")
                return@launch
            }
            val star = result.getOrNull()
            persistInlineConversation(star)
            collapseInlineChat()
            LocalCacheStore.setActiveConversationId(null)
            if (star != null) onInlineCondensed(star)
            else BaizeToast.show("对话已保存")
        }
    }

    fun sendInlineMessage(rawText: String, existingFailedUserIndex: Int? = null) {
        val clean = rawText.trim()
        if (clean.isEmpty() || inlineStreaming || inlineCondensing) return

        val activeConvId = inlineConvId ?: "conv-${UUID.randomUUID().toString().take(8)}".also {
            inlineConvId = it
        }

        val userIndex: Int
        if (existingFailedUserIndex != null && existingFailedUserIndex in inlineMessages.indices) {
            userIndex = existingFailedUserIndex
            inlineMessages[userIndex] = inlineMessages[userIndex].copy(sendStatus = "sending")
        } else {
            inlineMessages.add(
                MessageUi(
                    id = UUID.randomUUID().toString(),
                    sessionId = activeConvId,
                    role = "user",
                    content = clean,
                    createdAt = repo.nowIso(),
                    sendStatus = "sending"
                )
            )
            userIndex = inlineMessages.lastIndex
        }

        persistInlineConversation()

        val assistantId = UUID.randomUUID().toString()
        inlineMessages.add(
            MessageUi(
                id = assistantId,
                sessionId = activeConvId,
                role = "assistant",
                content = "",
                createdAt = repo.nowIso(),
                sendStatus = "sending"
            )
        )
        val aiIndex = inlineMessages.lastIndex
        inlineStreaming = true

        inlineStreamJob = scope.launch {
            if (inlineRemoteSessionId == "local-draft-session" && !TokenManager.get().isNullOrBlank()) {
                inlineRemoteSessionId = repo.openFreshRemoteSession()
            }

            var offlineFailed = false
            repo.streamChatReply(
                sessionId = inlineRemoteSessionId,
                userText = clean,
                uploadedImageUrls = emptyList(),
                triggerSource = "companion_inline"
            ).collect { chunk ->
                chunk.remoteSessionId?.let {
                    inlineRemoteSessionId = it
                    return@collect
                }
                if (chunk.isOfflineQueued) {
                    offlineFailed = true
                    if (userIndex in inlineMessages.indices) {
                        inlineMessages[userIndex] = inlineMessages[userIndex].copy(sendStatus = "failed_offline")
                    }
                    if (aiIndex in inlineMessages.indices) {
                        inlineMessages.removeAt(aiIndex)
                    }
                    BaizeToast.show(chunk.errorMessage ?: "当前离线，消息已暂存本地")
                    return@collect
                }
                if (userIndex in inlineMessages.indices && inlineMessages[userIndex].sendStatus != "sent") {
                    inlineMessages[userIndex] = inlineMessages[userIndex].copy(sendStatus = "sent")
                }
                if (aiIndex in inlineMessages.indices) {
                    val old = inlineMessages[aiIndex]
                    val nextContent = when {
                        chunk.errorMessage != null && old.content.isBlank() -> chunk.errorMessage
                        else -> old.content + chunk.deltaText
                    }
                    baizeExpression = chunk.expression
                    inlineMessages[aiIndex] = old.copy(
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
                                FiveToneAudioEngine.stop()
                            }
                            else -> {
                                val mapped = when {
                                    rawCode.contains("gong") || chunk.fiveToneCode.contains("宫") -> "gong" to "宫音 · 秋湖月夜"
                                    rawCode.contains("shang") || chunk.fiveToneCode.contains("商") -> "shang" to "商音 · 空山新雨"
                                    rawCode.contains("jiao") || chunk.fiveToneCode.contains("角") -> "jiao" to "角音 · 清风竹林"
                                    rawCode.contains("zhi") || chunk.fiveToneCode.contains("徵") -> "zhi" to "徵音 · 暖阳晴川"
                                    else -> "yu" to "羽音 · 梅花三弄"
                                }
                                FiveToneAudioEngine.start(mapped.first, mapped.second, "phone", 30)
                                BaizeToast.show("已开启五音伴眠：${mapped.second}")
                            }
                        }
                    }
                }
            }

            if (!offlineFailed && aiIndex in inlineMessages.indices) {
                val finalMsg = inlineMessages[aiIndex]
                if (finalMsg.content.isBlank()) {
                    inlineMessages.removeAt(aiIndex)
                } else {
                    BaizeTtsManager.speak(context, finalMsg.content, messageId = finalMsg.id)
                }
            }
            inlineStreaming = false
            persistInlineConversation()
        }
    }

    // 流式输出与提示卡浮现时平滑跟随滚动至最新底部
    LaunchedEffect(inlineMessages.size, inlineMessages.lastOrNull()?.content?.length, inlineStreaming, completedTurns) {
        if (inlineModeActive) {
            val totalItems = inlineListState.layoutInfo.totalItemsCount
            if (totalItems > 0) {
                runCatching { inlineListState.scrollToItem(totalItems - 1) }
            }
        }
    }

    val micPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            showVoiceInputSheet = true
        } else {
            BaizeToast.show("需要麦克风权限以开启语音转写输入")
        }
    }

    BackHandler(
        enabled = inlineModeActive &&
            !showBreathingModal &&
            !showDailyLotModal &&
            !showFiveToneModal &&
            !showVoiceInputSheet &&
            !showVoiceTimbreSheet
    ) {
        if (inlineStreaming) {
            inlineStreamJob?.cancel()
            inlineStreaming = false
            BaizeTtsManager.stop()
            persistInlineConversation()
        } else {
            collapseInlineChat()
        }
    }

    // 每次回到【伴聊】实时刷新配置、设备与手札计数，并在已登录态下向真实后端拉取最新设备与配置
    LaunchedEffect(Unit) {
        config = LocalCacheStore.loadConfig()
        devices = LocalCacheStore.loadDevices()
        diaryCount = LocalCacheStore.loadDiaries().size
        if (!TokenManager.get().isNullOrBlank()) {
            config = repo.fetchUserConfig()
            devices = repo.fetchDevices().toMutableList()
        }
    }

    // 接收桌搭物理戳一戳同步事件
    LaunchedEffect(Unit) {
        BaizeRealtimeClient.remoteInteractionEvents.collect {
            autoStrokeSeq++
            pokeBubble = "桌边实体白泽也在轻轻摇铃回应你呢～"
            lastTouchZone = "双端灵犀"
        }
    }

    // 注册摇一摇加速度计传感器监听（安全注销防泄漏，内联轻聊时防误触）
    val currentInlineActive by rememberUpdatedState(inlineModeActive)
    DisposableEffect(context) {
        val sensorManager = context.getSystemService(Context.SENSOR_SERVICE) as? SensorManager
        val accelerometer = sensorManager?.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)
        val detector = ShakeDetector {
            if (!showDailyLotModal && !currentInlineActive) {
                lastTouchZone = "摇签问吉"
                pokeBubble = "灵签筒轻轻摇响，来看看今日天时吉言吧～"
                showDailyLotModal = true
            }
        }
        if (sensorManager != null && accelerometer != null) {
            runCatching {
                sensorManager.registerListener(detector, accelerometer, SensorManager.SENSOR_DELAY_UI)
            }
        }
        onDispose {
            runCatching { sensorManager?.unregisterListener(detector) }
        }
    }

    val tianShi = remember { SolarTermCalculator.computeToday() }
    val isDemo = TokenManager.isDemoMode()
    val deviceOnline = telemetry.online || (!isDemo && devices.firstOrNull()?.onlineStatus == "online")
    val hasLiveEnvTelemetry = telemetry.isLiveFromHardware &&
        telemetry.temperatureC != null &&
        telemetry.humidityPct != null
    val envStatusText = when {
        hasLiveEnvTelemetry ->
            "桌搭在线 · ${"%.1f".format(telemetry.temperatureC)}°C · 湿度 ${telemetry.humidityPct}% ▸"
        deviceOnline ->
            "桌搭已连接 ▸"
        else ->
            "连接桌面设备 ▸"
    }

    val topSubLabel = when {
        config.solarTermAuto && hasLiveEnvTelemetry -> tianShi.solarTerm
        config.solarTermAuto -> "${tianShi.lunarApprox} · ${tianShi.solarTerm}"
        else -> tianShi.dateText
    }

    val bottomSpace by animateDpAsState(
        targetValue = when {
            imeVisible -> 8.dp
            inlineModeActive -> 12.dp
            else -> 92.dp
        },
        animationSpec = tween(durationMillis = 200),
        label = "spirit_bottom_pad"
    )

    Box(modifier = modifier.fillMaxSize()) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .then(if (!imeVisible && inlineModeActive) Modifier.navigationBarsPadding() else Modifier)
                .imePadding()
                .padding(start = 20.dp, end = 20.dp, top = 12.dp, bottom = bottomSpace)
        ) {
            // 1. 顶部 Apple 人文流体风动态问候 +（常态灵签钮 / 轻聊态灵音与收起胶囊）
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(modifier = Modifier.weight(1f).padding(end = 8.dp)) {
                    Text(
                        text = "你好，$displayNickname",
                        style = TextStyle(
                            brush = greetingBrush,
                            fontFamily = appleGreetingFontFamily,
                            fontWeight = FontWeight.Medium,
                            fontSize = if (inlineModeActive) 19.5.sp else 24.5.sp,
                            letterSpacing = 0.02.em,
                            shadow = Shadow(
                                color = Color(0x55FFFFFF),
                                offset = Offset(0f, 1.2f),
                                blurRadius = 3f
                            )
                        ),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    if (!inlineModeActive || inlineMessages.isEmpty()) {
                        Spacer(Modifier.height(4.dp))
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(
                                text = topSubLabel,
                                color = BaizeColors.InkSecondary,
                                fontFamily = FontFamily.Serif,
                                fontSize = 11.5.sp,
                                letterSpacing = 0.03.em,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                            Box(
                                modifier = Modifier
                                    .padding(horizontal = 7.dp)
                                    .size(width = 1.dp, height = 10.dp)
                                    .background(BaizeColors.InkMuted.copy(alpha = 0.30f))
                            )
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                modifier = Modifier
                                    .clip(RoundedCornerShape(8.dp))
                                    .clickable { onNavigateToLingjingDevices() }
                                    .padding(vertical = 2.dp, horizontal = 3.dp)
                            ) {
                                Box(
                                    modifier = Modifier
                                        .size(6.dp)
                                        .clip(CircleShape)
                                        .background(if (deviceOnline) BaizeColors.ShiQing else BaizeColors.SwitchOffDot)
                                )
                                Spacer(Modifier.width(5.dp))
                                Text(
                                    text = envStatusText,
                                    color = BaizeColors.AccentText,
                                    fontFamily = FontFamily.Serif,
                                    fontSize = 11.5.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                        }
                    }
                }

                if (!inlineModeActive) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Box(
                            modifier = Modifier
                                .height(31.dp)
                                .baizeGlass(style = GlassStyle.Default, cornerRadius = 16.dp)
                                .clip(RoundedCornerShape(16.dp))
                                .clickable { showDailyLotModal = true }
                                .padding(horizontal = 11.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Text(
                                text = "今日灵签",
                                color = BaizeColors.InkPrimary,
                                fontFamily = FontFamily.Serif,
                                fontWeight = FontWeight.Normal,
                                fontSize = 11.5.sp,
                                letterSpacing = 0.03.em
                            )
                        }
                    }
                } else {
                    val voiceBadgeShort = resolveVoiceOption(voiceId).badge.removeSuffix("音")
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Box(
                            modifier = Modifier
                                .height(29.dp)
                                .baizeGlass(style = GlassStyle.Default, cornerRadius = 15.dp)
                                .clip(RoundedCornerShape(15.dp))
                                .clickable { showVoiceTimbreSheet = true }
                                .padding(horizontal = 9.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Text(
                                text = "$voiceBadgeShort ▾",
                                color = BaizeColors.InkPrimary,
                                fontFamily = FontFamily.Serif,
                                fontSize = 11.sp
                            )
                        }
                        Box(
                            modifier = Modifier
                                .size(29.dp)
                                .baizeGlass(style = if (ttsEnabled) GlassStyle.Teal else GlassStyle.Default, cornerRadius = 15.dp)
                                .clip(CircleShape)
                                .clickable {
                                    val next = !ttsEnabled
                                    TokenManager.setTtsEnabled(next)
                                    if (!next) {
                                        BaizeTtsManager.stop()
                                        BaizeToast.show("已切换为静音陪伴")
                                    } else {
                                        BaizeToast.show("已开启白泽语音朗读")
                                        val lastAi = inlineMessages.lastOrNull {
                                            it.role == "assistant" && it.sendStatus == "sent" && it.content.isNotBlank()
                                        }
                                        if (lastAi != null && !inlineStreaming) {
                                            BaizeTtsManager.speak(context, lastAi.content, messageId = lastAi.id, forceSpeak = true)
                                        }
                                    }
                                },
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(
                                imageVector = if (ttsEnabled) Icons.Default.VolumeUp else Icons.Default.VolumeOff,
                                contentDescription = if (ttsEnabled) "关闭朗读" else "开启朗读",
                                tint = if (ttsEnabled) BaizeColors.TealAction else BaizeColors.InkMuted,
                                modifier = Modifier.size(15.dp)
                            )
                        }
                        if (!inlineStreaming && inlineMessages.any { it.role == "user" }) {
                            TextButton(onClick = { saveConversation() }, enabled = !inlineCondensing) {
                                Text(if (inlineCondensing) "保存中" else "保存", fontSize = 12.sp)
                            }
                        }
                        if (!inlineStreaming) {
                            Box(
                                modifier = Modifier
                                    .height(29.dp)
                                    .baizeGlass(style = GlassStyle.Strong, cornerRadius = 15.dp)
                                    .clip(RoundedCornerShape(15.dp))
                                    .clickable { collapseInlineChat() }
                                    .padding(horizontal = 10.dp),
                                contentAlignment = Alignment.Center
                            ) {
                                Text(
                                    text = "收起轻聊",
                                    color = BaizeColors.InkSecondary,
                                    fontFamily = FontFamily.Serif,
                                    fontSize = 11.sp
                                )
                            }
                        }
                    }
                }
            }

            if (!inlineModeActive) {
                Spacer(Modifier.height(26.dp))
                Spacer(Modifier.weight(0.32f))

                // 2. 核心白泽舞台（常态全尺寸 222.dp，气泡悬浮于头顶）
                Box(modifier = Modifier.fillMaxWidth()) {
                    Row(
                        modifier = Modifier.align(Alignment.TopEnd).padding(top = 6.dp, end = 2.dp),
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        VerticalPoemColumn("向暖而生")
                        VerticalPoemColumn("草木有灵")
                    }

                    Column(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalAlignment = Alignment.CenterHorizontally
                    ) {
                        InteractiveBaizeMascot(
                            externalExpression = baizeExpression,
                            autoStrokeSeq = autoStrokeSeq,
                            onTouchFeedback = { zoneTag, bubbleText, newExpr ->
                                lastTouchZone = zoneTag
                                baizeExpression = newExpr
                                pokeBubble = bubbleText
                                BaizeRealtimeClient.sendInteraction(if (zoneTag.contains("顺毛")) "stroke" else "poke")
                                scope.launch {
                                    val captured = bubbleText
                                    delay(3000)
                                    if (pokeBubble == captured) {
                                        pokeBubble = null
                                        baizeExpression = "calm"
                                    }
                                }
                            }
                        )

                        Spacer(Modifier.height(2.dp))

                        val fiveToneBtnLabel = if (audioState.isPlaying) "伴眠播放中" else "五音伴眠"

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceEvenly
                        ) {
                            StageLinearActionBtn(kind = "hand", label = "抚摸顺毛") {
                                autoStrokeSeq++
                                val msg = "绒毛软软的，白泽乖巧地蹭了蹭你的手心"
                                lastTouchZone = null
                                pokeBubble = msg
                                BaizeRealtimeClient.sendInteraction("stroke")
                                scope.launch {
                                    delay(3000)
                                    if (pokeBubble == msg) pokeBubble = null
                                }
                            }
                            StageLinearActionBtn(kind = "wind", label = "4-7-8 共呼吸") { showBreathingModal = true }
                            StageLinearActionBtn(
                                kind = "music",
                                label = fiveToneBtnLabel,
                                highlighted = audioState.isPlaying
                            ) { showFiveToneModal = true }
                        }
                    }

                    // 绝对悬浮于白泽头顶上方的互动轻语（仅淡入淡出，零高度挤占）
                    androidx.compose.animation.AnimatedVisibility(
                        visible = !pokeBubble.isNullOrBlank(),
                        enter = fadeIn(tween(180)),
                        exit = fadeOut(tween(220)),
                        modifier = Modifier
                            .align(Alignment.TopCenter)
                            .offset(y = (-24).dp)
                            .zIndex(2f)
                    ) {
                        Box(
                            modifier = Modifier
                                .baizeGlass(style = GlassStyle.Strong, cornerRadius = 999.dp)
                                .padding(horizontal = 14.dp, vertical = 6.dp)
                        ) {
                            Text(
                                text = pokeBubble ?: "",
                                fontSize = 12.sp,
                                color = BaizeColors.InkPrimary,
                                fontFamily = FontFamily.Serif,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }
                    }
                }

                Spacer(Modifier.weight(1f))
                Spacer(Modifier.height(8.dp))

                // 3. 「白泽 · 你的身心小知己」与「执笔随记」稳居底部聊天输入框正上方
                FrostedJadeCard(
                    style = GlassStyle.Default,
                    cornerRadius = 16.dp,
                    contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            text = "白泽 · 你的身心小知己",
                            fontSize = 12.sp,
                            color = BaizeColors.AccentIcon,
                            fontFamily = FontFamily.Serif
                        )
                        Spacer(Modifier.weight(1f))
                        Text(
                            text = "继续对话 ▸",
                            fontSize = 12.sp,
                            color = BaizeColors.AccentText,
                            fontFamily = FontFamily.Serif,
                            fontWeight = FontWeight.Medium,
                            modifier = Modifier
                                .clip(RoundedCornerShape(8.dp))
                                .clickable { onResumeLatestChat() }
                                .padding(horizontal = 4.dp, vertical = 2.dp)
                        )
                    }
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = if (config.solarTermAuto) {
                            "${tianShi.solarTerm}时节，${tianShi.healthTip}。"
                        } else {
                            "忙碌之余，也别忘了停下来温柔照顾自己。"
                        },
                        fontFamily = FontFamily.Serif,
                        fontSize = 14.5.sp,
                        lineHeight = 22.sp,
                        color = BaizeColors.InkPrimary
                    )
                }

                Spacer(Modifier.height(10.dp))

                // 3.5 执笔随记入口栏（紧邻聊天输入框上方）
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(44.dp)
                        .baizeGlass(style = GlassStyle.Jade, cornerRadius = 14.dp)
                        .clip(RoundedCornerShape(14.dp))
                        .clickable { onOpenDiary() }
                        .padding(horizontal = 14.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .size(26.dp)
                            .clip(CircleShape)
                            .background(Color(0x88FFFFFF)),
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            imageVector = Icons.Default.Edit,
                            contentDescription = "执笔随记",
                            tint = BaizeColors.TealAction,
                            modifier = Modifier.size(14.dp)
                        )
                    }
                    Spacer(Modifier.width(10.dp))
                    Text(
                        text = "执笔随记",
                        color = BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 13.5.sp,
                        modifier = Modifier.weight(1f)
                    )
                    Text(
                        text = if (diaryCount > 0) "共 $diaryCount 篇 ▸" else "写日记 ▸",
                        color = BaizeColors.AccentText,
                        fontFamily = FontFamily.Serif,
                        fontSize = 12.sp
                    )
                }

                Spacer(Modifier.height(11.dp))
            } else {
                // 2B. 小艺式渐进上移舞台 + 向下流式生长对话流
                val compactMascotSize by animateDpAsState(
                    targetValue = if (inlineMessages.isNotEmpty()) 114.dp else 146.dp,
                    animationSpec = tween(durationMillis = 260, easing = FastOutSlowInEasing),
                    label = "inline_mascot_compact"
                )

                LazyColumn(
                    state = inlineListState,
                    contentPadding = PaddingValues(top = 6.dp, bottom = 10.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth()
                ) {
                    item(key = "inline_compact_stage") {
                        Column(
                            horizontalAlignment = Alignment.CenterHorizontally,
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(vertical = 2.dp)
                        ) {
                            InteractiveBaizeMascot(
                                externalExpression = baizeExpression,
                                autoStrokeSeq = autoStrokeSeq,
                                modifier = Modifier.size(compactMascotSize),
                                onTouchFeedback = { zoneTag, bubbleText, newExpr ->
                                    lastTouchZone = zoneTag
                                    baizeExpression = newExpr
                                    pokeBubble = bubbleText
                                    BaizeRealtimeClient.sendInteraction(if (zoneTag.contains("顺毛")) "stroke" else "poke")
                                }
                            )
                            if (inlineMessages.isEmpty()) {
                                Spacer(Modifier.height(4.dp))
                                Text(
                                    text = "白泽正竖起耳朵，先在这里轻聊几句吧～",
                                    color = BaizeColors.InkSecondary,
                                    fontFamily = FontFamily.Serif,
                                    fontSize = 13.sp
                                )
                                Spacer(Modifier.height(6.dp))
                                Box(
                                    modifier = Modifier
                                        .clip(RoundedCornerShape(999.dp))
                                        .baizeGlass(style = GlassStyle.Default, cornerRadius = 999.dp)
                                        .clickable {
                                            focusManager.clearFocus()
                                            inputFocused = false
                                            onInlineChatActiveChanged(false)
                                            onResumeLatestChat()
                                        }
                                        .padding(horizontal = 12.dp, vertical = 5.dp)
                                ) {
                                    Text(
                                        text = "进入正式对话舱 / 查看历史对话 ▸",
                                        color = BaizeColors.AccentText,
                                        fontFamily = FontFamily.Serif,
                                        fontSize = 11.5.sp
                                    )
                                }
                            }
                        }
                    }

                    itemsIndexed(inlineMessages, key = { _, m -> m.id }) { idx, msg ->
                        if (msg.role == "user") {
                            InlineUserBubble(
                                message = msg,
                                onRetry = {
                                    if (!inlineStreaming) {
                                        sendInlineMessage(msg.content, existingFailedUserIndex = idx)
                                    }
                                }
                            )
                        } else {
                            InlineAssistantBubble(
                                message = msg,
                                isStreamingThis = inlineStreaming && idx == inlineMessages.lastIndex,
                                isSpeakingThis = isSpeaking && speakingMsgId == msg.id,
                                onToggleSpeak = {
                                    BaizeTtsManager.speak(context, msg.content, messageId = msg.id, forceSpeak = true)
                                },
                                onCopy = {
                                    clipboard.setText(AnnotatedString(msg.content))
                                    BaizeToast.show("已复制白泽回复")
                                },
                                onDial = { phoneNumber ->
                                    val intent = Intent(Intent.ACTION_DIAL, Uri.parse("tel:$phoneNumber"))
                                    runCatching { context.startActivity(intent) }
                                }
                            )
                        }
                    }

                    if (completedTurns >= 1 && !inlineStreaming) {
                        item(key = "celia_formal_cabin_prompt") {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(top = 2.dp)
                                    .baizeGlass(style = GlassStyle.Jade, cornerRadius = 18.dp)
                                    .clip(RoundedCornerShape(18.dp))
                                    .clickable { handoffToFormalChatCabin() }
                                    .padding(horizontal = 14.dp, vertical = 11.dp)
                            ) {
                                Box(
                                    contentAlignment = Alignment.Center,
                                    modifier = Modifier
                                        .size(30.dp)
                                        .clip(CircleShape)
                                        .background(Color(0x99FFFFFF))
                                ) {
                                    Icon(
                                        imageVector = Icons.Default.AutoAwesome,
                                        contentDescription = null,
                                        tint = BaizeColors.TealAction,
                                        modifier = Modifier.size(16.dp)
                                    )
                                }
                                Spacer(Modifier.width(10.dp))
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(
                                        text = "✦ 聊得投契 · 进入正式对话舱深聊",
                                        color = BaizeColors.InkPrimary,
                                        fontFamily = FontFamily.Serif,
                                        fontWeight = FontWeight.SemiBold,
                                        fontSize = 13.5.sp
                                    )
                                    Spacer(Modifier.height(2.dp))
                                    Text(
                                        text = "无缝接续当前对话 · 支持传图 / 中医建议 / 保存对话 ▸",
                                        color = BaizeColors.AccentText,
                                        fontFamily = FontFamily.Serif,
                                        fontSize = 11.5.sp
                                    )
                                }
                            }
                        }
                    }
                }
            }

            // 4. 首页内联真交互对话栏（麦克风语音转字 + BasicTextField + 展开/传图 + 发送/停止）
            val canSendInline = inlineInput.isNotBlank() && !inlineStreaming
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .defaultMinSize(minHeight = 52.dp)
                    .baizeGlass(style = GlassStyle.Strong, cornerRadius = 26.dp)
                    .clip(RoundedCornerShape(26.dp))
                    .padding(start = 8.dp, end = 7.dp, top = 4.dp, bottom = 4.dp)
            ) {
                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier
                        .size(36.dp)
                        .clip(CircleShape)
                        .clickable {
                            val hasMic = ContextCompat.checkSelfPermission(
                                context,
                                Manifest.permission.RECORD_AUDIO
                            ) == PackageManager.PERMISSION_GRANTED
                            if (hasMic) {
                                showVoiceInputSheet = true
                            } else {
                                micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                            }
                        }
                ) {
                    Icon(
                        imageVector = Icons.Default.Mic,
                        contentDescription = "语音倾谈",
                        tint = BaizeColors.TealAction,
                        modifier = Modifier.size(20.dp)
                    )
                }

                Spacer(Modifier.width(4.dp))

                BasicTextField(
                    value = inlineInput,
                    onValueChange = { inlineInput = it },
                    maxLines = 4,
                    cursorBrush = SolidColor(BaizeColors.TealAction),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
                    keyboardActions = KeyboardActions(
                        onSend = {
                            if (canSendInline) {
                                val txt = inlineInput.trim()
                                inlineInput = ""
                                sendInlineMessage(txt)
                            }
                        }
                    ),
                    textStyle = TextStyle(
                        color = BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontSize = 14.5.sp,
                        lineHeight = 21.sp
                    ),
                    modifier = Modifier
                        .weight(1f)
                        .defaultMinSize(minHeight = 40.dp)
                        .onFocusChanged { inputFocused = it.isFocused },
                    decorationBox = { innerTextField ->
                        Box(
                            contentAlignment = Alignment.CenterStart,
                            modifier = Modifier
                                .fillMaxWidth()
                                .defaultMinSize(minHeight = 40.dp)
                                .padding(vertical = 4.dp)
                        ) {
                            if (inlineInput.isEmpty()) {
                                Text(
                                    text = "和白泽说说心里话…",
                                    color = BaizeColors.InkMuted,
                                    fontFamily = FontFamily.Serif,
                                    fontSize = 14.5.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                            innerTextField()
                        }
                    }
                )

                Spacer(Modifier.width(4.dp))

                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier
                        .size(34.dp)
                        .clip(CircleShape)
                        .clickable { handoffToFormalChatCabin() }
                ) {
                    Icon(
                        imageVector = if (inlineMessages.isNotEmpty()) Icons.Default.OpenInFull else Icons.Default.AddPhotoAlternate,
                        contentDescription = if (inlineMessages.isNotEmpty()) "进入正式对话舱" else "传图与完整对话舱",
                        tint = BaizeColors.InkSecondary,
                        modifier = Modifier.size(18.5.dp)
                    )
                }

                Spacer(Modifier.width(4.dp))

                Box(
                    modifier = Modifier
                        .size(36.dp)
                        .clip(CircleShape)
                        .background(
                            when {
                                inlineStreaming -> BaizeColors.TealAction
                                canSendInline -> BaizeColors.TealAction
                                else -> Color(0xFFDCE7F2)
                            }
                        )
                        .clickable {
                            when {
                                inlineStreaming -> {
                                    inlineStreamJob?.cancel()
                                    inlineStreaming = false
                                    BaizeTtsManager.stop()
                                    persistInlineConversation()
                                }
                                canSendInline -> {
                                    val txt = inlineInput.trim()
                                    inlineInput = ""
                                    sendInlineMessage(txt)
                                }
                                inlineMessages.isNotEmpty() -> {
                                    handoffToFormalChatCabin()
                                }
                                inputFocused -> {
                                    BaizeToast.show("先输入一句想和白泽说的话吧～")
                                }
                                else -> {
                                    handoffToFormalChatCabin()
                                }
                            }
                        },
                    contentAlignment = Alignment.Center
                ) {
                    Icon(
                        imageVector = if (inlineStreaming) Icons.Default.Stop else Icons.Default.ArrowUpward,
                        contentDescription = if (inlineStreaming) "停止生成" else "发送",
                        tint = if (inlineStreaming || canSendInline) Color.White else Color(0xFF334C63),
                        modifier = Modifier.size(17.5.dp)
                    )
                }
            }

            Spacer(Modifier.height(5.dp))
            Text(
                text = "温柔陪伴，不替代专业医疗建议",
                color = BaizeColors.InkMuted,
                fontFamily = FontFamily.Serif,
                fontSize = 11.sp,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth()
            )
        }

        condensedToastStar?.let { star ->
            GlassModalDialog(onDismiss = onDismissCondensedToast) {
                Text(
                    "已同步至星野",
                    color = BaizeColors.InkPrimary,
                    fontFamily = FontFamily.Serif,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 18.sp,
                    letterSpacing = 0.08.em
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    "「${star.title}」 · ${star.starHost ?: "未归宿"}",
                    color = BaizeColors.AccentText,
                    fontFamily = FontFamily.Serif,
                    fontSize = 14.sp
                )
                Spacer(Modifier.height(8.dp))
                Text(star.summary, color = BaizeColors.InkSecondary, fontSize = 13.5.sp, lineHeight = 22.sp)
                Spacer(Modifier.height(14.dp))
                Box(
                    modifier = Modifier
                        .align(Alignment.CenterHorizontally)
                        .height(35.dp)
                        .clip(RoundedCornerShape(999.dp))
                        .background(BaizeColors.TealAction)
                        .clickable {
                            onDismissCondensedToast()
                            onStarCondensedToStarfield(star.id)
                        }
                        .padding(horizontal = 22.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Text("前往星野赏星 →", color = Color.White, fontFamily = FontFamily.Serif, fontSize = 13.sp)
                }
                TextButton(
                    onClick = onDismissCondensedToast,
                    modifier = Modifier.align(Alignment.CenterHorizontally)
                ) {
                    Text("留在伴聊", color = BaizeColors.InkMuted, fontSize = 12.sp)
                }
            }
        }

        if (showBreathingModal) {
            Breathing478Dialog(onDismiss = { showBreathingModal = false })
        }
        if (showDailyLotModal) {
            DailyFortuneLotDialog(
                repo = repo,
                onDismiss = { showDailyLotModal = false }
            )
        }
        if (showFiveToneModal) {
            FiveToneAudioSheet(onDismiss = { showFiveToneModal = false })
        }
        if (showVoiceInputSheet) {
            BaizeVoiceInputSheet(
                onDismiss = { showVoiceInputSheet = false },
                onConfirmText = { text, sendNow ->
                    showVoiceInputSheet = false
                    if (sendNow) {
                        sendInlineMessage(text)
                    } else {
                        inlineInput = if (inlineInput.isBlank()) text else "$inlineInput $text"
                        inputFocused = true
                    }
                }
            )
        }
        if (showVoiceTimbreSheet) {
            BaizeVoiceTimbreSheet(
                onDismiss = { showVoiceTimbreSheet = false },
                onVoiceSynced = { newVoice ->
                    scope.launch {
                        val cfg = LocalCacheStore.loadConfig().copy(voiceId = newVoice)
                        config = cfg
                        LocalCacheStore.saveConfig(cfg)
                        runCatching { repo.saveUserConfig(cfg) }
                    }
                }
            )
        }
    }
}

@Composable
private fun InlineUserBubble(
    message: MessageUi,
    onRetry: () -> Unit
) {
    Column(
        horizontalAlignment = Alignment.End,
        modifier = Modifier.fillMaxWidth()
    ) {
        Box(
            modifier = Modifier
                .widthIn(max = 278.dp)
                .clip(RoundedCornerShape(topStart = 18.dp, topEnd = 6.dp, bottomStart = 18.dp, bottomEnd = 18.dp))
                .background(Color(0xD8ECF6F8))
                .border(
                    1.dp,
                    Color(0x99FFFFFF),
                    RoundedCornerShape(topStart = 18.dp, topEnd = 6.dp, bottomStart = 18.dp, bottomEnd = 18.dp)
                )
                .padding(horizontal = 14.dp, vertical = 10.dp)
        ) {
            Text(
                text = message.content,
                color = BaizeColors.InkPrimary,
                fontFamily = FontFamily.Serif,
                fontSize = 14.5.sp,
                lineHeight = 22.sp
            )
        }
        if (message.sendStatus == "failed_offline") {
            Spacer(Modifier.height(4.dp))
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
                    tint = BaizeColors.CinnabarSeal,
                    modifier = Modifier.size(12.5.dp)
                )
                Spacer(Modifier.width(4.dp))
                Text(
                    text = "离线暂存 · 点击重发",
                    color = BaizeColors.CinnabarSeal,
                    fontFamily = FontFamily.Serif,
                    fontSize = 11.sp
                )
            }
        }
    }
}

@Composable
private fun InlineAssistantBubble(
    message: MessageUi,
    isStreamingThis: Boolean,
    isSpeakingThis: Boolean,
    onToggleSpeak: () -> Unit,
    onCopy: () -> Unit,
    onDial: (String) -> Unit
) {
    Column(
        horizontalAlignment = Alignment.Start,
        modifier = Modifier
            .fillMaxWidth()
            .padding(end = 12.dp)
    ) {
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(topStart = 6.dp, topEnd = 18.dp, bottomStart = 18.dp, bottomEnd = 18.dp))
                .background(Color(0xE8FDFEFE))
                .border(
                    1.dp,
                    Color(0xCCFFFFFF),
                    RoundedCornerShape(topStart = 6.dp, topEnd = 18.dp, bottomStart = 18.dp, bottomEnd = 18.dp)
                )
                .padding(horizontal = 14.dp, vertical = 11.dp)
        ) {
            Column {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    BaizeHeadAvatar(
                        expression = message.expression,
                        size = 26.dp
                    )
                    Spacer(Modifier.width(7.dp))
                    Text(
                        text = "白泽",
                        color = BaizeColors.InkSecondary,
                        fontFamily = FontFamily.Serif,
                        fontWeight = FontWeight.Medium,
                        fontSize = 12.sp
                    )
                }

                Spacer(Modifier.height(7.dp))

                if (message.isSafetyAlert) {
                    Surface(
                        color = Color(0xFFFDF7F5),
                        shape = RoundedCornerShape(12.dp),
                        border = BorderStroke(1.dp, Color(0xFFE8D8D2)),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(modifier = Modifier.padding(12.dp)) {
                            Text(
                                text = "安全关怀提示",
                                color = Color(0xFF7A4842),
                                fontFamily = FontFamily.Serif,
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 12.5.sp
                            )
                            Spacer(Modifier.height(5.dp))
                            Text(
                                text = message.content.ifEmpty { "正在为你连接安全援助信息…" },
                                color = BaizeColors.InkPrimary,
                                fontFamily = FontFamily.Serif,
                                fontSize = 13.8.sp,
                                lineHeight = 21.sp
                            )
                            Spacer(Modifier.height(10.dp))
                            Row(
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                InlineSafetyDialButton("12356 心理援助", "12356", onDial, Modifier.weight(1f))
                                InlineSafetyDialButton("120 急诊急救", "120", onDial, Modifier.weight(1f))
                            }
                            Spacer(Modifier.height(6.dp))
                            InlineSafetyDialButton(
                                label = "400-161-9995 24小时热线",
                                phone = "400-161-9995",
                                onDial = onDial,
                                modifier = Modifier.fillMaxWidth()
                            )
                        }
                    }
                } else {
                    Text(
                        text = if (message.content.isEmpty() && isStreamingThis) "白泽正在轻声思索…" else message.content,
                        color = if (message.content.isEmpty() && isStreamingThis) BaizeColors.InkMuted else BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontSize = 14.5.sp,
                        lineHeight = 22.5.sp
                    )

                    message.actionCard?.let { card ->
                        Spacer(Modifier.height(8.dp))
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(12.dp))
                                .background(Color(0x205CB5CE))
                                .padding(horizontal = 11.dp, vertical = 8.dp)
                        ) {
                            Column {
                                Text(
                                    text = "轻调养 · ${card.title.substringBefore("（").substringBefore("(").ifBlank { card.code }}",
                                    color = BaizeColors.AccentText,
                                    fontFamily = FontFamily.Serif,
                                    fontWeight = FontWeight.SemiBold,
                                    fontSize = 12.5.sp
                                )
                                Spacer(Modifier.height(2.dp))
                                Text(
                                    text = card.method,
                                    color = BaizeColors.InkSecondary,
                                    fontFamily = FontFamily.Serif,
                                    fontSize = 12.sp,
                                    lineHeight = 18.5.sp
                                )
                            }
                        }
                    }

                    if (!isStreamingThis && message.content.isNotBlank()) {
                        Spacer(Modifier.height(6.dp))
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(12.dp)
                        ) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                modifier = Modifier
                                    .clip(RoundedCornerShape(999.dp))
                                    .background(if (isSpeakingThis) Color(0x245CB5CE) else Color.Transparent)
                                    .clickable(onClick = onToggleSpeak)
                                    .padding(horizontal = if (isSpeakingThis) 7.dp else 2.dp, vertical = 2.dp)
                            ) {
                                Icon(
                                    imageVector = if (isSpeakingThis) Icons.Default.Stop else Icons.Default.VolumeUp,
                                    contentDescription = if (isSpeakingThis) "停止朗读" else "朗读此条",
                                    tint = if (isSpeakingThis) BaizeColors.TealAction else BaizeColors.InkMuted,
                                    modifier = Modifier.size(15.dp)
                                )
                                if (isSpeakingThis) {
                                    Spacer(Modifier.width(3.dp))
                                    Text(
                                        text = "朗读中",
                                        color = BaizeColors.AccentText,
                                        fontFamily = FontFamily.Serif,
                                        fontSize = 10.5.sp
                                    )
                                }
                            }
                            Icon(
                                imageVector = Icons.Default.ContentCopy,
                                contentDescription = "复制",
                                tint = BaizeColors.InkMuted,
                                modifier = Modifier
                                    .size(14.5.dp)
                                    .clickable(onClick = onCopy)
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun InlineSafetyDialButton(
    label: String,
    phone: String,
    onDial: (String) -> Unit,
    modifier: Modifier = Modifier
) {
    Button(
        onClick = { onDial(phone) },
        shape = RoundedCornerShape(10.dp),
        colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF6B4E47), contentColor = Color.White),
        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 6.dp),
        modifier = modifier.height(34.dp)
    ) {
        Icon(Icons.Default.Call, contentDescription = null, modifier = Modifier.size(13.dp))
        Spacer(Modifier.width(4.dp))
        Text(label, fontSize = 11.5.sp, fontFamily = FontFamily.Serif, maxLines = 1)
    }
}

@Composable
private fun VerticalPoemColumn(text: String) {
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        text.forEach { ch ->
            Text(
                text = ch.toString(),
                color = BaizeColors.InkMuted,
                fontFamily = FontFamily.Serif,
                fontSize = 11.5.sp,
                lineHeight = 15.sp
            )
        }
    }
}

@Composable
private fun StageLinearActionBtn(
    kind: String,
    label: String,
    highlighted: Boolean = false,
    onClick: () -> Unit
) {
    Column(
        modifier = Modifier
            .defaultMinSize(minWidth = 72.dp, minHeight = 50.dp)
            .clip(RoundedCornerShape(12.dp))
            .background(if (highlighted) Color(0x285CB5CE) else Color.Transparent)
            .clickable(onClick = onClick)
            .padding(horizontal = 8.dp, vertical = 4.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center
    ) {
        Canvas(modifier = Modifier.size(21.dp)) {
            val sw = 1.45.dp.toPx()
            val stroke = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)
            val c = if (highlighted) BaizeColors.TealAction else BaizeColors.AccentIcon
            val softFill = c.copy(alpha = 0.18f)
            val w = size.width
            val h = size.height
            when (kind) {
                "hand" -> {
                    // 圆润可爱的小猫爪图案：上方四颗弧形排列脚趾豆 + 下方心形饱满掌垫
                    val toeW = w * 0.17f
                    val toeH = h * 0.23f
                    val toes = listOf(
                        Triple(w * 0.20f, h * 0.44f, -26f),
                        Triple(w * 0.39f, h * 0.25f, -9f),
                        Triple(w * 0.61f, h * 0.25f, 9f),
                        Triple(w * 0.80f, h * 0.44f, 26f)
                    )
                    toes.forEach { (cx, cy, deg) ->
                        rotate(degrees = deg, pivot = Offset(cx, cy)) {
                            val topLeft = Offset(cx - toeW * 0.5f, cy - toeH * 0.5f)
                            val ovalSize = Size(toeW, toeH)
                            drawOval(color = softFill, topLeft = topLeft, size = ovalSize)
                            drawOval(color = c, topLeft = topLeft, size = ovalSize, style = stroke)
                        }
                    }

                    val padPath = Path().apply {
                        moveTo(w * 0.50f, h * 0.46f)
                        cubicTo(w * 0.65f, h * 0.46f, w * 0.77f, h * 0.61f, w * 0.74f, h * 0.76f)
                        cubicTo(w * 0.72f, h * 0.87f, w * 0.60f, h * 0.88f, w * 0.50f, h * 0.83f)
                        cubicTo(w * 0.40f, h * 0.88f, w * 0.28f, h * 0.87f, w * 0.26f, h * 0.76f)
                        cubicTo(w * 0.23f, h * 0.61f, w * 0.35f, h * 0.46f, w * 0.50f, h * 0.46f)
                        close()
                    }
                    drawPath(path = padPath, color = softFill)
                    drawPath(path = padPath, color = c, style = stroke)
                }
                "wind" -> {
                    drawLine(c, Offset(w * 0.14f, h * 0.35f), Offset(w * 0.72f, h * 0.35f), strokeWidth = sw, cap = StrokeCap.Round)
                    drawArc(c, -90f, 220f, false, Offset(w * 0.62f, h * 0.15f), Size(w * 0.22f, h * 0.20f), style = stroke)
                    drawLine(c, Offset(w * 0.14f, h * 0.55f), Offset(w * 0.84f, h * 0.55f), strokeWidth = sw, cap = StrokeCap.Round)
                    drawLine(c, Offset(w * 0.22f, h * 0.75f), Offset(w * 0.64f, h * 0.75f), strokeWidth = sw, cap = StrokeCap.Round)
                }
                else -> {
                    drawCircle(c, radius = w * 0.13f, center = Offset(w * 0.30f, h * 0.74f), style = stroke)
                    drawCircle(c, radius = w * 0.13f, center = Offset(w * 0.72f, h * 0.66f), style = stroke)
                    drawLine(c, Offset(w * 0.43f, h * 0.74f), Offset(w * 0.43f, h * 0.24f), strokeWidth = sw, cap = StrokeCap.Round)
                    drawLine(c, Offset(w * 0.85f, h * 0.66f), Offset(w * 0.85f, h * 0.18f), strokeWidth = sw, cap = StrokeCap.Round)
                    drawLine(c, Offset(w * 0.43f, h * 0.24f), Offset(w * 0.85f, h * 0.18f), strokeWidth = sw, cap = StrokeCap.Round)
                }
            }
        }
        Spacer(Modifier.height(4.dp))
        Text(
            text = label,
            color = if (highlighted) BaizeColors.AccentText else BaizeColors.InkPrimary,
            fontFamily = FontFamily.Serif,
            fontWeight = if (highlighted) FontWeight.SemiBold else FontWeight.Normal,
            fontSize = 12.sp
        )
    }
}

@Composable
private fun GlassModalDialog(
    onDismiss: () -> Unit,
    content: @Composable ColumnScope.() -> Unit
) {
    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .fillMaxSize()
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = onDismiss
                )
        ) {
            Column(
                modifier = Modifier
                    .padding(horizontal = 24.dp)
                    .fillMaxWidth()
                    .baizeGlass(style = GlassStyle.Strong, cornerRadius = 24.dp)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .padding(24.dp),
                content = content
            )
            BaizeToastWindowHost(bottomOffset = 32.dp)
        }
    }
}

/**
 * 精确校准 4-7-8 正念共呼吸（精巧小卡片 + 纯净大幅缩放呼吸圆 + 简洁两行文案 +「完成并记录」）
 */
@Composable
private fun Breathing478Dialog(onDismiss: () -> Unit) {
    val scope = rememberCoroutineScope()
    val repo = remember { com.baize.app.data.repository.ConversationRepository() }
    val telemetry by com.baize.app.core.network.BaizeRealtimeClient.deviceTelemetry.collectAsState()
    var initialMeasuredHr by remember { mutableStateOf<Int?>(null) }

    LaunchedEffect(telemetry.online, telemetry.heartRateBpm) {
        val liveHr = telemetry.heartRateBpm
        if (initialMeasuredHr == null && telemetry.online && liveHr != null && liveHr > 0) {
            initialMeasuredHr = liveHr
        }
    }

    var phaseTitle by remember { mutableStateOf("吸气") }
    var phaseHint by remember { mutableStateOf("随圆圈张开，用鼻缓缓吸气") }
    var remainingSec by remember { mutableIntStateOf(4) }
    var completedRounds by remember { mutableIntStateOf(0) }
    var totalElapsedSec by remember { mutableIntStateOf(0) }

    // 从极小（0.24f）舒展至饱满（1.0f），再由饱满（1.0f）收缩回极小（0.24f），每次张合即一次吸呼
    val breathScale = remember { Animatable(0.24f) }

    LaunchedEffect(Unit) {
        while (isActive) {
            // 1. 4 秒吸气（从小到大明显张开）
            phaseTitle = "吸气"
            phaseHint = "随圆圈张开，用鼻缓缓吸气"
            launch { breathScale.animateTo(1.0f, tween(durationMillis = 4000, easing = FastOutSlowInEasing)) }
            for (s in 4 downTo 1) {
                remainingSec = s
                delay(1000L)
                totalElapsedSec++
            }

            // 2. 7 秒屏息（保持饱满轻柔微驻）
            phaseTitle = "屏息"
            phaseHint = "放松双肩，让气息平稳停驻"
            for (s in 7 downTo 1) {
                remainingSec = s
                val microTarget = if (s % 2 == 0) 1.0f else 0.96f
                launch { breathScale.animateTo(microTarget, tween(durationMillis = 950, easing = LinearEasing)) }
                delay(1000L)
                totalElapsedSec++
            }

            // 3. 8 秒呼气（从大到小明显收拢）
            phaseTitle = "呼气"
            phaseHint = "随圆圈缩小，缓慢均匀呼气"
            launch { breathScale.animateTo(0.24f, tween(durationMillis = 8000, easing = FastOutSlowInEasing)) }
            for (s in 8 downTo 1) {
                remainingSec = s
                delay(1000L)
                totalElapsedSec++
            }
            completedRounds++
        }
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .fillMaxSize()
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = onDismiss
                )
        ) {
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                modifier = Modifier
                    .widthIn(max = 288.dp)
                    .fillMaxWidth(0.88f)
                    .baizeGlass(style = GlassStyle.Strong, cornerRadius = 22.dp)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .padding(horizontal = 18.dp, vertical = 16.dp)
            ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "4-7-8 正念呼吸",
                    fontFamily = FontFamily.Serif,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 16.sp,
                    color = BaizeColors.InkPrimary
                )
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        text = "${completedRounds}轮 · ${totalElapsedSec}s",
                        fontFamily = FontFamily.Serif,
                        fontSize = 11.sp,
                        color = BaizeColors.InkMuted
                    )
                    Spacer(Modifier.width(6.dp))
                    Box(
                        modifier = Modifier
                            .size(24.dp)
                            .clip(CircleShape)
                            .clickable(onClick = onDismiss),
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "关闭",
                            tint = BaizeColors.InkMuted,
                            modifier = Modifier.size(16.dp)
                        )
                    }
                }
            }

            Spacer(Modifier.height(10.dp))

            // 纯净呼吸引导圆：去掉灵兽遮挡，极大极小对比鲜明
            Box(
                contentAlignment = Alignment.Center,
                modifier = Modifier.size(148.dp)
            ) {
                Canvas(modifier = Modifier.fillMaxSize()) {
                    val center = Offset(size.width * 0.5f, size.height * 0.5f)
                    val maxR = size.minDimension * 0.47f
                    val curR = (maxR * breathScale.value).coerceAtLeast(maxR * 0.22f)

                    // 外圈最大舒展参考虚影环与中心最小收拢参考点
                    drawCircle(
                        color = BaizeColors.BiQing.copy(alpha = 0.24f),
                        radius = maxR,
                        center = center,
                        style = Stroke(width = 1.dp.toPx())
                    )
                    drawCircle(
                        color = BaizeColors.TealAction.copy(alpha = 0.14f),
                        radius = maxR * 0.24f,
                        center = center
                    )

                    // 柔和外层呼吸光晕
                    drawCircle(
                        brush = Brush.radialGradient(
                            colors = listOf(
                                BaizeColors.ShiQing.copy(alpha = 0.42f),
                                BaizeColors.BiQing.copy(alpha = 0.18f),
                                Color.Transparent
                            ),
                            center = center,
                            radius = (curR * 1.22f).coerceAtMost(size.minDimension * 0.5f)
                        ),
                        radius = (curR * 1.22f).coerceAtMost(size.minDimension * 0.5f),
                        center = center
                    )

                    // 鲜明主呼吸球（从极小凝珠到饱满圆月平滑过渡）
                    drawCircle(
                        brush = Brush.radialGradient(
                            colors = listOf(
                                Color(0xFFE6FAF3),
                                Color(0xFF7BCFA6).copy(alpha = 0.88f),
                                Color(0xFF4AA8C0).copy(alpha = 0.92f)
                            ),
                            center = Offset(center.x - curR * 0.2f, center.y - curR * 0.2f),
                            radius = curR * 1.25f
                        ),
                        radius = curR,
                        center = center
                    )
                    drawCircle(
                        color = Color.White.copy(alpha = 0.72f),
                        radius = curR,
                        center = center,
                        style = Stroke(width = 1.4.dp.toPx())
                    )
                }
            }

            Spacer(Modifier.height(6.dp))

            Text(
                text = "$phaseTitle · ${remainingSec} 秒",
                fontFamily = FontFamily.Serif,
                fontWeight = FontWeight.SemiBold,
                fontSize = 15.5.sp,
                color = BaizeColors.AccentText
            )

            Spacer(Modifier.height(4.dp))

            // 严格精简为两行居中短句，绝不折出孤字
            Text(
                text = phaseHint,
                fontFamily = FontFamily.Serif,
                fontSize = 12.sp,
                color = BaizeColors.InkSecondary,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth()
            )
            Spacer(Modifier.height(2.dp))
            Text(
                text = "轻搭礼盒「探脉窗」可同步心率",
                fontSize = 11.sp,
                color = BaizeColors.InkMuted,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth()
            )

            Spacer(Modifier.height(12.dp))

            Box(
                modifier = Modifier
                    .height(34.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .background(BaizeColors.TealAction)
                    .clickable {
                        if (totalElapsedSec > 0) {
                            val dateLabel = SimpleDateFormat("MM/dd", Locale.CHINA).format(Date())
                            val preMeasured = initialMeasuredHr
                            val postMeasured = telemetry.heartRateBpm?.takeIf { telemetry.online && it > 0 }
                            val hasRealHr = preMeasured != null && postMeasured != null
                            LocalCacheStore.addBreathingLog(
                                BreathingRecordDto(
                                    id = "br-" + UUID.randomUUID().toString().take(6),
                                    dateLabel = dateLabel,
                                    preHr = if (hasRealHr) preMeasured!! else 0,
                                    postHr = if (hasRealHr) postMeasured!! else 0,
                                    durationSec = totalElapsedSec,
                                    measurementSource = if (hasRealHr) "desk_sensor" else null
                                )
                            )
                            if (hasRealHr) {
                                scope.launch {
                                    runCatching {
                                        repo.triggerPortraitProfile(
                                            com.baize.app.data.model.ProfileTriggerRequest(
                                                trigger = "biometric_sync",
                                                rhythmStats = repo.buildMeasuredRhythmStats()
                                            )
                                        )
                                    }
                                }
                                BaizeToast.show("已记录实测共呼吸心率（$preMeasured → $postMeasured BPM）")
                            } else {
                                BaizeToast.show("已记录本次练习时长")
                            }
                        }
                        onDismiss()
                    }
                    .padding(horizontal = 24.dp),
                contentAlignment = Alignment.Center
            ) {
                Text("完成并记录", color = Color.White, fontFamily = FontFamily.Serif, fontSize = 12.5.sp)
            }
            }
            BaizeToastWindowHost(bottomOffset = 32.dp)
        }
    }
}

/**
 * 正统国风切角八边形宣纸朱砂灵签符牌（同日锁定 repo.fetchDailyLot() + 420ms 竹筒出签上浮仪式感）
 */
@Composable
private fun DailyFortuneLotDialog(
    repo: ConversationRepository,
    onDismiss: () -> Unit
) {
    var lot by remember { mutableStateOf<DailyLotDto?>(null) }
    val revealAnim = remember { Animatable(0f) }

    LaunchedEffect(Unit) {
        val fetched = repo.fetchDailyLot()
        lot = fetched
        revealAnim.snapTo(0f)
        revealAnim.animateTo(
            targetValue = 1f,
            animationSpec = tween(durationMillis = 420, easing = FastOutSlowInEasing)
        )
    }

    val slideOffsetPx = with(LocalDensity.current) {
        ((1f - revealAnim.value) * 18f).dp.toPx()
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .fillMaxSize()
                .background(Color(0x78141A20))
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = onDismiss
                )
        ) {
            val currentLot = lot
            if (currentLot == null) {
                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier
                        .padding(horizontal = 20.dp)
                        .clip(RoundedCornerShape(999.dp))
                        .background(Color(0xEEFCF7EC))
                        .padding(horizontal = 22.dp, vertical = 10.dp)
                ) {
                    Text(
                        text = "正在启封今日灵签…",
                        fontFamily = FontFamily.Serif,
                        fontSize = 13.sp,
                        color = Color(0xFF5C483D)
                    )
                }
            } else {
                val rawSignNo: String? = currentLot.signNo
                val rawRank: String? = currentLot.fortuneRank
                val signNoCn = remember(rawSignNo) { toChineseSignNo(rawSignNo) }
                val fortuneRank = remember(rawRank, rawSignNo) { resolveFortuneRank(rawRank, rawSignNo) }
                val lotTitle = currentLot.title.trim().ifBlank { "顺遂安康" }
                val poemPair = remember(currentLot.poem) { splitLotPoemLines(currentLot.poem) }
                val yiItems = remember(currentLot.yiShort) { splitShortLotTerms(currentLot.yiShort, fallback = listOf("静心", "早眠", "温饮")) }
                val jiItems = remember(currentLot.jiShort) { splitShortLotTerms(currentLot.jiShort, fallback = listOf("急躁", "熬夜")) }
                val cleanWhisper = remember(currentLot.whisper) {
                    currentLot.whisper
                        .replace(Regex("^(白泽私语|解签)[：:]\\s*"), "")
                        .trim()
                        .ifBlank { "心怀温润，顺势而行，今日自有清风明月相伴。" }
                }

                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    modifier = Modifier
                        .padding(horizontal = 20.dp)
                        .graphicsLayer {
                            alpha = revealAnim.value
                            translationY = slideOffsetPx
                        }
                ) {
                    // 预留顶部朱红丝绦挂绳露头空间
                    Spacer(Modifier.height(18.dp))

                    // 切角八边形古宣灵签木牌主体（宽 302.dp）
                    Box(
                        modifier = Modifier
                            .width(302.dp)
                            .clickable(
                                interactionSource = remember { MutableInteractionSource() },
                                indication = null,
                                onClick = {}
                            )
                    ) {
                        // 底层 Canvas：切角八边形宣纸牌面 + 顶部穿绳圆孔与朱红丝绦 + 双道朱砂金红内框线与云角折线
                        Canvas(modifier = Modifier.matchParentSize()) {
                            drawOctagonalTalismanPlaque()
                        }

                        // 签面核心四区内容
                        Column(
                            horizontalAlignment = Alignment.CenterHorizontally,
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(start = 21.dp, end = 21.dp, top = 26.dp, bottom = 22.dp)
                        ) {
                            // 1) 顶部朱砂横额印章囊
                            Box(
                                contentAlignment = Alignment.Center,
                                modifier = Modifier
                                    .height(28.dp)
                                    .clip(RoundedCornerShape(999.dp))
                                    .background(Color(0xFFA62B2B))
                                    .border(0.6.dp, Color(0x48FFF3E0), RoundedCornerShape(999.dp))
                                    .padding(horizontal = 16.dp)
                            ) {
                                Text(
                                    text = "第 $signNoCn 签 · $lotTitle",
                                    color = Color(0xFFFFF8EE),
                                    fontFamily = FontFamily.Serif,
                                    fontWeight = FontWeight.SemiBold,
                                    fontSize = 12.8.sp,
                                    letterSpacing = 0.06.em,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }

                            Spacer(Modifier.height(14.dp))

                            // 2) 三栏中堂主体（左「宜」竖框 · 正中 44.sp 朱砂吉凶大字与双列七言签诗 · 右「忌」竖框）
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                // 左侧竖排雕花细框：宜
                                LotSideVerticalCartouche(
                                    badgeChar = "宜",
                                    isYi = true,
                                    terms = yiItems,
                                    modifier = Modifier
                                        .width(44.dp)
                                        .height(236.dp)
                                )

                                // 正中央视觉核心：大吉 / 中吉 / 小吉 / 平签 + 双列竖排七言签诗
                                Column(
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.Center,
                                    modifier = Modifier
                                        .weight(1f)
                                        .padding(horizontal = 6.dp)
                                ) {
                                    LotAuspiciousOrnament(width = 38.dp)

                                    Spacer(Modifier.height(2.dp))

                                    Box(contentAlignment = Alignment.Center) {
                                        // 大字背后极淡古印底纹光晕，烘托朱砂字立体感
                                        Canvas(modifier = Modifier.size(92.dp)) {
                                            val c = Offset(size.width * 0.5f, size.height * 0.5f)
                                            drawCircle(
                                                color = Color(0xFFA42424).copy(alpha = 0.045f),
                                                radius = size.minDimension * 0.46f,
                                                center = c
                                            )
                                            drawCircle(
                                                color = Color(0xFFC47D70).copy(alpha = 0.14f),
                                                radius = size.minDimension * 0.46f,
                                                center = c,
                                                style = Stroke(width = 0.7.dp.toPx())
                                            )
                                        }

                                        val rankChars = fortuneRank.take(3)
                                        val rankFontSize = if (rankChars.length <= 2) 44.sp else 32.sp
                                        Column(
                                            horizontalAlignment = Alignment.CenterHorizontally,
                                            verticalArrangement = Arrangement.spacedBy((-6).dp)
                                        ) {
                                            rankChars.forEach { ch ->
                                                Text(
                                                    text = ch.toString(),
                                                    color = Color(0xFFA42424),
                                                    fontFamily = FontFamily.Serif,
                                                    fontWeight = FontWeight.Bold,
                                                    fontSize = rankFontSize,
                                                    lineHeight = rankFontSize
                                                )
                                            }
                                        }
                                    }

                                    Spacer(Modifier.height(3.dp))
                                    LotAuspiciousOrnament(width = 28.dp)
                                    Spacer(Modifier.height(7.dp))

                                    // 竖排双列七言签诗（右列上句、左列下句，清秀克制不抢中央大字风头）
                                    Row(
                                        horizontalArrangement = Arrangement.Center,
                                        verticalAlignment = Alignment.Top
                                    ) {
                                        if (poemPair.second.isNotBlank()) {
                                            LotPoemVerticalColumn(poemPair.second)
                                            Spacer(Modifier.width(12.dp))
                                            Box(
                                                modifier = Modifier
                                                    .padding(top = 4.dp)
                                                    .width(0.6.dp)
                                                    .height(104.dp)
                                                    .background(Color(0xFFE0CBB8))
                                            )
                                            Spacer(Modifier.width(12.dp))
                                        }
                                        LotPoemVerticalColumn(poemPair.first)
                                    }
                                }

                                // 右侧竖排雕花细框：忌
                                LotSideVerticalCartouche(
                                    badgeChar = "忌",
                                    isYi = false,
                                    terms = jiItems,
                                    modifier = Modifier
                                        .width(44.dp)
                                        .height(236.dp)
                                )
                            }

                            Spacer(Modifier.height(14.dp))

                            // 3) 底部两至三行温润私语（去除冗余「解签」按钮）
                            Text(
                                text = cleanWhisper,
                                color = Color(0xFF5C483D),
                                fontFamily = FontFamily.Serif,
                                fontSize = 12.5.sp,
                                lineHeight = 19.sp,
                                textAlign = TextAlign.Center,
                                maxLines = 3,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 8.dp)
                            )
                        }
                    }

                    Spacer(Modifier.height(14.dp))

                    // 4) 签牌正下方悬浮轻巧收起小胶囊
                    Box(
                        contentAlignment = Alignment.Center,
                        modifier = Modifier
                            .height(32.dp)
                            .clip(RoundedCornerShape(999.dp))
                            .background(Color(0xDEFCF7EC))
                            .border(0.8.dp, Color(0x88FFFFFF), RoundedCornerShape(999.dp))
                            .clickable(onClick = onDismiss)
                            .padding(horizontal = 22.dp)
                    ) {
                        Text(
                            text = "收签入袖",
                            color = Color(0xFF4A372E),
                            fontFamily = FontFamily.Serif,
                            fontWeight = FontWeight.Medium,
                            fontSize = 12.5.sp,
                            letterSpacing = 0.08.em
                        )
                    }
                }
            }
            BaizeToastWindowHost(bottomOffset = 32.dp)
        }
    }
}

private fun DrawScope.drawOctagonalTalismanPlaque() {
    val w = size.width
    val h = size.height
    val cut = 22.dp.toPx()

    fun octagonPath(inset: Float): Path {
        val c = (cut - inset * 0.5858f).coerceAtLeast(4f)
        val l = inset
        val t = inset
        val r = w - inset
        val b = h - inset
        return Path().apply {
            moveTo(l + c, t)
            lineTo(r - c, t)
            lineTo(r, t + c)
            lineTo(r, b - c)
            lineTo(r - c, b)
            lineTo(l + c, b)
            lineTo(l, b - c)
            lineTo(l, t + c)
            close()
        }
    }

    // 柔和立体投影层
    val shadowOffset1 = 4.dp.toPx()
    val shadowPath = Path().apply {
        moveTo(cut, shadowOffset1)
        lineTo(w - cut, shadowOffset1)
        lineTo(w, cut + shadowOffset1)
        lineTo(w, h - cut + shadowOffset1)
        lineTo(w - cut, h + shadowOffset1)
        lineTo(cut, h + shadowOffset1)
        lineTo(0f, h - cut + shadowOffset1)
        lineTo(0f, cut + shadowOffset1)
        close()
    }
    drawPath(path = shadowPath, color = Color(0x300D1015))

    // 温润古宣象牙米白底色渐变
    val outerPath = octagonPath(0f)
    drawPath(
        path = outerPath,
        brush = Brush.verticalGradient(
            colors = listOf(
                Color(0xFFFCF7EC),
                Color(0xFFF9F1E0),
                Color(0xFFF6EBD8)
            )
        )
    )
    // 中堂微暖宣纸柔光
    drawCircle(
        brush = Brush.radialGradient(
            colors = listOf(Color(0x70FFFDF8), Color.Transparent),
            center = Offset(w * 0.5f, h * 0.44f),
            radius = w * 0.52f
        ),
        radius = w * 0.52f,
        center = Offset(w * 0.5f, h * 0.44f)
    )
    // 外沿极细木宣描边
    drawPath(
        path = outerPath,
        color = Color(0xFFE0CCB4),
        style = Stroke(width = 0.9.dp.toPx())
    )

    // 紧贴切角边缘的古典双道细朱砂金红内框线
    val insetOuter = 9.5.dp.toPx()
    val insetInner = 13.dp.toPx()
    drawPath(
        path = octagonPath(insetOuter),
        color = Color(0xFFC47D70),
        style = Stroke(width = 1.3.dp.toPx(), join = StrokeJoin.Miter)
    )
    drawPath(
        path = octagonPath(insetInner),
        color = Color(0xFFD9A79C),
        style = Stroke(width = 0.6.dp.toPx(), join = StrokeJoin.Miter)
    )

    // 四角小巧内凹云角折线点缀（克制典雅）
    val innerCut = (cut - insetInner * 0.5858f).coerceAtLeast(4f)
    val notch = 4.2.dp.toPx()
    val notchStroke = Stroke(width = 0.75.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round)
    val cornerColor = Color(0xFFC47D70).copy(alpha = 0.85f)
    // 左上与右上、左下与右下内角回纹小折线
    listOf(
        Triple(insetInner + innerCut + notch * 0.6f, insetInner + notch, 1f to 1f),
        Triple(w - insetInner - innerCut - notch * 0.6f, insetInner + notch, -1f to 1f),
        Triple(insetInner + innerCut + notch * 0.6f, h - insetInner - notch, 1f to -1f),
        Triple(w - insetInner - innerCut - notch * 0.6f, h - insetInner - notch, -1f to -1f)
    ).forEach { (cx, cy, dir) ->
        val (dx, dy) = dir
        val p = Path().apply {
            moveTo(cx, cy + dy * notch)
            lineTo(cx, cy)
            lineTo(cx + dx * notch, cy)
        }
        drawPath(p, color = cornerColor, style = notchStroke)
    }

    // 顶部正中穿绳圆孔与一缕纤细朱红丝绦挂绳
    val holeCenter = Offset(w * 0.5f, 13.dp.toPx())
    val holeRadius = 3.6.dp.toPx()
    drawCircle(
        color = Color(0xFF42312D),
        radius = holeRadius,
        center = holeCenter
    )
    drawCircle(
        color = Color(0xFFB87A6C),
        radius = holeRadius,
        center = holeCenter,
        style = Stroke(width = 1.1.dp.toPx())
    )

    val cordColor = Color(0xFFB42825)
    val cordStroke = Stroke(width = 1.65.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round)
    val leftCord = Path().apply {
        moveTo(holeCenter.x - 0.8.dp.toPx(), holeCenter.y - 1.dp.toPx())
        cubicTo(
            holeCenter.x - 11.dp.toPx(),
            -5.dp.toPx(),
            holeCenter.x - 8.dp.toPx(),
            -16.dp.toPx(),
            holeCenter.x - 2.dp.toPx(),
            -19.dp.toPx()
        )
    }
    val rightCord = Path().apply {
        moveTo(holeCenter.x + 0.8.dp.toPx(), holeCenter.y - 1.dp.toPx())
        cubicTo(
            holeCenter.x + 7.dp.toPx(),
            -4.dp.toPx(),
            holeCenter.x + 6.dp.toPx(),
            -15.dp.toPx(),
            holeCenter.x - 2.dp.toPx(),
            -19.dp.toPx()
        )
    }
    drawPath(leftCord, color = cordColor, style = cordStroke)
    drawPath(rightCord, color = cordColor.copy(alpha = 0.92f), style = cordStroke)
    // 孔口小巧如意绳结珠
    drawCircle(
        color = Color(0xFF941B1B),
        radius = 2.6.dp.toPx(),
        center = Offset(holeCenter.x, holeCenter.y + 1.8.dp.toPx())
    )
}

@Composable
private fun LotSideVerticalCartouche(
    badgeChar: String,
    isYi: Boolean,
    terms: List<String>,
    modifier: Modifier = Modifier
) {
    val outerLineColor = if (isYi) Color(0xFFBD7568) else Color(0xFF9E8276)
    val innerLineColor = if (isYi) Color(0xFFD8A79D) else Color(0xFFC5B0A6)
    val badgeColor = if (isYi) Color(0xFFA42424) else Color(0xFF5A4036)
    val badgeBg = if (isYi) Color(0xFFFDF2EE) else Color(0xFFF7F0E8)
    val textInk = if (isYi) Color(0xFF4A372E) else Color(0xFF5A463E)

    val totalChars = terms.sumOf { it.length }
    val charFontSize = if (totalChars > 8) 10.8.sp else 11.5.sp
    val charLineHeight = if (totalChars > 8) 12.2.sp else 13.8.sp

    Box(
        contentAlignment = Alignment.TopCenter,
        modifier = modifier
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            fun cartouchePath(inset: Float): Path {
                val l = inset
                val r = size.width - inset
                val t = inset
                val b = size.height - inset
                val w = r - l
                val archH = w * 0.34f
                val step = 3.6.dp.toPx()
                return Path().apply {
                    moveTo(l + step, t + archH)
                    quadraticBezierTo(l + w * 0.5f, t - archH * 0.28f, r - step, t + archH)
                    lineTo(r, t + archH + step * 0.7f)
                    lineTo(r, b - archH - step * 0.7f)
                    lineTo(r - step, b - archH)
                    quadraticBezierTo(l + w * 0.5f, b + archH * 0.28f, l + step, b - archH)
                    lineTo(l, b - archH - step * 0.7f)
                    lineTo(l, t + archH + step * 0.7f)
                    close()
                }
            }
            drawPath(
                path = cartouchePath(0.8.dp.toPx()),
                color = outerLineColor,
                style = Stroke(width = 1.0.dp.toPx(), join = StrokeJoin.Round)
            )
            drawPath(
                path = cartouchePath(3.4.dp.toPx()),
                color = innerLineColor,
                style = Stroke(width = 0.55.dp.toPx(), join = StrokeJoin.Round)
            )
        }

        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            modifier = Modifier
                .fillMaxSize()
                .padding(top = 12.dp, bottom = 12.dp, start = 4.dp, end = 4.dp)
        ) {
            Box(
                contentAlignment = Alignment.Center,
                modifier = Modifier
                    .size(20.dp)
                    .clip(CircleShape)
                    .background(badgeBg)
                    .border(1.dp, badgeColor.copy(alpha = 0.78f), CircleShape)
            ) {
                Text(
                    text = badgeChar,
                    color = badgeColor,
                    fontFamily = FontFamily.Serif,
                    fontWeight = FontWeight.Bold,
                    fontSize = 11.5.sp
                )
            }

            Spacer(Modifier.height(4.dp))

            // 古风空心小圆珠分隔符
            Canvas(modifier = Modifier.size(4.dp)) {
                drawCircle(
                    color = outerLineColor,
                    radius = size.minDimension * 0.42f,
                    style = Stroke(width = 0.85.dp.toPx())
                )
            }

            Spacer(Modifier.height(4.dp))

            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center,
                modifier = Modifier.weight(1f)
            ) {
                terms.forEachIndexed { idx, word ->
                    word.forEach { ch ->
                        Text(
                            text = ch.toString(),
                            color = textInk,
                            fontFamily = FontFamily.Serif,
                            fontSize = charFontSize,
                            lineHeight = charLineHeight
                        )
                    }
                    if (idx < terms.lastIndex) {
                        Spacer(Modifier.height(3.dp))
                        Box(
                            modifier = Modifier
                                .size(2.5.dp)
                                .clip(CircleShape)
                                .background(outerLineColor.copy(alpha = 0.72f))
                        )
                        Spacer(Modifier.height(3.dp))
                    }
                }
            }
        }
    }
}

@Composable
private fun LotAuspiciousOrnament(width: androidx.compose.ui.unit.Dp) {
    Canvas(modifier = Modifier.width(width).height(8.dp)) {
        val cx = size.width * 0.5f
        val cy = size.height * 0.5f
        val r = 2.6.dp.toPx()
        val diamond = Path().apply {
            moveTo(cx, cy - r)
            lineTo(cx + r, cy)
            lineTo(cx, cy + r)
            lineTo(cx - r, cy)
            close()
        }
        drawPath(diamond, color = Color(0xFFA42424).copy(alpha = 0.82f))
        val lineColor = Color(0xFFC47D70).copy(alpha = 0.72f)
        val sw = 0.75.dp.toPx()
        drawLine(lineColor, Offset(0f, cy), Offset(cx - r - 3.dp.toPx(), cy), sw, StrokeCap.Round)
        drawLine(lineColor, Offset(cx + r + 3.dp.toPx(), cy), Offset(size.width, cy), sw, StrokeCap.Round)
    }
}

@Composable
private fun LotPoemVerticalColumn(line: String) {
    Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(1.dp)
    ) {
        line.take(8).forEach { ch ->
            Text(
                text = ch.toString(),
                color = Color(0xFF5A3E34),
                fontFamily = FontFamily.Serif,
                fontWeight = FontWeight.Medium,
                fontSize = 13.sp,
                lineHeight = 15.2.sp
            )
        }
    }
}

private fun toChineseSignNo(raw: String?): String {
    val cleaned = raw?.trim().orEmpty()
        .removePrefix("第")
        .removeSuffix("签")
        .trim()
    if (cleaned.isEmpty()) return "〇一"
    val digitsOnly = cleaned.filter { it.isDigit() }
    if (digitsOnly.isNotEmpty()) {
        val padded = digitsOnly.padStart(2, '0').takeLast(2)
        val cnDigits = charArrayOf('〇', '一', '二', '三', '四', '五', '六', '七', '八', '九')
        return buildString {
            padded.forEach { d -> append(cnDigits[d - '0']) }
        }
    }
    return cleaned
}

private fun resolveFortuneRank(rawRank: String?, rawSignNo: String?): String {
    val clean = rawRank?.trim().orEmpty()
    if (clean.isNotEmpty()) {
        return if (clean.length == 1 && clean == "吉") "大吉" else clean
    }
    // 兜底按签号映射：~88% 吉签（大吉/中吉/小吉），仅 ~12% 温和「平签」
    val num = rawSignNo?.filter { it.isDigit() }?.toIntOrNull() ?: 1
    return when (((num - 1) % 8 + 8) % 8) {
        0, 1, 2 -> "大吉"
        3, 4 -> "中吉"
        5, 6 -> "小吉"
        else -> "平签"
    }
}

private fun splitLotPoemLines(rawPoem: String): Pair<String, String> {
    val parts = rawPoem
        .replace("「", "")
        .replace("」", "")
        .split(Regex("[，。；！？,.;!?\\r\\n]+"))
        .map { it.trim() }
        .filter { it.isNotEmpty() }
    return when {
        parts.size >= 2 -> parts[0] to parts[1]
        parts.size == 1 && parts[0].length >= 10 -> {
            val mid = parts[0].length / 2
            parts[0].substring(0, mid) to parts[0].substring(mid)
        }
        parts.size == 1 -> parts[0] to ""
        else -> "青云得路玉堂春" to "万里东风一片新"
    }
}

private fun splitShortLotTerms(raw: String, fallback: List<String>): List<String> {
    val parsed = raw
        .split(Regex("[、，,·/\\s]+"))
        .map { it.trim().take(4) }
        .filter { it.isNotEmpty() }
        .take(3)
    return parsed.ifEmpty { fallback }
}

/**
 * 真实五音伴眠播放器面板（搭载 55 分钟单曲音频 + 主流播放器控件 + 喜马拉雅式循环飘字 + 15/30/0~55分齿轮定时）
 */
@Composable
internal fun FiveToneAudioSheet(onDismiss: () -> Unit) {
    val context = LocalContext.current
    val playback by FiveToneAudioEngine.state.collectAsState()

    val isDeviceChannel = playback.targetChannel == "device"
    var showCustomGearWheel by remember {
        mutableStateOf(playback.timerMinutes > 0 && playback.timerMinutes != 15 && playback.timerMinutes != 30)
    }

    // 进度条拖拽暂存态
    var draggingFraction by remember { mutableStateOf<Float?>(null) }

    val totalMs = playback.durationMs.coerceAtLeast(1000)
    val liveFraction = (playback.currentPositionMs.toFloat() / totalMs.toFloat()).coerceIn(0f, 1f)
    val displayFraction = draggingFraction ?: liveFraction
    val displayPosMs = (displayFraction * totalMs).roundToInt()

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .fillMaxSize()
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = onDismiss
                )
        ) {
            Column(
                modifier = Modifier
                    .padding(horizontal = 20.dp)
                    .fillMaxWidth()
                    .baizeGlass(style = GlassStyle.Strong, cornerRadius = 24.dp)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .padding(horizontal = 20.dp, vertical = 18.dp)
            ) {
                // 1. 顶部标题栏 + 右上角关闭小叉
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "《黄帝内经》五音伴眠",
                    fontFamily = FontFamily.Serif,
                    fontWeight = FontWeight.SemiBold,
                    fontSize = 17.5.sp,
                    color = BaizeColors.InkPrimary
                )
                Box(
                    modifier = Modifier
                        .size(28.dp)
                        .clip(CircleShape)
                        .background(Color(0x55FFFFFF))
                        .clickable(onClick = onDismiss),
                    contentAlignment = Alignment.Center
                ) {
                    Icon(
                        imageVector = Icons.Default.Close,
                        contentDescription = "关闭",
                        tint = BaizeColors.InkSecondary,
                        modifier = Modifier.size(17.dp)
                    )
                }
            }

            Spacer(Modifier.height(12.dp))

            // 2. 保留本机与桌面白泽双播放通道选项
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                GuofengPillChip(
                    text = "手机本机播放",
                    style = if (!isDeviceChannel) GlassStyle.Teal else GlassStyle.Default,
                    textColor = if (!isDeviceChannel) BaizeColors.AccentText else BaizeColors.InkMuted,
                    modifier = Modifier.weight(1f)
                ) {
                    FiveToneAudioEngine.setTargetChannel("phone", context)
                }
                GuofengPillChip(
                    text = "桌面白泽播放",
                    style = if (isDeviceChannel) GlassStyle.Teal else GlassStyle.Default,
                    textColor = if (isDeviceChannel) BaizeColors.AccentText else BaizeColors.InkMuted,
                    modifier = Modifier.weight(1f)
                ) {
                    FiveToneAudioEngine.setTargetChannel("device", context)
                }
            }

            Spacer(Modifier.height(16.dp))

            // 3. 主流音乐/听书音频播放器卡片（动态声波谱条 + 进度滑块 + 快退15s / 暂停开始键 / 快进15s）
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(18.dp))
                    .background(Color(0x52FFFFFF))
                    .border(1.dp, Color(0xAAFFFFFF), RoundedCornerShape(18.dp))
                    .padding(horizontal = 16.dp, vertical = 14.dp)
            ) {
                // 动态音频声波律动图案
                AudioWaveformVisualizer(isPlaying = playback.isPlaying)

                Spacer(Modifier.height(8.dp))

                // 播放进度条
                Slider(
                    value = displayFraction,
                    onValueChange = { frac -> draggingFraction = frac.coerceIn(0f, 1f) },
                    onValueChangeFinished = {
                        draggingFraction?.let { frac ->
                            FiveToneAudioEngine.seekToMs((frac * totalMs).roundToInt(), context)
                        }
                        draggingFraction = null
                    },
                    colors = SliderDefaults.colors(
                        thumbColor = BaizeColors.TealAction,
                        activeTrackColor = BaizeColors.TealAction,
                        inactiveTrackColor = BaizeColors.BiQing.copy(alpha = 0.28f)
                    ),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(26.dp)
                )

                // 当前播放时间 / 总时长
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 4.dp),
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Text(
                        text = formatAudioTimeMs(displayPosMs),
                        fontSize = 11.sp,
                        color = BaizeColors.InkSecondary
                    )
                    Text(
                        text = formatAudioTimeMs(totalMs),
                        fontSize = 11.sp,
                        color = BaizeColors.InkMuted
                    )
                }

                Spacer(Modifier.height(8.dp))

                // 常见播放器三键控制：快退15秒 · 中央圆形开始/暂停主控键 · 快进15秒
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(28.dp)
                ) {
                    Seek15IconButton(isForward = false) {
                        FiveToneAudioEngine.seekBySeconds(-15, context)
                    }

                    // 点击暂停/开始键直接播放或暂停
                    Box(
                        modifier = Modifier
                            .size(56.dp)
                            .clip(CircleShape)
                            .background(
                                Brush.linearGradient(
                                    listOf(BaizeColors.BiQing, BaizeColors.TealAction)
                                )
                            )
                            .border(1.5.dp, Color.White.copy(alpha = 0.8f), CircleShape)
                            .clickable { FiveToneAudioEngine.togglePlayPause(context) },
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            imageVector = if (playback.isPlaying) Icons.Default.Pause else Icons.Default.PlayArrow,
                            contentDescription = if (playback.isPlaying) "暂停" else "开始播放",
                            tint = Color.White,
                            modifier = Modifier.size(30.dp)
                        )
                    }

                    Seek15IconButton(isForward = true) {
                        FiveToneAudioEngine.seekBySeconds(15, context)
                    }
                }
            }

            Spacer(Modifier.height(12.dp))

            // 4. 播放器下方循环飘过五音释义字幕（喜马拉雅 / 听书音乐软件式无缝跑马灯）
            SeamlessFiveToneMarquee(
                text = "宫音健脾和胃   ·   商音润肺舒忧   ·   角音疏肝解郁   ·   徵音养心振奋   ·   羽音润肾安眠   ·   "
            )

            Spacer(Modifier.height(14.dp))

            // 5. 定时行：定时： 15分钟  30分钟  自定义
            val customSelected = showCustomGearWheel ||
                (playback.timerMinutes > 0 && playback.timerMinutes != 15 && playback.timerMinutes != 30)
            val customLabel = if (playback.timerMinutes > 0 && playback.timerMinutes != 15 && playback.timerMinutes != 30) {
                "${playback.timerMinutes}分钟"
            } else {
                "自定义"
            }

            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(
                    text = "定时：",
                    fontSize = 12.5.sp,
                    fontFamily = FontFamily.Serif,
                    color = BaizeColors.InkSecondary
                )
                GuofengPillChip(
                    text = "15分钟",
                    style = if (playback.timerMinutes == 15 && !showCustomGearWheel) GlassStyle.Jade else GlassStyle.Default,
                    textColor = if (playback.timerMinutes == 15 && !showCustomGearWheel) BaizeColors.AccentText else BaizeColors.InkMuted,
                    modifier = Modifier.weight(1f)
                ) {
                    showCustomGearWheel = false
                    val next = if (playback.timerMinutes == 15) 0 else 15
                    FiveToneAudioEngine.setTimerMinutes(next)
                }
                GuofengPillChip(
                    text = "30分钟",
                    style = if (playback.timerMinutes == 30 && !showCustomGearWheel) GlassStyle.Jade else GlassStyle.Default,
                    textColor = if (playback.timerMinutes == 30 && !showCustomGearWheel) BaizeColors.AccentText else BaizeColors.InkMuted,
                    modifier = Modifier.weight(1f)
                ) {
                    showCustomGearWheel = false
                    val next = if (playback.timerMinutes == 30) 0 else 30
                    FiveToneAudioEngine.setTimerMinutes(next)
                }
                GuofengPillChip(
                    text = customLabel,
                    style = if (customSelected) GlassStyle.Jade else GlassStyle.Default,
                    textColor = if (customSelected) BaizeColors.AccentText else BaizeColors.InkMuted,
                    modifier = Modifier.weight(1.1f)
                ) {
                    showCustomGearWheel = !showCustomGearWheel
                }
            }

            // 实时显示当前循环模式或剩余定时秒数
            Spacer(Modifier.height(6.dp))
            Text(
                text = when {
                    playback.timerMinutes <= 0 -> "默认循环播放"
                    playback.isPlaying && playback.remainingSeconds > 0 -> {
                        val rm = playback.remainingSeconds / 60
                        val rs = playback.remainingSeconds % 60
                        String.format(Locale.CHINA, "剩余 %02d:%02d", rm, rs)
                    }
                    else -> "定时 ${playback.timerMinutes} 分钟"
                },
                fontSize = 11.sp,
                fontFamily = FontFamily.Serif,
                color = if (playback.timerMinutes > 0) BaizeColors.AccentText else BaizeColors.InkMuted,
                modifier = Modifier.padding(start = 2.dp)
            )

            // 6. 点击「自定义」展开 0~55 分钟齿轮拨轮选择器（往上翻到底为 0，往下翻到底为 55，中间一分钟一格楞）
            AnimatedVisibility(visible = showCustomGearWheel) {
                Column(modifier = Modifier.padding(top = 10.dp)) {
                    GearMinuteWheelPicker(
                        initialMinute = playback.timerMinutes.coerceIn(0, 55),
                        onMinuteSelected = { minute ->
                            FiveToneAudioEngine.setTimerMinutes(minute)
                        }
                    )
                }
            }
            }
            BaizeToastWindowHost(bottomOffset = 32.dp)
        }
    }
}

/**
 * 动态音频声波谱条图案（常见音乐/听书播放器标志性视觉）
 */
@Composable
private fun AudioWaveformVisualizer(isPlaying: Boolean) {
    val infiniteTransition = rememberInfiniteTransition(label = "audio_wave")
    val phase by infiniteTransition.animateFloat(
        initialValue = 0f,
        targetValue = 6.283f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 1600, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "wave_phase"
    )
    val baseHeights = remember {
        floatArrayOf(
            0.24f, 0.38f, 0.54f, 0.34f, 0.72f, 0.50f, 0.88f, 0.62f, 0.96f,
            0.74f, 0.96f, 0.62f, 0.88f, 0.50f, 0.72f, 0.34f, 0.54f, 0.38f, 0.24f
        )
    }

    Canvas(
        modifier = Modifier
            .fillMaxWidth(0.76f)
            .height(34.dp)
    ) {
        val count = baseHeights.size
        val barWidth = 3.2.dp.toPx()
        val gap = ((size.width - barWidth * count) / (count - 1).coerceAtLeast(1)).coerceAtLeast(2f)
        val centerY = size.height * 0.5f

        for (i in 0 until count) {
            val animFactor = if (isPlaying) {
                0.55f + 0.45f * kotlin.math.sin(phase + i * 0.62f).let { (it + 1f) * 0.5f }
            } else {
                0.42f
            }
            val barH = (size.height * baseHeights[i] * animFactor).coerceAtLeast(4.dp.toPx())
            val x = i * (barWidth + gap)
            drawRoundRect(
                color = if (i % 2 == 0) BaizeColors.TealAction.copy(alpha = 0.82f)
                else BaizeColors.BiQing.copy(alpha = 0.72f),
                topLeft = Offset(x, centerY - barH * 0.5f),
                size = Size(barWidth, barH),
                cornerRadius = CornerRadius(barWidth * 0.5f, barWidth * 0.5f)
            )
        }
    }
}

/**
 * 经典播放器快退 15 秒 / 快进 15 秒圆弧箭头按钮
 */
@Composable
private fun Seek15IconButton(
    isForward: Boolean,
    onClick: () -> Unit
) {
    Box(
        modifier = Modifier
            .size(40.dp)
            .clip(CircleShape)
            .background(Color(0x66FFFFFF))
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center
    ) {
        Canvas(modifier = Modifier.size(26.dp)) {
            val strokeW = 1.6.dp.toPx()
            val c = BaizeColors.InkPrimary
            val pad = 3.dp.toPx()
            val arcSize = Size(size.width - pad * 2, size.height - pad * 2)
            if (isForward) {
                drawArc(
                    color = c,
                    startAngle = -65f,
                    sweepAngle = 290f,
                    useCenter = false,
                    topLeft = Offset(pad, pad),
                    size = arcSize,
                    style = Stroke(width = strokeW, cap = StrokeCap.Round)
                )
                // 右上顺时针小箭头
                val tipX = size.width * 0.68f
                val tipY = size.height * 0.16f
                drawLine(c, Offset(tipX - 4.dp.toPx(), tipY - 1.dp.toPx()), Offset(tipX + 1.dp.toPx(), tipY + 2.dp.toPx()), strokeW, StrokeCap.Round)
                drawLine(c, Offset(tipX + 1.dp.toPx(), tipY + 2.dp.toPx()), Offset(tipX - 2.dp.toPx(), tipY + 5.dp.toPx()), strokeW, StrokeCap.Round)
            } else {
                drawArc(
                    color = c,
                    startAngle = -115f,
                    sweepAngle = -290f,
                    useCenter = false,
                    topLeft = Offset(pad, pad),
                    size = arcSize,
                    style = Stroke(width = strokeW, cap = StrokeCap.Round)
                )
                // 左上逆时针小箭头
                val tipX = size.width * 0.32f
                val tipY = size.height * 0.16f
                drawLine(c, Offset(tipX + 4.dp.toPx(), tipY - 1.dp.toPx()), Offset(tipX - 1.dp.toPx(), tipY + 2.dp.toPx()), strokeW, StrokeCap.Round)
                drawLine(c, Offset(tipX - 1.dp.toPx(), tipY + 2.dp.toPx()), Offset(tipX + 2.dp.toPx(), tipY + 5.dp.toPx()), strokeW, StrokeCap.Round)
            }
        }
        Text(
            text = "15",
            fontSize = 8.5.sp,
            fontWeight = FontWeight.SemiBold,
            color = BaizeColors.InkPrimary,
            modifier = Modifier.padding(top = 2.dp)
        )
    }
}

/**
 * 喜马拉雅 / 听书音乐软件式无缝循环横向飘字跑马灯
 */
@Composable
private fun SeamlessFiveToneMarquee(text: String) {
    var singleWidthPx by remember { mutableIntStateOf(0) }
    val transition = rememberInfiniteTransition(label = "five_tone_marquee")
    val progress by transition.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 16000, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "marquee_offset"
    )

    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .fillMaxWidth()
            .height(30.dp)
            .clip(RoundedCornerShape(999.dp))
            .background(Color(0x3DFFFFFF))
            .padding(horizontal = 10.dp)
    ) {
        Text(
            text = "♪",
            fontSize = 12.sp,
            color = BaizeColors.TealAction,
            fontWeight = FontWeight.Bold
        )
        Spacer(Modifier.width(6.dp))
        Box(
            contentAlignment = Alignment.CenterStart,
            modifier = Modifier
                .weight(1f)
                .fillMaxHeight()
                .clipToBounds()
                .graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }
                .drawWithContent {
                    drawContent()
                    // 左右两端柔和渐隐羽化遮罩
                    drawRect(
                        brush = Brush.horizontalGradient(
                            0.0f to Color.Transparent,
                            0.08f to Color.Black,
                            0.92f to Color.Black,
                            1.0f to Color.Transparent
                        ),
                        blendMode = BlendMode.DstIn
                    )
                }
        ) {
            val shiftPx = if (singleWidthPx > 0) -(progress * singleWidthPx).roundToInt() else 0
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .wrapContentWidth(unbounded = true, align = Alignment.Start)
                    .offset { IntOffset(shiftPx, 0) }
            ) {
                Text(
                    text = text,
                    fontFamily = FontFamily.Serif,
                    fontSize = 12.5.sp,
                    color = BaizeColors.InkSecondary,
                    maxLines = 1,
                    softWrap = false,
                    modifier = Modifier.onSizeChanged { singleWidthPx = it.width }
                )
                Text(
                    text = text,
                    fontFamily = FontFamily.Serif,
                    fontSize = 12.5.sp,
                    color = BaizeColors.InkSecondary,
                    maxLines = 1,
                    softWrap = false
                )
            }
        }
    }
}

/**
 * 0 ~ 55 分钟仿真齿轮拨轮选择器（往上翻到底为 0，往下翻到底为 55，中间 1 分钟一格楞 + 触感反馈）
 */
@Composable
private fun GearMinuteWheelPicker(
    initialMinute: Int,
    onMinuteSelected: (Int) -> Unit
) {
    val haptic = LocalHapticFeedback.current
    val scope = rememberCoroutineScope()
    val itemHeight = 32.dp
    val visibleCount = 5
    val wheelHeight = itemHeight * visibleCount
    val verticalPad = itemHeight * (visibleCount / 2)
    val itemHeightPx = with(LocalDensity.current) { itemHeight.toPx() }

    val listState = rememberLazyListState(initialFirstVisibleItemIndex = initialMinute.coerceIn(0, 55))
    val flingBehavior = rememberSnapFlingBehavior(lazyListState = listState)

    // 实时计算正中心对准的分钟刻度（0..55）
    val centerMinute by remember {
        derivedStateOf {
            val layout = listState.layoutInfo
            if (layout.visibleItemsInfo.isEmpty()) {
                initialMinute.coerceIn(0, 55)
            } else {
                val viewportCenter = (layout.viewportStartOffset + layout.viewportEndOffset) / 2
                layout.visibleItemsInfo
                    .minByOrNull { abs((it.offset + it.size / 2) - viewportCenter) }
                    ?.index
                    ?.coerceIn(0, 55) ?: 0
            }
        }
    }

    // 每拨过 1 分钟刻度触发齿轮过楞微震感，停稳或变更即同步定时
    var initialized by remember { mutableStateOf(false) }
    LaunchedEffect(centerMinute) {
        if (initialized) {
            runCatching { haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove) }
            onMinuteSelected(centerMinute)
        } else {
            initialized = true
        }
    }

    Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(Color(0x52FFFFFF))
            .border(1.dp, Color(0xAAFFFFFF), RoundedCornerShape(16.dp))
            .padding(horizontal = 14.dp, vertical = 8.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(
                text = "上翻至 0 · 下翻至 55 分钟",
                fontSize = 10.5.sp,
                fontFamily = FontFamily.Serif,
                color = BaizeColors.InkMuted
            )
            Text(
                text = if (centerMinute == 0) "循环播放" else "${centerMinute} 分钟",
                fontSize = 11.5.sp,
                fontFamily = FontFamily.Serif,
                fontWeight = FontWeight.SemiBold,
                color = BaizeColors.AccentText
            )
        }

        Spacer(Modifier.height(4.dp))

        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .fillMaxWidth()
                .height(wheelHeight)
        ) {
            // 中央选中槽高亮与两侧齿轮刻度楞线
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(itemHeight)
                    .clip(RoundedCornerShape(10.dp))
                    .background(Color(0x385CB5CE))
                    .border(1.dp, BaizeColors.BiQing.copy(alpha = 0.55f), RoundedCornerShape(10.dp))
            )

            Canvas(modifier = Modifier.fillMaxSize()) {
                // 左右两侧齿轮拨片刻度纹（营造 1 分钟一格楞的机械滚轮观感）
                val tickCount = 9
                val stepY = size.height / (tickCount + 1)
                for (i in 1..tickCount) {
                    val y = stepY * i
                    val isCenter = i == (tickCount + 1) / 2
                    val tickLen = if (isCenter) 14.dp.toPx() else 7.dp.toPx()
                    val alpha = if (isCenter) 0.85f else 0.30f
                    val color = BaizeColors.TealAction.copy(alpha = alpha)
                    val sw = if (isCenter) 1.8.dp.toPx() else 1.1.dp.toPx()
                    drawLine(color, Offset(6.dp.toPx(), y), Offset(6.dp.toPx() + tickLen, y), sw, StrokeCap.Round)
                    drawLine(color, Offset(size.width - 6.dp.toPx() - tickLen, y), Offset(size.width - 6.dp.toPx(), y), sw, StrokeCap.Round)
                }
            }

            LazyColumn(
                state = listState,
                flingBehavior = flingBehavior,
                contentPadding = PaddingValues(vertical = verticalPad),
                horizontalAlignment = Alignment.CenterHorizontally,
                modifier = Modifier.fillMaxSize()
            ) {
                items(count = 56, key = { it }) { minute ->
                    val itemOffsetRatio by remember(minute) {
                        derivedStateOf {
                            val layout = listState.layoutInfo
                            val itemInfo = layout.visibleItemsInfo.firstOrNull { it.index == minute }
                            if (itemInfo == null || itemHeightPx <= 0f) {
                                2f
                            } else {
                                val vpCenter = (layout.viewportStartOffset + layout.viewportEndOffset) * 0.5f
                                val itemCenter = itemInfo.offset + itemInfo.size * 0.5f
                                ((itemCenter - vpCenter) / (itemHeightPx * 2.2f)).coerceIn(-1.2f, 1.2f)
                            }
                        }
                    }
                    val absRatio = abs(itemOffsetRatio).coerceIn(0f, 1f)
                    val isSelected = minute == centerMinute

                    Box(
                        contentAlignment = Alignment.Center,
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(itemHeight)
                            .graphicsLayer {
                                rotationX = -itemOffsetRatio * 38f
                                val sc = 1.06f - absRatio * 0.24f
                                scaleX = sc
                                scaleY = sc
                                alpha = (1f - absRatio * 0.72f).coerceIn(0.22f, 1f)
                            }
                            .clickable {
                                scope.launch { listState.animateScrollToItem(minute) }
                                onMinuteSelected(minute)
                            }
                    ) {
                        Text(
                            text = if (minute == 0) "0 分钟 · 循环" else "${minute} 分钟",
                            fontFamily = FontFamily.Serif,
                            fontWeight = if (isSelected) FontWeight.SemiBold else FontWeight.Normal,
                            fontSize = if (isSelected) 15.sp else 13.5.sp,
                            color = if (isSelected) BaizeColors.InkPrimary else BaizeColors.InkSecondary
                        )
                    }
                }
            }
        }
    }
}

private fun formatAudioTimeMs(ms: Int): String {
    val totalSec = (ms / 1000).coerceAtLeast(0)
    val min = totalSec / 60
    val sec = totalSec % 60
    return String.format(Locale.CHINA, "%02d:%02d", min, sec)
}

private fun symbolLabel(symbol: String?) = when (symbol) {
    "zhuque" -> "南方朱雀"
    "baihu" -> "西方白虎"
    "xuanwu" -> "北方玄武"
    else -> "东方苍龙"
}
