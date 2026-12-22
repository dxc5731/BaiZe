package com.baize.app.core.network

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.data.repository.ConversationRepository
import java.net.URLEncoder
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import kotlin.math.min
import kotlin.random.Random

data class LiveDeviceTelemetry(
    val online: Boolean = false,
    val temperatureC: Float? = null,
    val humidityPct: Int? = null,
    val batteryPct: Int? = null,
    val heartRateBpm: Int? = null,
    val spo2Pct: Int? = null,
    val ambientLux: Float? = null,
    val isDarkEnv: Boolean? = null,
    val breathingSessions7d: Int? = null,
    val avgHrDropBpm: Float? = null,
    val lastSyncedAt: String? = null,
    val isLiveFromHardware: Boolean = false,
    val snapshotUrl: String? = null,
    val streamUrl: String? = null,
    val snapshotCapturedAt: String? = null,
    val deviceId: String? = null
)

data class ReminderBannerEvent(
    val id: String,
    val text: String,
    val triggerTime: String
)

/**
 * App 侧实时同步与网络监听中枢（落实 API契约 §4.7、2.3 强提醒转推与 §8 断网恢复）：
 * - OkHttp WebSocket 长连接（JWT 鉴权 + 指数退避重连）；
 * - 统一分发 device_status / config_updated / interaction / reminder_receipt / star_created；
 * - 后端未开通 WS 时平滑退化为 60s 轻量轮询 timeout_pushed_app 强提醒；
 * - 监听 ConnectivityManager 网络恢复，触发断网未发草稿自动补发。
 */
object BaizeRealtimeClient {
    private const val CHANNEL_ID = "baize_strong_reminders"
    private const val PREFS_DEVICE_KEYS = "baize_device_keys_prefs"

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var appContext: Context? = null
    private var webSocket: WebSocket? = null
    private var reconnectJob: Job? = null
    private var pollJob: Job? = null
    private var backoffAttempts = 0
    private var networkRegistered = false
    @Volatile private var appWsReady = false
    private val notifiedReminderIds = mutableSetOf<String>()
    private val memoryDeviceKeys = ConcurrentHashMap<String, String>()

    private val _isNetworkOnline = MutableStateFlow(true)
    val isNetworkOnline: StateFlow<Boolean> = _isNetworkOnline

