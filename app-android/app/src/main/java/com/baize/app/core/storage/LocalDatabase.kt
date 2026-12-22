package com.baize.app.core.storage

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.baize.app.core.auth.TokenManager
import com.baize.app.data.model.*
import com.google.gson.Gson
import com.google.gson.reflect.TypeToken
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking

private val Context.cacheDataStore: DataStore<Preferences> by preferencesDataStore(name = "baize_cache_datastore")

/**
 * 统一本地持久化仓库（Room SQLite 7 张表 + Jetpack DataStore 扩展状态与多模态生活手札缓存）：
 * - 草稿对话与断网未发队列、星辰与重评时间轴、长期记忆、动作卡、提醒、结契设备落入 Room SQLite；
 * - 用户配置、多模态生活手札（M04-02）、九维养生倾向基线、隐私分项授权、呼吸平复记录、穿戴健康摘要落入 DataStore；
 * - 严守数据诚实规范：演示数据明确标记 isDemo = true / dataSource = "sandbox_demo"。
 */
object LocalCacheStore {
    private val KEY_CONFIG = stringPreferencesKey("cached_config_json")
    private val KEY_CONTINUE_STAR = stringPreferencesKey("active_continue_star_json")
    private val KEY_DIARIES = stringPreferencesKey("multimodal_diaries_json")
    private val KEY_TENDENCIES = stringPreferencesKey("nine_tendencies_json")
    private val KEY_PRIVACY = stringPreferencesKey("privacy_consent_json")
    private val KEY_BREATHING_LOGS = stringPreferencesKey("breathing_logs_json")
    private val KEY_WEARABLE_SNAPSHOT = stringPreferencesKey("wearable_snapshot_json")
    private val KEY_PENDING_FOODS = stringPreferencesKey("pending_food_suggestions_json")
    private val KEY_DAILY_LOT = stringPreferencesKey("daily_lot_cache_json")
    private val KEY_STARFIELD_QUERY = stringPreferencesKey("pending_starfield_search_query")
    private val KEY_ACTION_WEIGHTS = stringPreferencesKey("action_feedback_weights_json")
    private val KEY_TCM_FEEDBACK_VOTES = stringPreferencesKey("tcm_feedback_votes_json")
    private val KEY_ACTIVE_CONV_ID = stringPreferencesKey("active_conversation_id")
    private val KEY_REMOTE_PROFILE = stringPreferencesKey("remote_profile_cache_json")

    private val gson = Gson()
    private val ioScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private var db: BaizeRoomDatabase? = null
    private var dataStore: DataStore<Preferences>? = null

    @Volatile private var cachedConfig: UserConfigDto = UserConfigDto()
    @Volatile private var cachedContinueStar: StarDto? = null
    @Volatile private var cachedDiaries: List<DiaryEntryDto>? = null
    @Volatile private var cachedMemories: List<MemoryDto>? = null
    @Volatile private var cachedTendencies: NineTendencyScoresDto = NineTendencyScoresDto()
    @Volatile private var cachedPrivacy: PrivacyConsentDto = PrivacyConsentDto()
    @Volatile private var cachedBreathingLogs: List<BreathingRecordDto>? = null
    @Volatile private var wearableOwner = ""
    @Volatile private var cachedWearable: WearableHealthSnapshotDto = WearableHealthSnapshotDto()
    @Volatile private var cachedPendingFoods: List<String> = emptyList()
    @Volatile private var cachedRemoteProfile: RemoteProfileDto? = null
    @Volatile private var cachedDailyLot: DailyLotDto? = null
    @Volatile private var pendingStarfieldQuery: String? = null
    @Volatile private var cachedActionWeights: Map<String, Int> = emptyMap()
    @Volatile private var cachedTcmVotes: Map<String, String> = emptyMap()
    @Volatile private var activeConversationId: String? = null
    @Volatile private var pendingChatOpenMode: String = "new" // "new" | "resume"
    @Volatile private var pendingChatDraftText: String = ""
    @Volatile private var pendingOpenWellnessHub: Boolean = false

    fun setPendingChatDraftText(text: String) {
        pendingChatDraftText = text
    }

    fun consumePendingChatDraftText(): String {
        val current = pendingChatDraftText
        pendingChatDraftText = ""
        return current
    }

    fun init(context: Context) {
        if (db != null) return
        val appCtx = context.applicationContext
        db = BaizeRoomDatabase.getInstance(appCtx)
        val store = appCtx.cacheDataStore
        dataStore = store
        runBlocking(Dispatchers.IO) {
            val prefs = runCatching { store.data.first() }.getOrNull()
            prefs?.get(KEY_CONFIG)?.let { raw ->
                runCatching { gson.fromJson(raw, UserConfigDto::class.java) }.getOrNull()?.let {
                    cachedConfig = it.copy(chatBackgroundMode = TokenManager.chatBackgroundMode())
                }
            }
            prefs?.get(KEY_CONTINUE_STAR)?.let { raw ->
                cachedContinueStar = runCatching { gson.fromJson(raw, StarDto::class.java) }.getOrNull()
            }
            prefs?.get(KEY_DIARIES)?.let { raw ->
                val t = object : TypeToken<List<DiaryEntryDto>>() {}.type
                cachedDiaries = runCatching { gson.fromJson<List<DiaryEntryDto>>(raw, t) }.getOrNull()
            }
            prefs?.get(KEY_TENDENCIES)?.let { raw ->
                runCatching { gson.fromJson(raw, NineTendencyScoresDto::class.java) }.getOrNull()?.let {
                    cachedTendencies = it
                }
            }
            prefs?.get(KEY_PRIVACY)?.let { raw ->
                runCatching { gson.fromJson(raw, PrivacyConsentDto::class.java) }.getOrNull()?.let {
                    cachedPrivacy = it
                }
            }
            prefs?.get(KEY_BREATHING_LOGS)?.let { raw ->
                val t = object : TypeToken<List<BreathingRecordDto>>() {}.type
                cachedBreathingLogs = runCatching { gson.fromJson<List<BreathingRecordDto>>(raw, t) }.getOrNull()
            }
            prefs?.get(KEY_WEARABLE_SNAPSHOT)?.let { raw ->
                runCatching { gson.fromJson(raw, WearableHealthSnapshotDto::class.java) }.getOrNull()?.let {
                    cachedWearable = if (it.dataSource == "sandbox_demo") it.copy(isDemo = true) else WearableHealthSnapshotDto()
                }
            }
            prefs?.get(KEY_PENDING_FOODS)?.let { raw ->
                val t = object : TypeToken<List<String>>() {}.type
                runCatching { gson.fromJson<List<String>>(raw, t) }.getOrNull()?.let {
                    cachedPendingFoods = it
                }
            }
            prefs?.get(KEY_REMOTE_PROFILE)?.let { raw ->
                cachedRemoteProfile = runCatching { gson.fromJson(raw, RemoteProfileDto::class.java) }.getOrNull()
            }
            prefs?.get(KEY_DAILY_LOT)?.let { raw ->
                cachedDailyLot = runCatching { gson.fromJson(raw, DailyLotDto::class.java) }.getOrNull()
            }
            prefs?.get(KEY_ACTION_WEIGHTS)?.let { raw ->
                val t = object : TypeToken<Map<String, Int>>() {}.type
                runCatching { gson.fromJson<Map<String, Int>>(raw, t) }.getOrNull()?.let {
                    cachedActionWeights = it
                }
            }
            prefs?.get(KEY_TCM_FEEDBACK_VOTES)?.let { raw ->
                val t = object : TypeToken<Map<String, String>>() {}.type
                runCatching { gson.fromJson<Map<String, String>>(raw, t) }.getOrNull()?.let {
                    cachedTcmVotes = it
                }
            }
            activeConversationId = prefs?.get(KEY_ACTIVE_CONV_ID)
        }
    }

