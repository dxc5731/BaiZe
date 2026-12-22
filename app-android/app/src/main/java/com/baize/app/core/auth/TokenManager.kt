package com.baize.app.core.auth

import android.content.Context
import android.os.Build
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking

private val Context.authDataStore: DataStore<Preferences> by preferencesDataStore(name = "baize_auth_datastore")

/**
 * 基于 Jetpack DataStore Preferences 持久化管理 JWT Token、账号个人资料（头像/昵称/状态/身体基线）、后端地址与聊天背景模式。
 */
object TokenManager {
    const val DEFAULT_BASE_URL = "http://10.0.2.2:8000/api/v1/"
    const val HOTSPOT_BASE_URL = "http://192.168.137.1:8000/api/v1/"

    fun isProbablyEmulator(): Boolean {
        val fp = Build.FINGERPRINT.orEmpty()
        val model = Build.MODEL.orEmpty()
        val prod = Build.PRODUCT.orEmpty()
        val brand = Build.BRAND.orEmpty()
        val dev = Build.DEVICE.orEmpty()
        return fp.startsWith("generic") ||
            fp.lowercase().contains("vbox") ||
            fp.lowercase().contains("emulator") ||
            model.contains("google_sdk") ||
            model.contains("Emulator") ||
            model.contains("Android SDK built for") ||
            prod.contains("sdk") ||
            prod.contains("emulator") ||
            (brand.startsWith("generic") && dev.startsWith("generic"))
    }

    private val KEY_TOKEN = stringPreferencesKey("jwt_token")
    private val KEY_USER_ID = stringPreferencesKey("user_id")
    private val KEY_NICKNAME = stringPreferencesKey("nickname")
    private val KEY_PHONE = stringPreferencesKey("phone")
    private val KEY_QUIZ_DONE = booleanPreferencesKey("onboarding_quiz_done")
    private val KEY_GUEST_MODE = booleanPreferencesKey("guest_demo_mode")
    private val KEY_BASE_URL = stringPreferencesKey("server_base_url")
    private val KEY_CHAT_BG_MODE = stringPreferencesKey("chat_background_mode")
    private val KEY_TTS_ENABLED = booleanPreferencesKey("baize_tts_enabled")
    private val KEY_VOICE_ID = stringPreferencesKey("baize_voice_id")

    // 个人中心（洞天）扩展资料字段
    private val KEY_AVATAR_URI = stringPreferencesKey("avatar_uri")
    private val KEY_AVATAR_PRESET = stringPreferencesKey("avatar_preset")
    private val KEY_STATUS_MOOD = stringPreferencesKey("status_mood")
    private val KEY_SIGNATURE = stringPreferencesKey("user_signature")
    private val KEY_GENDER = stringPreferencesKey("user_gender")
    private val KEY_BIRTHDAY = stringPreferencesKey("user_birthday")
    private val KEY_HEIGHT_CM = stringPreferencesKey("user_height_cm")
    private val KEY_WEIGHT_KG = stringPreferencesKey("user_weight_kg")

    private val ioScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var dataStore: DataStore<Preferences>? = null

    @Volatile private var memoryToken: String? = null
    @Volatile private var memoryUserId: String = "demo"
    @Volatile private var memoryNickname: String = "访客"
    @Volatile private var memoryPhone: String = "138****0000"
    @Volatile private var memoryQuizDone: Boolean = false
    @Volatile private var memoryGuestMode: Boolean = false
    @Volatile private var memoryBaseUrl: String = DEFAULT_BASE_URL
    @Volatile private var memoryChatBgMode: String = "pure_white"
    @Volatile private var memoryTtsEnabled: Boolean = true
    @Volatile private var memoryVoiceId: String = "loli"

    @Volatile private var memoryAvatarUri: String? = null
    @Volatile private var memoryAvatarPreset: String = "calm"
    @Volatile private var memoryStatusMood: String = "温玉安宁"
    @Volatile private var memorySignature: String = "草木有本心，岁岁常安宁"
    @Volatile private var memoryGender: String = "未填写"
    @Volatile private var memoryBirthday: String = ""
    @Volatile private var memoryHeightCm: String = ""
    @Volatile private var memoryWeightKg: String = ""

