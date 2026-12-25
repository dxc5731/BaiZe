@file:OptIn(ExperimentalMaterial3Api::class)
package com.baize.app.feature.spirit

import android.Manifest
import android.content.Intent
import android.graphics.Typeface
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Call
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ContentCopy
import androidx.compose.material.icons.filled.GraphicEq
import androidx.compose.material.icons.filled.History
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.VolumeOff
import androidx.compose.material.icons.filled.VolumeUp
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.baize.app.core.audio.BaizeTtsManager
import com.baize.app.core.audio.BaizeVoiceSessionController
import com.baize.app.core.audio.BaizeVoiceTimbreSheet
import com.baize.app.core.audio.VoiceSessionState
import com.baize.app.core.audio.VoiceUtteranceResult
import com.baize.app.core.audio.resolveVoiceOption
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.BaizeRealtimeClient
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.data.model.ChatConversationMetaDto
import com.baize.app.data.model.MessageUi
import com.baize.app.data.model.SpeakerContextDto
import com.baize.app.data.model.SpeakerMatchDto
import com.baize.app.data.model.StarDto
import com.baize.app.data.model.VoiceprintStatusDto
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.ui.components.BaizeHeadAvatar
import com.baize.app.ui.components.BaizeToast
import com.baize.app.ui.components.BaizeToastWindowHost
import com.baize.app.ui.components.GlassStyle
import com.baize.app.ui.components.baizeGlass
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import java.util.UUID
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

/**
 * 极简沉浸语音【伴聊】首页：
 * - 单屏纯净白泽实拍/精绘动作视频舞台，去除一切冗余卡片、灵签、日期、共呼吸、五音伴眠与文本输入框；
 * - 授予麦克风权限后直接进入半双工连续语音聊天（说完自动发送、白泽播报期间静默防回声、播完自动恢复倾听）；
 * - 白泽回复文字流式浮现在白泽右上方悬浮玉白气泡中，动作视频随开心/难过/鼓励/倾听实时联动。
 */