    /** 切换账号/退出登录时清理用户域本地数据，彻底防止多账号串台 */
    fun clearUserData() {
        cachedConfig = UserConfigDto(chatBackgroundMode = TokenManager.chatBackgroundMode())
        cachedContinueStar = null
        cachedDiaries = null
        cachedMemories = null
        cachedTendencies = NineTendencyScoresDto()
        cachedPrivacy = PrivacyConsentDto()
        cachedBreathingLogs = null
        cachedPendingFoods = emptyList()
        cachedRemoteProfile = null
        cachedDailyLot = null
        pendingStarfieldQuery = null
        cachedActionWeights = emptyMap()
        cachedTcmVotes = emptyMap()
        activeConversationId = null
        memoryFallbackConversations.clear()
        memoryFallbackMessages.clear()
        val database = db
        val store = dataStore
        if (database != null || store != null) {
            runBlocking(Dispatchers.IO) {
                runCatching { database?.chatSessionDao()?.clearAllSync() }
                runCatching { database?.draftMessageDao()?.clearAllSync() }
                runCatching { database?.starDao()?.clearAllSync() }
                runCatching { database?.starReviewDao()?.clearAllSync() }
                runCatching { database?.memoryDao()?.clearAllSync() }
                runCatching { database?.reminderDao()?.clearAllSync() }
                runCatching { database?.deviceDao()?.clearAllSync() }
                runCatching {
                    store?.edit { prefs ->
                        prefs.remove(KEY_PENDING_FOODS)
                        prefs.remove(KEY_TENDENCIES)
                        prefs.remove(KEY_REMOTE_PROFILE)
                        prefs.clear()
                    }
                }
            }
        }
    }

    // ==================== 跨页跳转星野自动搜星聚云关键词 ====================
    fun setPendingStarfieldSearchQuery(query: String?) {
        pendingStarfieldQuery = query?.trim()?.takeIf { it.isNotEmpty() }
    }

    fun consumePendingStarfieldSearchQuery(): String? {
        val q = pendingStarfieldQuery
        pendingStarfieldQuery = null
        return q
    }

    fun setPendingChatOpenMode(mode: String) {
        pendingChatOpenMode = mode
    }

    fun consumePendingChatOpenMode(): String {
        val m = pendingChatOpenMode
        pendingChatOpenMode = "new"
        return m
    }

    fun setPendingOpenWellnessHub(open: Boolean) {
        pendingOpenWellnessHub = open
    }

    fun consumePendingOpenWellnessHub(): Boolean {
        val v = pendingOpenWellnessHub
        pendingOpenWellnessHub = false
        return v
    }

    fun getTcmFeedbackVote(itemId: String): String? = cachedTcmVotes[itemId]

    fun setTcmFeedbackVote(itemId: String, vote: String?) {
        val next = cachedTcmVotes.toMutableMap().apply {
            if (vote == null) remove(itemId) else put(itemId, vote)
        }
        cachedTcmVotes = next
        ioScope.launch { dataStore?.edit { it[KEY_TCM_FEEDBACK_VOTES] = gson.toJson(next) } }
    }

    // ==================== 多会话历史与按会话消息持久化（1:1 对齐 ChatGPT / DeepSeek / 豆包） ====================
    @Volatile
    private var memoryFallbackConversations: MutableList<ChatConversationMetaDto> = defaultSeedConversations().toMutableList()
    private val memoryFallbackMessages: MutableMap<String, List<MessageUi>> = mutableMapOf()

    fun getActiveConversationId(): String? = activeConversationId

    fun setActiveConversationId(convId: String?) {
        activeConversationId = convId
        ioScope.launch {
            dataStore?.edit { prefs ->
                if (convId.isNullOrBlank()) prefs.remove(KEY_ACTIVE_CONV_ID) else prefs[KEY_ACTIVE_CONV_ID] = convId
            }
        }
    }

    fun loadConversations(): List<ChatConversationMetaDto> {
        val sDao = db?.chatSessionDao() ?: return memoryFallbackConversations.sortedByDescending { it.updatedAt }
        var rows = sDao.getAllSync()
        if (rows.isEmpty()) {
            seedDefaultConversationsIntoRoom()
            rows = sDao.getAllSync()
        }
        return rows.map { r ->
            ChatConversationMetaDto(
                id = r.id,
                remoteSessionId = r.remoteSessionId,
                title = r.title,
                preview = r.preview,
                createdAt = r.createdAt,
                updatedAt = r.updatedAt,
                isCondensed = r.isCondensed,
                starId = r.starId,
                starHost = r.starHost
            )
        }
    }

    fun upsertConversation(meta: ChatConversationMetaDto) {
        val sDao = db?.chatSessionDao()
        if (sDao == null) {
            memoryFallbackConversations.removeAll { it.id == meta.id }
            memoryFallbackConversations.add(0, meta)
            return
        }
        sDao.upsertSync(
            ChatSessionEntity(
                id = meta.id,
                remoteSessionId = meta.remoteSessionId,
                title = meta.title,
                preview = meta.preview,
                createdAt = meta.createdAt,
                updatedAt = meta.updatedAt,
                isCondensed = meta.isCondensed,
                starId = meta.starId,
                starHost = meta.starHost
            )
        )
    }

