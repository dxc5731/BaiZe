package com.baize.app.data.repository

import android.content.Context
import android.net.Uri
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.ApiClient
import com.baize.app.core.network.BaizeRealtimeClient
import com.baize.app.core.network.ParsedSseEvent
import com.baize.app.core.network.RedFlagDetector
import com.baize.app.core.network.SseFrameAccumulator
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.core.util.FiveToneAudioEngine
import com.baize.app.core.util.MediaCaptureHelper
import com.baize.app.core.util.SolarTermCalculator
import com.baize.app.data.model.*
import com.baize.app.data.remote.AuthApi
import com.baize.app.data.remote.ConversationApi
import com.google.gson.Gson
import com.google.gson.JsonElement
import com.google.gson.reflect.TypeToken
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import retrofit2.HttpException
import java.io.IOException
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import java.util.UUID

class NetworkOfflineException(message: String) : IOException(message)

sealed class ContinueStarOutcome {
    data class Created(val session: SessionDto?, val star: StarDto) : ContinueStarOutcome()
    data class NeedsConfirm(val existingSessionId: String?, val star: StarDto) : ContinueStarOutcome()
    data class PendingDevice(val star: StarDto) : ContinueStarOutcome()
    data class Error(val message: String) : ContinueStarOutcome()
}

/**
 * 灵兽白泽统一客户端数据仓库（直连真实后端 + 多模态手札同步 + 穿戴健康档案交接层 + Room/DataStore 离线兜底）。
 */