@Composable
fun SpiritScreen(
    modifier: Modifier = Modifier,
    condensedToastStar: StarDto? = null,
    onDismissCondensedToast: () -> Unit = {},
    onStarCondensedToStarfield: (String) -> Unit = {},
    onInlineCondensed: (StarDto) -> Unit = {}
) {
    val context = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val clipboard = LocalClipboardManager.current
    val scope = rememberCoroutineScope()
    val repo = remember { ConversationRepository() }

    val voiceMessages = remember { mutableStateListOf<MessageUi>() }
    var activeConvId by remember { mutableStateOf<String?>(null) }
    var remoteSessionId by remember { mutableStateOf("local-draft-session") }
    var streaming by remember { mutableStateOf(false) }
    var condensing by remember { mutableStateOf(false) }
    var streamJob by remember { mutableStateOf<Job?>(null) }

    // 白泽右上角气泡与动作视频状态
    var bubbleText by remember { mutableStateOf<String?>(null) }
    var bubbleMessageId by remember { mutableStateOf<String?>(null) }
    var bubbleIsThinking by remember { mutableStateOf(false) }
    var bubbleIsSafetyAlert by remember { mutableStateOf(false) }
    var activeMotion by remember { mutableStateOf(BaizeMotionState.IDLE) }
    var motionTriggerSeq by remember { mutableIntStateOf(0) }
    var currentExpression by remember { mutableStateOf("calm") }

    var showVoiceTimbreSheet by remember { mutableStateOf(false) }
    var showTranscriptSheet by remember { mutableStateOf(false) }
    var showVoiceprintSheet by remember { mutableStateOf(false) }
    var voiceprintStatus by remember { mutableStateOf<VoiceprintStatusDto?>(null) }
    var currentSpeaker by remember { mutableStateOf<SpeakerMatchDto?>(null) }
    var permissionRequestedOnce by remember { mutableStateOf(false) }
    var permissionDeniedExplicitly by remember { mutableStateOf(false) }

    val ttsEnabled by TokenManager.ttsEnabledFlow.collectAsState()
    val voiceId by TokenManager.voiceIdFlow.collectAsState()
    val isTtsSpeaking by BaizeTtsManager.isSpeaking.collectAsState()

    val nickname by TokenManager.nicknameFlow.collectAsState()
    val displayNickname = if (nickname.isNullOrBlank()) {
        TokenManager.nickname().ifBlank { "旅人" }
    } else {
        nickname.toString().trim()
    }

    val appleGreetingFontFamily = remember {
        FontFamily(Typeface.create("sans-serif-medium", Typeface.NORMAL))
    }

    fun triggerMotion(motion: BaizeMotionState) {
        activeMotion = motion
        motionTriggerSeq += 1
    }

    fun persistVoiceConversation(star: StarDto? = null) {
        val convId = activeConvId ?: return
        val validMsgs = voiceMessages.filter {
            (it.role == "user" || it.role == "assistant") && it.content.isNotBlank()
        }
        if (validMsgs.isEmpty()) return

        val existing = LocalCacheStore.loadConversations().firstOrNull { it.id == convId }
        val firstUserClean = validMsgs.firstOrNull { it.role == "user" }
            ?.content
            ?.replace(Regex("[\\r\\n]+"), " ")
            ?.trim()
            .orEmpty()
        val autoTitle = firstUserClean.take(14).ifBlank { "与白泽的语音倾谈" }
        val resolvedTitle = existing?.title?.takeIf { it.isNotBlank() && it != "新对话" } ?: autoTitle
        val previewText = validMsgs.lastOrNull()?.content.orEmpty().replace(Regex("[\\r\\n]+"), " ").trim().take(40)
        val now = repo.nowIso()

        val meta = ChatConversationMetaDto(
            id = convId,
            remoteSessionId = remoteSessionId.takeIf { it.isNotBlank() && it != "local-draft-session" }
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

    // 使用可变 lambda 槽避免控制器与 sendVoiceTurn 循环引用
    val sendTurnRef = remember { mutableStateOf<(VoiceUtteranceResult) -> Unit>({}) }
    val voiceController = remember {
        BaizeVoiceSessionController(
            context = context,
            onUtteranceFinalized = { utterance -> sendTurnRef.value(utterance) }
        )
    }
    val voiceSnap by voiceController.snapshot.collectAsState()

    fun sendVoiceTurn(utterance: VoiceUtteranceResult) {
        val clean = utterance.text.trim()
        if (clean.isEmpty() || streaming || condensing) {
            voiceController.onAiTurnCompleted()
            return
        }

        val speaker = utterance.speaker
        if (speaker != null) {
            currentSpeaker = speaker
        }
        val speakerRole = speaker?.role ?: "unknown"
        val isGuestTurn = speakerRole == "guest"
        val isPrivacyIsolatedTurn = isGuestTurn || speakerRole == "uncertain"
        val speakerContextDto = speaker?.takeIf { it.role in setOf("owner", "uncertain", "guest") }?.let {
            SpeakerContextDto(
                role = it.role,
                displayName = it.ownerName ?: displayNickname,
                confidence = it.confidence,
                verifiedOwner = it.verifiedOwner,
                reason = it.reason
            )
        }

        val convId = activeConvId ?: "conv-${UUID.randomUUID().toString().take(8)}".also {
            if (!isPrivacyIsolatedTurn) activeConvId = it
        }
        // 访客或声纹待确认的发言绝不写入主人本地会话历史与存星列表，杜绝记忆污染
        var userIndex = -1
        var aiIndex = -1
        val assistantId = UUID.randomUUID().toString()
        if (!isPrivacyIsolatedTurn) {
            voiceMessages.add(
                MessageUi(
                    id = UUID.randomUUID().toString(),
                    sessionId = convId,
                    role = "user",
                    content = clean,
                    createdAt = repo.nowIso(),
                    sendStatus = "sending"
                )
            )
            userIndex = voiceMessages.lastIndex
            persistVoiceConversation()

            voiceMessages.add(
                MessageUi(
                    id = assistantId,
                    sessionId = convId,
                    role = "assistant",
                    content = "",
                    createdAt = repo.nowIso(),
                    sendStatus = "sending"
                )
            )
            aiIndex = voiceMessages.lastIndex
        }

        streaming = true
        bubbleMessageId = assistantId
        bubbleText = ""
        bubbleIsThinking = true
        bubbleIsSafetyAlert = false
        currentExpression = "thinking"
        triggerMotion(BaizeMotionState.LISTEN)
        voiceController.onAiThinkingStarted()

        streamJob?.cancel()
        streamJob = scope.launch {
            if (remoteSessionId == "local-draft-session" && !TokenManager.get().isNullOrBlank()) {
                remoteSessionId = repo.openFreshRemoteSession()
            }

            var offlineFailed = false
            var ttsStreamStarted = false
            var appliedEmotionMotion = false
            val sentenceBuf = StringBuilder()
            val liveReplyBuf = StringBuilder()

            fun flushReadySentences(forceAll: Boolean) {
                if (!TokenManager.isTtsEnabled()) {
                    sentenceBuf.setLength(0)
                    return
                }
                while (sentenceBuf.isNotEmpty()) {
                    val str = sentenceBuf.toString()
                    val breakIdx = str.indexOfFirst { it in charArrayOf('。', '！', '？', '!', '?', '；', ';', '\n', '～') }
                    if (breakIdx >= 0 && (breakIdx >= 4 || forceAll)) {
                        val segment = str.substring(0, breakIdx + 1).trim()
                        sentenceBuf.delete(0, breakIdx + 1)
                        if (segment.isNotEmpty()) {
                            BaizeTtsManager.enqueueStreamSentence(segment)
                        }
                    } else if (forceAll) {
                        val rest = str.trim()
                        sentenceBuf.setLength(0)
                        if (rest.isNotEmpty()) {
                            BaizeTtsManager.enqueueStreamSentence(rest)
                        }
                    } else {
                        break
                    }
                }
            }

            repo.streamChatReply(
                sessionId = remoteSessionId,
                userText = clean,
                uploadedImageUrls = emptyList(),
                triggerSource = "voice_companion",
                isGuest = isGuestTurn,
                speakerContext = speakerContextDto,
                voiceEmotion = utterance.emotion
            ).collect { chunk ->
                chunk.remoteSessionId?.let {
                    remoteSessionId = it
                    return@collect
                }
                if (chunk.isOfflineQueued) {
                    offlineFailed = true
                    if (userIndex in voiceMessages.indices) {
                        voiceMessages[userIndex] = voiceMessages[userIndex].copy(sendStatus = "failed_offline")
                    }
                    if (aiIndex in voiceMessages.indices) {
                        voiceMessages.removeAt(aiIndex)
                    }
                    bubbleIsThinking = false
                    bubbleText = "网络好像开小差了，联网后再和我聊聊吧～"
                    triggerMotion(BaizeMotionState.SAD)
                    BaizeToast.show(chunk.errorMessage ?: "当前离线，消息已暂存本地")
                    return@collect
                }

                if (userIndex in voiceMessages.indices && voiceMessages[userIndex].sendStatus != "sent") {
                    voiceMessages[userIndex] = voiceMessages[userIndex].copy(sendStatus = "sent")
                }

                // 首行 expression_hint 或 response_meta 到达即刻切白泽动作视频 + 语调
                val nextExpr = chunk.expression.ifBlank { currentExpression }
                if (nextExpr != currentExpression && nextExpr != "calm") {
                    currentExpression = nextExpr
                    BaizeTtsManager.updateStreamExpression(nextExpr)
                    val targetMotion = resolveBaizeMotion(nextExpr)
                    if (targetMotion != BaizeMotionState.IDLE) {
                        appliedEmotionMotion = true
                        triggerMotion(targetMotion)
                    }
                } else if (!appliedEmotionMotion && chunk.done && nextExpr != "calm") {
                    currentExpression = nextExpr
                    val targetMotion = resolveBaizeMotion(nextExpr)
                    if (targetMotion != BaizeMotionState.IDLE) {
                        appliedEmotionMotion = true
                        triggerMotion(targetMotion)
                    }
                }

                if (chunk.deltaText.isNotEmpty()) {
                    bubbleIsThinking = false
                    if (!ttsStreamStarted) {
                        ttsStreamStarted = true
                        voiceController.onAiSpeakingStarted()
                        if (!appliedEmotionMotion) {
                            val fallbackMotion = resolveBaizeMotion(currentExpression)
                            triggerMotion(if (fallbackMotion == BaizeMotionState.LISTEN) BaizeMotionState.IDLE else fallbackMotion)
                        }
                        if (TokenManager.isTtsEnabled()) {
                            BaizeTtsManager.beginVoiceStream(
                                context = context,
                                messageId = chunk.assistantMessageId ?: assistantId,
                                expression = currentExpression
                            )
                        }
                    }
                    sentenceBuf.append(chunk.deltaText)
                    liveReplyBuf.append(chunk.deltaText)
                    flushReadySentences(forceAll = false)
                }

                if (aiIndex in voiceMessages.indices) {
                    val old = voiceMessages[aiIndex]
                    val nextContent = when {
                        chunk.errorMessage != null && old.content.isBlank() -> chunk.errorMessage
                        else -> old.content + chunk.deltaText
                    }
                    val safety = chunk.isSafetyAlert || old.isSafetyAlert
                    bubbleIsSafetyAlert = safety
                    if (safety) {
                        triggerMotion(BaizeMotionState.SAD)
                    }
                    val updatedMsg = old.copy(
                        id = chunk.assistantMessageId ?: old.id,
                        content = nextContent,
                        expression = nextExpr,
                        actionCard = chunk.actionCard ?: old.actionCard,
                        isSafetyAlert = safety,
                        sendStatus = when {
                            chunk.errorMessage != null -> "failed_stream"
                            chunk.done -> "sent"
                            else -> "sending"
                        }
                    )
                    voiceMessages[aiIndex] = updatedMsg
                    if (nextContent.isNotBlank()) {
                        bubbleText = nextContent
                        bubbleMessageId = updatedMsg.id
                        bubbleIsThinking = false
                    }
                } else {
                    // 访客/待确认隐私隔离态：仅驱动白泽右上角气泡与安全提示，不落盘主人聊天记录
                    if (chunk.isSafetyAlert) {
                        bubbleIsSafetyAlert = true
                        triggerMotion(BaizeMotionState.SAD)
                    }
                    val isolatedText = liveReplyBuf.toString().ifBlank { chunk.errorMessage.orEmpty() }
                    if (isolatedText.isNotBlank()) {
                        bubbleText = isolatedText
                        bubbleMessageId = chunk.assistantMessageId ?: assistantId
                        bubbleIsThinking = false
                    }
                }
            }

            bubbleIsThinking = false
            val finalReplyText = if (aiIndex in voiceMessages.indices) {
                voiceMessages[aiIndex].content
            } else {
                liveReplyBuf.toString()
            }
            if (!offlineFailed && finalReplyText.isNotBlank()) {
                if (ttsStreamStarted) {
                    flushReadySentences(forceAll = true)
                    BaizeTtsManager.finishVoiceStream()
                } else if (TokenManager.isTtsEnabled()) {
                    voiceController.onAiSpeakingStarted()
                    BaizeTtsManager.speak(
                        context = context,
                        rawText = finalReplyText,
                        messageId = bubbleMessageId ?: assistantId,
                        expression = currentExpression
                    )
                }
            } else {
                if (aiIndex in voiceMessages.indices && voiceMessages[aiIndex].content.isBlank()) {
                    voiceMessages.removeAt(aiIndex)
                }
                BaizeTtsManager.finishVoiceStream()
            }

            streaming = false
            if (!isPrivacyIsolatedTurn) {
                persistVoiceConversation()
            }

            // 等待白泽语音播报完整结束后，延迟自动恢复倾听，杜绝麦克风回采自问自答
            if (BaizeTtsManager.isSpeaking.value) {
                BaizeTtsManager.isSpeaking.first { !it }
            }
            if (!streaming) {
                voiceController.onAiTurnCompleted()
            }
        }
    }

    sendTurnRef.value = ::sendVoiceTurn

    fun interruptAndListen() {
        streamJob?.cancel()
        streamJob = null
        streaming = false
        bubbleIsThinking = false
        BaizeTtsManager.stop()
        persistVoiceConversation()
        voiceController.startListening()
    }

    fun saveVoiceConversation() {
        if (condensing || streaming) return
        condensing = true
        BaizeTtsManager.stop()
        voiceController.pauseListening("正在把本次聊天凝星入野…")
        scope.launch {
            val result = repo.saveConversation(remoteSessionId, voiceMessages.toList())
            condensing = false
            if (result.isFailure) {
                persistVoiceConversation()
                BaizeToast.show("对话已保留，联网后可再次保存入星野")
                voiceController.startListening()
                return@launch
            }
            val star = result.getOrNull()
            persistVoiceConversation(star)
            voiceMessages.clear()
            activeConvId = null
            remoteSessionId = "local-draft-session"
            bubbleText = null
            bubbleIsSafetyAlert = false
            LocalCacheStore.setActiveConversationId(null)
            if (star != null) {
                triggerMotion(BaizeMotionState.HAPPY)
                onInlineCondensed(star)
            } else {
                BaizeToast.show("对话已保存")
                voiceController.startListening()
            }
        }
    }

    val micPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            permissionDeniedExplicitly = false
            voiceController.syncPermissionAndAutoStart(autoStartIfGranted = true)
            bubbleText = "我准备好听你说话啦，随时开口聊吧～"
            triggerMotion(BaizeMotionState.HAPPY)
        } else {
            permissionDeniedExplicitly = true
            voiceController.syncPermissionAndAutoStart(autoStartIfGranted = false)
            BaizeToast.show("开启麦克风权限后即可直接和白泽语音聊天")
        }
    }

    // 首次进入伴聊页自动检查并请求语音权限；已授权则直接开启连续语音伴聊
    LaunchedEffect(Unit) {
        BaizeTtsManager.init(context)
        if (!TokenManager.get().isNullOrBlank()) {
            runCatching { repo.fetchUserConfig() }
            runCatching { voiceprintStatus = repo.fetchVoiceprintStatus() }
        }
        if (voiceController.hasMicPermission()) {
            voiceController.syncPermissionAndAutoStart(autoStartIfGranted = true)
        } else {
            voiceController.syncPermissionAndAutoStart(autoStartIfGranted = false)
            if (!permissionRequestedOnce) {
                permissionRequestedOnce = true
                delay(280)
                micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
            }
        }
    }

    // 监听语音倾听态自动切换白泽歪头倾听视频（不打断正在播放的开心/难过/鼓励动作）
    LaunchedEffect(voiceSnap.state, streaming) {
        when (voiceSnap.state) {
            VoiceSessionState.LISTENING -> {
                if (activeMotion == BaizeMotionState.IDLE) {
                    triggerMotion(BaizeMotionState.LISTEN)
                }
            }
            VoiceSessionState.IDLE,
            VoiceSessionState.PAUSED,
            VoiceSessionState.NO_PERMISSION,
            VoiceSessionState.ENGINE_UNAVAILABLE -> {
                if (!streaming && activeMotion == BaizeMotionState.LISTEN) {
                    activeMotion = BaizeMotionState.IDLE
                }
            }
            else -> Unit
        }
    }

    // 接收桌搭实体白泽互动同步
    LaunchedEffect(Unit) {
        BaizeRealtimeClient.remoteInteractionEvents.collect {
            bubbleText = "桌边实体白泽也在轻轻摇铃回应你呢～"
            bubbleIsThinking = false
            bubbleIsSafetyAlert = false
            triggerMotion(BaizeMotionState.HAPPY)
        }
    }

    // 前后台切换安全释放麦克风与朗读
    DisposableEffect(lifecycle) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_PAUSE -> {
                    BaizeTtsManager.stop()
                    voiceController.onForegroundChanged(false)
                }
                Lifecycle.Event.ON_RESUME -> {
                    voiceController.onForegroundChanged(true)
                    if (voiceController.hasMicPermission()) {
                        permissionDeniedExplicitly = false
                        voiceController.syncPermissionAndAutoStart(autoStartIfGranted = true)
                    }
                }
                else -> Unit
            }
        }
        lifecycle.addObserver(observer)
        onDispose {
            lifecycle.removeObserver(observer)
            streamJob?.cancel()
            BaizeTtsManager.stop()
            voiceController.release()
            persistVoiceConversation()
        }
    }

    val screenWidthDp = LocalConfiguration.current.screenWidthDp.dp
    val hasConversationTurns = voiceMessages.any { it.role == "user" }
    val showBubble = bubbleIsThinking || !bubbleText.isNullOrBlank()

    Box(modifier = modifier.fillMaxSize()) {
        // 1. 全屏白泽多情绪动作视频舞台（核心唯一主体）
        BaizeVideoStage(
            motionState = activeMotion,
            motionTriggerSeq = motionTriggerSeq,
            onMotionCompleted = { finished ->
                if (activeMotion == finished) {
                    activeMotion = if (voiceSnap.state == VoiceSessionState.LISTENING) {
                        BaizeMotionState.LISTEN
                    } else {
                        BaizeMotionState.IDLE
                    }
                }
            },
            onTouchFeedback = { zoneTag, msg, targetMotion ->
                bubbleIsThinking = false
                bubbleIsSafetyAlert = false
                bubbleText = msg
                bubbleMessageId = null
                triggerMotion(targetMotion)
                BaizeRealtimeClient.sendInteraction(if (zoneTag.contains("顺毛")) "stroke" else "poke")
                scope.launch {
                    val captured = msg
                    delay(4200)
                    if (bubbleText == captured && !streaming && !isTtsSpeaking) {
                        bubbleText = null
                    }
                }
            },
            modifier = Modifier.fillMaxSize()
        )

        // 2. 极简透明顶栏（左轻柔问候 + 声纹对象身份小胶囊；右音色 / 静音 / 存星）
        val activeSpeaker = currentSpeaker ?: voiceSnap.lastSpeaker
        val isGuestDisplay = activeSpeaker?.role == "guest"
        Row(
            verticalAlignment = Alignment.Top,
            horizontalArrangement = Arrangement.SpaceBetween,
            modifier = Modifier
                .align(Alignment.TopCenter)
                .fillMaxWidth()
                .statusBarsPadding()
                .padding(horizontal = 20.dp, vertical = 12.dp)
        ) {
            Column(modifier = Modifier.weight(1f).padding(end = 10.dp)) {
                Text(
                    text = if (isGuestDisplay) "你好，来访的朋友" else "你好，$displayNickname",
                    style = TextStyle(
                        color = Color(0xFF214252),
                        fontFamily = appleGreetingFontFamily,
                        fontWeight = FontWeight.Medium,
                        fontSize = 20.sp,
                        letterSpacing = 0.02.em,
                        shadow = Shadow(
                            color = Color(0x88FFFFFF),
                            offset = Offset(0f, 1.5f),
                            blurRadius = 4f
                        )
                    ),
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                Spacer(Modifier.height(5.dp))
                val (badgeStyle, badgeColor, badgeText) = when {
                    activeSpeaker?.role == "owner" -> {
                        val pct = activeSpeaker.confidence?.let { " · ${(it * 100).toInt()}%" }.orEmpty()
                        Triple(GlassStyle.Jade, Color(0xFF1F6359), "✓ 主人本人$pct")
                    }
                    activeSpeaker?.role == "uncertain" -> {
                        val pct = activeSpeaker.confidence?.let { " · ${(it * 100).toInt()}%" }.orEmpty()
                        Triple(GlassStyle.Default, Color(0xFF8C5B12), "? 待确认身份$pct")
                    }
                    activeSpeaker?.role == "guest" -> {
                        Triple(GlassStyle.Strong, Color(0xFF963D35), "访客模式 · 已隔离隐私")
                    }
                    voiceprintStatus?.enrolled == true && voiceprintStatus?.enabled == false -> {
                        Triple(GlassStyle.Default, BaizeColors.InkMuted, "声纹保护已暂停")
                    }
                    voiceprintStatus?.enrolled == true -> {
                        Triple(GlassStyle.Teal, BaizeColors.TealAction, "声纹认主待命中")
                    }
                    else -> {
                        Triple(GlassStyle.Default, BaizeColors.InkSecondary, "录入主人声纹 ▸")
                    }
                }
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .height(24.dp)
                        .baizeGlass(style = badgeStyle, cornerRadius = 12.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .clickable {
                            BaizeTtsManager.stop()
                            voiceController.pauseListening("正在管理声纹认主…")
                            showVoiceprintSheet = true
                        }
                        .padding(horizontal = 9.dp)
                ) {
                    Icon(
                        imageVector = Icons.Default.GraphicEq,
                        contentDescription = "声纹身份",
                        tint = badgeColor,
                        modifier = Modifier.size(12.dp)
                    )
                    Spacer(Modifier.width(4.dp))
                    Text(
                        text = badgeText,
                        color = badgeColor,
                        fontFamily = FontFamily.Serif,
                        fontSize = 11.sp,
                        maxLines = 1
                    )
                }
            }

            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(7.dp)
            ) {
                val voiceBadgeShort = resolveVoiceOption(voiceId).badge.removeSuffix("音")
                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier
                        .height(30.dp)
                        .baizeGlass(style = GlassStyle.Default, cornerRadius = 15.dp)
                        .clip(RoundedCornerShape(15.dp))
                        .clickable { showVoiceTimbreSheet = true }
                        .padding(horizontal = 10.dp)
                ) {
                    Text(
                        text = "$voiceBadgeShort ▾",
                        color = BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontSize = 11.5.sp
                    )
                }

                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier
                        .size(30.dp)
                        .baizeGlass(
                            style = if (ttsEnabled) GlassStyle.Teal else GlassStyle.Default,
                            cornerRadius = 15.dp
                        )
                        .clip(CircleShape)
                        .clickable {
                            val next = !ttsEnabled
                            TokenManager.setTtsEnabled(next)
                            if (!next) {
                                BaizeTtsManager.stop()
                                BaizeToast.show("已静音朗读")
                            } else {
                                BaizeToast.show("已开启白泽语音朗读")
                            }
                        }
                ) {
                    Icon(
                        imageVector = if (ttsEnabled) Icons.Default.VolumeUp else Icons.Default.VolumeOff,
                        contentDescription = if (ttsEnabled) "静音" else "开启朗读",
                        tint = if (ttsEnabled) BaizeColors.TealAction else BaizeColors.InkMuted,
                        modifier = Modifier.size(15.dp)
                    )
                }

                if (hasConversationTurns && !streaming) {
                    Box(
                        contentAlignment = Alignment.Center,
                        modifier = Modifier
                            .height(30.dp)
                            .baizeGlass(style = GlassStyle.Jade, cornerRadius = 15.dp)
                            .clip(RoundedCornerShape(15.dp))
                            .clickable(enabled = !condensing) { saveVoiceConversation() }
                            .padding(horizontal = 10.dp)
                    ) {
                        Text(
                            text = if (condensing) "凝星中" else "存星",
                            color = BaizeColors.AccentText,
                            fontFamily = FontFamily.Serif,
                            fontWeight = FontWeight.Medium,
                            fontSize = 11.5.sp
                        )
                    }
                }
            }
        }

        // 3. 白泽右上角悬浮流式回复气泡（固定锚定在白泽右耳斜上方空白水彩处，不挡脸）
        AnimatedVisibility(
            visible = showBubble,
            enter = fadeIn(tween(190)) + scaleIn(tween(220), initialScale = 0.92f),
            exit = fadeOut(tween(200)) + scaleOut(tween(180), targetScale = 0.95f),
            modifier = Modifier
                .align(Alignment.TopEnd)
                .statusBarsPadding()
                .padding(top = 62.dp, end = 16.dp)
        ) {
            BaizeTopRightReplyBubble(
                text = bubbleText.orEmpty(),
                isThinking = bubbleIsThinking,
                isSpeaking = isTtsSpeaking && bubbleMessageId != null,
                maxWidth = (screenWidthDp * 0.62f).coerceIn(180.dp, 260.dp),
                onTapSpeak = {
                    val txt = bubbleText?.trim().orEmpty()
                    if (txt.isNotEmpty() && !bubbleIsThinking) {
                        BaizeTtsManager.speak(
                            context = context,
                            rawText = txt,
                            messageId = bubbleMessageId ?: "bubble_replay",
                            forceSpeak = true,
                            expression = currentExpression
                        )
                    }
                }
            )
        }

        // 4. 底部纯语音交互区（零输入框：1行实时转写字幕 + 中央灵犀声纹球 + 两侧极简控制）
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .fillMaxWidth()
                .navigationBarsPadding()
                .padding(start = 24.dp, end = 24.dp, bottom = 90.dp)
        ) {
            // 红旗高危安全兜底拨号浮层（仅在命中安全拦截时浮现）
            AnimatedVisibility(visible = bubbleIsSafetyAlert) {
                Surface(
                    color = Color(0xF6FDF7F5),
                    shape = RoundedCornerShape(16.dp),
                    border = BorderStroke(1.dp, Color(0xFFE8D8D2)),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(bottom = 12.dp)
                ) {
                    Column(modifier = Modifier.padding(12.dp)) {
                        Text(
                            text = "安全关怀援助",
                            color = Color(0xFF7A4842),
                            fontFamily = FontFamily.Serif,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 12.5.sp
                        )
                        Spacer(Modifier.height(8.dp))
                        Row(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            SafetyDialChip("12356 心理援助", "12356", Modifier.weight(1f)) { phone ->
                                runCatching { context.startActivity(Intent(Intent.ACTION_DIAL, Uri.parse("tel:$phone"))) }
                            }
                            SafetyDialChip("120 急诊急救", "120", Modifier.weight(1f)) { phone ->
                                runCatching { context.startActivity(Intent(Intent.ACTION_DIAL, Uri.parse("tel:$phone"))) }
                            }
                        }
                    }
                }
            }

            // 仅用户开口说话时浮现的 1 行轻灰实时转写字幕
            AnimatedVisibility(
                visible = voiceSnap.partialTranscript.isNotBlank() &&
                    (voiceSnap.state == VoiceSessionState.LISTENING || voiceSnap.state == VoiceSessionState.THINKING),
                enter = fadeIn(tween(150)),
                exit = fadeOut(tween(180))
            ) {
                Box(
                    modifier = Modifier
                        .padding(bottom = 12.dp)
                        .clip(RoundedCornerShape(999.dp))
                        .background(Color(0x9EFFFFFF))
                        .border(1.dp, Color(0xB8FFFFFF), RoundedCornerShape(999.dp))
                        .padding(horizontal = 14.dp, vertical = 6.dp)
                ) {
                    Text(
                        text = "“${voiceSnap.partialTranscript}”",
                        color = BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontSize = 13.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                }
            }

            // 核心语音声纹球 + 左右轻量辅助钮
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.Center,
                modifier = Modifier.fillMaxWidth()
            ) {
                // 左侧：收音中可一键暂停收音
                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier.size(44.dp)
                ) {
                    if (voiceSnap.state == VoiceSessionState.LISTENING) {
                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .size(38.dp)
                                .baizeGlass(style = GlassStyle.Default, cornerRadius = 19.dp)
                                .clip(CircleShape)
                                .clickable { voiceController.pauseListening() }
                        ) {
                            Icon(
                                imageVector = Icons.Default.Pause,
                                contentDescription = "暂停收音",
                                tint = BaizeColors.InkSecondary,
                                modifier = Modifier.size(18.dp)
                            )
                        }
                    }
                }

                Spacer(Modifier.width(22.dp))

                // 中央灵犀语音球
                BaizeVoiceOrb(
                    state = voiceSnap.state,
                    rmsLevel = voiceSnap.rmsLevel,
                    onClick = {
                        when (voiceSnap.state) {
                            VoiceSessionState.NO_PERMISSION -> {
                                if (permissionDeniedExplicitly) {
                                    val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
                                        data = Uri.fromParts("package", context.packageName, null)
                                    }
                                    runCatching { context.startActivity(intent) }
                                } else {
                                    micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                                }
                            }
                            VoiceSessionState.LISTENING -> voiceController.finishSpeechOrPause()
                            VoiceSessionState.THINKING,
                            VoiceSessionState.SPEAKING -> interruptAndListen()
                            VoiceSessionState.IDLE,
                            VoiceSessionState.PAUSED,
                            VoiceSessionState.ENGINE_UNAVAILABLE -> voiceController.startListening()
                        }
                    }
                )

                Spacer(Modifier.width(22.dp))

                // 右侧：有聊天记录时可弹出只读回顾抽屉（查看本轮语音文字）
                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier.size(44.dp)
                ) {
                    if (voiceMessages.isNotEmpty()) {
                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .size(38.dp)
                                .baizeGlass(style = GlassStyle.Default, cornerRadius = 19.dp)
                                .clip(CircleShape)
                                .clickable { showTranscriptSheet = true }
                        ) {
                            Icon(
                                imageVector = Icons.Default.History,
                                contentDescription = "对话记录",
                                tint = BaizeColors.InkSecondary,
                                modifier = Modifier.size(18.dp)
                            )
                        }
                    }
                }
            }

            Spacer(Modifier.height(8.dp))

            Text(
                text = voiceSnap.statusHint,
                color = Color(0xFF456272),
                fontFamily = FontFamily.Serif,
                fontSize = 12.sp,
                textAlign = TextAlign.Center,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }

        // 5. 凝星成功提示弹窗
        condensedToastStar?.let { star ->
            VoiceGlassModalDialog(onDismiss = onDismissCondensedToast) {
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
                        .height(36.dp)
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

        // 6. 白泽灵音音色面板
        if (showVoiceTimbreSheet) {
            BaizeVoiceTimbreSheet(
                onDismiss = { showVoiceTimbreSheet = false },
                onVoiceSynced = { newVoice ->
                    scope.launch {
                        val cfg = LocalCacheStore.loadConfig().copy(voiceId = newVoice)
                        LocalCacheStore.saveConfig(cfg)
                        runCatching { repo.saveUserConfig(cfg) }
                    }
                }
            )
        }

        // 7. 主人声纹认主与访客隔离管理弹窗
        if (showVoiceprintSheet) {
            BaizeVoiceprintDialog(
                repo = repo,
                onDismiss = {
                    showVoiceprintSheet = false
                    if (voiceController.hasMicPermission() && !streaming) {
                        voiceController.startListening()
                    }
                },
                onStatusChanged = { updated ->
                    voiceprintStatus = updated
                    if (updated == null || !updated.enrolled || !updated.enabled) {
                        currentSpeaker = null
                        voiceController.clearSpeakerState()
                    }
                }
            )
        }

        // 7. 本次语音倾谈只读回看半屏面板（无输入框，仅回顾/复制/重听/存星）
        if (showTranscriptSheet) {
            VoiceTranscriptSheet(
                messages = voiceMessages,
                onDismiss = { showTranscriptSheet = false },
                onCopy = { txt ->
                    clipboard.setText(AnnotatedString(txt))
                    BaizeToast.show("已复制内容")
                },
                onSpeak = { msg ->
                    BaizeTtsManager.speak(
                        context = context,
                        rawText = msg.content,
                        messageId = msg.id,
                        forceSpeak = true,
                        expression = msg.expression
                    )
                },
                onSaveToStar = {
                    showTranscriptSheet = false
                    saveVoiceConversation()
                }
            )
        }
    }
}