    fun renameConversation(convId: String, newTitle: String) {
        val dao = db?.chatSessionDao()
        if (dao == null) {
            val idx = memoryFallbackConversations.indexOfFirst { it.id == convId }
            if (idx >= 0) {
                val old = memoryFallbackConversations[idx]
                memoryFallbackConversations[idx] = old.copy(title = newTitle.trim().ifBlank { old.title })
            }
            return
        }
        val existing = dao.getByIdSync(convId) ?: return
        dao.upsertSync(existing.copy(title = newTitle.trim().ifBlank { existing.title }))
    }

    fun deleteConversation(convId: String) {
        val sDao = db?.chatSessionDao()
        if (sDao == null) {
            memoryFallbackConversations.removeAll { it.id == convId }
            memoryFallbackMessages.remove(convId)
        } else {
            sDao.deleteByIdSync(convId)
            db?.draftMessageDao()?.deleteBySessionSync(convId)
        }
        if (activeConversationId == convId) {
            setActiveConversationId(null)
        }
    }

    fun saveConversationMessages(convId: String, messages: List<MessageUi>) {
        val dao = db?.draftMessageDao()
        if (dao == null) {
            memoryFallbackMessages[convId] = messages.toList()
            return
        }
        val entities = messages.mapIndexed { index, m ->
            DraftMessageEntity(
                id = m.id,
                sessionId = convId,
                role = m.role,
                content = m.content,
                createdAt = m.createdAt,
                expression = m.expression,
                actionCardJson = m.actionCard?.let { gson.toJson(it) },
                feedbackState = m.feedbackState,
                imageUrisJson = gson.toJson(m.imageUris),
                isSafetyAlert = m.isSafetyAlert,
                sendStatus = m.sendStatus,
                sortOrder = index
            )
        }
        dao.deleteBySessionSync(convId)
        if (entities.isNotEmpty()) dao.insertAllSync(entities)
    }

    fun loadConversationMessages(convId: String): List<MessageUi> {
        val dao = db?.draftMessageDao() ?: return memoryFallbackMessages[convId].orEmpty()
        val listType = object : TypeToken<List<String>>() {}.type
        return dao.getBySessionSync(convId).map { e ->
            MessageUi(
                id = e.id,
                sessionId = e.sessionId,
                role = e.role,
                content = e.content,
                createdAt = e.createdAt,
                expression = e.expression,
                actionCard = e.actionCardJson?.let { runCatching { gson.fromJson(it, ActionCardDto::class.java) }.getOrNull() },
                feedbackState = e.feedbackState,
                imageUris = runCatching { gson.fromJson<List<String>>(e.imageUrisJson, listType) }.getOrNull() ?: emptyList(),
                isSafetyAlert = e.isSafetyAlert,
                sendStatus = e.sendStatus
            )
        }
    }

    private fun defaultSeedConversations(): List<ChatConversationMetaDto> = listOf(
        ChatConversationMetaDto(
            id = "conv-seed-shoulder",
            title = "久坐敲代码肩颈发硬怎么缓解",
            preview = "可以试试先顶按脑后风池穴一分钟，再泡杯温陈皮玫瑰水。",
            createdAt = "2026-12-01T16:20:00+08:00",
            updatedAt = "2026-12-01T16:28:00+08:00",
            isCondensed = false
        ),
        ChatConversationMetaDto(
            id = "conv-seed-sleep",
            title = "深夜改方案脑子停不下来失眠",
            preview = "先把屏幕亮度调低，右手拇指轻轻揉左手腕神门穴三十圈。",
            createdAt = "2026-11-30T23:15:00+08:00",
            updatedAt = "2026-11-30T23:26:00+08:00",
            isCondensed = true,
            starId = "star-xw-dou-1",
            starHost = "斗宿"
        ),
        ChatConversationMetaDto(
            id = "conv-seed-hot100",
            title = "终于刷完 Hot 100 阶段复盘",
            preview = "两个月的坚持真的太不容易了，今晚好好睡一觉庆祝一下！",
            createdAt = "2026-11-26T22:05:00+08:00",
            updatedAt = "2026-11-26T22:18:00+08:00",
            isCondensed = true,
            starId = "star-ql-xin-2",
            starHost = "心宿"
        )
    )

    private fun seedDefaultConversationsIntoRoom() {
        val sDao = db?.chatSessionDao() ?: return
        val mDao = db?.draftMessageDao() ?: return
        if (!TokenManager.isDemoMode() && !TokenManager.get().isNullOrBlank()) return
        val seeds = defaultSeedConversations()
        sDao.upsertAllSync(
            seeds.map {
                ChatSessionEntity(
                    id = it.id,
                    remoteSessionId = it.remoteSessionId,
                    title = it.title,
                    preview = it.preview,
                    createdAt = it.createdAt,
                    updatedAt = it.updatedAt,
                    isCondensed = it.isCondensed,
                    starId = it.starId,
                    starHost = it.starHost
                )
            }
        )
        val seedMsgs = listOf(
            MessageUi("m-s1-1", "conv-seed-shoulder", "user", "下午连着调了三小时代码，现在脖子和肩膀特别僵硬。", "2026-12-01T16:20:00+08:00"),
            MessageUi("m-s1-2", "conv-seed-shoulder", "assistant", "连坐三小时斜方肌一直在吃力，难怪会发僵。先停下手头键盘两分钟：双手抱头、双拇指顶在后脑勺下方凹陷的风池穴微向上推按二十下，肩膀会立刻松快不少；手边要是有温水，也可以泡一小瓣陈皮玫瑰润一润。", "2026-12-01T16:21:00+08:00", expression = "empathetic"),
            MessageUi("m-s2-1", "conv-seed-sleep", "user", "快十二点了躺在床上脑子里还在过明天的任务清单，怎么都睡不着。", "2026-11-30T23:15:00+08:00"),
            MessageUi("m-s2-2", "conv-seed-sleep", "assistant", "越想强迫自己马上入睡，大脑反而越紧绷。明天要做的事我已经替你记着啦，现在把呼气拉长一点，用右手大拇指轻轻画圈揉左手腕内侧的神门穴，或者点右上角「中医」听一段五音伴眠曲，慢慢放空就好。", "2026-11-30T23:16:00+08:00", expression = "sleepy"),
            MessageUi("m-s3-1", "conv-seed-hot100", "user", "今晚终于把最后一道动态规划 AC 了，坚持了整整两个月！", "2026-11-26T22:05:00+08:00"),
            MessageUi("m-s3-2", "conv-seed-hot100", "assistant", "太棒啦！每天晚自习雷打不动刷两道，能一路啃下动态规划真的特别了不起。这份踏实的成就感最养人，今晚早点洗漱睡个好觉好好犒劳自己！", "2026-11-26T22:06:00+08:00", expression = "happy")
        )
        seedMsgs.groupBy { it.sessionId }.forEach { (cid, list) ->
            saveConversationMessages(cid, list)
        }
    }