    private val _unauthorizedEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 1)
    val unauthorizedEvents: SharedFlow<Unit> = _unauthorizedEvents

    private val _chatBgModeFlow = MutableStateFlow("pure_white")
    val chatBgModeFlow: StateFlow<String> = _chatBgModeFlow

    private val _ttsEnabledFlow = MutableStateFlow(true)
    val ttsEnabledFlow: StateFlow<Boolean> = _ttsEnabledFlow

    private val _voiceIdFlow = MutableStateFlow("loli")
    val voiceIdFlow: StateFlow<String> = _voiceIdFlow

    private val _nicknameFlow = MutableStateFlow("访客")
    val nicknameFlow: StateFlow<String> = _nicknameFlow

    private val _weightKgFlow = MutableStateFlow("")
    val weightKgFlow: StateFlow<String> = _weightKgFlow

    fun normalizeVoiceId(raw: String?): String {
        return when (raw?.trim()) {
            "cub", "gentle", "youth", "loli", "soft_loli", "shota", "warm_shota" -> raw.trim()
            "default" -> "cub"
            "boy" -> "shota"
            else -> "loli"
        }
    }

    private fun userQuizKey(uid: String): Preferences.Key<Boolean> =
        booleanPreferencesKey("onboarding_quiz_done_${uid.ifBlank { "demo" }}")

    fun init(context: Context) {
        if (dataStore != null) return
        val store = context.applicationContext.authDataStore
        dataStore = store
        runBlocking(Dispatchers.IO) {
            val prefs = runCatching { store.data.first() }.getOrNull() ?: return@runBlocking
            memoryToken = prefs[KEY_TOKEN]
            memoryUserId = prefs[KEY_USER_ID] ?: "demo"
            memoryNickname = prefs[KEY_NICKNAME] ?: "访客"
            _nicknameFlow.value = memoryNickname
            memoryPhone = prefs[KEY_PHONE] ?: "138****0000"
            memoryQuizDone = prefs[userQuizKey(memoryUserId)] ?: prefs[KEY_QUIZ_DONE] ?: false
            memoryGuestMode = prefs[KEY_GUEST_MODE] ?: false
            val defaultForDevice = if (isProbablyEmulator()) DEFAULT_BASE_URL else HOTSPOT_BASE_URL
            memoryBaseUrl = normalizeBaseUrl(prefs[KEY_BASE_URL] ?: defaultForDevice)
            memoryChatBgMode = prefs[KEY_CHAT_BG_MODE] ?: "pure_white"
            _chatBgModeFlow.value = memoryChatBgMode
            memoryTtsEnabled = prefs[KEY_TTS_ENABLED] ?: true
            _ttsEnabledFlow.value = memoryTtsEnabled
            memoryVoiceId = normalizeVoiceId(prefs[KEY_VOICE_ID])
            _voiceIdFlow.value = memoryVoiceId
            memoryAvatarUri = prefs[KEY_AVATAR_URI]
            memoryAvatarPreset = prefs[KEY_AVATAR_PRESET] ?: "calm"
            memoryStatusMood = prefs[KEY_STATUS_MOOD] ?: "温玉安宁"
            memorySignature = prefs[KEY_SIGNATURE] ?: "草木有本心，岁岁常安宁"
            memoryGender = prefs[KEY_GENDER] ?: "未填写"
            memoryBirthday = prefs[KEY_BIRTHDAY] ?: ""
            memoryHeightCm = prefs[KEY_HEIGHT_CM] ?: ""
            memoryWeightKg = prefs[KEY_WEIGHT_KG] ?: ""
            _weightKgFlow.value = memoryWeightKg
        }
    }

    fun normalizeBaseUrl(raw: String): String {
        val trimmed = raw.trim().ifBlank { DEFAULT_BASE_URL }
        val withScheme = if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) trimmed else "http://$trimmed"
        val withSlash = if (withScheme.endsWith("/")) withScheme else "$withScheme/"
        return if (withSlash.endsWith("/api/v1/")) withSlash else "${withSlash.trimEnd('/')}/api/v1/"
    }

    fun saveSession(token: String, userId: String, phone: String, nickname: String?) {
        val safeNick = nickname?.takeIf { it.isNotBlank() } ?: "访客"
        val isSwitchingUser = memoryUserId != userId
        memoryToken = token
        memoryUserId = userId
        memoryPhone = phone
        memoryNickname = safeNick
        _nicknameFlow.value = safeNick
        memoryGuestMode = false
        if (isSwitchingUser) {
            memoryAvatarUri = null
            memoryGender = "未填写"
            memoryBirthday = ""
            memoryHeightCm = ""
            memoryWeightKg = ""
            _weightKgFlow.value = ""
        }
        val store = dataStore
        if (store != null) {
            runBlocking(Dispatchers.IO) {
                val prefs = runCatching { store.data.first() }.getOrNull()
                memoryQuizDone = prefs?.get(userQuizKey(userId)) ?: false
            }
        } else {
            memoryQuizDone = false
        }
        ioScope.launch {
            dataStore?.edit { prefs ->
                prefs[KEY_TOKEN] = token
                prefs[KEY_USER_ID] = userId
                prefs[KEY_PHONE] = phone
                prefs[KEY_NICKNAME] = safeNick
                prefs[KEY_GUEST_MODE] = false
                if (isSwitchingUser) {
                    prefs.remove(KEY_AVATAR_URI)
                    prefs.remove(KEY_GENDER)
                    prefs.remove(KEY_BIRTHDAY)
                    prefs.remove(KEY_HEIGHT_CM)
                    prefs.remove(KEY_WEIGHT_KG)
                }
            }
        }
    }

    fun enterDemoMode(nickname: String = "访客") {
        val safeNick = nickname.ifBlank { "访客" }
        memoryToken = null
        memoryUserId = "demo"
        memoryGuestMode = true
        memoryNickname = safeNick
        _nicknameFlow.value = safeNick
        ioScope.launch {
            dataStore?.edit { prefs ->
                prefs.remove(KEY_TOKEN)
                prefs[KEY_USER_ID] = "demo"
                prefs[KEY_GUEST_MODE] = true
                prefs[KEY_NICKNAME] = safeNick
            }
        }
    }

    fun set(value: String?) {
        memoryToken = value
        ioScope.launch {
            dataStore?.edit { prefs ->
                if (value == null) prefs.remove(KEY_TOKEN) else prefs[KEY_TOKEN] = value
            }
        }
    }

    fun get(): String? = memoryToken
    fun userId(): String = memoryUserId
    fun isLoggedInOrDemo(): Boolean = !memoryToken.isNullOrBlank() || memoryGuestMode
    fun isDemoMode(): Boolean = memoryToken.isNullOrBlank() && memoryGuestMode

    fun nickname(): String = memoryNickname
    fun setNickname(name: String) {
        val safe = name.ifBlank { "访客" }
        memoryNickname = safe
        _nicknameFlow.value = safe
        ioScope.launch { dataStore?.edit { it[KEY_NICKNAME] = safe } }
    }

    fun phone(): String = memoryPhone
    fun isQuizDone(): Boolean = memoryQuizDone
    fun markQuizDone() {
        memoryQuizDone = true
        val uid = memoryUserId
        ioScope.launch {
            dataStore?.edit {
                it[KEY_QUIZ_DONE] = true
                it[userQuizKey(uid)] = true
            }
        }
    }

    fun isTtsEnabled(): Boolean = memoryTtsEnabled
    fun setTtsEnabled(enabled: Boolean) {
        memoryTtsEnabled = enabled
        _ttsEnabledFlow.value = enabled
        ioScope.launch { dataStore?.edit { it[KEY_TTS_ENABLED] = enabled } }
    }

    fun voiceId(): String = memoryVoiceId
    fun setVoiceId(id: String) {
        val normalized = normalizeVoiceId(id)
        memoryVoiceId = normalized
        _voiceIdFlow.value = normalized
        ioScope.launch { dataStore?.edit { it[KEY_VOICE_ID] = normalized } }
    }

    fun baseUrl(): String = memoryBaseUrl
    fun setBaseUrl(rawUrl: String): String {
        val normalized = normalizeBaseUrl(rawUrl)
        memoryBaseUrl = normalized
        ioScope.launch { dataStore?.edit { it[KEY_BASE_URL] = normalized } }
        return normalized
    }

    fun chatBackgroundMode(): String = memoryChatBgMode
    fun setChatBackgroundMode(mode: String) {
        val safe = if (mode == "subtle_watercolor") "subtle_watercolor" else "pure_white"
        memoryChatBgMode = safe
        _chatBgModeFlow.value = safe
        ioScope.launch { dataStore?.edit { it[KEY_CHAT_BG_MODE] = safe } }
    }

    // 个人头像（自定义相册/相机图片 URI 或白泽国风预设神态）
    fun avatarUri(): String? = memoryAvatarUri
    fun avatarPreset(): String = memoryAvatarPreset
    fun setAvatarCustomUri(uriString: String?) {
        memoryAvatarUri = uriString
        ioScope.launch {
            dataStore?.edit { prefs ->
                if (uriString.isNullOrBlank()) prefs.remove(KEY_AVATAR_URI) else prefs[KEY_AVATAR_URI] = uriString
            }
        }
    }
    fun setAvatarPreset(preset: String) {
        memoryAvatarPreset = preset
        memoryAvatarUri = null
        ioScope.launch {
            dataStore?.edit { prefs ->
                prefs[KEY_AVATAR_PRESET] = preset
                prefs.remove(KEY_AVATAR_URI)
            }
        }
    }

    fun statusMood(): String = memoryStatusMood
    fun setStatusMood(mood: String) {
        memoryStatusMood = mood
        ioScope.launch { dataStore?.edit { it[KEY_STATUS_MOOD] = mood } }
    }

    fun signature(): String = memorySignature
    fun gender(): String = memoryGender
    fun birthday(): String = memoryBirthday
    fun heightCm(): String = memoryHeightCm
    fun weightKg(): String = memoryWeightKg

    fun updatePersonalProfile(
        nickname: String,
        signature: String,
        gender: String,
        birthday: String,
        heightCm: String,
        weightKg: String
    ) {
        val safeNick = nickname.trim().ifBlank { memoryNickname }
        memoryNickname = safeNick
        _nicknameFlow.value = safeNick
        memorySignature = signature.trim()
        memoryGender = gender.trim().ifBlank { "未填写" }
        memoryBirthday = birthday.trim()
        memoryHeightCm = heightCm.trim()
        memoryWeightKg = weightKg.trim()
        _weightKgFlow.value = memoryWeightKg
        ioScope.launch {
            dataStore?.edit { prefs ->
                prefs[KEY_NICKNAME] = safeNick
                prefs[KEY_SIGNATURE] = memorySignature
                prefs[KEY_GENDER] = memoryGender
                prefs[KEY_BIRTHDAY] = memoryBirthday
                prefs[KEY_HEIGHT_CM] = memoryHeightCm
                prefs[KEY_WEIGHT_KG] = memoryWeightKg
            }
        }
    }

    /** 智能体脂秤测量结果回写至个人中心基础档案，实现灵境 <-> 洞天 <-> 识人卷三端互通 */
    fun updateWeightFromScale(weightKgFloat: Float) {
        val formatted = String.format(java.util.Locale.US, "%.1f", weightKgFloat)
        memoryWeightKg = formatted
        _weightKgFlow.value = formatted
        ioScope.launch {
            dataStore?.edit { prefs ->
                prefs[KEY_WEIGHT_KG] = formatted
            }
        }
    }

    fun computedBmi(): Float? {
        val h = memoryHeightCm.toFloatOrNull()?.takeIf { it > 50f } ?: return null
        val w = memoryWeightKg.toFloatOrNull()?.takeIf { it > 15f } ?: return null
        val hm = h / 100f
        return (w / (hm * hm) * 10f).toInt() / 10f
    }

    fun notifyUnauthorized() {
        if (!memoryToken.isNullOrBlank()) {
            _unauthorizedEvents.tryEmit(Unit)
        }
    }

    fun logout() {
        memoryToken = null
        memoryUserId = "demo"
        memoryGuestMode = false
        memoryQuizDone = false
        memoryNickname = "访客"
        _nicknameFlow.value = "访客"
        memoryPhone = "138****0000"
        memoryAvatarUri = null
        memorySignature = "草木有本心，岁岁常安宁"
        memoryGender = "未填写"
        memoryBirthday = ""
        memoryHeightCm = ""
        memoryWeightKg = ""
        _weightKgFlow.value = ""
        val preservedUrl = memoryBaseUrl
        val preservedBg = memoryChatBgMode
        val preservedTts = memoryTtsEnabled
        val preservedVoice = memoryVoiceId
        ioScope.launch {
            dataStore?.edit { prefs ->
                val quizKeys = prefs.asMap().keys.filter { it.name.startsWith("onboarding_quiz_done_") }
                val quizSnapshots = quizKeys.associateWith { prefs[it] }
                prefs.clear()
                prefs[KEY_BASE_URL] = preservedUrl
                prefs[KEY_CHAT_BG_MODE] = preservedBg
                prefs[KEY_TTS_ENABLED] = preservedTts
                prefs[KEY_VOICE_ID] = preservedVoice
                quizSnapshots.forEach { (k, v) ->
                    @Suppress("UNCHECKED_CAST")
                    if (v is Boolean) prefs[k as Preferences.Key<Boolean>] = v
                }
            }
        }
    }
}