/**
 * 锚定于白泽右上角的玉白毛玻璃气泡（左下带指向白泽的小尾角，支持长文温和滚动与点击重听）。
 */
@Composable
private fun BaizeTopRightReplyBubble(
    text: String,
    isThinking: Boolean,
    isSpeaking: Boolean,
    maxWidth: androidx.compose.ui.unit.Dp,
    onTapSpeak: () -> Unit
) {
    val scrollState = rememberScrollState()
    LaunchedEffect(text.length) {
        if (text.isNotEmpty()) {
            scrollState.scrollTo(scrollState.maxValue)
        }
    }

    val infinite = rememberInfiniteTransition(label = "bubble_think")
    val dotPhase by infinite.animateFloat(
        initialValue = 0f,
        targetValue = 3f,
        animationSpec = infiniteRepeatable(tween(900, easing = LinearEasing), RepeatMode.Restart),
        label = "dot_phase"
    )

    Column(horizontalAlignment = Alignment.Start) {
        Box(
            modifier = Modifier
                .widthIn(min = 96.dp, max = maxWidth)
                .heightIn(max = 176.dp)
                .shadow(
                    elevation = 14.dp,
                    shape = RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp, bottomEnd = 20.dp, bottomStart = 6.dp),
                    ambientColor = Color(0x28365E78),
                    spotColor = Color(0x30365E78)
                )
                .clip(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp, bottomEnd = 20.dp, bottomStart = 6.dp))
                .background(
                    Brush.verticalGradient(
                        listOf(Color(0xEEFFFFFF), Color(0xDDF2FAF8))
                    )
                )
                .border(
                    width = 1.dp,
                    color = Color(0xD8FFFFFF),
                    shape = RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp, bottomEnd = 20.dp, bottomStart = 6.dp)
                )
                .clickable(onClick = onTapSpeak)
                .padding(horizontal = 14.dp, vertical = 11.dp)
        ) {
            if (isThinking && text.isBlank()) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(5.dp),
                    modifier = Modifier.padding(horizontal = 6.dp, vertical = 4.dp)
                ) {
                    repeat(3) { idx ->
                        val active = abs(dotPhase - idx) < 0.7f
                        Box(
                            modifier = Modifier
                                .size(if (active) 7.dp else 5.5.dp)
                                .clip(CircleShape)
                                .background(BaizeColors.TealAction.copy(alpha = if (active) 0.9f else 0.35f))
                        )
                    }
                }
            } else {
                Column(modifier = Modifier.verticalScroll(scrollState)) {
                    Text(
                        text = text,
                        color = BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontSize = 14.sp,
                        lineHeight = 21.5.sp
                    )
                    if (isSpeaking) {
                        Spacer(Modifier.height(4.dp))
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(
                                imageVector = Icons.Default.GraphicEq,
                                contentDescription = null,
                                tint = BaizeColors.TealAction,
                                modifier = Modifier.size(12.dp)
                            )
                            Spacer(Modifier.width(4.dp))
                            Text(
                                text = "轻声回应中",
                                color = BaizeColors.AccentText,
                                fontFamily = FontFamily.Serif,
                                fontSize = 10.5.sp
                            )
                        }
                    }
                }
            }
        }

        // 左下指向白泽头部的小气泡尾角
        Canvas(
            modifier = Modifier
                .padding(start = 18.dp)
                .size(width = 16.dp, height = 10.dp)
        ) {
            val tail = Path().apply {
                moveTo(2f, 0f)
                lineTo(size.width, 0f)
                lineTo(0f, size.height)
                close()
            }
            drawPath(tail, color = Color(0xDDF2FAF8))
        }
    }
}