    // ==================== 暂存草稿消息（按当前活跃会话隔离，绝不清空其他历史对话） ====================
    fun saveDraftMessages(messages: List<MessageUi>) {
        val targetConvId = activeConversationId ?: messages.firstOrNull()?.sessionId ?: "local-draft-session"
        saveConversationMessages(targetConvId, messages.map { it.copy(sessionId = targetConvId) })
    }

    fun loadDraftMessages(): List<MessageUi> {
        val targetConvId = activeConversationId ?: loadConversations().firstOrNull()?.id ?: return emptyList()
        return loadConversationMessages(targetConvId)
    }

    fun loadOfflineFailedMessages(): List<MessageUi> {
        val dao = db?.draftMessageDao() ?: return emptyList()
        val listType = object : TypeToken<List<String>>() {}.type
        return dao.getFailedOfflineSync().map { e ->
            MessageUi(
                id = e.id,
                sessionId = e.sessionId,
                role = e.role,
                content = e.content,
                createdAt = e.createdAt,
                expression = e.expression,
                actionCard = e.actionCardJson?.let { runCatching { gson.fromJson(it, ActionCardDto::class.java) }.getOrNull() },
                feedbackState = e.feedbackState,
                imageUris = runCatching { gson.fromJson<List<String>>(e.imageUrisJson, listType) }.getOrNull() ?: emptyList(),
                isSafetyAlert = e.isSafetyAlert,
                sendStatus = e.sendStatus
            )
        }
    }

    fun clearDraftMessages() {
        // 保留已保存的历史对话记录，仅切换出当前草稿游标以备新对话或引星续谈开启
        setActiveConversationId(null)
    }

    // ==================== 待续谈挂载星辰 ====================
    fun setActiveContinueStar(star: StarDto?) {
        cachedContinueStar = star
        ioScope.launch {
            dataStore?.edit { prefs ->
                if (star == null) prefs.remove(KEY_CONTINUE_STAR) else prefs[KEY_CONTINUE_STAR] = gson.toJson(star)
            }
        }
    }

    fun getActiveContinueStar(): StarDto? = cachedContinueStar

    // ==================== 多模态生活手札（日记本） ====================
    fun loadDiaries(): MutableList<DiaryEntryDto> {
        cachedDiaries?.let { return it.toMutableList() }
        if (!TokenManager.isDemoMode() && !TokenManager.get().isNullOrBlank()) {
            return mutableListOf()
        }
        val seeded = defaultSeedDiaries()
        cachedDiaries = seeded
        return seeded.toMutableList()
    }

    fun saveDiaries(entries: List<DiaryEntryDto>) {
        cachedDiaries = entries
        ioScope.launch {
            dataStore?.edit { it[KEY_DIARIES] = gson.toJson(entries) }
        }
    }

    internal suspend fun seedDemoDiaries(create: () -> List<DiaryEntryDto>) {
        if (!TokenManager.isDemoMode()) return
        val store = checkNotNull(dataStore)
        store.edit { prefs ->
            if (prefs[KEY_DIARIES] == null) {
                prefs[KEY_DIARIES] = gson.toJson(create())
            }
        }
        val saved = store.data.first()[KEY_DIARIES] ?: return
        cachedDiaries = gson.fromJson(saved, object : TypeToken<List<DiaryEntryDto>>() {}.type)
    }

    private fun defaultSeedDiaries(): List<DiaryEntryDto> = listOf(
        DiaryEntryDto(
            id = "diary-hot100",
            title = "终于刷完 Hot 100，坚持两个月的微光",
            body = "今天晚上终于把最后一道动态规划 AC 了！最近两个月每天晚自习都在坚持刷两道，中间好几次卡题想放弃，回看满屏绿色的通过记录真的太有成就感了。",
            moodEmoji = "😊",
            moodLabel = "欢欣·丹朱",
            color = "danzhu",
            emotionType = "xi",
            paperTheme = "xuan_warm",
            tags = listOf("学习打卡", "算法突破", "阶段成果"),
            checklist = listOf(
                DiaryChecklistItem("ck-1", "完成图论与动态规划专题复盘", true),
                DiaryChecklistItem("ck-2", "奖励自己十一点前早睡不熬夜", true)
            ),
            starId = "star-ql-xin-2",
            starHost = "心宿",
            extractedMemories = listOf(
                ExtractedMemoryCandidate(
                    id = "cand-1",
                    type = "ongoing_goal",
                    content = "连续两个月坚持算法刷题并达成 LeetCode Hot 100 阶段里程碑，技术攻坚能带来显著成就感",
                    sourceLabel = "手札文字+清单提取 · 待确认",
                    confirmed = false
                )
            ),
            createdAt = "2026-11-26T22:10:00+08:00",
            updatedAt = "2026-11-26T22:10:00+08:00"
        ),
        DiaryEntryDto(
            id = "diary-walk",
            title = "银杏道傍晚散步与温陈皮水",
            body = "下午联调接口稍微有点头昏，听白泽的话在晚饭后去银杏道慢走了二十五分钟，风吹在脸上特别舒服，回来泡了一壶陈皮温水，肩膀也不酸了。",
            moodEmoji = "😌",
            moodLabel = "平和·温玉",
            color = "wenyu",
            emotionType = "he",
            paperTheme = "tea_green",
            tags = listOf("运动散步", "节气调养", "放松时刻"),
            checklist = listOf(
                DiaryChecklistItem("ck-3", "傍晚慢走 25 分钟放松肩颈", true)
            ),
            starId = "star-zq-liu-1",
            starHost = "柳宿",
            extractedMemories = listOf(
                ExtractedMemoryCandidate(
                    id = "cand-2",
                    type = "explicit_preference",
                    content = "傍晚户外慢走与温热陈皮茶能有效缓解久坐敲代码的紧绷疲劳",
                    sourceLabel = "手札行为偏好提取 · 已确认",
                    confirmed = true
                )
            ),
            createdAt = "2026-11-25T18:20:00+08:00",
            updatedAt = "2026-11-25T18:20:00+08:00"
        )
    )

    // ==================== 九维养生倾向、隐私分项授权、呼吸记录、穿戴健康快照 ====================
    fun loadNineTendencies(): NineTendencyScoresDto = cachedTendencies
    fun saveNineTendencies(scores: NineTendencyScoresDto) {
        cachedTendencies = scores
        ioScope.launch { dataStore?.edit { it[KEY_TENDENCIES] = gson.toJson(scores) } }
    }