class ConversationRepository(
    private val apiProvider: () -> ConversationApi = { ApiClient.api },
    private val authApiProvider: () -> AuthApi = { ApiClient.authApi }
) {
    private val api: ConversationApi get() = apiProvider()
    private val authApi: AuthApi get() = authApiProvider()

    fun nowIso(): String {
        val sdf = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss+08:00", Locale.CHINA)
        return sdf.format(Date())
    }

    private fun extractHttpError(e: HttpException, fallback: String): String {
        val bodyStr = runCatching { e.response()?.errorBody()?.string() }.getOrNull()
        val detail = bodyStr?.let {
            runCatching {
                val obj = JSONObject(it)
                obj.optString("detail").ifBlank { obj.optString("msg") }
            }.getOrNull()
        }
        return detail?.takeIf { it.isNotBlank() } ?: "$fallback（HTTP ${e.code()}）"
    }

    // ==================== 账号认证 ====================
    suspend fun login(phone: String, password: String): Result<AuthResult> = withContext(Dispatchers.IO) {
        try {
            val res = try {
                authApi.loginClean(LoginRequestDto(phone = phone, password = password))
            } catch (_: Exception) {
                authApi.login(AuthRequest(phone = phone, password = password))
            }
            val data = res.data ?: return@withContext Result.failure(IllegalStateException(res.msg.ifBlank { "账号或密码错误" }))
            if (TokenManager.userId() != data.user.id || TokenManager.isDemoMode()) {
                LocalCacheStore.clearUserData()
            }
            TokenManager.saveSession(data.token, data.user.id, data.user.phone, data.user.nickname)
            syncActionCards()
            runCatching { fetchDevices() }
            runCatching { fetchUserConfig() }
            Result.success(data)
        } catch (e: HttpException) {
            Result.failure(IllegalStateException(extractHttpError(e, "登录失败")))
        } catch (e: IOException) {
            Result.failure(NetworkOfflineException("暂无法连接服务器（${TokenManager.baseUrl()}），请检查网络或切换体验模式"))
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    suspend fun register(phone: String, password: String, nickname: String): Result<AuthResult> = withContext(Dispatchers.IO) {
        try {
            val res = authApi.register(AuthRequest(phone = phone, password = password, nickname = nickname))
            val data = res.data ?: return@withContext Result.failure(IllegalStateException(res.msg.ifBlank { "注册失败" }))
            LocalCacheStore.clearUserData()
            TokenManager.saveSession(data.token, data.user.id, data.user.phone, data.user.nickname)
            syncActionCards()
            runCatching { fetchUserConfig() }
            Result.success(data)
        } catch (e: HttpException) {
            Result.failure(IllegalStateException(extractHttpError(e, "注册失败")))
        } catch (e: IOException) {
            Result.failure(NetworkOfflineException("暂无法连接服务器（${TokenManager.baseUrl()}），请检查网络或切换体验模式"))
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    // ==================== 会话与真 SSE 对话流（支持 1~3 张真实附图 + 触发源） ====================
    private suspend fun createRemoteSessionCompat(source: String = "app"): SessionDto? {
        return try {
            api.createSession(SessionCreateRequest(source = source)).data
        } catch (e: HttpException) {
            if (e.code() == 404 || e.code() == 405) {
                runCatching { api.createSessionNoSlash(SessionCreateRequest(source = source)).data }.getOrNull()
            } else null
        } catch (_: Exception) {
            null
        }
    }

    private fun SessionMessageDto.toSafeMessageUi(overrideSessionId: String? = null, fallbackImages: List<String>? = null): MessageUi {
        val resolvedImgs = attachments?.mapNotNull { resolveMediaUrl(it) }?.distinct().orEmpty()
            .ifEmpty { fallbackImages?.mapNotNull { resolveMediaUrl(it) }.orEmpty() }
        val resolvedCard = actionCardId?.takeIf { it.isNotBlank() }?.let { cid ->
            LocalCacheStore.loadActionCards().firstOrNull { it.id == cid || it.code == cid }
        }
        return MessageUi(
            id = id,
            sessionId = overrideSessionId ?: sessionId,
            role = role,
            content = content,
            createdAt = createdAt,
            expression = expression?.takeIf { it.isNotBlank() } ?: "calm",
            actionCard = resolvedCard,
            imageUris = resolvedImgs,
            sendStatus = "sent"
        )
    }

    suspend fun getOrCreateCurrentSession(): String = withContext(Dispatchers.IO) {
        if (!TokenManager.get().isNullOrBlank()) {
            try {
                val cur = api.currentSession().data
                if (cur != null) return@withContext cur.id
                val created = createRemoteSessionCompat("app")
                if (created != null) return@withContext created.id
            } catch (_: Exception) {}
        }
        "local-draft-session"
    }

    suspend fun loadCurrentDraftMessages(sessionId: String): List<MessageUi> = withContext(Dispatchers.IO) {
        val local = LocalCacheStore.loadDraftMessages()
        if (!TokenManager.get().isNullOrBlank() && sessionId != "local-draft-session") {
            try {
                val remote = api.sessionMessages(sessionId).data
                if (!remote.isNullOrEmpty()) {
                    val localImagesById = local.associate { it.id to it.imageUris }
                    val offlinePending = local.filter { it.sendStatus == "failed_offline" || it.role == "user_preset" }
                    val merged = remote.map { dto ->
                        dto.toSafeMessageUi(fallbackImages = localImagesById[dto.id])
                    } + offlinePending
                    LocalCacheStore.saveDraftMessages(merged)
                    return@withContext merged
                }
            } catch (_: Exception) {}
        }
        local
    }

    data class StreamChunk(
        val deltaText: String = "",
        val done: Boolean = false,
        val expression: String = "calm",
        val actionCard: ActionCardDto? = null,
        val isSafetyAlert: Boolean = false,
        val fiveToneCode: String? = null,
        val assistantMessageId: String? = null,
        val remoteSessionId: String? = null,
        val errorMessage: String? = null,
        val isOfflineQueued: Boolean = false
    )

    fun streamChatReply(
        sessionId: String,
        userText: String,
        uploadedImageUrls: List<String> = emptyList(),
        triggerSource: String = "normal",
        config: UserConfigDto = LocalCacheStore.loadConfig(),
        isGuest: Boolean = false,
        speakerContext: SpeakerContextDto? = null,
        voiceEmotion: String? = null
    ): Flow<StreamChunk> = flow {
        if (RedFlagDetector.isRedFlag(userText)) {
            val safeText = "我听到了你此刻非常沉重甚至危险的信号，你的安全比一切都重要。我现在先停下所有普通养生建议——如果你正感到躯体剧烈不适（如胸痛冷汗、呼吸困难），请立即拨打 120 或前往最近急诊；如果你正承受难以独自消化的心理痛苦，请马上联系身边信任的人或直接点击下方 24 小时心理援助热线。"
            for (ch in safeText.chunked(6)) {
                emit(StreamChunk(deltaText = ch, expression = "empathetic", isSafetyAlert = true))
                delay(24)
            }
            emit(StreamChunk(done = true, expression = "empathetic", isSafetyAlert = true))
            return@flow
        }

        val hasToken = !TokenManager.get().isNullOrBlank()
        if (hasToken && sessionId != "local-draft-session") {
            var receivedAnyContent = false
            try {
                val multimodalMap = voiceEmotion?.takeIf { it.isNotBlank() }?.let {
                    mapOf<String, Any>("paralinguistic_tag" to it)
                }
                val reqBody = SendMessageRequest(
                    content = userText,
                    attachments = uploadedImageUrls.takeIf { it.isNotEmpty() },
                    triggerSource = triggerSource,
                    isGuest = isGuest || speakerContext?.role == "guest",
                    speakerContext = speakerContext,
                    multimodal = multimodalMap
                )
                val body = try {
                    api.sendMessageStream(sessionId, reqBody)
                } catch (e: HttpException) {
                    // 若原会话已被后端 12 分钟巡检或续谈闭合（400/404），自动重开 active_draft 会话无缝续聊
                    if (e.code() == 400 || e.code() == 404) {
                        val reopened = createRemoteSessionCompat("app")
                        if (reopened == null) throw e
                        api.sendMessageStream(reopened.id, reqBody).also {
                            emit(StreamChunk(remoteSessionId = reopened.id))
                        }
                    } else {
                        throw e
                    }
                }
                val source = body.source()
                val accumulator = SseFrameAccumulator()
                var expr = "calm"
                var matchedCard: ActionCardDto? = null
                var safetyFlag = false
                var fiveTone: String? = null
                var assistantId: String? = null
                var receivedEnd = false
                var streamError: String? = null

                suspend fun dispatch(parsed: ParsedSseEvent) {
                    when (parsed) {
                        is ParsedSseEvent.MessageStart -> assistantId = parsed.messageId
                        is ParsedSseEvent.ExpressionHint -> {
                            expr = parsed.expression
                            emit(StreamChunk(expression = expr, assistantMessageId = assistantId))
                        }
                        is ParsedSseEvent.TextDelta -> {
                            receivedAnyContent = true
                            emit(StreamChunk(deltaText = parsed.text, expression = expr, assistantMessageId = assistantId))
                        }
                        is ParsedSseEvent.ResponseMeta -> {
                            if (!parsed.expression.isNullOrBlank()) expr = parsed.expression
                            safetyFlag = safetyFlag || parsed.isSafetyAlert
                            fiveTone = parsed.fiveToneCode ?: fiveTone
                            if (!safetyFlag && !parsed.actionCardId.isNullOrBlank()) {
                                matchedCard = resolveActionCard(parsed.actionCardId)
                            }
                        }
                        is ParsedSseEvent.MessageEnd -> {
                            assistantId = parsed.assistantMessageId ?: assistantId
                            receivedEnd = true
                        }
                        is ParsedSseEvent.Error -> streamError = parsed.message
                    }
                }

                try {
                    while (!source.exhausted()) {
                        val line = source.readUtf8Line() ?: break
                        accumulator.feedLine(line)?.let { dispatch(it) }
                    }
                    accumulator.flush()?.let { dispatch(it) }
                    val error = streamError ?: if (!receivedAnyContent || !receivedEnd) {
                        "回复生成中断，请稍后重试"
                    } else null
                    emit(
                        StreamChunk(
                            done = true,
                            expression = expr,
                            actionCard = matchedCard.takeIf { error == null && !safetyFlag },
                            isSafetyAlert = safetyFlag,
                            fiveToneCode = fiveTone.takeIf { error == null && !safetyFlag },
                            assistantMessageId = assistantId,
                            errorMessage = error
                        )
                    )
                    return@flow
                } finally {
                    source.close()
                }
            } catch (_: IOException) {
                emit(
                    StreamChunk(
                        done = true,
                        isOfflineQueued = true,
                        errorMessage = "当前网络不可用，消息已暂存本地，联网后可重试"
                    )
                )
                return@flow
            } catch (e: Exception) {
                emit(StreamChunk(done = true, errorMessage = "服务端暂未响应（${e.message ?: "请稍后重试"}）"))
                return@flow
            }
        }

        if (!TokenManager.isDemoMode()) {
            emit(StreamChunk(done = true, isOfflineQueued = true, errorMessage = "暂时无法连接白泽，消息已保留"))
            return@flow
        }
        val expr = inferExpression(userText)
        val reply = craftRestrainedDemoReply(userText, uploadedImageUrls.size, config)
        for (piece in reply.chunked(5)) {
            emit(StreamChunk(deltaText = piece, expression = expr))
            delay(28)
        }
        emit(StreamChunk(done = true, expression = expr))
    }.flowOn(Dispatchers.IO)

    private suspend fun resolveActionCard(cardIdOrCode: String): ActionCardDto? {
        val cached = LocalCacheStore.loadActionCards()
        cached.firstOrNull { it.id == cardIdOrCode || it.code == cardIdOrCode }?.let { return it }
        val synced = syncActionCards()
        return synced.firstOrNull { it.id == cardIdOrCode || it.code == cardIdOrCode }
    }

    private fun inferExpression(text: String): String = when {
        listOf("不开心", "难过", "伤心", "委屈", "想哭", "失落", "低落", "心碎").any { text.contains(it) } -> "sad"
        listOf("获奖", "拿奖", "得奖", "一等奖", "二等奖", "三等奖", "金奖", "奖学金", "夺冠", "第一名").any { text.contains(it) } -> "encourage"
        listOf("开心", "高兴", "通过", "搞定", "哈哈", "太棒", "顺利", "刷完", "好消息", "成功").any { text.contains(it) } -> "happy"
        listOf("加油", "鼓励", "紧张", "没信心", "打气", "撑不住", "害怕搞砸", "面试", "考试", "答辩").any { text.contains(it) } -> "encourage"
        listOf("累", "烦", "睡不着", "失眠", "难受", "闷", "焦虑", "慌").any { text.contains(it) } -> "empathetic"
        listOf("怎么", "为什么", "计划", "怎么办", "帮我").any { text.contains(it) } -> "thinking"
        listOf("困", "晚安", "睡觉", "熬夜").any { text.contains(it) } -> "sleepy"
        else -> "calm"
    }

    private fun craftRestrainedDemoReply(text: String, imageCount: Int, config: UserConfigDto): String {
        val highEmpathy = config.empathyRatio >= 60
        val contStar = LocalCacheStore.getActiveContinueStar()
        val prefix = buildString {
            if (contStar != null) append("顺着「${contStar.title}」接着说，")
            if (imageCount > 0) append("我仔细看了你发来的 ${imageCount} 张图片，")
        }
        return when {
            listOf("不开心", "难过", "伤心", "委屈", "想哭", "失落", "低落", "心碎").any { text.contains(it) } ->
                "${prefix}听起来你现在心里沉甸甸的，不用硬撑着装没事，先靠过来歇一歇，我一直陪着你。"
            listOf("获奖", "拿奖", "得奖", "一等奖", "二等奖", "三等奖", "金奖", "奖学金", "夺冠", "第一名").any { text.contains(it) } ->
                "${prefix}太厉害啦！白泽给你竖起大拇指大大称赞，这份荣誉全是你认真努力换来的，真的太为你骄傲啦！"
            listOf("开心", "高兴", "通过", "搞定", "顺利", "哈哈", "刷完", "好消息", "成功").any { text.contains(it) } ->
                "${prefix}哇，真替你开心呀！这么亮堂堂的好消息，一定要好好奖励一下自己呢！"
            listOf("加油", "鼓励", "紧张", "没信心", "打气", "撑不住", "害怕搞砸", "面试", "考试", "答辩").any { text.contains(it) } ->
                "${prefix}你已经努力准备这么久啦！深吸一口气稳住节奏，白泽给你竖大拇指打气，一定没问题！"
            listOf("睡不着", "失眠", "熬夜").any { text.contains(it) } ->
                "${prefix}越想逼自己快点睡着，念头反而越清醒。先把手机调暗一点，今晚脑子里转不停的是哪件事？"
            listOf("累", "烦", "闷", "焦虑", "压力", "肩").any { text.contains(it) } ->
                if (highEmpathy) {
                    "${prefix}听起来这段时间确实绷得很紧，先不用急着把所有事理顺，慢慢跟我说说吧。"
                } else {
                    "${prefix}先把压力拆小一点：起身舒展两分钟，再只处理眼下最轻的一件小事就好。"
                }
            else ->
                "${prefix}我在认真听呢，不管想随口聊聊还是理一理心事，都可以直接跟我说。"
        }
    }

    // ==================== 手动保存对话（兼容后端 close 返回 star 或 star_id） ====================
    private fun archiveTurns(messages: List<MessageUi>): List<DialogueTurn> = messages.mapNotNull { message ->
        if (message.role !in setOf("user", "assistant") || message.sendStatus != "sent") return@mapNotNull null
        DialogueTurn(message.role, message.content, formatShortTime(message.createdAt), message.imageUris)
    }

    suspend fun saveConversation(sessionId: String, draftMessages: List<MessageUi>): Result<StarDto?> =
        withContext(Dispatchers.IO) {
            try {
                check(draftMessages.none { it.role == "user" && it.sendStatus != "sent" })
                val star = if (sessionId == "local-draft-session" && TokenManager.isDemoMode()) {
                    null
                } else {
                    check(sessionId.isNotBlank() && sessionId != "local-draft-session" && !TokenManager.get().isNullOrBlank())
                    val close = checkNotNull(api.closeSession(sessionId).data)
                    check(close.status == "closed" || close.status == "already_closed")
                    if (close.archived == false) null else {
                        close.star ?: close.starId?.let { id -> checkNotNull(api.getStar(id).data) }
                    }
                }
                val archived = star?.let {
                    normalizeStar(it.copy(
                        source = "app",
                        sourceChannel = "app",
                        transcript = it.transcript?.takeIf { turns -> turns.isNotEmpty() } ?: archiveTurns(draftMessages)
                    ))
                }?.takeIf(::isRenderableStar)
                check(star == null || archived != null) { "服务端暂未返回有效星辰" }
                if (archived != null) {
                    val previous = LocalCacheStore.loadStars()
                    LocalCacheStore.saveStars(listOf(archived) + previous.filterNot {
                        it.id == archived.id || it.sessionId == sessionId
                    })
                    // 凝星入库后自动触发后端 WF3 画像平滑增量迭代（失败不阻断凝星返回）
                    runCatching {
                        triggerPortraitProfile(
                            ProfileTriggerRequest(
                                trigger = "star_archived",
                                starId = archived.id,
                                newClues = buildCluesFromStar(archived),
                                rhythmStats = buildMeasuredRhythmStats()
                            )
                        )
                    }
                }
                LocalCacheStore.setActiveContinueStar(null)
                Result.success(archived)
            } catch (cancelled: kotlinx.coroutines.CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                Result.failure(error)
            }
        }

    suspend fun saveDiary(
        context: Context,
        existingId: String?,
        title: String,
        body: String,
        moodEmoji: String,
        moodLabel: String,
        colorKey: String,
        emotionType: String,
        paperTheme: String,
        tags: List<String>,
        checklist: List<DiaryChecklistItem>,
        mediaItems: List<DiaryMediaItem>
    ): Pair<DiaryEntryDto, StarDto?> = withContext(Dispatchers.IO) {
        val now = nowIso()
        val safeTitle = title.trim().ifBlank {
            body.trim().replace(Regex("[#*>\\-\\s]"), "").take(8).ifBlank { "今日灵犀随记" }
        }

        // 1. 将新增本地图片/录音/视频同步上传至 /api/v1/uploads（严格对齐后端 image / voice / report 枚举）
        val syncedMedia = mediaItems.map { item ->
            if (!item.remoteUrl.isNullOrBlank()) {
                item
            } else {
                val uploadedUrl = runCatching {
                    val bytes = MediaCaptureHelper.readUriBytes(context, Uri.parse(item.localUri))
                    if (bytes != null && bytes.isNotEmpty() && item.kind != "video") {
                        val backendKind = normalizeUploadKind(item.kind)
                        val ext = if (backendKind == "voice") "m4a" else "jpg"
                        uploadSample(bytes, "diary_${backendKind}_${System.currentTimeMillis()}.$ext", backendKind)
                    } else null
                }.getOrNull()
                item.copy(remoteUrl = uploadedUrl?.takeUnless { it.startsWith("local://") })
            }
        }

        // 2. 提取待用户确认的结构化事件记忆候选（供前端展示一键确认入 Memory 库）
        val candidates = buildList {
            if (body.length >= 8 || checklist.isNotEmpty()) {
                val memType = when {
                    tags.any { it.contains("学习") || it.contains("目标") || it.contains("打卡") } || checklist.isNotEmpty() -> "ongoing_goal"
                    emotionType in listOf("kong", "nu", "you") -> "ongoing_stress"
                    tags.any { it.contains("运动") || it.contains("饮食") || it.contains("散步") } -> "explicit_preference"
                    else -> "repeated_event"
                }
                val summaryLine = buildString {
                    append("手札记录「$safeTitle」：")
                    append(body.trim().replace("\n", " ").take(48))
                    if (syncedMedia.isNotEmpty()) {
                        append("（含 ${syncedMedia.size} 项多媒体记录）")
                    }
                }
                add(
                    ExtractedMemoryCandidate(
                        id = "cand-${UUID.randomUUID().toString().take(6)}",
                        type = memType,
                        content = summaryLine,
                        sourceLabel = if (syncedMedia.isNotEmpty()) "多模态图文音视提取 · 待确认" else "生活手札提取 · 待确认",
                        confirmed = false
                    )
                )
            }
        }

        val diaries = LocalCacheStore.loadDiaries()
        val previousEntry = diaries.firstOrNull { it.id == existingId }
        val archiveRequestId = previousEntry?.archiveRequestId ?: UUID.randomUUID().toString()
        val entry = DiaryEntryDto(
            id = existingId ?: "diary-${UUID.randomUUID()}",
            archiveRequestId = archiveRequestId,
            title = safeTitle,
            body = body,
            moodEmoji = moodEmoji,
            moodLabel = moodLabel,
            color = colorKey,
            emotionType = emotionType,
            paperTheme = paperTheme,
            tags = tags,
            checklist = checklist,
            mediaItems = syncedMedia,
            starId = previousEntry?.starId,
            starHost = previousEntry?.starHost,
            extractedMemories = candidates,
            createdAt = previousEntry?.createdAt ?: now,
            updatedAt = now
        )

        val idx = diaries.indexOfFirst { it.id == entry.id }
        if (idx >= 0) diaries[idx] = entry else diaries.add(0, entry)
        LocalCacheStore.saveDiaries(diaries)

        // A diary archive is immutable. Wait for every supported attachment before first submission.
        val pendingMedia = syncedMedia.any { it.kind != "video" && it.remoteUrl.isNullOrBlank() }
        val createdStar = if (!pendingMedia && entry.starId == null && !TokenManager.get().isNullOrBlank()) {
            try {
                val text = body.ifBlank { checklist.joinToString("\n") { it.text } }
                val star = checkNotNull(api.syncMultimodalDiary(DiarySyncRequest(
                    clientDiaryId = archiveRequestId, title = safeTitle.take(64), content = text,
                    moodColor = colorKey, emotionType = emotionType, tags = tags,
                    mediaUrls = syncedMedia.mapNotNull { it.remoteUrl?.takeUnless { url -> url.startsWith("local://") } }.distinct()
                )).data)
                normalizeStar(star.copy(source = "diary", sourceChannel = "diary", mediaItems = syncedMedia))
                    .takeIf(::isRenderableStar)
            } catch (cancelled: kotlinx.coroutines.CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                null
            }
        } else null
        val savedEntry = if (createdStar != null) {
            LocalCacheStore.saveStars(listOf(createdStar) + LocalCacheStore.loadStars().filterNot { it.id == createdStar.id })
            // 手札落星后自动触发后端 WF3 画像迭代（失败不阻断手札保存）
            runCatching {
                triggerPortraitProfile(
                    ProfileTriggerRequest(
                        trigger = "star_archived",
                        starId = createdStar.id,
                        newClues = buildCluesFromDiary(entry),
                        rhythmStats = buildMeasuredRhythmStats()
                    )
                )
            }
            entry.copy(starId = createdStar.id, starHost = createdStar.starHost).also { updated ->
                LocalCacheStore.saveDiaries(LocalCacheStore.loadDiaries().map { if (it.id == updated.id) updated else it })
            }
        } else entry

        // 同步更新今日心情至穿戴/健康快照
        val snap = LocalCacheStore.loadWearableSnapshot()
        LocalCacheStore.saveWearableSnapshot(snap.copy(dailyMood = "$moodEmoji ${moodLabel.substringBefore('·')}"))

        savedEntry to createdStar
    }

    suspend fun confirmDiaryMemoryCandidate(diaryId: String, candidate: ExtractedMemoryCandidate): List<MemoryDto> =
        withContext(Dispatchers.IO) {
            val memories = createMemory(candidate.type, candidate.content)
            val diaries = LocalCacheStore.loadDiaries().map { d ->
                if (d.id == diaryId) {
                    d.copy(
                        extractedMemories = d.extractedMemories.map { c ->
                            if (c.id == candidate.id) c.copy(confirmed = true, sourceLabel = "已确认沉淀入长期记忆") else c
                        }
                    )
                } else d
            }
            LocalCacheStore.saveDiaries(diaries)
            memories
        }

    suspend fun deleteDiary(diaryId: String): List<DiaryEntryDto> = withContext(Dispatchers.IO) {
        val next = LocalCacheStore.loadDiaries().filterNot { it.id == diaryId }
        LocalCacheStore.saveDiaries(next)
        next
    }

    // ==================== 画像、九维心理观察与今日灵签同步（真实后端 GET /api/v1/fortunes/today 优先） ====================
    private fun sanitizeDailyLot(raw: DailyLotDto, fallbackDate: String): DailyLotDto {
        val safeDate = (raw.date as String?)?.trim()?.takeIf { it.isNotEmpty() } ?: fallbackDate
        val safeSignNo = (raw.signNo as String?)?.trim()?.takeIf { it.isNotEmpty() }?.padStart(2, '0') ?: "01"
        val safeTitle = (raw.title as String?)?.trim()?.takeIf { it.isNotEmpty() } ?: "青云得路"
        val safePoem = (raw.poem as String?)?.trim()?.takeIf { it.isNotEmpty() } ?: "青云得路玉堂春，万里东风一片新。"
        val safeYi = (raw.yiShort as String?)?.trim()?.takeIf { it.isNotEmpty() } ?: "顺时安居、专注一事"
        val safeJi = (raw.jiShort as String?)?.trim()?.takeIf { it.isNotEmpty() } ?: "熬夜久思、急躁争执"
        val safeWhisper = (raw.whisper as String?)?.trim().orEmpty()
        val safeSource = (raw.source as String?)?.trim()?.takeIf { it.isNotEmpty() } ?: "fallback"
        val resolvedRank = SolarTermCalculator.resolveFortuneRank(safeSignNo, safeTitle)
        return DailyLotDto(
            date = safeDate,
            title = safeTitle,
            poem = safePoem,
            yiShort = safeYi,
            jiShort = safeJi,
            whisper = safeWhisper,
            signNo = safeSignNo,
            fortuneRank = resolvedRank,
            source = safeSource
        )
    }

    suspend fun fetchDailyLot(): DailyLotDto = withContext(Dispatchers.IO) {
        val today = SimpleDateFormat("yyyy-MM-dd", Locale.CHINA).format(Date())
        val cached = LocalCacheStore.loadCachedDailyLot(today)
        val hasToken = !TokenManager.get().isNullOrBlank()
        // 已登录时始终优先向真实后端拉取 GET /api/v1/fortunes/today（服务端已按 user_id+date 毫秒级锁库，彻底杜绝旧版离线缓存遮蔽真签）
        if (hasToken) {
            val remote = try {
                api.fetchDailyLot().data
            } catch (e: HttpException) {
                if (e.code() == 404) runCatching { api.fetchDailyLotLegacy().data }.getOrNull() else null
            } catch (_: Exception) {
                null
            }
            if (remote != null) {
                val normalized = sanitizeDailyLot(remote, today)
                LocalCacheStore.saveCachedDailyLot(normalized)
                return@withContext normalized
            }
        }
        if (cached != null) {
            val normalizedCached = sanitizeDailyLot(cached, today)
            LocalCacheStore.saveCachedDailyLot(normalizedCached)
            return@withContext normalizedCached
        }
        val term = SolarTermCalculator.computeToday()
        val generated = sanitizeDailyLot(SolarTermCalculator.generateDailyLot(TokenManager.userId(), term), today)
        LocalCacheStore.saveCachedDailyLot(generated)
        generated
    }

    suspend fun uploadUriMedia(context: Context, uri: Uri, kind: String): String = withContext(Dispatchers.IO) {
        val bytes = MediaCaptureHelper.readUriBytes(context, uri)
        if (bytes != null && bytes.isNotEmpty() && kind != "video") {
            val uriLower = uri.toString().lowercase(Locale.ROOT)
            val rawLower = kind.trim().lowercase(Locale.ROOT)
            val normalizedKind = normalizeUploadKind(kind)
            val ext = when {
                normalizedKind == "voice" && uriLower.endsWith(".wav") -> "wav"
                normalizedKind == "voice" && uriLower.endsWith(".mp3") -> "mp3"
                normalizedKind == "voice" -> "m4a"
                normalizedKind == "report" && uriLower.endsWith(".pdf") -> "pdf"
                normalizedKind == "report" -> "png"
                uriLower.endsWith(".png") -> "png"
                else -> "jpg"
            }
            // 识别结契向导 / 认主样本校准场景（AuthAndOnboardingFlow 对正脸照传 kind="image" 且文件名前缀含 face_anchor/face_sample）
            val samplePrefix = when {
                rawLower in setOf("face", "face_sample", "face_anchor") ||
                    (rawLower == "image" && (uriLower.contains("face_anchor") || uriLower.contains("face_sample"))) -> "face_sample"
                rawLower in setOf("voice", "voiceprint", "voice_sample") -> "voiceprint"
                else -> normalizedKind
            }
            val effectiveKind = when (samplePrefix) {
                "face_sample" -> "face"
                "voiceprint" -> "voiceprint"
                else -> kind
            }
            return@withContext uploadSample(
                bytes = bytes,
                filename = "${samplePrefix}_${System.currentTimeMillis()}.$ext",
                kind = effectiveKind
            )
        }
        uri.toString()
    }

    companion object {
        private val repoGson = Gson()

        /**
         * 将初见十题问卷作答确定性映射为后端 WF3 `onboarding_quiz.json` 契约字符串键值，
         * 确保 `POST /api/v1/users/me/profile` (`trigger = "onboarding_quiz"`) 真实计算九种倾向与人设建议。
         */
        fun buildQuizPayloadForWf3(
            choices: List<Int>,
            finalFoods: List<String> = emptyList()
        ): Map<String, Any> {
            val q1Temp = when (choices.getOrNull(2)) {
                1 -> "cold_limbs"
                2 -> "dry_warm"
                else -> "balanced"
            }
            val q2Energy = when {
                choices.getOrNull(1) == 3 -> "low_energy"
                choices.getOrNull(1) == 1 -> "heavy_drowsy"
                choices.getOrNull(4) in listOf(1, 2) -> "tense_sigh"
                else -> "recover_fast"
            }
            val q3Sleep = when (choices.getOrNull(0)) {
                1 -> "hard_to_fall"
                2, 3 -> "late_and_light"
                else -> "regular"
            }
            val q4Digestion = when (choices.getOrNull(3)) {
                1, 3 -> "cold_sensitive"
                2 -> "oily_bitter"
                else -> "normal"
            }
            val q5Sensitivity = when {
                choices.getOrNull(2) == 3 -> "allergic"
                choices.getOrNull(1) == 2 || choices.getOrNull(6) == 0 -> "stiff_ache"
                else -> "stable"
            }
            val q6Comfort = when (choices.getOrNull(5)) {
                2 -> "empathy_first"
                3 -> "rational_first"
                else -> "balanced"
            }
            val q7Persona = when (choices.getOrNull(5)) {
                1 -> "wise_healer"
                3 -> "playful_beast"
                else -> "gentle"
            }
            return buildMap {
                put("q1_temp_feeling", q1Temp)
                put("q2_energy", q2Energy)
                put("q3_sleep", q3Sleep)
                put("q4_digestion", q4Digestion)
                put("q5_sensitivity", q5Sensitivity)
                put("q6_comfort_style", q6Comfort)
                put("q7_persona", q7Persona)
                if (finalFoods.isNotEmpty()) {
                    put("ignore_foods", finalFoods)
                }
            }
        }

        fun buildCluesFromStar(star: StarDto): Wf2ProfileCluesRequest? {
            val cleanTags = star.tags.orEmpty()
                .map { it.trim() }
                .filter { it.length in 2..12 && !it.endsWith("宿") && it !in setOf("伴聊凝星", "生活手札") }
                .distinct()
            val titleKeyword = star.title.trim().takeIf { it.length in 2..12 }
            val keywords = (cleanTags + listOfNotNull(titleKeyword)).distinct().take(5)
            if (keywords.isEmpty()) return null
            val isStress = star.emotionType in setOf("you", "nu", "si", "kong")
            return if (isStress) {
                Wf2ProfileCluesRequest(stressKeywords = keywords)
            } else {
                Wf2ProfileCluesRequest(habitClues = keywords)
            }
        }

        fun buildCluesFromDiary(entry: DiaryEntryDto): Wf2ProfileCluesRequest? {
            val cleanTags = entry.tags
                .map { it.trim() }
                .filter { it.length in 2..12 }
                .distinct()
            val titleKeyword = entry.title.trim().takeIf { it.length in 2..12 }
            val keywords = (cleanTags + listOfNotNull(titleKeyword)).distinct().take(5)
            if (keywords.isEmpty()) return null
            val isStress = entry.emotionType in setOf("you", "nu", "si", "kong")
            return if (isStress) {
                Wf2ProfileCluesRequest(stressKeywords = keywords)
            } else {
                Wf2ProfileCluesRequest(habitClues = keywords)
            }
        }

        fun normalizeUploadKind(rawKind: String): String = when (rawKind.trim().lowercase(Locale.ROOT)) {
            "audio", "voice", "voiceprint", "voice_sample", "voice_clone" -> "voice"
            "report", "pdf" -> "report"
            else -> "image" // face / avatar / image / photo 均映射为后端 uploads.py 支持的 image
        }

        /** 提取后端 users/me/samples 校验合法的样本路径（/static/... 或 http(s)://... 且 <= 255 字符） */
        fun toValidBackendSampleUrl(rawUrl: String?): String? {
            val trimmed = rawUrl?.trim()?.takeIf { it.isNotEmpty() && it != "null" } ?: return null
            val staticIdx = trimmed.indexOf("/static/")
            val candidate = if (staticIdx >= 0) trimmed.substring(staticIdx) else trimmed
            if (candidate.length > 255) return null
            return if (
                candidate.startsWith("/static/") ||
                candidate.startsWith("http://") ||
                candidate.startsWith("https://")
            ) {
                candidate
            } else {
                null
            }
        }

        /** 规范化后端 DeviceOut（后端不含数据库 UUID id，仅暴露硬件 device_id，统一兜底 id = deviceId 防 Room/UI 空指针） */
        fun normalizeDeviceDto(raw: DeviceDto, liveOnlineOverride: Boolean? = null): DeviceDto {
            val safeHwId = (raw.deviceId as String?)?.trim().orEmpty()
            val safeId = (raw.id as String?)?.trim()?.takeIf { it.isNotEmpty() } ?: safeHwId.ifEmpty { "dev-default" }
            val rawStatus = (raw.onlineStatus as String?)?.trim()?.lowercase(Locale.ROOT).orEmpty()
            val resolvedStatus = when {
                liveOnlineOverride == true -> "online"
                liveOnlineOverride == false -> "offline"
                rawStatus == "online" -> "online"
                else -> "offline"
            }
            return raw.copy(
                id = safeId,
                deviceId = safeHwId.ifEmpty { safeId },
                onlineStatus = resolvedStatus,
                snapshotUrl = resolveMediaUrl(raw.snapshotUrl),
                streamUrl = resolveMediaUrl(raw.streamUrl)
            )
        }

        /** 兼容解析 GET /api/v1/stars 返回直接数组 list[StarOut] 或分页对象 {"items": [...]} */
        fun parseStarListCompat(elem: JsonElement?): List<StarDto> {
            if (elem == null || elem.isJsonNull) return emptyList()
            val listType = object : TypeToken<List<StarDto>>() {}.type
            return runCatching {
                when {
                    elem.isJsonArray -> repoGson.fromJson<List<StarDto>>(elem, listType).orEmpty()
                    elem.isJsonObject -> {
                        val obj = elem.asJsonObject
                        val arr = obj.get("items") ?: obj.get("stars") ?: obj.get("list")
                        if (arr != null && arr.isJsonArray) {
                            repoGson.fromJson<List<StarDto>>(arr, listType).orEmpty()
                        } else {
                            emptyList()
                        }
                    }
                    else -> emptyList()
                }
            }.getOrDefault(emptyList())
        }

        fun normalizeStarColorKey(rawColor: String?): String? {
            val c = rawColor?.trim()?.lowercase(Locale.ROOT)?.takeIf { it.isNotEmpty() } ?: return null
            return when (c) {
                "chiyan", "red" -> "danzhu"
                "cangqing", "cyan", "green" -> "cangdai"
                "yuebai", "white" -> "shuangyue"
                "minghuang", "yellow", "amber" -> "hupo"
                else -> c
            }
        }

        /** 将后端返回的相对路径（如 /static/image/xxx.jpg、/uploads/xxx.jpg）或 base64 统一解析为可访问 URL */
        fun resolveMediaUrl(rawUrl: String?): String? = BaizeRealtimeClient.resolveServerMediaUrl(rawUrl)

        /** 统一识别星野三大真实事件来源：desk_device（桌搭对话）/ diary（随心手札）/ app（伴聊对话） */
        fun normalizeSourceChannel(
            rawSourceChannel: String?,
            rawSource: String?,
            sceneTag: String? = null,
            tags: List<String>? = null,
            deviceId: String? = null
        ): String {
            fun classify(token: String?): String? {
                val t = token?.trim()?.lowercase(Locale.ROOT)?.takeIf { it.isNotEmpty() } ?: return null
                return when {
                    t.contains("diary") || t.contains("journal") || t.contains("手札") -> "diary"
                    t.contains("desk") || t.contains("hardware") || t.contains("gateway") ||
                        t == "device" || t.contains("embedded") || t.contains("iot") || t.contains("桌搭") -> "desk_device"
                    t == "app" || t == "mobile" || t == "phone" || t == "companion" -> "app"
                    else -> null
                }
            }

            val explicitChannel = classify(rawSourceChannel)
            if (explicitChannel != null && explicitChannel != "app") return explicitChannel
            val explicitSource = classify(rawSource)
            if (explicitSource != null && explicitSource != "app") return explicitSource
            if (!deviceId.isNullOrBlank()) return "desk_device"
            if (sceneTag?.contains("手札") == true || tags?.any { it.contains("手札") } == true) return "diary"
            if (sceneTag?.contains("桌搭") == true || sceneTag?.contains("探脉") == true || sceneTag?.contains("灵眸") == true) {
                return "desk_device"
            }
            return explicitChannel ?: explicitSource ?: "app"
        }

        fun legacySourceFromChannel(channel: String): String = when (channel) {
            "desk_device" -> "device"
            "diary" -> "diary"
            else -> "app"
        }

        fun formatShortTime(rawTime: String?): String {
            val s = rawTime?.trim().orEmpty()
            if (s.isEmpty()) return ""
            if (s.length <= 8 && s.contains(":")) return s
            val m = Regex("(\\d{2}:\\d{2})").find(s)
            return m?.groupValues?.getOrNull(1) ?: s.take(16)
        }

        /** 诚实组装环境与体征快照文案：仅当真实记录非空时生成，无真实记录严格返回 null 绝不造假 */
        fun buildEnvSnapshotText(star: StarDto): String? {
            val baseText = star.envSnapshotText?.trim()?.takeIf { it.isNotEmpty() }
                ?: star.envSnapshot?.trim()?.takeIf { it.isNotEmpty() }
            if (baseText != null) {
                return if (star.heartRate != null && !baseText.contains("心率") && !baseText.contains("BPM", ignoreCase = true)) {
                    "$baseText · 心率 ${star.heartRate} 次/分"
                } else {
                    baseText
                }
            }
            val parts = buildList {
                star.temperatureC?.let { add(String.format(Locale.CHINA, "室温 %.1f℃", it)) }
                star.humidityPct?.let { add("湿度 ${it}%") }
                star.heartRate?.let { add("心率 $it 次/分") }
            }
            return parts.takeIf { it.isNotEmpty() }?.joinToString(" · ")
        }

        fun normalizeStar(
            star: StarDto,
            sessionSource: String? = null,
            sessionDeviceId: String? = null
        ): StarDto {
            val normalizedTurns = star.transcript?.map { turn ->
                turn.copy(
                    time = formatShortTime(turn.time),
                    imageUris = turn.imageUris
                        ?.mapNotNull { resolveMediaUrl(it) }
                        ?.distinct()
                        ?.takeIf { it.isNotEmpty() }
                )
            }
            val normalizedMedia = star.mediaItems?.map { item ->
                item.copy(remoteUrl = resolveMediaUrl(item.remoteUrl) ?: item.remoteUrl)
            }
            val firstTurnIsDiary = normalizedTurns?.firstOrNull()?.text?.startsWith("【生活手札") == true
            val channel = if (firstTurnIsDiary) {
                "diary"
            } else {
                normalizeSourceChannel(
                    rawSourceChannel = sessionSource ?: star.sourceChannel,
                    rawSource = star.source,
                    sceneTag = star.sceneTag,
                    tags = star.tags,
                    deviceId = sessionDeviceId ?: star.deviceId
                )
            }
            val aggregatedSceneImages = buildList {
                addAll(star.sceneImages.orEmpty())
                normalizedMedia.orEmpty()
                    .filter { it.kind.lowercase(Locale.ROOT) in setOf("image", "photo", "pic") }
                    .forEach { add(it.remoteUrl ?: it.localUri) }
                normalizedTurns.orEmpty().forEach { addAll(it.imageUris.orEmpty()) }
            }.mapNotNull { resolveMediaUrl(it) }.distinct()

            val summary = (star.summary as String?).orEmpty().trim()
            val legacyPlaceholder = !star.isDemo && (
                summary.startsWith("本次对话已结束，内容已保留") ||
                    (star.id.startsWith("star-") && channel != "desk_device")
                )
            val resolvedEnv = buildEnvSnapshotText(star)

            return star.copy(
                fourSymbol = star.fourSymbol.takeUnless { legacyPlaceholder },
                starHost = star.starHost?.trim()?.takeIf { it.isNotEmpty() && !legacyPlaceholder },
                color = normalizeStarColorKey(star.color).takeUnless { legacyPlaceholder },
                emotionType = star.emotionType.takeUnless { legacyPlaceholder },
                summary = summary.takeUnless { legacyPlaceholder }.orEmpty(),
                deviceId = sessionDeviceId ?: star.deviceId,
                source = legacySourceFromChannel(channel),
                sourceChannel = channel,
                sceneImages = aggregatedSceneImages,
                envSnapshotText = resolvedEnv,
                envSnapshot = star.envSnapshot ?: resolvedEnv,
                transcript = normalizedTurns,
                mediaItems = normalizedMedia
            )
        }

        fun isRenderableStar(star: StarDto): Boolean =
            star.id.isNotBlank() && star.summary.isNotBlank()

        fun matchesActionHorizon(card: ActionCardDto, horizon: String): Boolean {
            val timingText = "${card.timing.orEmpty()} ${card.duration.orEmpty()} ${card.category.orEmpty()}"
            return when (horizon) {
                "now" -> card.category == "acupoint" || card.category == "exercise" || timingText.contains("分钟") || timingText.contains("片刻")
                "today" -> card.category == "food" || timingText.contains("午后") || timingText.contains("睡前") || timingText.contains("当晚")
                "long_term" -> timingText.contains("长期") || timingText.contains("日常") || card.category == "music" || card.category == "exercise"
                else -> true
            }
        }
    }

    // ==================== 星图全量真接口操作 ====================
    internal suspend fun fetchRemoteStarsAllScopes(): List<StarDto> {
        val pageSize = 200
        val stars = mutableListOf<StarDto>()
        var offset = 0
        while (true) {
            val response = api.starsCompat(limit = pageSize, offset = offset)
            val data = checkNotNull(response.data)
            check(data.isJsonArray || (data.isJsonObject && listOf("items", "stars", "list").any {
                data.asJsonObject.get(it)?.isJsonArray == true
            })) { "星野返回格式异常" }
            val page = parseStarListCompat(data)
            stars.addAll(page)
            if (page.size < pageSize) return stars.distinctBy { it.id }
            offset += page.size
        }
    }

    suspend fun getAllStars(): List<StarDto> = withContext(Dispatchers.IO) {
        val local = LocalCacheStore.loadStars().map { normalizeStar(it) }
        if (!TokenManager.get().isNullOrBlank()) {
            try {
                val remote = fetchRemoteStarsAllScopes()
                run {
                    val localById = local.associateBy { it.id }
                    val mergedRemote = remote.map { r ->
                        val prev = localById[r.id]
                        normalizeStar(
                            r.copy(
                                source = r.source ?: prev?.source,
                                sourceChannel = r.sourceChannel?.takeIf { it != "app" } ?: prev?.sourceChannel ?: r.sourceChannel,
                                sceneImages = (r.sceneImages.orEmpty() + prev?.sceneImages.orEmpty()).distinct(),
                                envSnapshot = r.envSnapshot ?: prev?.envSnapshot,
                                envSnapshotText = r.envSnapshotText ?: prev?.envSnapshotText,
                                heartRate = r.heartRate ?: prev?.heartRate,
                                classicNote = r.classicNote ?: prev?.classicNote,
                                captureDesc = r.captureDesc ?: prev?.captureDesc,
                                transcript = r.transcript?.takeIf { it.isNotEmpty() } ?: prev?.transcript,
                                mediaItems = prev?.mediaItems ?: r.mediaItems,
                                reviews = LocalCacheStore.getStarReviews(r.id).ifEmpty { r.reviews ?: prev?.reviews },
                                isDemo = false
                            )
                        )
                    }
                    val merged = mergedRemote.filter(::isRenderableStar)
                    LocalCacheStore.saveStars(merged)
                    return@withContext merged
                }
            } catch (cancelled: kotlinx.coroutines.CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                return@withContext local.filter { isRenderableStar(it) && !it.isDemo && it.userId == TokenManager.userId() }
            }
        }
        local.filter { isRenderableStar(it) && TokenManager.isDemoMode() && it.isDemo }
    }

    /**
     * 星野点击某颗星辰拉取真实详情与原对话（打通伴聊、手札、桌搭 ASR 转写文本及对话期间真实抓拍/上传图像）：
     * 1. 调用 GET /api/v1/stars/{star_id} 获取完整星辰详情与场景快照；
     * 2. 若有关联 session_id，调用 GET /api/v1/sessions/{session_id}/messages 拉取逐轮对话与附件照片 URL；
     * 3. 统一规范化图片完整 HTTP URL、聚合 sceneImages 并持久化回本地缓存。
     */
    suspend fun loadStarTranscript(starId: String): List<StarDto> = withContext(Dispatchers.IO) {
        val stars = LocalCacheStore.loadStars().map { normalizeStar(it) }
        val target = stars.firstOrNull { it.id == starId }
        val remote = !TokenManager.get().isNullOrBlank() && target?.isDemo != true &&
            !starId.startsWith("star-") && !starId.startsWith("local-chat-")
        val detailStar = if (remote) runCatching { api.getStar(starId).data }.getOrNull() else null
        val base = detailStar ?: target ?: return@withContext stars
        val sid = base.sessionId ?: target?.sessionId
        val localConversation = LocalCacheStore.loadConversations().firstOrNull {
            it.starId == starId || (sid != null && it.remoteSessionId == sid)
        }
        val localTurns = localConversation?.let { archiveTurns(LocalCacheStore.loadConversationMessages(it.id)) }
            ?.takeIf { it.isNotEmpty() }
        val sessionMeta = if (remote && !sid.isNullOrBlank()) {
            runCatching { api.getSession(sid).data }.getOrNull()
        } else null
        val remoteReviews = if (remote) runCatching { api.starReviews(starId).data }.getOrNull() else null

        val remoteTurns: List<DialogueTurn>? = if (remote && !sid.isNullOrBlank()) {
            val msgs = runCatching { api.sessionMessages(sid).data }.getOrNull()
            msgs?.takeIf { it.isNotEmpty() }?.map { m ->
                DialogueTurn(
                    role = m.role,
                    text = m.content,
                    time = formatShortTime(m.createdAt),
                    imageUris = m.attachments?.mapNotNull { resolveMediaUrl(it) }?.distinct()?.takeIf { it.isNotEmpty() }
                )
            }
        } else null

        val mergedReviews = LocalCacheStore.getStarReviews(starId)
            .ifEmpty { remoteReviews ?: detailStar?.reviews ?: target?.reviews }

        val enriched = normalizeStar(
            base.copy(
                source = detailStar?.source ?: target?.source,
                sourceChannel = detailStar?.sourceChannel ?: target?.sourceChannel,
                classicNote = detailStar?.classicNote ?: target?.classicNote,
                envSnapshot = detailStar?.envSnapshot ?: target?.envSnapshot,
                envSnapshotText = detailStar?.envSnapshotText ?: target?.envSnapshotText,
                heartRate = detailStar?.heartRate ?: target?.heartRate,
                temperatureC = detailStar?.temperatureC ?: target?.temperatureC,
                humidityPct = detailStar?.humidityPct ?: target?.humidityPct,
                captureDesc = detailStar?.captureDesc ?: target?.captureDesc,
                sceneImages = (detailStar?.sceneImages.orEmpty() + target?.sceneImages.orEmpty()).distinct(),
                transcript = remoteTurns ?: detailStar?.transcript?.takeIf { it.isNotEmpty() }
                    ?: target?.transcript?.takeIf { it.isNotEmpty() } ?: localTurns,
                mediaItems = target?.mediaItems ?: detailStar?.mediaItems,
                reviews = mergedReviews
            ),
            sessionSource = sessionMeta?.source,
            sessionDeviceId = sessionMeta?.deviceId
        )

        val updated = if (stars.any { it.id == starId }) {
            stars.map { if (it.id == starId) enriched else it }
        } else {
            listOf(enriched) + stars
        }
        LocalCacheStore.saveStars(updated)
        updated
    }

    suspend fun renameStar(starId: String, newTitle: String): List<StarDto> = withContext(Dispatchers.IO) {
        val clean = newTitle.trim().take(24)
        if (clean.isEmpty()) return@withContext LocalCacheStore.loadStars()
        if (!TokenManager.get().isNullOrBlank()) {
            runCatching { api.patchStar(starId, StarPatchRequest(title = clean)) }
        }
        val list = LocalCacheStore.loadStars().map { if (it.id == starId) it.copy(title = clean) else it }
        LocalCacheStore.saveStars(list)
        list
    }

    suspend fun toggleStarFavorite(starId: String): List<StarDto> = withContext(Dispatchers.IO) {
        val current = LocalCacheStore.loadStars()
        val nextVal = !(current.firstOrNull { it.id == starId }?.isFavorite ?: false)
        if (!TokenManager.get().isNullOrBlank()) {
            runCatching { api.patchStar(starId, StarPatchRequest(isFavorite = nextVal)) }
        }
        val list = current.map { if (it.id == starId) it.copy(isFavorite = nextVal) else it }
        LocalCacheStore.saveStars(list)
        list
    }

    suspend fun toggleStarArchiveToSea(starId: String): List<StarDto> = withContext(Dispatchers.IO) {
        val current = LocalCacheStore.loadStars()
        val nextVal = !(current.firstOrNull { it.id == starId }?.isArchivedToSea ?: false)
        if (!TokenManager.get().isNullOrBlank()) {
            runCatching { api.patchStar(starId, StarPatchRequest(isArchivedToSea = nextVal)) }
        }
        val list = current.map { if (it.id == starId) it.copy(isArchivedToSea = nextVal) else it }
        LocalCacheStore.saveStars(list)
        list
    }

    suspend fun deleteStar(starId: String): List<StarDto> = withContext(Dispatchers.IO) {
        if (!TokenManager.get().isNullOrBlank()) {
            runCatching { api.deleteStar(starId) }
        }
        val list = LocalCacheStore.loadStars().filterNot { it.id == starId }
        LocalCacheStore.saveStars(list)
        list
    }

    suspend fun reviewStarColor(starId: String, newColor: String, newEmotion: String, note: String): List<StarDto> =
        withContext(Dispatchers.IO) {
            var createdReview: StarReviewDto? = null
            if (!TokenManager.get().isNullOrBlank()) {
                createdReview = runCatching {
                    api.reviewStar(starId, StarReviewRequest(newColor, newEmotion, note.ifBlank { null })).data?.review
                }.getOrNull()
            }
            val review = createdReview ?: StarReviewDto(
                id = "rev-${UUID.randomUUID().toString().take(8)}",
                starId = starId,
                newColor = newColor,
                newEmotionType = newEmotion,
                newNote = note.ifBlank { "重新观星校准心境" },
                reviewedAt = nowIso()
            )
            LocalCacheStore.saveStarReview(review)
            val allReviews = LocalCacheStore.getStarReviews(starId)
            val list = LocalCacheStore.loadStars().map {
                if (it.id == starId) it.copy(color = newColor, emotionType = newEmotion, reviews = allReviews) else it
            }
            LocalCacheStore.saveStars(list)
            list
        }

    suspend fun continueFromStar(starId: String, channel: String, force: Boolean = false): ContinueStarOutcome =
        withContext(Dispatchers.IO) {
            val star = LocalCacheStore.loadStars().firstOrNull { it.id == starId }
                ?: return@withContext ContinueStarOutcome.Error("未找到目标记忆星辰")

            if (channel == "device") {
                val hardware = BaizeRealtimeClient.deviceTelemetry.value
                val online = hardware.online && hardware.deviceId?.let { id ->
                    runCatching { api.getDeviceOnline(id).data?.online }.getOrNull() == true
                } == true
                if (!online) return@withContext ContinueStarOutcome.Error("桌搭未连接")
            }
            if (!TokenManager.get().isNullOrBlank() && !star.isDemo && !star.id.startsWith("star-") && !star.id.startsWith("local-chat-")) {
                try {
                    val res = api.continueFromStar(starId, StarContinueRequest(channel = channel, force = force)).data
                    if (res != null) {
                        return@withContext when (res.status) {
                            "pending_device" -> ContinueStarOutcome.PendingDevice(star)
                            "needs_confirm" -> ContinueStarOutcome.NeedsConfirm(res.existingSessionId, star)
                            "created" -> {
                                LocalCacheStore.clearDraftMessages()
                                LocalCacheStore.setActiveContinueStar(star)
                                ContinueStarOutcome.Created(res.session, star)
                            }
                            else -> ContinueStarOutcome.Error("续谈状态未知：${res.status}")
                        }
                    }
                } catch (_: Exception) {}
            }

            if (channel == "device") {
                return@withContext ContinueStarOutcome.Error("无法同步到桌搭")
            }

            val hasActiveLocalDraft = LocalCacheStore.loadDraftMessages().any { it.role == "user" }
            if (hasActiveLocalDraft && !force) {
                return@withContext ContinueStarOutcome.NeedsConfirm(null, star)
            }
            LocalCacheStore.clearDraftMessages()
            LocalCacheStore.setActiveContinueStar(star)
            ContinueStarOutcome.Created(null, star)
        }

    // ==================== 动作卡与反馈 ====================
    private fun sanitizeActionCard(card: ActionCardDto): ActionCardDto {
        val rawTitle = (card.title as String?)?.trim().orEmpty()
        val safeTitle = rawTitle.ifBlank {
            card.stateLabel?.take(12)?.takeIf { it.isNotBlank() } ?: card.code
        }
        val safeRisk = (card.riskLevel as String?)?.takeIf { it.isNotBlank() } ?: "light"
        return card.copy(title = safeTitle, riskLevel = safeRisk)
    }

    suspend fun syncActionCards(): List<ActionCardDto> = withContext(Dispatchers.IO) {
        if (!TokenManager.get().isNullOrBlank()) {
            val remote = runCatching { api.actions().data }.getOrNull()
            if (!remote.isNullOrEmpty()) {
                val sanitized = remote.map { sanitizeActionCard(it) }
                LocalCacheStore.saveActionCards(sanitized)
                return@withContext sanitized
            }
        }
        LocalCacheStore.loadActionCards()
    }

    suspend fun submitFeedback(cardId: String, result: String, starId: String? = null) = withContext(Dispatchers.IO) {
        LocalCacheStore.recordActionFeedbackWeight(cardId, result)
        if (!TokenManager.get().isNullOrBlank()) {
            val resolvedId = LocalCacheStore.loadActionCards()
                .firstOrNull { it.id == cardId || it.code == cardId }
                ?.id ?: cardId
            if (!resolvedId.startsWith("act-") && !resolvedId.startsWith("tcm-")) {
                runCatching { api.submitActionFeedback(resolvedId, ActionFeedbackRequest(result = result, starId = starId)) }
            }
        }
    }

    /** M06 按三时距（now 此刻 / today 今天 / long_term 长期）与历史反馈动态权重排序推荐动作卡 */
    fun getRankedActionsByHorizon(horizon: String): List<ActionCardDto> {
        val weights = LocalCacheStore.getActionFeedbackWeights()
        val all = LocalCacheStore.loadActionCards()
        val matched = all.filter { matchesActionHorizon(it, horizon) }.ifEmpty { all }
        return matched.sortedByDescending { weights[it.id] ?: weights[it.code] ?: 0 }
    }

    suspend fun analyzeDiaryPhotos(starId: String): DiaryPhotoAnalysisDto? =
        runCatching { api.analyzeDiaryPhotos(starId).data }.getOrNull()

    suspend fun fetchMemoryTimelines(): List<MemoryTimelineDto> =
        runCatching { api.memoryTimelines().data }.getOrNull().orEmpty()

    // ==================== 长期记忆 CRUD ====================
    suspend fun fetchMemories(): List<MemoryDto> = withContext(Dispatchers.IO) {
        if (!TokenManager.get().isNullOrBlank()) {
            val remote = runCatching { api.memories().data }.getOrNull()
            if (remote != null) {
                LocalCacheStore.saveMemories(remote)
                return@withContext remote
            }
        }
        LocalCacheStore.loadMemories()
    }

    suspend fun createMemory(type: String, content: String): List<MemoryDto> = withContext(Dispatchers.IO) {
        val clean = content.trim()
        if (clean.isEmpty()) return@withContext LocalCacheStore.loadMemories()
        val created = if (!TokenManager.get().isNullOrBlank()) {
            runCatching { api.createMemory(MemoryCreateRequest(type = type, content = clean)).data }.getOrNull()
        } else null
        val item = created ?: MemoryDto(
            id = "mem-${UUID.randomUUID().toString().take(8)}",
            userId = TokenManager.userId(),
            type = type,
            content = clean,
            importance = 0.85f,
            status = "active",
            createdAt = nowIso()
        )
        val list = LocalCacheStore.loadMemories()
        list.add(0, item)
        LocalCacheStore.saveMemories(list)
        list
    }

    suspend fun updateMemory(memoryId: String, newContent: String): List<MemoryDto> = withContext(Dispatchers.IO) {
        val clean = newContent.trim()
        if (clean.isEmpty()) return@withContext LocalCacheStore.loadMemories()
        if (!TokenManager.get().isNullOrBlank()) {
            runCatching { api.patchMemory(memoryId, MemoryPatchRequest(content = clean)) }
        }
        val list = LocalCacheStore.loadMemories().map {
            if (it.id == memoryId) it.copy(content = clean) else it
        }
        LocalCacheStore.saveMemories(list)
        list
    }

    suspend fun deleteMemory(memoryId: String): List<MemoryDto> = withContext(Dispatchers.IO) {
        if (!TokenManager.get().isNullOrBlank()) {
            runCatching { api.deleteMemory(memoryId) }
        }
        val list = LocalCacheStore.loadMemories().filterNot { it.id == memoryId }
        LocalCacheStore.saveMemories(list)
        list
    }

    // ==================== 提醒待办 CRUD ====================
    suspend fun fetchReminders(): List<ReminderDto> = withContext(Dispatchers.IO) {
        if (!TokenManager.get().isNullOrBlank()) {
            val remote = runCatching { api.reminders().data }.getOrNull()
            if (remote != null) {
                LocalCacheStore.saveReminders(remote)
                return@withContext remote
            }
        }
        LocalCacheStore.loadReminders()
    }

    private fun normalizeTriggerTimeToIso(raw: String): String {
        val trimmed = raw.trim()
        if (Regex("^\\d{4}-\\d{2}-\\d{2}T\\d{2}:\\d{2}").containsMatchIn(trimmed)) {
            return trimmed
        }
        val cal = Calendar.getInstance()
        val hmMatch = Regex("(\\d{1,2})[:：](\\d{2})").find(trimmed)
        if (hmMatch != null) {
            var hour = hmMatch.groupValues[1].toIntOrNull()?.coerceIn(0, 23) ?: 21
            val minute = hmMatch.groupValues[2].toIntOrNull()?.coerceIn(0, 59) ?: 30
            if ((trimmed.contains("晚") || trimmed.contains("下午") || trimmed.contains("夜")) && hour in 1..11) {
                hour += 12
            }
            if (trimmed.contains("明")) {
                cal.add(Calendar.DAY_OF_YEAR, 1)
            }
            cal.set(Calendar.HOUR_OF_DAY, hour)
            cal.set(Calendar.MINUTE, minute)
            cal.set(Calendar.SECOND, 0)
            if (!trimmed.contains("明") && cal.timeInMillis < System.currentTimeMillis() - 60_000L) {
                cal.add(Calendar.DAY_OF_YEAR, 1)
            }
            return SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss+08:00", Locale.CHINA).format(cal.time)
        }
        cal.add(Calendar.HOUR_OF_DAY, 1)
        return SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss+08:00", Locale.CHINA).format(cal.time)
    }

    /** 解析当前账号已绑定的真实硬件 device_id（绝不返回数据库 UUID 或本地演示占位号） */
    private suspend fun resolveBoundHardwareDeviceId(): String? {
        val cached = LocalCacheStore.loadDevices()
            .firstOrNull { BaizeRealtimeClient.isPhysicalDeskId(it.deviceId) && !it.id.startsWith("dev-") }
            ?.deviceId
            ?.trim()
        if (!cached.isNullOrEmpty()) return cached
        if (!TokenManager.get().isNullOrBlank()) {
            val fetched = runCatching { fetchDevices() }.getOrNull()
            return fetched?.firstOrNull { it.deviceId.isNotBlank() && !it.id.startsWith("dev-") }?.deviceId?.trim()
        }
        return null
    }

    suspend fun createReminder(triggerTimeIso: String, text: String, type: String = "strong"): List<ReminderDto> =
        withContext(Dispatchers.IO) {
            val clean = text.trim()
            if (clean.isEmpty()) return@withContext LocalCacheStore.loadReminders()
            val validIso = normalizeTriggerTimeToIso(triggerTimeIso)
            // 严格对齐 backend/app/api/v1/reminders.py：ReminderCreate.device_id 必须传硬件 device_id（如 "demo-desk-001"）！
            val primaryHwDeviceId = resolveBoundHardwareDeviceId()
            val created = if (!TokenManager.get().isNullOrBlank()) {
                runCatching {
                    api.createReminder(
                        ReminderCreateRequest(
                            type = type,
                            triggerTime = validIso,
                            text = clean,
                            deviceId = primaryHwDeviceId
                        )
                    ).data
                }.getOrNull() ?: if (primaryHwDeviceId != null) {
                    runCatching {
                        api.createReminder(
                            ReminderCreateRequest(type = type, triggerTime = validIso, text = clean, deviceId = null)
                        ).data
                    }.getOrNull()
                } else null
            } else null
            val item = created ?: ReminderDto(
                id = "rem-${UUID.randomUUID().toString().take(8)}",
                type = type,
                triggerTime = validIso,
                text = clean,
                status = "pending",
                deviceId = primaryHwDeviceId
            )
            val list = LocalCacheStore.loadReminders()
            list.removeAll { it.id == item.id }
            list.add(0, item)
            LocalCacheStore.saveReminders(list)
            list
        }

    suspend fun updateReminderTextAndTime(reminderId: String, newTimeIso: String, newText: String): List<ReminderDto> =
        withContext(Dispatchers.IO) {
            val clean = newText.trim()
            if (clean.isEmpty()) return@withContext LocalCacheStore.loadReminders()
            val validIso = normalizeTriggerTimeToIso(newTimeIso)
            var remoteUpdated: ReminderDto? = null
            if (!TokenManager.get().isNullOrBlank() && !reminderId.startsWith("rem-")) {
                remoteUpdated = runCatching {
                    api.updateReminder(
                        reminderId,
                        ReminderUpdateRequest(triggerTime = validIso, text = clean)
                    ).data
                }.getOrNull()
            }
            val list = LocalCacheStore.loadReminders().map {
                if (it.id == reminderId) {
                    remoteUpdated ?: it.copy(triggerTime = validIso, text = clean)
                } else {
                    it
                }
            }
            LocalCacheStore.saveReminders(list)
            list
        }

    suspend fun updateReminderStatus(reminderId: String, status: String): List<ReminderDto> = withContext(Dispatchers.IO) {
        if (!TokenManager.get().isNullOrBlank() && !reminderId.startsWith("rem-")) {
            if (status == "cancelled") {
                // 优先调用后端标准取消端点 POST /api/v1/reminders/{id}/cancel，回退兼容 PATCH /status
                runCatching { api.cancelReminder(reminderId) }
                    .onFailure { runCatching { api.updateReminderStatus(reminderId, ReminderStatusPatch(status = "cancelled")) } }
            }
        }
        val list = if (status == "cancelled") {
            LocalCacheStore.loadReminders().filterNot { it.id == reminderId }
        } else {
            LocalCacheStore.loadReminders().map { if (it.id == reminderId) it.copy(status = status) else it }
        }
        LocalCacheStore.saveReminders(list)
        list
    }

    // ==================== 认主底库样本同步（GET/PUT /api/v1/users/me/samples） ====================
    suspend fun fetchUserSamples(): UserSampleDto? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) return@withContext null
        runCatching { api.getUserSamples().data }.getOrNull()
    }

    /**
     * 先 GET /api/v1/users/me/samples 读取已有另一项样本，再 PUT 更新当前样本（防止覆盖另一项为 null），
     * 确保硬件调用 GET /api/v1/devices/{device_id}/recognition-base 立即可读！
     */
    suspend fun syncUserRecognitionSample(sampleRole: String, rawReturnedUrl: String): UserSampleDto? =
        withContext(Dispatchers.IO) {
            if (TokenManager.get().isNullOrBlank()) return@withContext null
            val validUrl = toValidBackendSampleUrl(rawReturnedUrl) ?: return@withContext null
            val existing = runCatching { api.getUserSamples().data }.getOrNull()
            val updateReq = when (sampleRole.lowercase(Locale.ROOT)) {
                "face" -> UserSampleUpdateRequest(
                    faceImageUrl = validUrl,
                    voiceprintUrl = toValidBackendSampleUrl(existing?.voiceprintUrl)
                )
                "voice", "voiceprint" -> UserSampleUpdateRequest(
                    faceImageUrl = toValidBackendSampleUrl(existing?.faceImageUrl),
                    voiceprintUrl = validUrl
                )
                else -> return@withContext existing
            }
            runCatching { api.updateUserSamples(updateReq).data }.getOrNull()
        }

    // ==================== 五音伴眠真机遥控（GET /api/v1/audio/tracks + POST /api/v1/devices/{device_id}/audio） ====================
    suspend fun fetchAudioTracks(): List<AudioTrackDto> = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) return@withContext emptyList()
        runCatching { api.getAudioTracks().data.orEmpty() }.getOrDefault(emptyList())
    }

    suspend fun controlDeviceFiveToneAudio(
        action: String, // "play" | "stop"
        trackCode: String = "wu-gong",
        volume: Int? = null,
        deviceId: String? = null
    ): DeviceAudioResultDto? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) return@withContext null
        val hwDeviceId = deviceId?.trim()?.takeIf { it.isNotEmpty() && !it.startsWith("dev-") }
            ?: resolveBoundHardwareDeviceId()
            ?: return@withContext null
        val normalizedAction = if (action.equals("play", ignoreCase = true)) "play" else "stop"
        val validTrackId = FiveToneAudioEngine.resolveBackendTrackId(trackCode)
        val req = DeviceAudioRequest(
            trackId = if (normalizedAction == "play") validTrackId else validTrackId,
            action = normalizedAction,
            volume = volume?.coerceIn(0, 100)
        )
        runCatching { api.controlDeviceAudio(hwDeviceId, req).data }.getOrNull()
    }

    // ==================== 用户配置 & 设备 CRUD（含 /configs 同步、在线态核验与一次性 device_key 存储） ====================
    private suspend fun fetchRemoteConfigCompat(): RemoteUserConfigDto? {
        return try {
            api.getConfigSafe().data
        } catch (e: HttpException) {
            if (e.code() == 404) {
                runCatching { api.getConfigLegacy().data }.getOrNull()
                    ?: runCatching { api.getConfigMe().data }.getOrNull()
            } else null
        } catch (_: Exception) {
            null
        }
    }

    suspend fun fetchUserConfig(): UserConfigDto = withContext(Dispatchers.IO) {
        val local = LocalCacheStore.loadConfig()
        if (!TokenManager.get().isNullOrBlank()) {
            val remote = fetchRemoteConfigCompat()
            val remoteSamples = runCatching { api.getUserSamples().data }.getOrNull()
            if (remote != null) {
                val normalizedVoiceId = TokenManager.normalizeVoiceId(remote.voiceId)
                val merged = UserConfigDto(
                    userId = remote.userId?.takeIf { it.isNotBlank() } ?: local.userId,
                    personalityTone = remote.personalityTone?.takeIf { it.isNotBlank() } ?: local.personalityTone,
                    empathyRatio = remote.empathyRatio ?: local.empathyRatio,
                    wakeWord = remote.wakeWord?.takeIf { it.isNotBlank() } ?: local.wakeWord,
                    ignoreFoods = remote.ignoreFoods ?: emptyList(),
                    sensitiveTopics = remote.sensitiveTopics ?: emptyList(),
                    dndStart = remote.dndStart?.takeIf { it.isNotBlank() } ?: local.dndStart,
                    dndEnd = remote.dndEnd?.takeIf { it.isNotBlank() } ?: local.dndEnd,
                    careLevel = remote.careLevel?.takeIf { it.isNotBlank() } ?: local.careLevel,
                    darkAvoid = remote.darkAvoid ?: local.darkAvoid,
                    visionPrivacy = remote.visionPrivacy ?: local.visionPrivacy,
                    skinId = remote.skinId?.takeIf { it.isNotBlank() } ?: local.skinId,
                    voiceId = normalizedVoiceId,
                    pendingStarId = remote.pendingStarId ?: local.pendingStarId,
                    solarTermAuto = local.solarTermAuto,
                    chatBackgroundMode = TokenManager.chatBackgroundMode(),
                    deviceVolume = local.deviceVolume,
                    customVoiceSampleUri = local.customVoiceSampleUri,
                    voiceprintSampleUri = local.voiceprintSampleUri?.takeIf { it.isNotBlank() }
                        ?: resolveMediaUrl(remoteSamples?.voiceprintUrl),
                    faceSampleUri = local.faceSampleUri?.takeIf { it.isNotBlank() }
                        ?: resolveMediaUrl(remoteSamples?.faceImageUrl)
                )
                TokenManager.setVoiceId(merged.voiceId)
                LocalCacheStore.saveConfig(merged)
                return@withContext merged
            }
        }
        local
    }

    suspend fun saveUserConfig(config: UserConfigDto) = withContext(Dispatchers.IO) {
        val prevPendingStar = LocalCacheStore.loadConfig().pendingStarId
        val normalizedCfg = config.copy(voiceId = TokenManager.normalizeVoiceId(config.voiceId))
        TokenManager.setVoiceId(normalizedCfg.voiceId)
        LocalCacheStore.saveConfig(normalizedCfg)
        if (!TokenManager.get().isNullOrBlank()) {
            val req = UserConfigUpdateRequest(
                personalityTone = normalizedCfg.personalityTone,
                empathyRatio = normalizedCfg.empathyRatio,
                wakeWord = normalizedCfg.wakeWord,
                ignoreFoods = normalizedCfg.ignoreFoods,
                sensitiveTopics = normalizedCfg.sensitiveTopics,
                dndStart = normalizedCfg.dndStart,
                dndEnd = normalizedCfg.dndEnd,
                careLevel = normalizedCfg.careLevel,
                darkAvoid = normalizedCfg.darkAvoid,
                visionPrivacy = normalizedCfg.visionPrivacy,
                skinId = normalizedCfg.skinId,
                voiceId = normalizedCfg.voiceId,
                pendingStarId = normalizedCfg.pendingStarId
            )
            try {
                api.updateConfig(req)
            } catch (e: HttpException) {
                if (e.code() == 404) {
                    runCatching { api.updateConfigLegacy(req) }
                        .onFailure { runCatching { api.updateConfigMe(req) } }
                }
            } catch (_: Exception) {}

            // 后端 UserConfig.pending_star_id 通过 POST /api/v1/stars/{id}/continue (channel="device") 写入
            val nextPending = config.pendingStarId
            if (!nextPending.isNullOrBlank() && nextPending != prevPendingStar && !nextPending.startsWith("star-")) {
                runCatching { api.continueFromStar(nextPending, StarContinueRequest(channel = "device")) }
            }
        }
    }

    suspend fun fetchDevices(): List<DeviceDto> = withContext(Dispatchers.IO) {
        val bound = if (TokenManager.get().isNullOrBlank()) null else runCatching { api.devices().data }.getOrNull()
        if (bound == null) {
            BaizeRealtimeClient.syncFromDeviceRecord(online = false)
            return@withContext LocalCacheStore.loadDevices().map { it.copy(onlineStatus = "offline") }
        }
        val devices = bound.filter { BaizeRealtimeClient.isPhysicalDeskId(it.deviceId) }.map { device ->
            val online = runCatching { api.getDeviceOnline(device.deviceId).data?.online }.getOrNull() == true
            normalizeDeviceDto(device, liveOnlineOverride = online)
        }
        LocalCacheStore.saveDevices(devices)
        val primary = devices.firstOrNull()
        BaizeRealtimeClient.syncFromDeviceRecord(
            online = primary?.onlineStatus == "online",
            deviceId = primary?.deviceId,
            temperatureC = primary?.temperatureC,
            humidityPct = primary?.humidityPct,
            batteryPct = primary?.batteryPct,
            heartRateBpm = primary?.heartRateBpm,
            snapshotUrl = primary?.snapshotUrl,
            streamUrl = primary?.streamUrl,
            capturedAt = primary?.snapshotCapturedAt
        )
        devices
    }

    suspend fun fetchDeviceDetail(deviceId: String): DeviceDetailDto? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) return@withContext null
        val hwId = LocalCacheStore.loadDevices()
            .firstOrNull { it.id == deviceId || it.deviceId == deviceId }
            ?.deviceId
            ?: deviceId.trim()
        if (hwId.isEmpty() || hwId.startsWith("dev-")) return@withContext null
        runCatching {
            api.getDeviceDetail(hwId).data?.let { detail ->
                detail.copy(device = normalizeDeviceDto(detail.device, liveOnlineOverride = detail.online))
            }
        }.getOrNull()
    }

    suspend fun setDevicePrimaryUser(deviceId: String, targetUserId: String): DeviceDetailDto? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank() || targetUserId.isBlank()) return@withContext null
        val hwId = LocalCacheStore.loadDevices()
            .firstOrNull { it.id == deviceId || it.deviceId == deviceId }
            ?.deviceId
            ?: deviceId.trim()
        if (hwId.isEmpty() || hwId.startsWith("dev-")) return@withContext null
        val updated = runCatching {
            api.updateDevicePrimaryUser(hwId, DevicePrimaryUserUpdateRequest(userId = targetUserId)).data?.let { detail ->
                detail.copy(device = normalizeDeviceDto(detail.device, liveOnlineOverride = detail.online))
            }
        }.getOrNull()
        if (updated != null) {
            runCatching { fetchDevices() }
        }
        updated
    }

    // ==================== WF3 用户画像（GET / POST /api/v1/users/me/profile）与 WF6 报告（/api/v1/reports） ====================
    fun buildMeasuredRhythmStats(): RhythmStatsInputDto? {
        val realStars = LocalCacheStore.loadStars().filterNot { it.isDemo }
        val lateNightCount = realStars.count { star ->
            val raw = star.starTime ?: star.createdAt
            val hour = Regex("T(\\d{2}):").find(raw)?.groupValues?.getOrNull(1)?.toIntOrNull()
            hour != null && (hour >= 23 || hour < 6)
        }
        val measuredBreathing = LocalCacheStore.loadBreathingLogs().filter { it.hasMeasuredHeartRate }
        val avgDrop = measuredBreathing
            .map { (it.preHr - it.postHr).coerceAtLeast(0) }
            .average()
            .takeIf { !it.isNaN() }
            ?.toFloat()
        val wearable = LocalCacheStore.loadWearableSnapshot()
        val avgHr = wearable.restingHr?.takeIf {
            !wearable.isDemo && wearable.dataSource.isNotBlank() && wearable.measuredAt != null &&
                (wearable.qualityByMetric["resting_hr"] ?: return@takeIf false) >= 0.5f && it > 0
        }?.toFloat()
        if (lateNightCount == 0 && avgDrop == null && avgHr == null) return null
        return RhythmStatsInputDto(
            lateNightSessions7d = lateNightCount,
            avgHeartRateBpm = avgHr,
            avgHrDropAfterBreathing = avgDrop
        )
    }

    private fun cacheSyncedRemoteProfile(remote: RemoteProfileDto) {
        LocalCacheStore.saveRemoteProfile(remote)
        remote.nineTendencies?.let { scores ->
            LocalCacheStore.saveNineTendencies(scores)
        }
        val currentIgnore = LocalCacheStore.loadConfig().ignoreFoods
        val filteredPending = remote.pendingFoodTaboos.filter { candidate ->
            currentIgnore.none { ig -> ig.isNotBlank() && candidate.contains(ig.trim()) }
        }
        LocalCacheStore.savePendingFoodSuggestions(filteredPending)
    }

    suspend fun fetchPortraitProfile(): RemoteProfileDto? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) return@withContext LocalCacheStore.loadRemoteProfile()
        val remote = runCatching { api.fetchPortraitProfile().data }.getOrNull()
        if (remote != null) {
            cacheSyncedRemoteProfile(remote)
            return@withContext remote
        }
        LocalCacheStore.loadRemoteProfile()
    }

    suspend fun triggerPortraitProfile(
        request: ProfileTriggerRequest = ProfileTriggerRequest(
            trigger = "manual",
            rhythmStats = buildMeasuredRhythmStats()
        )
    ): RemoteProfileDto? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) return@withContext null
        val response = runCatching { api.triggerPortraitProfile(request).data }.getOrNull()
            ?: return@withContext null
        val mapped = response.toRemoteProfileDto()
        if (mapped.portrait != null) {
            cacheSyncedRemoteProfile(mapped)
        }
        if (!response.memories.isNullOrEmpty()) {
            runCatching { fetchMemories() }
        }
        mapped.takeIf { it.portrait != null } ?: LocalCacheStore.loadRemoteProfile()
    }

    suspend fun createBackendReport(
        style: String,
        periodStart: String,
        periodEnd: String
    ): Result<ReportOutDto> = withContext(Dispatchers.IO) {
        try {
            check(!TokenManager.get().isNullOrBlank()) { "请先登录在线账号后再生成云端报告" }
            val created = checkNotNull(
                api.createReport(
                    ReportCreateRequestDto(
                        style = style,
                        periodStart = periodStart,
                        periodEnd = periodEnd
                    )
                ).data
            ) { "服务端未返回报告结果" }
            Result.success(created)
        } catch (cancelled: kotlinx.coroutines.CancellationException) {
            throw cancelled
        } catch (e: HttpException) {
            Result.failure(IOException(extractHttpError(e, "生成报告失败")))
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    suspend fun fetchLatestBackendReport(
        style: String? = null,
        periodStart: String? = null,
        periodEnd: String? = null
    ): ReportOutDto? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) return@withContext null
        val list = runCatching {
            api.listReports(
                periodStart = periodStart,
                periodEnd = periodEnd,
                style = style,
                limit = 10
            ).data
        }.getOrNull().orEmpty()
        val firstOk = list.firstOrNull { it.status == "ok" } ?: list.firstOrNull() ?: return@withContext null
        val targetId = firstOk.reportId?.takeIf { it.isNotBlank() } ?: firstOk.id
        if (targetId.isBlank()) return@withContext null
        runCatching { api.getReport(targetId).data }.getOrNull()
    }

    suspend fun sendDeviceCommand(
        type: String,
        payload: Map<String, Any?> = emptyMap(),
        deviceId: String? = null
    ): DeviceCommandResultDto? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) return@withContext null
        val hwId = deviceId?.trim()?.takeIf { it.isNotEmpty() && !it.startsWith("dev-") }
            ?: resolveBoundHardwareDeviceId()
            ?: return@withContext null
        runCatching {
            api.sendDeviceCommand(hwId, DeviceCommandRequest(type = type, payload = payload)).data
        }.getOrNull()
    }

    /**
     * 【灵境】请求桌搭实景镜头抓拍或最新实景帧：
     * - 请求已连接设备的抓拍，按同一设备编号获取可用影像。
     * - 一旦获取真实抓拍 URL 或 base64 帧，立即同步 BaizeRealtimeClient.updateCameraSnapshot 并返回完整 URL；
     * - 若设备离线或后端尚未收到嵌入式摄像头实景帧，诚实返回 null（严禁用假图片冒充摄像头）。
     */
    suspend fun requestDeskCameraSnapshot(deviceId: String): String? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank() || !BaizeRealtimeClient.isPhysicalDeskId(deviceId)) return@withContext null
        val current = BaizeRealtimeClient.deviceTelemetry.value
        if (!current.online || current.deviceId != deviceId) return@withContext null
        if (runCatching { api.getDeviceOnline(deviceId).data?.online }.getOrNull() != true) {
            BaizeRealtimeClient.syncFromDeviceRecord(online = false, deviceId = deviceId)
            return@withContext null
        }
        val requested = runCatching { api.requestDeviceSnapshot(deviceId).data }.getOrNull()
        val latest = requested?.takeIf { it.snapshotUrl != null || it.frameBase64 != null }
            ?: runCatching { api.getDeviceSnapshot(deviceId).data }.getOrNull()
            ?: return@withContext null
        if (latest.onlineStatus == "offline") return@withContext null
        val raw = latest.snapshotUrl ?: latest.frameBase64?.takeIf { it.isNotBlank() }?.let { rawFrame ->
            if (rawFrame.startsWith("data:image/")) rawFrame else "data:image/jpeg;base64,$rawFrame"
        }
        val image = resolveMediaUrl(raw) ?: return@withContext null
        BaizeRealtimeClient.updateCameraSnapshot(image, latest.capturedAt)
        image
    }

    suspend fun bindDeskDevice(deviceId: String, pairCode: String, name: String): DeviceDto? = withContext(Dispatchers.IO) {
        val hardwareId = deviceId.trim()
        val code = pairCode.trim()
        if (TokenManager.get().isNullOrBlank() || !BaizeRealtimeClient.isPhysicalDeskId(hardwareId) ||
            code.length != 6 || !code.all { it in '0'..'9' }
        ) return@withContext null
        val result = runCatching {
            api.bindDevice(DeviceBindRequest(deviceId = hardwareId, name = name.ifBlank { null },
                pairCode = code, pairingCode = code)).data
        }.getOrNull() ?: return@withContext null
        BaizeRealtimeClient.saveBoundDeviceKey(result.device.deviceId, result.deviceKey)
        fetchDevices().firstOrNull { it.deviceId == result.device.deviceId }
            ?: normalizeDeviceDto(result.device, liveOnlineOverride = false)
    }

    suspend fun unbindDeskDevice(deviceId: String): List<DeviceDto>? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank() || !BaizeRealtimeClient.isPhysicalDeskId(deviceId)) return@withContext null
        val response = try {
            api.unbindDevice(deviceId)
        } catch (cancelled: kotlinx.coroutines.CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            return@withContext null
        }
        if (response.data?.get("status") != "unbound") return@withContext null
        val remaining = LocalCacheStore.loadDevices().filterNot { it.deviceId == deviceId }
        LocalCacheStore.saveDevices(remaining)
        return@withContext fetchDevices()
    }

    suspend fun uploadSample(bytes: ByteArray, filename: String, kind: String): String = withContext(Dispatchers.IO) {
        val rawKindLower = kind.trim().lowercase(Locale.ROOT)
        val fnLower = filename.lowercase(Locale.ROOT)
        val backendKind = normalizeUploadKind(kind)
        val isFaceRecognitionSample = rawKindLower in setOf("face", "face_sample", "face_anchor") ||
            (rawKindLower == "image" && (fnLower.contains("face_anchor") || fnLower.contains("face_sample")))
        val isVoiceRecognitionSample = (rawKindLower in setOf("voice", "voiceprint", "voice_sample")) &&
            !fnLower.startsWith("diary_")

        if (!TokenManager.get().isNullOrBlank()) {
            runCatching {
                val reqFile = bytes.toRequestBody("application/octet-stream".toMediaTypeOrNull())
                val part = MultipartBody.Part.createFormData("file", filename, reqFile)
                val kindBody = backendKind.toRequestBody("text/plain".toMediaTypeOrNull())
                val res = api.uploadFile(part, kindBody).data
                if (res != null) {
                    // 若为正脸认主照或声纹认主录音，自动调用 GET + PUT /api/v1/users/me/samples 写入后端用户认主底库！
                    if (isFaceRecognitionSample) {
                        syncUserRecognitionSample("face", res.url)
                    } else if (isVoiceRecognitionSample) {
                        syncUserRecognitionSample("voice", res.url)
                    }
                    return@withContext resolveMediaUrl(res.url) ?: res.url
                }
            }
        }
        "local://$backendKind/$filename"
    }

    // ==================== 多会话持久化与对话驱动「中医」三栏卡片引擎 ====================
    suspend fun ensureBackendDraftSessionForConversation(existingRemoteId: String?): String = withContext(Dispatchers.IO) {
        if (!TokenManager.get().isNullOrBlank()) {
            if (!existingRemoteId.isNullOrBlank() && existingRemoteId != "local-draft-session") {
                return@withContext existingRemoteId
            }
            try {
                val cur = api.currentSession().data
                if (cur != null) return@withContext cur.id
                val created = createRemoteSessionCompat("app")
                if (created != null) return@withContext created.id
            } catch (_: Exception) {}
        }
        "local-draft-session"
    }

    suspend fun openFreshRemoteSession(): String = withContext(Dispatchers.IO) {
        if (!TokenManager.get().isNullOrBlank()) {
            try {
                val cur = api.currentSession().data
                if (cur != null) {
                    // 若旧的 active_draft 无消息可直接复用，若有消息则开启新会话槽位
                    val msgs = runCatching { api.sessionMessages(cur.id).data }.getOrNull()
                    if (msgs.isNullOrEmpty()) return@withContext cur.id
                }
                val created = createRemoteSessionCompat("app")
                if (created != null) return@withContext created.id
            } catch (_: Exception) {}
        }
        "local-draft-session"
    }

    suspend fun loadMessagesForConversation(meta: ChatConversationMetaDto): List<MessageUi> = withContext(Dispatchers.IO) {
        val local = LocalCacheStore.loadConversationMessages(meta.id)
        val remoteId = meta.remoteSessionId
        if (!TokenManager.get().isNullOrBlank() && !remoteId.isNullOrBlank() && remoteId != "local-draft-session") {
            try {
                val remoteMsgs = api.sessionMessages(remoteId).data
                if (!remoteMsgs.isNullOrEmpty()) {
                    if (local.isNotEmpty() && local.size >= remoteMsgs.size) {
                        val enrichedLocal = local.mapIndexed { idx, localMsg ->
                            val remoteMatch = remoteMsgs.getOrNull(idx)?.takeIf { it.role == localMsg.role }
                                ?: remoteMsgs.firstOrNull { it.id == localMsg.id }
                            if (remoteMatch == null) {
                                localMsg
                            } else {
                                val remoteUi = remoteMatch.toSafeMessageUi(
                                    overrideSessionId = meta.id,
                                    fallbackImages = localMsg.imageUris
                                )
                                localMsg.copy(
                                    content = localMsg.content.ifBlank { remoteUi.content },
                                    expression = localMsg.expression.takeIf { it.isNotBlank() && it != "calm" }
                                        ?: remoteUi.expression.takeIf { it.isNotBlank() }
                                        ?: localMsg.expression,
                                    actionCard = localMsg.actionCard ?: remoteUi.actionCard,
                                    feedbackState = localMsg.feedbackState,
                                    imageUris = localMsg.imageUris.ifEmpty { remoteUi.imageUris },
                                    isSafetyAlert = localMsg.isSafetyAlert || remoteUi.isSafetyAlert
                                )
                            }
                        }
                        LocalCacheStore.saveConversationMessages(meta.id, enrichedLocal)
                        return@withContext enrichedLocal
                    }
                    val localById = local.associateBy { it.id }
                    val merged = remoteMsgs.mapIndexed { idx, dto ->
                        val prev = localById[dto.id]
                            ?: local.getOrNull(idx)?.takeIf { it.role == dto.role }
                            ?: local.firstOrNull { it.role == dto.role && it.content.trim() == dto.content.trim() }
                        val base = dto.toSafeMessageUi(overrideSessionId = meta.id, fallbackImages = prev?.imageUris)
                        if (prev == null) {
                            base
                        } else {
                            base.copy(
                                expression = prev.expression.takeIf { it.isNotBlank() && it != "calm" } ?: base.expression,
                                actionCard = prev.actionCard ?: base.actionCard,
                                feedbackState = prev.feedbackState,
                                imageUris = prev.imageUris.ifEmpty { base.imageUris },
                                isSafetyAlert = prev.isSafetyAlert || base.isSafetyAlert
                            )
                        }
                    }
                    LocalCacheStore.saveConversationMessages(meta.id, merged)
                    return@withContext merged
                }
            } catch (_: Exception) {}
        }
        local
    }

    fun buildDynamicTcmGuidance(
        messages: List<MessageUi>,
        sessionId: String,
        config: UserConfigDto = LocalCacheStore.loadConfig()
    ): List<TcmGuidanceItemDto> = TcmReplyGuidance.extract(messages, sessionId, config.ignoreFoods).map { item ->
        item.copy(feedbackVote = LocalCacheStore.getTcmFeedbackVote(item.id))
    }

    suspend fun voteTcmGuidance(item: TcmGuidanceItemDto, vote: String?) {
        val code = item.actionCardIdOrCode ?: return
        when (vote) {
            "up" -> submitFeedback(code, "better")
            "down" -> submitFeedback(code, "skipped")
        }
    }

    // ==================== 主人声纹认主与访客保护 ====================

    suspend fun fetchVoiceprintStatus(): VoiceprintStatusDto? = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) return@withContext null
        runCatching { api.getVoiceprintStatus().data }.getOrNull()
    }

    suspend fun enrollVoiceprintWav(
        wavBytes: ByteArray,
        reset: Boolean = false,
        displayName: String? = null
    ): Result<VoiceprintEnrollResultDto> = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) {
            return@withContext Result.failure(IllegalStateException("请先登录账号后再录入主人声纹"))
        }
        runCatching {
            val part = MultipartBody.Part.createFormData(
                "file",
                "voiceprint_enroll.wav",
                wavBytes.toRequestBody("audio/wav".toMediaType())
            )
            val resetBody = reset.toString().toRequestBody("text/plain".toMediaType())
            val nameBody = displayName?.takeIf { it.isNotBlank() }?.toRequestBody("text/plain".toMediaType())
            val resp = api.enrollVoiceprint(part, resetBody, nameBody)
            resp.data ?: error(resp.msg.ifBlank { "声纹录入失败" })
        }
    }

    suspend fun verifyVoiceprintWav(wavBytes: ByteArray): Result<SpeakerMatchDto> = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) {
            return@withContext Result.failure(IllegalStateException("请先登录账号后再校验声纹"))
        }
        runCatching {
            val part = MultipartBody.Part.createFormData(
                "file",
                "voiceprint_verify.wav",
                wavBytes.toRequestBody("audio/wav".toMediaType())
            )
            val resp = api.verifyVoiceprint(part)
            resp.data ?: error(resp.msg.ifBlank { "声纹校验失败" })
        }
    }

    suspend fun updateVoiceprintSettings(
        enabled: Boolean? = null,
        displayName: String? = null,
        sensitivity: String? = null
    ): Result<VoiceprintStatusDto> = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) {
            return@withContext Result.failure(IllegalStateException("请先登录账号"))
        }
        runCatching {
            val resp = api.updateVoiceprintSettings(
                VoiceprintSettingsRequest(
                    enabled = enabled,
                    displayName = displayName,
                    sensitivity = sensitivity
                )
            )
            resp.data ?: error(resp.msg.ifBlank { "更新声纹设置失败" })
        }
    }

    suspend fun deleteVoiceprint(): Result<VoiceprintStatusDto> = withContext(Dispatchers.IO) {
        if (TokenManager.get().isNullOrBlank()) {
            return@withContext Result.failure(IllegalStateException("请先登录账号"))
        }
        runCatching {
            val resp = api.deleteVoiceprint()
            resp.data ?: VoiceprintStatusDto(enrolled = false)
        }
    }
}