/**
 * 底部中央灵犀语音声纹球（零输入框，集成权限引导 / 实时声纹 / 思考态 / 播报可打断态）。
 */
@Composable
private fun BaizeVoiceOrb(
    state: VoiceSessionState,
    rmsLevel: Float,
    onClick: () -> Unit
) {
    val infinite = rememberInfiniteTransition(label = "voice_orb_anim")
    val pulse by infinite.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(1300, easing = FastOutSlowInEasing), RepeatMode.Restart),
        label = "orb_pulse"
    )
    val wavePhase by infinite.animateFloat(
        initialValue = 0f,
        targetValue = (2f * PI).toFloat(),
        animationSpec = infiniteRepeatable(tween(1100, easing = LinearEasing), RepeatMode.Restart),
        label = "orb_wave"
    )

    val isActiveListening = state == VoiceSessionState.LISTENING
    val isSpeaking = state == VoiceSessionState.SPEAKING
    val isThinking = state == VoiceSessionState.THINKING

    val orbBrush = when (state) {
        VoiceSessionState.LISTENING -> Brush.linearGradient(listOf(Color(0xFF4CB39D), Color(0xFF3E8CA6)))
        VoiceSessionState.SPEAKING -> Brush.linearGradient(listOf(Color(0xFF5CB5CE), Color(0xFF4E7CA0)))
        VoiceSessionState.THINKING -> Brush.linearGradient(listOf(Color(0xFF7FA6BE), Color(0xFF567D98)))
        VoiceSessionState.NO_PERMISSION -> Brush.linearGradient(listOf(Color(0xFFE598A8), Color(0xFFCC788D)))
        else -> Brush.linearGradient(listOf(Color(0xDDFFFFFF), Color(0xCCF0F7F8)))
    }

    Box(
        contentAlignment = Alignment.Center,
        modifier = Modifier.size(88.dp)
    ) {
        // 外圈声波呼吸涟漪
        if (isActiveListening || isSpeaking || isThinking) {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val baseR = 32.dp.toPx()
                val amp = if (isActiveListening) rmsLevel.coerceIn(0.15f, 1f) else 0.45f
                val maxExpand = 14.dp.toPx() * (0.65f + amp * 0.55f)
                val ringColor = if (isActiveListening) Color(0xFF4CB39D) else Color(0xFF5CB5CE)
                drawCircle(
                    color = ringColor.copy(alpha = (1f - pulse) * 0.36f),
                    radius = baseR + pulse * maxExpand,
                    style = Stroke(width = 2.dp.toPx())
                )
                val p2 = (pulse + 0.5f) % 1f
                drawCircle(
                    color = ringColor.copy(alpha = (1f - p2) * 0.25f),
                    radius = baseR + p2 * maxExpand,
                    style = Stroke(width = 1.4.dp.toPx())
                )
            }
        }

        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .size(64.dp)
                .shadow(
                    elevation = if (isActiveListening || isSpeaking) 14.dp else 8.dp,
                    shape = CircleShape,
                    ambientColor = Color(0x38365E78),
                    spotColor = Color(0x45365E78)
                )
                .clip(CircleShape)
                .background(orbBrush)
                .border(1.5.dp, Color(0xCCFFFFFF), CircleShape)
                .clickable(onClick = onClick)
        ) {
            when (state) {
                VoiceSessionState.LISTENING -> {
                    Canvas(modifier = Modifier.size(width = 30.dp, height = 24.dp)) {
                        val bars = 5
                        val gap = 3.dp.toPx()
                        val bw = (size.width - gap * (bars - 1)) / bars
                        val cy = size.height / 2f
                        val amp = rmsLevel.coerceIn(0.22f, 1.0f)
                        for (i in 0 until bars) {
                            val centerWeight = 1f - abs(i - 2) * 0.24f
                            val wave = (sin(wavePhase + i * 0.9f) * 0.5f + 0.5f)
                            val bh = (size.height * (0.24f + 0.72f * centerWeight * wave * amp)).coerceAtLeast(4.dp.toPx())
                            drawRoundRect(
                                color = Color.White,
                                topLeft = Offset(i * (bw + gap), cy - bh / 2f),
                                size = Size(bw, bh),
                                cornerRadius = CornerRadius(bw / 2f, bw / 2f)
                            )
                        }
                    }
                }
                VoiceSessionState.SPEAKING -> {
                    Icon(
                        imageVector = Icons.Default.Stop,
                        contentDescription = "打断并开口",
                        tint = Color.White,
                        modifier = Modifier.size(24.dp)
                    )
                }
                VoiceSessionState.THINKING -> {
                    Icon(
                        imageVector = Icons.Default.GraphicEq,
                        contentDescription = "思考中",
                        tint = Color.White,
                        modifier = Modifier.size(25.dp)
                    )
                }
                VoiceSessionState.NO_PERMISSION -> {
                    Icon(
                        imageVector = Icons.Default.MicOff,
                        contentDescription = "开启语音权限",
                        tint = Color.White,
                        modifier = Modifier.size(24.dp)
                    )
                }
                else -> {
                    Icon(
                        imageVector = Icons.Default.Mic,
                        contentDescription = "开始语音聊天",
                        tint = BaizeColors.TealAction,
                        modifier = Modifier.size(26.dp)
                    )
                }
            }
        }
    }
}

