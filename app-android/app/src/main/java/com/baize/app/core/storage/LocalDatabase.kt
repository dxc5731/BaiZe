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
                    cachedWearable = it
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
    private var memoryFallbackConversations: MutableList<ChatConversationMetaDto> = mutableListOf()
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
        return sDao.getAllSync().map { r ->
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
        return cachedDiaries.orEmpty().toMutableList()
    }

    fun saveDiaries(entries: List<DiaryEntryDto>) {
        cachedDiaries = entries
        ioScope.launch {
            dataStore?.edit { it[KEY_DIARIES] = gson.toJson(entries) }
        }
    }

    fun loadNineTendencies(): NineTendencyScoresDto = cachedTendencies
    fun saveNineTendencies(scores: NineTendencyScoresDto) {
        cachedTendencies = scores
        ioScope.launch { dataStore?.edit { it[KEY_TENDENCIES] = gson.toJson(scores) } }
    }

    fun loadPrivacyConsent(): PrivacyConsentDto = cachedPrivacy
    fun savePrivacyConsent(consent: PrivacyConsentDto) {
        cachedPrivacy = consent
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

    fun loadWearableSnapshot(): WearableHealthSnapshotDto {
        val customBmi = TokenManager.computedBmi()
        val customWeight = TokenManager.weightKg().toFloatOrNull()
        return cachedWearable.copy(
            weightKg = customWeight ?: cachedWearable.weightKg,
            bmi = customBmi ?: cachedWearable.bmi
        )
    }

    fun saveWearableSnapshot(snapshot: WearableHealthSnapshotDto) {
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
        return mutableListOf()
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
        return cachedMemories.orEmpty().toMutableList()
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
        return mutableListOf()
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
}