    fun loadPrivacyConsent(): PrivacyConsentDto = cachedPrivacy
    fun savePrivacyConsent(consent: PrivacyConsentDto) {
        cachedPrivacy = consent
        saveWearableSnapshot(applyWearableConsent(cachedWearable))
        ioScope.launch { dataStore?.edit { it[KEY_PRIVACY] = gson.toJson(consent) } }
    }

    fun loadBreathingLogs(): List<BreathingRecordDto> = cachedBreathingLogs.orEmpty().filterNot {
        it.id in setOf("br-1", "br-2", "br-3", "br-4")
    }

    fun addBreathingLog(record: BreathingRecordDto) {
        val updated = (loadBreathingLogs() + record).takeLast(6)
        cachedBreathingLogs = updated
        ioScope.launch { dataStore?.edit { it[KEY_BREATHING_LOGS] = gson.toJson(updated) } }
    }

    private fun applyWearableConsent(snapshot: WearableHealthSnapshotDto): WearableHealthSnapshotDto {
        var result = snapshot
        if (!cachedPrivacy.allowWearableSleep) result = result.copy(sleepHours=null, deepSleepHours=null, lightSleepHours=null, awakeCount=null, sleepQualityScore=null)
        if (!cachedPrivacy.allowWearableHeartStress) result = result.copy(currentHr=null, restingHr=null, stressIndex=null, stressTrend="", rmssd=null, spo2=null)
        if (!cachedPrivacy.allowWearableStepsBody) result = result.copy(steps=null, activeMinutes=null, weightKg=null, bodyFatPct=null, musclePct=null, bmi=null)
        return result
    }

    fun loadWearableSnapshot(): WearableHealthSnapshotDto {
        val snapshot = if (TokenManager.isDemoMode()) {
            if (cachedWearable.isDemo) cachedWearable else com.baize.app.data.model.DemoSnapshotFactory.createSandboxDemo()
        } else if (wearableOwner == TokenManager.userId() && !cachedWearable.isDemo) cachedWearable else WearableHealthSnapshotDto()
        return applyWearableConsent(snapshot)
    }

    fun saveWearableSnapshot(input: WearableHealthSnapshotDto) {
        val snapshot = applyWearableConsent(input)
        wearableOwner = TokenManager.userId()
        cachedWearable = snapshot
        ioScope.launch { dataStore?.edit { it[KEY_WEARABLE_SNAPSHOT] = gson.toJson(snapshot) } }
    }

    fun loadPendingFoodSuggestions(): List<String> = cachedPendingFoods
    fun savePendingFoodSuggestions(items: List<String>) {
        cachedPendingFoods = items
        ioScope.launch { dataStore?.edit { it[KEY_PENDING_FOODS] = gson.toJson(items) } }
    }

    fun loadRemoteProfile(): RemoteProfileDto? = cachedRemoteProfile
    fun saveRemoteProfile(profile: RemoteProfileDto?) {
        cachedRemoteProfile = profile
        ioScope.launch {
            dataStore?.edit { prefs ->
                if (profile == null) prefs.remove(KEY_REMOTE_PROFILE) else prefs[KEY_REMOTE_PROFILE] = gson.toJson(profile)
            }
        }
    }

    fun loadCachedDailyLot(todayDate: String): DailyLotDto? =
        cachedDailyLot?.takeIf { it.date == todayDate }

    fun saveCachedDailyLot(lot: DailyLotDto) {
        cachedDailyLot = lot
        ioScope.launch { dataStore?.edit { it[KEY_DAILY_LOT] = gson.toJson(lot) } }
    }

    // ==================== M06 动作卡反馈动态调权（better 升权 / skipped 降权） ====================
    fun getActionFeedbackWeights(): Map<String, Int> = cachedActionWeights

    fun recordActionFeedbackWeight(cardIdOrCode: String, result: String) {
        val delta = when (result) {
            "better" -> 25
            "done" -> 10
            "skipped" -> -18
            else -> 0
        }
        val nextScore = ((cachedActionWeights[cardIdOrCode] ?: 0) + delta).coerceIn(-60, 100)
        val updated = cachedActionWeights.toMutableMap().apply { put(cardIdOrCode, nextScore) }
        cachedActionWeights = updated
        ioScope.launch { dataStore?.edit { it[KEY_ACTION_WEIGHTS] = gson.toJson(updated) } }
    }

    // ==================== 本地星辰库 & 重评快照时间轴 ====================
    fun loadStars(): MutableList<StarDto> {
        val starDao = db?.starDao()
        val reviewDao = db?.starReviewDao()
        if (starDao != null) {
            val rows = starDao.getAllSync()
            if (rows.isNotEmpty()) {
                val reviewsByStar = reviewDao?.getAllSync()?.groupBy { it.starId }.orEmpty()
                val parsed = rows.mapNotNull { row ->
                    runCatching { gson.fromJson(row.payloadJson, StarDto::class.java) }.getOrNull()?.let { star ->
                        val localReviews = reviewsByStar[star.id]?.map { r ->
                            StarReviewDto(r.id, r.starId, r.newColor, r.newEmotionType, r.newNote, r.reviewedAt)
                        }
                        if (!localReviews.isNullOrEmpty()) star.copy(reviews = localReviews) else star
                    }
                }.toMutableList()
                if (parsed.isNotEmpty()) return parsed
            }
        }
        val seeded = defaultSeedStars().toMutableList()
        saveStars(seeded)
        return seeded
    }

    fun saveStars(stars: List<StarDto>) {
        val dao = db?.starDao() ?: return
        dao.clearAllSync()
        dao.upsertAllSync(
            stars.map { s ->
                StarEntity(
                    id = s.id,
                    payloadJson = gson.toJson(s),
                    createdAt = s.createdAt,
                    isFavorite = s.isFavorite,
                    isArchivedToSea = s.isArchivedToSea
                )
            }
        )
    }

    fun saveStarReview(review: StarReviewDto) {
        db?.starReviewDao()?.insertSync(
            StarReviewEntity(
                id = review.id,
                starId = review.starId,
                newColor = review.newColor,
                newEmotionType = review.newEmotionType,
                newNote = review.newNote,
                reviewedAt = review.reviewedAt
            )
        )
    }

    fun getStarReviews(starId: String): List<StarReviewDto> {
        return db?.starReviewDao()?.getForStarSync(starId)?.map { r ->
            StarReviewDto(r.id, r.starId, r.newColor, r.newEmotionType, r.newNote, r.reviewedAt)
        }.orEmpty()
    }