@Composable
private fun SafetyDialChip(
    label: String,
    phone: String,
    modifier: Modifier = Modifier,
    onDial: (String) -> Unit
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
private fun VoiceTranscriptSheet(
    messages: List<MessageUi>,
    onDismiss: () -> Unit,
    onCopy: (String) -> Unit,
    onSpeak: (MessageUi) -> Unit,
    onSaveToStar: () -> Unit
) {
    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(
            contentAlignment = Alignment.BottomCenter,
            modifier = Modifier
                .fillMaxSize()
                .background(Color(0x361E3140))
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = onDismiss
                )
        ) {
            val shape = RoundedCornerShape(topStart = 26.dp, topEnd = 26.dp)
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .fillMaxHeight(0.62f)
                    .clip(shape)
                    .background(Brush.verticalGradient(listOf(Color(0xFCFBFEFD), Color(0xF6EFF7F5))))
                    .border(1.dp, Color(0xCCFFFFFF), shape)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .navigationBarsPadding()
                    .padding(horizontal = 20.dp, vertical = 16.dp)
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        text = "本次语音伴聊记录",
                        color = BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 16.sp,
                        modifier = Modifier.weight(1f)
                    )
                    if (messages.any { it.role == "user" }) {
                        TextButton(onClick = onSaveToStar) {
                            Text("凝星保存", color = BaizeColors.TealAction, fontFamily = FontFamily.Serif, fontSize = 12.5.sp)
                        }
                    }
                    IconButton(onClick = onDismiss, modifier = Modifier.size(32.dp)) {
                        Icon(Icons.Default.Close, contentDescription = "关闭", tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
                    }
                }

                Spacer(Modifier.height(8.dp))

                LazyColumn(
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                    modifier = Modifier.weight(1f).fillMaxWidth()
                ) {
                    items(messages, key = { it.id }) { msg ->
                        if (msg.role == "user") {
                            Row(
                                horizontalArrangement = Arrangement.End,
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Box(
                                    modifier = Modifier
                                        .widthIn(max = 260.dp)
                                        .clip(RoundedCornerShape(16.dp))
                                        .background(Color(0xFFE6F3F6))
                                        .padding(horizontal = 12.dp, vertical = 8.dp)
                                ) {
                                    Text(
                                        text = msg.content,
                                        color = BaizeColors.InkPrimary,
                                        fontFamily = FontFamily.Serif,
                                        fontSize = 13.5.sp,
                                        lineHeight = 20.sp
                                    )
                                }
                            }
                        } else if (msg.content.isNotBlank()) {
                            Column(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clip(RoundedCornerShape(16.dp))
                                    .background(Color(0xE8FFFFFF))
                                    .border(1.dp, Color(0x66B8D4CA), RoundedCornerShape(16.dp))
                                    .padding(horizontal = 12.dp, vertical = 9.dp)
                            ) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    BaizeHeadAvatar(expression = msg.expression, size = 22.dp)
                                    Spacer(Modifier.width(6.dp))
                                    Text("白泽", color = BaizeColors.InkSecondary, fontFamily = FontFamily.Serif, fontSize = 11.5.sp)
                                    Spacer(Modifier.weight(1f))
                                    Icon(
                                        imageVector = Icons.Default.VolumeUp,
                                        contentDescription = "朗读",
                                        tint = BaizeColors.TealAction,
                                        modifier = Modifier.size(15.dp).clickable { onSpeak(msg) }
                                    )
                                    Spacer(Modifier.width(12.dp))
                                    Icon(
                                        imageVector = Icons.Default.ContentCopy,
                                        contentDescription = "复制",
                                        tint = BaizeColors.InkMuted,
                                        modifier = Modifier.size(14.dp).clickable { onCopy(msg.content) }
                                    )
                                }
                                Spacer(Modifier.height(5.dp))
                                Text(
                                    text = msg.content,
                                    color = BaizeColors.InkPrimary,
                                    fontFamily = FontFamily.Serif,
                                    fontSize = 13.5.sp,
                                    lineHeight = 20.5.sp
                                )
                            }
                        }
                    }
                }
            }
            BaizeToastWindowHost(bottomOffset = 24.dp)
        }
    }
}

@Composable
private fun VoiceGlassModalDialog(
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
                .background(Color(0x361E3140))
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = onDismiss
                )
                .padding(horizontal = 24.dp)
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .baizeGlass(style = GlassStyle.Strong, cornerRadius = 24.dp)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .padding(horizontal = 22.dp, vertical = 20.dp),
                content = content
            )
        }
    }
}