    private val _networkRestoredEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 1)
    val networkRestoredEvents: SharedFlow<Unit> = _networkRestoredEvents

    private val _deviceTelemetry = MutableStateFlow(LiveDeviceTelemetry())
    val deviceTelemetry: StateFlow<LiveDeviceTelemetry> = _deviceTelemetry

    internal fun isPhysicalDeskId(deviceId: String?): Boolean {
        val id = deviceId?.trim().orEmpty().lowercase(java.util.Locale.ROOT)
        return id.isNotEmpty() && !id.startsWith("demo-") && !id.startsWith("mock-")
    }

    private val _remoteInteractionEvents = MutableSharedFlow<String>(extraBufferCapacity = 4)
    val remoteInteractionEvents: SharedFlow<String> = _remoteInteractionEvents

    private val _configUpdatedEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 2)
    val configUpdatedEvents: SharedFlow<Unit> = _configUpdatedEvents

    private val _starCreatedEvents = MutableSharedFlow<String>(extraBufferCapacity = 2)
    val starCreatedEvents: SharedFlow<String> = _starCreatedEvents

    private val _albumUpdatedEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 4)
    val albumUpdatedEvents: SharedFlow<Unit> = _albumUpdatedEvents

    private val _reminderUpdatedEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 4)
    val reminderUpdatedEvents: SharedFlow<Unit> = _reminderUpdatedEvents

    private val _profileUpdatedEvents = MutableSharedFlow<Unit>(extraBufferCapacity = 2)
    val profileUpdatedEvents: SharedFlow<Unit> = _profileUpdatedEvents

    private val _strongReminderBanner = MutableStateFlow<ReminderBannerEvent?>(null)
    val strongReminderBanner: StateFlow<ReminderBannerEvent?> = _strongReminderBanner

    fun init(context: Context) {
        if (appContext == null) {
            appContext = context.applicationContext
            ensureNotificationChannel(context.applicationContext)
        }
        registerNetworkCallback(context.applicationContext)
    }

    fun startIfLoggedIn() {
        if (TokenManager.get().isNullOrBlank()) {
            stop()
            return
        }
        connectWebSocket()
        startReminderPollingFallback()
    }

    fun stop() {
        reconnectJob?.cancel()
        pollJob?.cancel()
        appWsReady = false
        useLegacyWsPathFallback = false
        webSocket?.close(1000, "client_stop")
        webSocket = null
        backoffAttempts = 0
        _deviceTelemetry.value = LiveDeviceTelemetry()
    }

    /** 安全持久化绑定设备返回的一次性设备级密钥（供调试核验或近场配网使用，绝不混用用户 JWT） */
    fun saveBoundDeviceKey(hardwareDeviceId: String, deviceKey: String?) {
        val hwId = hardwareDeviceId.trim()
        val key = deviceKey?.trim()
        if (hwId.isEmpty() || key.isNullOrEmpty()) return
        memoryDeviceKeys[hwId] = key
        runCatching {
            appContext?.getSharedPreferences(PREFS_DEVICE_KEYS, Context.MODE_PRIVATE)
                ?.edit()
                ?.putString("dev_key_$hwId", key)
                ?.apply()
        }
    }

    fun getBoundDeviceKey(hardwareDeviceId: String): String? {
        val hwId = hardwareDeviceId.trim()
        if (hwId.isEmpty()) return null
        memoryDeviceKeys[hwId]?.let { return it }
        val stored = runCatching {
            appContext?.getSharedPreferences(PREFS_DEVICE_KEYS, Context.MODE_PRIVATE)
                ?.getString("dev_key_$hwId", null)
        }.getOrNull()
        if (!stored.isNullOrBlank()) {
            memoryDeviceKeys[hwId] = stored
        }
        return stored
    }

    fun dismissBanner() {
        _strongReminderBanner.value = null
    }

    /** 将后端相对静态路径（如 /static/image/xxx.jpg）或裸 base64 规范化为可直接加载的完整 URL */
    fun resolveServerMediaUrl(rawUrl: String?): String? {
        val trimmed = rawUrl?.trim()?.takeIf { it.isNotEmpty() && it != "null" } ?: return null
        if (
            trimmed.startsWith("http://", ignoreCase = true) ||
            trimmed.startsWith("https://", ignoreCase = true) ||
            trimmed.startsWith("data:", ignoreCase = true) ||
            trimmed.startsWith("content://", ignoreCase = true) ||
            trimmed.startsWith("file://", ignoreCase = true) ||
            trimmed.startsWith("rtsp://", ignoreCase = true) ||
            trimmed.startsWith("ws://", ignoreCase = true) ||
            trimmed.startsWith("wss://", ignoreCase = true)
        ) {
            return trimmed
        }
        if (trimmed.startsWith("local://", ignoreCase = true)) {
            return null
        }
        if (trimmed.startsWith("/9j/") && trimmed.length > 64) {
            return "data:image/jpeg;base64,$trimmed"
        }
        if (trimmed.startsWith("iVBORw0KGgo") && trimmed.length > 64) {
            return "data:image/png;base64,$trimmed"
        }
        val origin = TokenManager.baseUrl()
            .trimEnd('/')
            .removeSuffix("/api/v1")
            .removeSuffix("/api")
            .trimEnd('/')
        return "$origin/${trimmed.trimStart('/')}"
    }

    /** 实时更新桌搭摄像头抓拍帧或视频流地址（供 REST 主动抓拍与 WS 推送双向汇入） */
    fun updateCameraSnapshot(
        snapshotUrl: String?,
        capturedAt: String? = null,
        streamUrl: String? = null
    ) {
        val resolvedSnap = resolveServerMediaUrl(snapshotUrl)
        val resolvedStream = resolveServerMediaUrl(streamUrl)
        val cur = _deviceTelemetry.value
        if (!cur.online || resolvedSnap == null && resolvedStream == null) return
        val nextSnap = resolvedSnap ?: cur.snapshotUrl
        val nextStream = resolvedStream ?: cur.streamUrl
        val effectiveTime = capturedAt?.takeIf { it.isNotBlank() }
        _deviceTelemetry.value = cur.copy(
            isLiveFromHardware = true,
            snapshotUrl = nextSnap,
            streamUrl = nextStream,
            snapshotCapturedAt = if (resolvedSnap != null) (effectiveTime ?: cur.snapshotCapturedAt) else cur.snapshotCapturedAt,
            lastSyncedAt = effectiveTime ?: cur.lastSyncedAt
        )
    }

    /** 从 GET /api/v1/devices 真实设备记录同步在线态、传感器与最新实景帧（绝不伪造缺失项） */
    fun syncFromDeviceRecord(
        online: Boolean,
        deviceId: String? = null,
        temperatureC: Float? = null,
        humidityPct: Int? = null,
        batteryPct: Int? = null,
        heartRateBpm: Int? = null,
        spo2Pct: Int? = null,
        ambientLux: Float? = null,
        isDarkEnv: Boolean? = null,
        breathingSessions7d: Int? = null,
        avgHrDropBpm: Float? = null,
        snapshotUrl: String? = null,
        streamUrl: String? = null,
        capturedAt: String? = null
    ) {
        val physicalId = deviceId?.takeIf(::isPhysicalDeskId)
        if (!online || physicalId == null) {
            _deviceTelemetry.value = LiveDeviceTelemetry(deviceId = physicalId)
            return
        }
        val cur = _deviceTelemetry.value.takeIf { it.deviceId == physicalId } ?: LiveDeviceTelemetry(deviceId = physicalId)
        val resolvedSnap = resolveServerMediaUrl(snapshotUrl)
        val resolvedStream = resolveServerMediaUrl(streamUrl)
        val hasHardwareMetrics = (
            temperatureC != null || humidityPct != null || batteryPct != null ||
                heartRateBpm != null || spo2Pct != null || ambientLux != null ||
                resolvedSnap != null || resolvedStream != null
            )
        _deviceTelemetry.value = cur.copy(
            online = online,
            temperatureC = temperatureC ?: cur.temperatureC,
            humidityPct = humidityPct ?: cur.humidityPct,
            batteryPct = batteryPct ?: cur.batteryPct,
            heartRateBpm = heartRateBpm ?: cur.heartRateBpm,
            spo2Pct = spo2Pct ?: cur.spo2Pct,
            ambientLux = ambientLux ?: cur.ambientLux,
            isDarkEnv = isDarkEnv ?: cur.isDarkEnv,
            breathingSessions7d = breathingSessions7d ?: cur.breathingSessions7d,
            avgHrDropBpm = avgHrDropBpm ?: cur.avgHrDropBpm,
            isLiveFromHardware = if (!online) false else (cur.isLiveFromHardware || hasHardwareMetrics),
            snapshotUrl = resolvedSnap ?: cur.snapshotUrl,
            streamUrl = resolvedStream ?: cur.streamUrl,
            snapshotCapturedAt = if (resolvedSnap != null) (capturedAt?.takeIf { it.isNotBlank() } ?: cur.snapshotCapturedAt) else cur.snapshotCapturedAt,
            lastSyncedAt = capturedAt?.takeIf { it.isNotBlank() } ?: cur.lastSyncedAt
        )
    }

    /**
     * 手机端戳一戳/顺毛通过 App WS（/api/v1/app/ws）实时同步给桌搭：
     * - 严格对齐 docs/api/websocket-events.md：上行只发 {"type": "poke", "payload": {"device_id": "<硬件device_id>"}}
     * - payload.device_id 必须是硬件标识字符串 device.deviceId（如 "demo-desk-001"），绝不传数据库 UUID！
     */
    fun sendInteraction(action: String): Boolean {
        val ws = webSocket ?: return false
        val safeType = if (action.trim().equals("stroke", ignoreCase = true)) "stroke" else "poke"
        val candidates = LocalCacheStore.loadDevices()
            .filter { it.deviceId.isNotBlank() && it.deviceId != "BAIZE-BOX-01" && !it.id.startsWith("dev-") }
        val hwDeviceId = (candidates.firstOrNull { it.onlineStatus == "online" } ?: candidates.firstOrNull())
            ?.deviceId
            ?.trim()
        if (hwDeviceId.isNullOrEmpty()) {
            if (!TokenManager.get().isNullOrBlank()) {
                scope.launch {
                    val fresh = runCatching { ConversationRepository().fetchDevices() }.getOrNull().orEmpty()
                        .filter { it.deviceId.isNotBlank() && it.deviceId != "BAIZE-BOX-01" }
                    val fetchedHwId = (fresh.firstOrNull { it.onlineStatus == "online" } ?: fresh.firstOrNull())?.deviceId?.trim()
                    if (!fetchedHwId.isNullOrEmpty()) {
                        val envelope = JSONObject().apply {
                            put("type", safeType)
                            put("payload", JSONObject().apply { put("device_id", fetchedHwId) })
                        }
                        runCatching { webSocket?.send(envelope.toString()) }
                    }
                }
            }
            return false
        }
        val envelope = JSONObject().apply {
            put("type", safeType)
            put("payload", JSONObject().put("device_id", hwDeviceId))
        }
        return ws.send(envelope.toString())
    }

    private var useLegacyWsPathFallback = false

    /**
     * 首选真实后端封板地址：ws://<host>/api/v1/app/ws?token=<JWT>
     * 仅在旧环境明确返回 404 时才临时回退 /api/v1/ws。
     */
    private fun buildCandidateWsUrl(token: String): String {
        val rawApiBase = TokenManager.baseUrl().trimEnd('/')
        val wsSchemeBase = when {
            rawApiBase.startsWith("https://", ignoreCase = true) ->
                "wss://" + rawApiBase.substringAfter("://")
            rawApiBase.startsWith("http://", ignoreCase = true) ->
                "ws://" + rawApiBase.substringAfter("://")
            rawApiBase.startsWith("wss://", ignoreCase = true) ||
                rawApiBase.startsWith("ws://", ignoreCase = true) -> rawApiBase
            else -> "ws://$rawApiBase"
        }
        val normalizedApiV1 = if (wsSchemeBase.endsWith("/api/v1", ignoreCase = true)) {
            wsSchemeBase
        } else {
            "${wsSchemeBase.trimEnd('/')}/api/v1"
        }
        val encodedToken = runCatching { URLEncoder.encode(token, "UTF-8") }.getOrDefault(token)
        return if (!useLegacyWsPathFallback) {
            "$normalizedApiV1/app/ws?token=$encodedToken"
        } else {
            "$normalizedApiV1/ws?token=$encodedToken"
        }
    }

    private fun connectWebSocket() {
        val token = TokenManager.get()?.trim()
        if (token.isNullOrEmpty() || webSocket != null) return
        val request = Request.Builder()
            .url(buildCandidateWsUrl(token))
            .header("Authorization", "Bearer $token")
            .build()

        webSocket = ApiClient.okHttpClient.newWebSocket(
            request,
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    backoffAttempts = 0
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    handleIncomingMessage(text)
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    this@BaizeRealtimeClient.webSocket = null
                    appWsReady = false
                    if (response?.code == 401) {
                        TokenManager.notifyUnauthorized()
                        return
                    }
                    if (response?.code == 404) {
                        useLegacyWsPathFallback = !useLegacyWsPathFallback
                    }
                    scheduleReconnect()
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    this@BaizeRealtimeClient.webSocket = null
                    appWsReady = false
                    if (code == 4401) {
                        TokenManager.notifyUnauthorized()
                        return
                    }
                    if (code != 1000) scheduleReconnect()
                }
            }
        )
    }

    private fun scheduleReconnect() {
        if (TokenManager.get().isNullOrBlank()) return
        reconnectJob?.cancel()
        reconnectJob = scope.launch {
            val baseSec = min(30, 1 shl min(backoffAttempts, 5))
            val jitterMs = Random.nextLong(150, 900)
            backoffAttempts++
            delay(baseSec * 1000L + jitterMs)
            connectWebSocket()
        }
    }

    private fun startReminderPollingFallback() {
        if (pollJob?.isActive == true) return
        pollJob = scope.launch {
            while (!TokenManager.get().isNullOrBlank()) {
                runCatching {
                    val list = ApiClient.api.reminders().data.orEmpty()
                    val timeoutOnes = list.filter { it.status == "timeout_pushed_app" }
                    timeoutOnes.firstOrNull { it.id !in notifiedReminderIds }?.let { rem ->
                        notifiedReminderIds.add(rem.id)
                        dispatchStrongReminder(rem.id, rem.text, rem.triggerTime)
                    }
                }
                delay(60_000L)
            }
        }
    }

    private fun JSONObject.optFloatAny(vararg keys: String): Float? {
        for (k in keys) {
            if (has(k) && !isNull(k)) {
                val d = optDouble(k, Double.NaN)
                if (!d.isNaN() && !d.isInfinite()) return d.toFloat()
            }
        }
        return null
    }

    private fun JSONObject.optIntAny(vararg keys: String): Int? {
        for (k in keys) {
            if (has(k) && !isNull(k)) {
                val str = optString(k).trim()
                str.toIntOrNull()?.let { return it }
                str.toDoubleOrNull()?.toInt()?.let { return it }
            }
        }
        return null
    }

    private fun JSONObject.optStringAny(vararg keys: String): String? {
        for (k in keys) {
            if (has(k) && !isNull(k)) {
                val v = optString(k).trim()
                if (v.isNotEmpty() && v != "null") return v
            }
        }
        return null
    }

    internal fun handleIncomingMessage(raw: String) {
        val obj = runCatching { JSONObject(raw) }.getOrNull() ?: return
        val type = obj.optString("type").ifBlank { obj.optString("event") }
        val payload = obj.optJSONObject("payload") ?: obj
        val sensorsObj = payload.optJSONObject("sensors") ?: payload.optJSONObject("environment")
        val envelopeTime = obj.optString("occurred_at").ifBlank { null }

        when (type) {
            "app.ready" -> {
                appWsReady = true
                backoffAttempts = 0
                scope.launch {
                    runCatching { ConversationRepository().fetchDevices() }
                }
            }
            "poke", "stroke" -> _remoteInteractionEvents.tryEmit(type)
            "config.updated", "config_updated", "device.config_sync" -> {
                scope.launch {
                    runCatching { ConversationRepository().fetchUserConfig() }
                    _configUpdatedEvents.tryEmit(Unit)
                }
            }
            "reminder.updated", "reminder_updated" -> {
                scope.launch {
                    runCatching { ConversationRepository().fetchReminders() }
                    _reminderUpdatedEvents.tryEmit(Unit)
                }
            }
            "album.updated", "album_updated", "device.photo_captured" -> {
                _albumUpdatedEvents.tryEmit(Unit)
            }
            "profile.updated", "profile_updated" -> {
                scope.launch {
                    runCatching { ConversationRepository().fetchPortraitProfile() }
                    _profileUpdatedEvents.tryEmit(Unit)
                }
            }
            "reminder.timeout" -> {
                val id = payload.optString("reminder_id").ifBlank { System.currentTimeMillis().toString() }
                val text = payload.optString("text").ifBlank { "你有一条来自白泽的约定提醒" }
                val time = payload.optString("trigger_time", "")
                if (notifiedReminderIds.add(id)) {
                    dispatchStrongReminder(id, text, time)
                }
                scope.launch {
                    runCatching { ConversationRepository().fetchReminders() }
                    _reminderUpdatedEvents.tryEmit(Unit)
                }
            }
            "device_status",
            "device.heartbeat",
            "heartbeat",
            "sensor_snapshot",
            "device.sensor_snapshot",
            "scene_event",
            "device.scene_event",
            "camera_snapshot",
            "device.camera_snapshot",
            "camera_frame" -> {
                val cur = _deviceTelemetry.value
                val deviceId = payload.optStringAny("device_id") ?: obj.optStringAny("device_id")
                if (deviceId == null || deviceId != cur.deviceId || !isPhysicalDeskId(deviceId)) return
                val explicitStatus = payload.optString("online_status").lowercase()
                val online = when {
                    payload.has("online") -> payload.optBoolean("online", false)
                    explicitStatus == "offline" -> false
                    explicitStatus == "online" -> true
                    else -> cur.online
                }
                if (!online) {
                    _deviceTelemetry.value = LiveDeviceTelemetry(deviceId = deviceId)
                    return
                }

                val temp = payload.optFloatAny("temperature", "temperature_c", "temp_c", "temp")
                    ?: sensorsObj?.optFloatAny("temperature", "temperature_c", "temp_c", "temp")
                val hum = payload.optIntAny("humidity", "humidity_pct", "hum")
                    ?: sensorsObj?.optIntAny("humidity", "humidity_pct", "hum")
                val bat = payload.optIntAny("battery", "battery_pct", "battery_level", "soc")
                    ?: sensorsObj?.optIntAny("battery", "battery_pct", "battery_level", "soc")
                val hr = payload.optIntAny("heart_rate", "heart_rate_bpm", "hr", "bpm")
                    ?: sensorsObj?.optIntAny("heart_rate", "heart_rate_bpm", "hr", "bpm")
                val spo2 = payload.optIntAny("spo2", "spo2_pct")
                    ?: sensorsObj?.optIntAny("spo2", "spo2_pct")
                val lux = payload.optFloatAny("ambient_lux", "als_lux", "lux")
                    ?: sensorsObj?.optFloatAny("ambient_lux", "als_lux", "lux")
                val darkEnv = if (payload.has("is_dark_env") && !payload.isNull("is_dark_env")) {
                    payload.optBoolean("is_dark_env")
                } else null

                val rawSnapUrl = payload.optStringAny(
                    "snapshot_url",
                    "image_url",
                    "camera_frame_url",
                    "last_snapshot_url",
                    "frame_url"
                )
                val rawBase64 = payload.optStringAny("frame_base64", "image_base64", "snapshot_base64")
                val base64DataUrl = rawBase64?.let { b64 ->
                    if (b64.startsWith("data:image", ignoreCase = true)) b64 else "data:image/jpeg;base64,$b64"
                }
                val resolvedSnap = resolveServerMediaUrl(rawSnapUrl ?: base64DataUrl)
                val resolvedStream = resolveServerMediaUrl(
                    payload.optStringAny("stream_url", "mjpeg_url", "video_stream_url", "rtsp_http_url")
                )
                val occurredAt = payload.optStringAny("captured_at", "snapshot_captured_at", "occurred_at", "timestamp", "updated_at")
                    ?: envelopeTime

                val anyLiveField = temp != null || hum != null || bat != null || hr != null ||
                    spo2 != null || lux != null ||
                    resolvedSnap != null || resolvedStream != null ||
                    type.contains("sensor") || type.contains("scene") || type.contains("camera")

                _deviceTelemetry.value = cur.copy(
                    online = online,
                    temperatureC = temp ?: cur.temperatureC,
                    humidityPct = hum ?: cur.humidityPct,
                    batteryPct = bat ?: cur.batteryPct,
                    heartRateBpm = hr ?: cur.heartRateBpm,
                    spo2Pct = spo2 ?: cur.spo2Pct,
                    ambientLux = lux ?: cur.ambientLux,
                    isDarkEnv = darkEnv ?: cur.isDarkEnv,
                    lastSyncedAt = occurredAt ?: cur.lastSyncedAt,
                    isLiveFromHardware = if (!online) false else (cur.isLiveFromHardware || anyLiveField),
                    snapshotUrl = resolvedSnap ?: cur.snapshotUrl,
                    streamUrl = resolvedStream ?: cur.streamUrl,
                    snapshotCapturedAt = if (resolvedSnap != null) (occurredAt ?: cur.snapshotCapturedAt) else cur.snapshotCapturedAt
                )
            }
            "interaction", "device.interaction" -> {
                val act = payload.optString("action", "poke")
                _remoteInteractionEvents.tryEmit(act)
            }
            "reminder_receipt", "timeout_pushed_app" -> {
                val status = payload.optString("status", type)
                if (status == "timeout_pushed_app" || status == "no_reply_timeout" || type == "timeout_pushed_app") {
                    val id = payload.optString("reminder_id", System.currentTimeMillis().toString())
                    val text = payload.optString("text", "你有一条来自白泽的约定提醒")
                    val time = payload.optString("trigger_time", "")
                    if (notifiedReminderIds.add(id)) {
                        dispatchStrongReminder(id, text, time)
                    }
                }
                scope.launch {
                    runCatching { ConversationRepository().fetchReminders() }
                    _reminderUpdatedEvents.tryEmit(Unit)
                }
            }
            "star.created", "star_created", "device.star_created" -> {
                val starObj = payload.optJSONObject("star") ?: payload
                val starSignal = starObj.optString("id")
                    .ifBlank { starObj.optString("star_id") }
                    .ifBlank { starObj.optString("title", "新记忆星辰") }
                _starCreatedEvents.tryEmit(starSignal)
                _albumUpdatedEvents.tryEmit(Unit)
            }
        }
    }

    private fun dispatchStrongReminder(id: String, text: String, triggerTime: String) {
        _strongReminderBanner.value = ReminderBannerEvent(id, text, triggerTime)
        val ctx = appContext ?: return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        val notification = NotificationCompat.Builder(ctx, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_popup_reminder)
            .setContentTitle("白泽约定提醒")
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .build()
        runCatching { NotificationManagerCompat.from(ctx).notify(id.hashCode(), notification) }
    }

    private fun ensureNotificationChannel(context: Context) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "白泽约定强提醒",
                NotificationManager.IMPORTANCE_HIGH
            ).apply {
                description = "当桌面实体白泽超时无应答时，转推至手机的重要约定提醒"
            }
            val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
            nm?.createNotificationChannel(channel)
        }
    }

    private fun registerNetworkCallback(context: Context) {
        if (networkRegistered) return
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        networkRegistered = true
        val request = NetworkRequest.Builder()
            .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .build()
        runCatching {
            cm.registerNetworkCallback(
                request,
                object : ConnectivityManager.NetworkCallback() {
                    override fun onAvailable(network: Network) {
                        val wasOffline = !_isNetworkOnline.value
                        _isNetworkOnline.value = true
                        if (wasOffline) {
                            _networkRestoredEvents.tryEmit(Unit)
                            if (!TokenManager.get().isNullOrBlank()) connectWebSocket()
                        }
                    }

                    override fun onLost(network: Network) {
                        _isNetworkOnline.value = false
                        _deviceTelemetry.value = LiveDeviceTelemetry()
                    }
                }
            )
        }
    }
}