    // ==================== 用户配置 ====================
    fun loadConfig(): UserConfigDto = cachedConfig.copy(chatBackgroundMode = TokenManager.chatBackgroundMode())

    fun saveConfig(config: UserConfigDto) {
        cachedConfig = config
        TokenManager.setChatBackgroundMode(config.chatBackgroundMode)
        ioScope.launch {
            dataStore?.edit { it[KEY_CONFIG] = gson.toJson(config) }
        }
    }

    // ==================== 长期记忆 ====================
    fun loadMemories(): MutableList<MemoryDto> {
        val dao = db?.memoryDao()
        if (dao != null) {
            val rows = dao.getAllSync()
            if (rows.isNotEmpty()) {
                val mapped = rows.map {
                    MemoryDto(it.id, it.userId, it.type, it.content, it.importance, it.status, it.createdAt)
                }
                cachedMemories = mapped
                return mapped.toMutableList()
            }
        }
        cachedMemories?.let { return it.toMutableList() }
        if (!TokenManager.isDemoMode() || TokenManager.isQuizDone()) {
            return mutableListOf()
        }
        val demoSeeded = mutableListOf(
            MemoryDto("mem-1", "demo", "ongoing_goal", "正在冲刺软创赛「灵兽白泽」项目，12月25日前需完成校内材料与原型交付", 0.95f, "active", "2026-11-28T21:30:00+08:00"),
            MemoryDto("mem-2", "demo", "ongoing_stress", "近期常在深夜 23:30 后复盘代码与文档，偶有入睡慢与肩颈发紧", 0.85f, "active", "2026-11-29T23:45:00+08:00"),
            MemoryDto("mem-3", "demo", "explicit_preference", "遇到焦虑时偏爱先被温和接住情绪，再要一个 3 分钟内能做完的小动作", 0.88f, "active", "2026-11-26T19:20:00+08:00"),
            MemoryDto("mem-4", "demo", "repeated_event", "每周三下午与队友对齐接口契约，散步吹风后心情明显放松", 0.76f, "active", "2026-11-25T18:10:00+08:00")
        )
        return demoSeeded
    }

    fun saveMemories(memories: List<MemoryDto>) {
        cachedMemories = memories.toList()
        val dao = db?.memoryDao() ?: return
        dao.clearAllSync()
        if (memories.isNotEmpty()) {
            dao.upsertAllSync(memories.map { MemoryEntity(it.id, it.userId, it.type, it.content, it.importance, it.status, it.createdAt) })
        }
    }

    // ==================== 提醒待办 ====================
    fun loadReminders(): MutableList<ReminderDto> {
        val dao = db?.reminderDao()
        if (dao != null) {
            val rows = dao.getAllSync()
            if (rows.isNotEmpty()) {
                return rows.map { ReminderDto(it.id, it.type, it.triggerTime, it.text, it.status) }.toMutableList()
            }
        }
        if (!TokenManager.isDemoMode() && !TokenManager.get().isNullOrBlank()) {
            return mutableListOf()
        }
        val seeded = mutableListOf(
            ReminderDto("rem-1", "strong", "2026-12-01T21:30:00+08:00", "把养生壶里的温陈皮水喝完，顺便揉三分钟内关穴", "pending"),
            ReminderDto("rem-2", "surprise", "2026-12-01T23:00:00+08:00", "小雪夜凉，合上电脑歇一歇眼睛吧（暗光免打扰守护中）", "pending"),
            ReminderDto("rem-3", "strong", "2026-11-30T16:00:00+08:00", "起身活动肩颈，远眺窗外三分钟", "completed")
        )
        saveReminders(seeded)
        return seeded
    }

    fun saveReminders(reminders: List<ReminderDto>) {
        val dao = db?.reminderDao() ?: return
        dao.clearAllSync()
        if (reminders.isNotEmpty()) {
            dao.upsertAllSync(reminders.map { ReminderEntity(it.id, it.type, it.triggerTime, it.text, it.status) })
        }
    }

    // ==================== 结契设备 ====================
    fun loadDevices(): MutableList<DeviceDto> = db?.deviceDao()?.getAllSync().orEmpty()
        .filterNot { it.id == "dev-1" && it.deviceId == "BAIZE-BOX-01" }
        .map { DeviceDto(it.id, it.deviceId, it.name, it.onlineStatus, it.defaultUserId, it.firmwareVersion) }
        .toMutableList()

    fun saveDevices(devices: List<DeviceDto>) {
        val dao = db?.deviceDao() ?: return
        dao.clearAllSync()
        if (devices.isNotEmpty()) {
            dao.upsertAllSync(devices.map { DeviceEntity(it.id, it.deviceId, it.name, it.onlineStatus, it.defaultUserId, it.firmwareVersion) })
        }
    }

    // ==================== 后端缓存动作卡 + 内置兜底动作卡 ====================
    fun saveActionCards(cards: List<ActionCardDto>) {
        val dao = db?.actionCardDao() ?: return
        if (cards.isEmpty()) return
        dao.clearAllSync()
        dao.upsertAllSync(cards.map { ActionCardEntity(it.id, it.code, gson.toJson(it)) })
    }

    fun loadActionCards(): List<ActionCardDto> {
        val cached = db?.actionCardDao()?.getAllSync()?.mapNotNull {
            runCatching { gson.fromJson(it.payloadJson, ActionCardDto::class.java) }.getOrNull()
        }.orEmpty()
        return if (cached.isNotEmpty()) cached else builtInActionCards()
    }

    fun builtInActionCards(): List<ActionCardDto> = listOf(
        ActionCardDto(
            id = "act-taichong",
            code = "taichong",
            title = "推揉太冲 · 引气下行",
            stateLabel = "与人置气、胸口闷堵或思虑烦躁后",
            timing = "情绪刚平复时，或当晚睡前",
            duration = "2 — 3 分钟",
            method = "大脚趾与二脚趾趾缝向上摸至两骨交汇凹陷处，拇指由足背向趾端缓推，微酸胀即可。",
            contraindication = "足背皮肤破损、局部外伤或凝血异常者不做。",
            sourceRef = "GB/T 12346《经穴名称与定位》；《黄帝内经·素问》",
            category = "acupoint",
            riskLevel = "light"
        ),
        ActionCardDto(
            id = "act-shenmen",
            code = "shenmen",
            title = "轻按神门 · 安神定志",
            stateLabel = "夜间脑子停不下来、心慌难眠时",
            timing = "熄灯躺下前，配合缓慢深长呼气",
            duration = "1 — 3 分钟",
            method = "手腕横纹小指侧凹陷处，以对侧拇指指腹轻柔画圈按揉，左右各三十下，力道宜轻柔。",
            contraindication = "腕部腱鞘急性红肿疼痛时暂停。",
            sourceRef = "GB/T 12346《经穴名称与定位》",
            category = "acupoint",
            riskLevel = "light"
        ),
        ActionCardDto(
            id = "act-neiguan",
            code = "neiguan",
            title = "按揉内关 · 宽胸宁心",
            stateLabel = "答辩/汇报前心跳加快、胸闷气短",
            timing = "上场前片刻，或久坐憋闷时",
            duration = "1 — 2 分钟",
            method = "腕横纹向上三横指、两筋之间，拇指垂直轻按并配合 4-7-8 慢呼气，微酸即松。",
            contraindication = "局部皮损忌按；若伴剧烈胸痛冷汗请立即停止并就医。",
            sourceRef = "GB/T 12346《经穴名称与定位》",
            category = "acupoint",
            riskLevel = "light"
        ),
        ActionCardDto(
            id = "act-chenpi",
            code = "chenpi_tea",
            title = "温饮陈皮水 · 理气健脾",
            stateLabel = "久坐伏案、胃口不开、胸胁微闷",
            timing = "午后三四点，避开空腹与睡前",
            duration = "5 分钟冲泡慢饮",
            method = "取日常干陈皮少许以沸水焖泡五分钟，趁温小口慢饮，嗅闻柑香舒展眉头（日常茶饮，非药用剂量）。",
            contraindication = "胃酸过多、口干咽痛明显及孕期人群慎饮。",
            sourceRef = "《中国药典》药食同源目录 · 日常食养参考",
            category = "food",
            riskLevel = "light"
        ),
        ActionCardDto(
            id = "act-shoulder",
            code = "baduanjin_shoulder",
            title = "两手托天 · 舒肩展背",
            stateLabel = "连敲代码两小时、肩颈僵硬发沉",
            timing = "工位/书桌起身间隙",
            duration = "2 分钟（6 次呼吸）",
            method = "双脚与肩同宽，十指交叉掌心向上缓缓托举过顶，吸气微展胸廓，呼气两臂如羽毛缓落。",
            contraindication = "急性肩周拉伤或头晕目眩时改为坐姿缓动。",
            sourceRef = "国家体育总局健身气功《八段锦》第一式简化",
            category = "exercise",
            riskLevel = "light"
        )
    )

    private fun defaultSeedStars(): List<StarDto> = listOf(
        StarDto(
            id = "star-ql-xin-1",
            title = "秋夜答辩终落定",
            summary = "连续两周打磨架构方案，上台前手心微汗，和白泽做完一轮呼吸引导后顺利讲完，导师点头认可那一刻如释重负。",
            fourSymbol = "qinglong",
            starHost = "心宿",
            color = "danzhu",
            emotionType = "xi",
            sceneTag = "工位 · 答辩后",
            tags = listOf("答辩通过", "软创赛冲刺", "成就感"),
            isFavorite = true,
            createdAt = "2026-11-29T20:15:00+08:00",
            source = "device",
            classicNote = "《素问》：心在志为喜，在色为赤。东方苍龙心宿映照赤诚欢欣之刻。",
            envSnapshot = "室温 23.4℃ · 湿度 46%",
            heartRate = 76,
            captureDesc = "桌搭灵眸初态帧：双手比耶微笑，嘴角上扬",
            transcript = listOf(
                DialogueTurn("user", "白泽！刚开题汇报完，老师夸我们四象星图的点子特别妙！", "20:12"),
                DialogueTurn("assistant", "哇！我就知道你这两周熬的夜全算数！快让本瑞兽摇摇铃铛替你庆贺～今晚不许再改文档啦，好好吃顿热乎的。", "20:13"),
                DialogueTurn("user", "哈哈好，紧绷好几天的弦终于松下来了。", "20:14")
            ),
            isDemo = true
        ),
        StarDto(
            id = "star-ql-xin-2",
            title = "百题通关小里程",
            summary = "坚持两个月刷完阶段算法题单，深夜合上电脑时满心踏实，将图文手札凝入心宿。",
            fourSymbol = "qinglong",
            starHost = "心宿",
            color = "danzhu",
            emotionType = "xi",
            sceneTag = "手札随记 · 22:10",
            tags = listOf("算法打卡", "坚持", "里程碑"),
            isFavorite = false,
            createdAt = "2026-11-26T22:10:00+08:00",
            source = "diary",
            classicNote = "《素问》：喜则气和志达，荣卫通利。",
            envSnapshot = "室温 22.8℃ · 湿度 44%",
            heartRate = 74,
            captureDesc = "多模态手札截图：LeetCode Hot 100 达成",
            transcript = listOf(
                DialogueTurn("user", "【生活手札】终于把最后一道动态规划啃下来了，两个月没断过！", "22:08"),
                DialogueTurn("assistant", "一寸光阴一寸功，这颗丹朱色的星辰专为你今晚的坚持点亮。", "22:09")
            ),
            isDemo = true
        ),
        StarDto(
            id = "star-ql-jiao-1",
            title = "三人契约初对齐",
            summary = "理清后端、AI 与客户端的边界，不再担心大家沟通少撞代码，心里有了清晰章法。",
            fourSymbol = "qinglong",
            starHost = "角宿",
            color = "hupo",
            emotionType = "si",
            sceneTag = "图书馆 · 傍晚",
            tags = listOf("接口契约对齐", "团队分工", "架构思考"),
            isFavorite = false,
            createdAt = "2026-11-30T19:40:00+08:00",
            source = "app",
            classicNote = "《素问》：脾在志为思，在色为黄。角宿为苍龙之首，万事谋定而后动。",
            envSnapshot = "室温 21.5℃ · 湿度 42%",
            transcript = listOf(
                DialogueTurn("user", "今天把三个人各自负责哪一块彻底划清楚了，心里踏实不少。", "19:38"),
                DialogueTurn("assistant", "谋定而后动最省心力，琥珀暖光替你记下这份条理。", "19:39")
            ),
            isDemo = true
        ),
        StarDto(
            id = "star-ql-fang-1",
            title = "深夜改稿寻头绪",
            summary = "面对多份方案文档一度觉得杂乱，边喝温陈皮水边拆解模块后慢慢理顺。",
            fourSymbol = "qinglong",
            starHost = "房宿",
            color = "hupo",
            emotionType = "si",
            sceneTag = "书桌 · 23:10",
            tags = listOf("深夜晚睡", "方案梳理", "温饮护脾"),
            createdAt = "2026-11-27T23:10:00+08:00",
            source = "device",
            classicNote = "《晋书·天文志》：房四星为明堂，思虑澄明则脉络自现。",
            envSnapshot = "室温 22.0℃ · 湿度 39%",
            heartRate = 81,
            isDemo = true
        ),
        StarDto(
            id = "star-ql-kang-1",
            title = "初探安卓破畏难",
            summary = "第一次装好开发环境跑起虚拟手机，原来未知的技术栈一步步拆开也并不可怕。",
            fourSymbol = "qinglong",
            starHost = "亢宿",
            color = "wenyu",
            emotionType = "he",
            sceneTag = "宿舍 · 夜晚",
            tags = listOf("新技能", "软创赛冲刺"),
            createdAt = "2026-11-30T22:45:00+08:00",
            source = "app",
            classicNote = "《中庸》：致中和，天地位焉，万物育焉。",
            isDemo = true
        ),
        StarDto(
            id = "star-zq-xing-1",
            title = "冬日暖锅与老友",
            summary = "傍晚和室友去吃热气腾腾的小火锅，聊起大一糗事笑到肚子疼，阴霾一扫而空。",
            fourSymbol = "zhuque",
            starHost = "星宿",
            color = "danzhu",
            emotionType = "xi",
            sceneTag = "校外小馆 · 晚餐",
            tags = listOf("室友聚餐", "放松", "人间烟火"),
            isFavorite = true,
            createdAt = "2026-11-28T19:30:00+08:00",
            source = "app",
            classicNote = "南方朱雀主礼与暖意，赤羽映笑颜。",
            captureDesc = "手机随手拍：沸腾番茄锅与碰杯瞬间",
            isDemo = true
        ),
        StarDto(
            id = "star-zq-liu-1",
            title = "落叶小径慢散步",
            summary = "晚饭后绕操场慢走两圈，耳机里听着宫调古琴，晚风吹散了一整天的紧绷。",
            fourSymbol = "zhuque",
            starHost = "柳宿",
            color = "wenyu",
            emotionType = "he",
            sceneTag = "手札随记 · 傍晚",
            tags = listOf("饭后散步", "肩颈久坐", "五音伴行"),
            createdAt = "2026-11-25T18:20:00+08:00",
            source = "diary",
            classicNote = "温玉生辉，气血和畅。",
            heartRate = 72,
            isDemo = true
        ),
        StarDto(
            id = "star-bh-mao-1",
            title = "截止前夕心弦紧",
            summary = "校内提交倒计时临近，担心时间不够用而莫名心慌，长按白泽做了 4-7-8 共呼吸后心率从 96 缓降至 78。",
            fourSymbol = "baihu",
            starHost = "昴宿",
            color = "xuanming",
            emotionType = "kong",
            sceneTag = "书桌 · 23:20",
            tags = listOf("截止焦虑", "深夜晚睡", "4-7-8呼吸"),
            createdAt = "2026-11-24T23:20:00+08:00",
            source = "device",
            classicNote = "《素问》：肾在志为恐，在色为玄。觉察紧绷即是安顿之始。",
            envSnapshot = "室温 21.8℃ · 湿度 35%（偏燥）",
            heartRate = 78,
            captureDesc = "祥云探脉实测：呼吸引导前 96 BPM → 引导后 78 BPM",
            transcript = listOf(
                DialogueTurn("user", "总觉得要做的事太多了，心里有点发慌静不下来……", "23:15"),
                DialogueTurn("assistant", "先别去想下周的事，把手搭在探脉窗上，跟我的星云光圈吸气四拍、屏息七拍、慢呼八拍，我们先只把这一分钟过稳。", "23:16"),
                DialogueTurn("user", "呼……跟着做了五轮，胸口没那么发紧了。", "23:19")
            ),
            isDemo = true
        ),
        StarDto(
            id = "star-bh-kui-1",
            title = "误会闷气推太冲",
            summary = "白天沟通小误会憋了一肚子闷气，照着白泽给的卡片推揉三分钟太冲穴，酸胀散开后释怀许多。",
            fourSymbol = "baihu",
            starHost = "奎宿",
            color = "cangdai",
            emotionType = "nu",
            sceneTag = "宿舍 · 晚间",
            tags = listOf("郁气疏解", "太冲穴"),
            createdAt = "2026-11-22T21:40:00+08:00",
            source = "device",
            classicNote = "《素问》：肝在志为怒，在色为青。木郁达之，气行则舒。",
            isDemo = true
        ),
        StarDto(
            id = "star-bh-shen-1",
            title = "雨夜微凉念家书",
            summary = "降温下雨的夜晚忽然有点想家，摸着桌面白泽毛茸茸的耳朵聊了十分钟家常菜，眼眶微热但心里暖了。",
            fourSymbol = "baihu",
            starHost = "参宿",
            color = "shuangyue",
            emotionType = "you",
            sceneTag = "窗边 · 雨夜",
            tags = listOf("想家", "无声抚摸"),
            createdAt = "2026-11-20T22:50:00+08:00",
            source = "device",
            classicNote = "《素问》：肺在志为忧，在色为白。霜月澄明，温柔自持。",
            captureDesc = "无声抚摸触发：轻抚小屏三次，白泽主动轻声宽慰",
            isDemo = true
        ),
        StarDto(
            id = "star-xw-dou-1",
            title = "按揉神门得安眠",
            summary = "昨晚十一点前放下手机，听羽调流水古琴配神门穴轻揉，久违地一觉睡到天亮。",
            fourSymbol = "xuanwu",
            starHost = "斗宿",
            color = "wenyu",
            emotionType = "he",
            sceneTag = "睡前 · 22:50",
            tags = listOf("早睡", "神门穴", "羽音助眠"),
            isFavorite = true,
            createdAt = "2026-11-29T22:55:00+08:00",
            source = "device",
            classicNote = "北方玄武主藏养精神，夜卧早起，必待日光。",
            envSnapshot = "室温 20.6℃ · 湿度 48% · 暗光伴眠已开启",
            heartRate = 68,
            isDemo = true
        ),
        StarDto(
            id = "star-xw-shi-1",
            title = "戒掉深夜冰奶茶",
            summary = "正想点冰饮被白泽温柔拦下，改泡了一杯暖胃红枣陈皮水，第二天早起胃里舒坦多了。",
            fourSymbol = "xuanwu",
            starHost = "室宿",
            color = "hupo",
            emotionType = "si",
            sceneTag = "书桌 · 21:15",
            tags = listOf("温饮护脾", "饮食调律"),
            createdAt = "2026-11-23T21:15:00+08:00",
            source = "app",
            classicNote = "饮食有节，脾土得温。",
            isDemo = true
        )
    )
}
