@file:OptIn(ExperimentalMaterial3Api::class)
package com.baize.app.feature.lingjing

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.util.Base64
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Matrix
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.baize.app.R
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.ApiClient
import com.baize.app.core.network.BaizeRealtimeClient
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.core.util.FiveToneAudioEngine
import com.baize.app.data.model.ReminderDto
import com.baize.app.data.model.UserConfigDto
import com.baize.app.data.model.WearableHealthSnapshotDto
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.ui.components.BaizeToast
import com.baize.app.ui.components.BaizeToastWindowHost
import com.baize.app.ui.components.BiQingHairline
import com.baize.app.ui.components.GlassInputBox
import com.baize.app.ui.theme.BaizeColors
import java.net.URL
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.Request
import kotlin.math.roundToInt

private data class LampColorOption(
    val key: String,
    val label: String,
    val dotColor: Color,
    val glowColor: Color
)

private val SoftSlateAccent = Color(0xFF42627B)
private val SoftSlateTint = Color(0xFFDCEAF5)

private val LAMP_COLOR_OPTIONS = listOf(
    LampColorOption("wenyu", "温玉", Color(0xFF82C8B2), Color(0xFFC8EFE2)),
    LampColorOption("hupo", "暖杏", Color(0xFFE8B878), Color(0xFFFAE6C8)),
    LampColorOption("shuangyue", "晴雾", Color(0xFF8DB4DC), Color(0xFFD8E8F8)),
    LampColorOption("cangdai", "清荷", Color(0xFF9EB2D8), Color(0xFFE2E9F8))
)

private val WATCH_MOOD_OPTIONS = listOf("平和", "愉悦", "专注", "疲惫")

@Composable
fun LingjingDeviceHubScreen(
    modifier: Modifier = Modifier,
    onOpenBindWizard: () -> Unit = {},
    onContinueStarInChat: () -> Unit = {},
    onOpenFiveToneModal: () -> Unit = {}
) {
    val scope = rememberCoroutineScope()
    val repo = remember { ConversationRepository() }

    val fiveToneState by FiveToneAudioEngine.state.collectAsState()
    val liveWeightStr by TokenManager.weightKgFlow.collectAsState()
    val telemetry by BaizeRealtimeClient.deviceTelemetry.collectAsState()

    var config by remember { mutableStateOf(LocalCacheStore.loadConfig()) }
    var wearable by remember { mutableStateOf(LocalCacheStore.loadWearableSnapshot()) }
    val devices = remember { mutableStateListOf(*LocalCacheStore.loadDevices().toTypedArray()) }
    val reminders = remember { mutableStateListOf(*LocalCacheStore.loadReminders().toTypedArray()) }
    val stars = remember { mutableStateListOf(*LocalCacheStore.loadStars().toTypedArray()) }
    val diaries = remember { LocalCacheStore.loadDiaries() }

    val primaryDevice = devices.firstOrNull { it.onlineStatus == "online" } ?: devices.firstOrNull()
    val isDeviceOnline = telemetry.online && primaryDevice?.deviceId == telemetry.deviceId
    var fullscreenSnapshotUrl by remember { mutableStateOf<String?>(null) }

    var lampBrightness by remember(primaryDevice?.deviceId, isDeviceOnline) { mutableFloatStateOf(0f) }
    var lastSentBrightness by remember(primaryDevice?.deviceId, isDeviceOnline) { mutableStateOf<Float?>(null) }
    var sendingLight by remember { mutableStateOf(false) }
    var pokeTriggered by remember { mutableStateOf(false) }
    var cameraSnapPulse by remember { mutableStateOf(false) }

    var mountedStarId by remember { mutableStateOf(config.pendingStarId ?: stars.firstOrNull()?.id) }
    var showReminderDialog by remember { mutableStateOf(false) }
    var showTopicDialog by remember { mutableStateOf(false) }
    var showScaleCalibrateDialog by remember { mutableStateOf(false) }

    val liveWeightFloat = remember(liveWeightStr, wearable.weightKg) {
        liveWeightStr.toFloatOrNull()?.takeIf { it in 20f..250f } ?: wearable.weightKg
    }
    val liveBmiFloat = remember(liveWeightStr, wearable.bmi) {
        TokenManager.computedBmi() ?: wearable.bmi
    }

    LaunchedEffect(Unit) {
        config = repo.fetchUserConfig()
        wearable = LocalCacheStore.loadWearableSnapshot()
        val freshDevs = repo.fetchDevices()
        devices.clear()
        devices.addAll(freshDevs)
        val freshRems = repo.fetchReminders()
        reminders.clear()
        reminders.addAll(freshRems)
        val freshStars = runCatching { repo.getAllStars() }.getOrDefault(emptyList())
        if (freshStars.isNotEmpty()) {
            stars.clear()
            stars.addAll(freshStars)
            if (mountedStarId == null) mountedStarId = config.pendingStarId ?: freshStars.firstOrNull()?.id
        }
        while (true) {
            delay(8_000)
            val refreshed = repo.fetchDevices()
            devices.clear()
            devices.addAll(refreshed)
        }
    }

    LaunchedEffect(Unit) {
        BaizeRealtimeClient.configUpdatedEvents.collect {
            config = LocalCacheStore.loadConfig()
        }
    }

    LaunchedEffect(Unit) {
        BaizeRealtimeClient.reminderUpdatedEvents.collect {
            reminders.clear()
            reminders.addAll(LocalCacheStore.loadReminders())
        }
    }

    LaunchedEffect(Unit) {
        BaizeRealtimeClient.remoteInteractionEvents.collect { act ->
            pokeTriggered = true
            val tip = if (act == "stroke") "收到桌搭白泽顺毛回应～" else "收到桌搭白泽戳一戳～"
            BaizeToast.show(tip)
        }
    }

    LaunchedEffect(pokeTriggered) {
        if (pokeTriggered) {
            delay(260L)
            pokeTriggered = false
        }
    }

    LaunchedEffect(cameraSnapPulse) {
        if (cameraSnapPulse) {
            delay(240L)
            cameraSnapPulse = false
        }
    }

    fun persistConfig(updated: UserConfigDto) {
        config = updated
        scope.launch { repo.saveUserConfig(updated) }
    }

    fun persistWearable(updated: WearableHealthSnapshotDto) {
        wearable = updated
        LocalCacheStore.saveWearableSnapshot(updated)
    }

    val cleanDeviceName = remember(primaryDevice?.name) {
        (primaryDevice?.name ?: "白泽桌搭")
            .substringBefore("（")
            .substringBefore("(")
            .trim()
            .ifBlank { "白泽桌搭" }
    }

    val activeLampOption = LAMP_COLOR_OPTIONS[0]
    val ambientLightOn = isDeviceOnline && (lastSentBrightness ?: 0f) > 0f

    fun sendLight(brightness: Float) {
        val deviceId = primaryDevice?.deviceId ?: return
        if (!isDeviceOnline || sendingLight) return
        sendingLight = true
        scope.launch {
            val sent = repo.sendDeviceCommand(deviceId = deviceId, type = "command.light", payload = mapOf(
                "state" to if (brightness > 0f) "on" else "off",
                "brightness" to brightness.roundToInt()
            ))?.sent == true
            sendingLight = false
            if (sent) {
                lastSentBrightness = brightness
                lampBrightness = brightness
            } else {
                lampBrightness = lastSentBrightness ?: 0f
                BaizeToast.show("灯光指令发送失败")
            }
        }
    }
    val avatarScale by animateFloatAsState(
        targetValue = if (pokeTriggered) 1.06f else 1.0f,
        animationSpec = tween(220),
        label = "baize_poke_scale"
    )

    val fiveToneLabel = if (fiveToneState.isPlaying) "伴眠播放中" else "五音伴眠"

    val activeWatchMood = remember(wearable.dailyMood) {
        when {
            wearable.dailyMood.contains("愉悦") || wearable.dailyMood.contains("欢欣") -> "愉悦"
            wearable.dailyMood.contains("专注") -> "专注"
            wearable.dailyMood.contains("疲惫") -> "疲惫"
            else -> "平和"
        }
    }

    Box(modifier = modifier.fillMaxSize()) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .verticalScroll(rememberScrollState())
                .padding(start = 20.dp, end = 20.dp, top = 14.dp, bottom = 112.dp)
        ) {
            // ==================== 第一板块（置顶直入，去左上角冗余页名）：白泽桌搭 + 右上角「+ 添加设备」 ====================
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.weight(1f)
                ) {
                    Text(
                        text = cleanDeviceName,
                        fontSize = 17.5.sp,
                        fontWeight = FontWeight.SemiBold,
                        fontFamily = FontFamily.SansSerif,
                        color = BaizeColors.InkPrimary,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false)
                    )

                    Spacer(Modifier.width(8.dp))

                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .background(Color(0x66FFFFFF))
                            .padding(horizontal = 7.dp, vertical = 3.dp)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(6.dp)
                                .clip(CircleShape)
                                .background(if (isDeviceOnline) SoftSlateAccent else BaizeColors.SwitchOffDot)
                        )
                        Spacer(Modifier.width(4.dp))
                        Text(
                            text = if (isDeviceOnline) "在线" else "未连接",
                            fontSize = 11.5.sp,
                            color = if (isDeviceOnline) SoftSlateAccent else BaizeColors.InkMuted,
                            fontFamily = FontFamily.SansSerif,
                            maxLines = 1
                        )
                    }
                }

                Spacer(Modifier.width(8.dp))

                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(Color(0xA6FFFFFF))
                        .clickable(onClick = onOpenBindWizard)
                        .padding(horizontal = 11.dp, vertical = 5.dp)
                ) {
                    Icon(
                        imageVector = Icons.Default.Add,
                        contentDescription = "添加设备",
                        tint = SoftSlateAccent,
                        modifier = Modifier.size(13.5.dp)
                    )
                    Spacer(Modifier.width(3.dp))
                    Text(
                        text = "添加设备",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Medium,
                        color = SoftSlateAccent,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                }
            }

            Spacer(Modifier.height(5.dp))

            val temperature = telemetry.temperatureC?.takeIf { isDeviceOnline }
            val humidity = telemetry.humidityPct?.takeIf { isDeviceOnline }
            val liveHr = telemetry.heartRateBpm?.takeIf { isDeviceOnline && it > 0 }
            val liveSpo2 = telemetry.spo2Pct?.takeIf { isDeviceOnline && it > 0 }
            val liveLux = telemetry.ambientLux?.takeIf { isDeviceOnline }
            if (temperature != null || humidity != null || liveHr != null || liveSpo2 != null || liveLux != null) {
                val readings = listOfNotNull(
                    temperature?.let { String.format(Locale.CHINA, "室温 %.1f°C", it) },
                    humidity?.let { "湿度 $it%" },
                    liveLux?.let { String.format(Locale.CHINA, "光照 %.0f lux", it) },
                    liveHr?.let { "探脉 $it BPM" },
                    liveSpo2?.let { "血氧 $it%" }
                )
                Text(readings.joinToString(" · "), fontSize = 12.sp, color = BaizeColors.InkMuted)
            }
            Spacer(Modifier.height(12.dp))

            val activeSnapshotUrl = telemetry.snapshotUrl?.takeIf { isDeviceOnline }
            val activeCapturedAt = telemetry.snapshotCapturedAt?.takeIf { isDeviceOnline }

            // 置顶双栏无边框清透布局：左侧 2D 白泽灵兽互动，右侧桌搭实景镜头视窗
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(156.dp),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Box(
                    modifier = Modifier
                        .weight(0.44f)
                        .fillMaxHeight()
                        .clip(RoundedCornerShape(16.dp))
                        .background(Color(0x88FFFFFF))
                        .clickable(
                            interactionSource = remember { MutableInteractionSource() },
                            indication = null
                        ) {
                            pokeTriggered = true
                            val tip = when {
                                !isDeviceOnline -> "桌搭未连接"
                                BaizeRealtimeClient.sendInteraction("poke") -> "已发送互动"
                                else -> "互动发送失败"
                            }
                            BaizeToast.show(tip)
                        },
                    contentAlignment = Alignment.Center
                ) {
                    val glowAlpha = if (ambientLightOn && (isDeviceOnline)) {
                        0.22f + (lampBrightness / 100f) * 0.28f
                    } else {
                        0.10f
                    }
                    Box(
                        modifier = Modifier
                            .size(124.dp)
                            .background(
                                brush = Brush.radialGradient(
                                    colors = listOf(
                                        activeLampOption.glowColor.copy(alpha = glowAlpha),
                                        Color.Transparent
                                    )
                                ),
                                shape = CircleShape
                            )
                    )

                    Image(
                        painter = painterResource(id = R.drawable.baize_calm),
                        contentDescription = "白泽桌搭",
                        modifier = Modifier
                            .size(106.dp)
                            .offset(y = (-6).dp)
                            .scale(avatarScale)
                    )

                    if (isDeviceOnline) Text(
                        text = "轻点互动",
                        fontSize = 10.5.sp,
                        color = BaizeColors.InkMuted,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1,
                        modifier = Modifier
                            .align(Alignment.BottomCenter)
                            .padding(bottom = 8.dp)
                    )
                }

                DeskCameraPreviewPane(
                    isDeviceOnline = isDeviceOnline,
                    privacyCameraOn = config.visionPrivacy,
                    snapshotUrl = activeSnapshotUrl,
                    snapshotCapturedAt = activeCapturedAt,
                    snapPulse = cameraSnapPulse,
                    onEnableVisionPrivacy = {
                        persistConfig(config.copy(visionPrivacy = true))
                        BaizeToast.show("已开启桌搭镜头感知")
                    },
                    onRefreshCapture = {
                        val targetId = primaryDevice?.deviceId
                        if (isDeviceOnline && targetId != null) {
                            cameraSnapPulse = true
                            scope.launch {
                                val freshUrl = repo.requestDeskCameraSnapshot(targetId)
                                if (freshUrl == null) {
                                    BaizeToast.show("暂无新抓拍")
                                }
                            }
                        }
                    },
                    onPreviewFullscreen = { url -> fullscreenSnapshotUrl = url },
                    modifier = Modifier
                        .weight(0.56f)
                        .fillMaxHeight()
                )
            }

            Spacer(Modifier.height(10.dp))

            // 2×2 无边框极简开关块
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                DeskTogglePill(
                    iconKind = "lamp",
                    label = "氛围灯",
                    enabled = ambientLightOn,
                    onClick = { sendLight(if (ambientLightOn) 0f else 60f) },
                    canClick = isDeviceOnline && !sendingLight,
                    modifier = Modifier.weight(1f)
                )
                DeskTogglePill(
                    iconKind = "camera",
                    label = "镜头感知",
                    enabled = config.visionPrivacy,
                    onClick = {
                        val next = !config.visionPrivacy
                        persistConfig(config.copy(visionPrivacy = next))
                    },
                    modifier = Modifier.weight(1f)
                )
            }

            Spacer(Modifier.height(8.dp))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                DeskTogglePill(
                    iconKind = "moon",
                    label = "夜间勿扰",
                    enabled = config.darkAvoid,
                    onClick = {
                        val next = !config.darkAvoid
                        persistConfig(config.copy(darkAvoid = next))
                    },
                    modifier = Modifier.weight(1f)
                )
                DeskTogglePill(
                    iconKind = "music",
                    label = fiveToneLabel,
                    enabled = fiveToneState.isPlaying,
                    onClick = onOpenFiveToneModal,
                    modifier = Modifier.weight(1f)
                )
            }

            Spacer(Modifier.height(12.dp))

            if (isDeviceOnline) {
                val brightness = lastSentBrightness?.roundToInt()
                Text(
                    text = if (brightness == null) "设置灯光亮度" else "灯光设定 $brightness%",
                    fontSize = 12.5.sp,
                    color = BaizeColors.InkSecondary
                )
                Slider(
                    value = lampBrightness,
                    onValueChange = { lampBrightness = it },
                    onValueChangeFinished = { sendLight(lampBrightness) },
                    enabled = !sendingLight,
                    valueRange = 0f..100f,
                    colors = SliderDefaults.colors(thumbColor = SoftSlateAccent, activeTrackColor = SoftSlateAccent),
                    modifier = Modifier.fillMaxWidth()
                )
            }

            // 小巧精致双快捷胶囊（居中偏左收敛，拒绝大通栏按钮）
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                DeskActionPill(
                    label = "定时提醒",
                    onClick = { showReminderDialog = true }
                )
                DeskActionPill(
                    label = "同步待聊话题",
                    onClick = {
                        if (isDeviceOnline) showTopicDialog = true
                        else BaizeToast.show("桌搭未连接")
                    }
                )
            }

            BiQingHairline(Modifier.padding(vertical = 16.dp))

            // ==================== 第二板块：智能手表与实板探脉 ====================
            val hasRealBoardBio = telemetry.heartRateBpm != null || (telemetry.breathingSessions7d ?: 0) > 0
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = if (hasRealBoardBio) "智能手表 · 祥云探脉" else "智能手表",
                    fontSize = 17.sp,
                    fontWeight = FontWeight.SemiBold,
                    fontFamily = FontFamily.SansSerif,
                    color = BaizeColors.InkPrimary,
                    maxLines = 1
                )

                if (hasRealBoardBio) {
                    Text("实板已同步", fontSize = 12.sp, color = BaizeColors.AccentText)
                } else if (wearable.dataSource == "sandbox_demo") {
                    Text("示例数据", fontSize = 12.sp, color = BaizeColors.InkMuted)
                }
            }

            Spacer(Modifier.height(10.dp))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                WatchMetricTile(
                    label = if ((telemetry.breathingSessions7d ?: 0) > 0) "7日4-7-8调息" else "睡眠时长",
                    primaryValue = if ((telemetry.breathingSessions7d ?: 0) > 0) "${telemetry.breathingSessions7d} 次" else "${wearable.sleepHours} 小时",
                    secondaryValue = telemetry.avgHrDropBpm?.let { String.format(Locale.CHINA, "均降心率 %.1f BPM", it) }
                        ?: "深睡 ${wearable.deepSleepHours} 小时",
                    modifier = Modifier.weight(1f)
                )
                WatchMetricTile(
                    label = if (telemetry.heartRateBpm != null) "实测探脉心率" else "静息心率",
                    primaryValue = "${telemetry.heartRateBpm ?: wearable.restingHr} 次/分",
                    secondaryValue = telemetry.spo2Pct?.let { "实测血氧 $it%" } ?: "当前 ${wearable.currentHr} 次/分",
                    modifier = Modifier.weight(1f)
                )
            }

            Spacer(Modifier.height(8.dp))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                WatchMetricTile(
                    label = "压力指数",
                    primaryValue = "${wearable.stressIndex}",
                    secondaryValue = "状态平稳",
                    modifier = Modifier.weight(1f)
                )
                WatchMetricTile(
                    label = "今日步数",
                    primaryValue = "${wearable.steps} 步",
                    secondaryValue = "活动 ${wearable.activeMinutes} 分钟",
                    modifier = Modifier.weight(1f)
                )
            }

            Spacer(Modifier.height(10.dp))

            // 单行今日心情轻量选择（无外框，浅晴雾蓝高亮，不用深绿块）
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(14.dp))
                    .background(Color(0x80FFFFFF))
                    .padding(horizontal = 14.dp, vertical = 9.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "今日心情",
                    fontSize = 13.sp,
                    color = BaizeColors.InkSecondary,
                    fontFamily = FontFamily.SansSerif,
                    maxLines = 1
                )

                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    WATCH_MOOD_OPTIONS.forEach { mood ->
                        val selected = activeWatchMood == mood
                        Box(
                            modifier = Modifier
                                .clip(RoundedCornerShape(999.dp))
                                .background(if (selected) SoftSlateTint else Color.Transparent)
                                .clickable {
                                    persistWearable(wearable.copy(dailyMood = mood, updatedAt = "刚刚"))
                                }
                                .padding(horizontal = 10.dp, vertical = 4.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Text(
                                text = mood,
                                fontSize = 12.sp,
                                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                                color = if (selected) SoftSlateAccent else BaizeColors.InkMuted,
                                fontFamily = FontFamily.SansSerif,
                                maxLines = 1
                            )
                        }
                    }
                }
            }

            BiQingHairline(Modifier.padding(vertical = 16.dp))

            // ==================== 第三板块：智能体脂秤（移除底部网页端板块） ====================
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "智能体脂秤",
                    fontSize = 17.sp,
                    fontWeight = FontWeight.SemiBold,
                    fontFamily = FontFamily.SansSerif,
                    color = BaizeColors.InkPrimary,
                    maxLines = 1
                )

                Text(
                    text = "校准体重 ›",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Medium,
                    color = SoftSlateAccent,
                    fontFamily = FontFamily.SansSerif,
                    maxLines = 1,
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(Color(0x88FFFFFF))
                        .clickable { showScaleCalibrateDialog = true }
                        .padding(horizontal = 10.dp, vertical = 4.dp)
                )
            }

            Spacer(Modifier.height(10.dp))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                WatchMetricTile(
                    label = "体重",
                    primaryValue = "${String.format(Locale.CHINA, "%.1f", liveWeightFloat)} kg",
                    secondaryValue = when {
                        liveWeightStr.toFloatOrNull() != null -> "手动填写"
                        wearable.dataSource == "sandbox_demo" -> "示例数据"
                        else -> "更新于 ${wearable.updatedAt}"
                    },
                    modifier = Modifier.weight(1f)
                )
                WatchMetricTile(
                    label = "BMI",
                    primaryValue = String.format(Locale.CHINA, "%.1f", liveBmiFloat),
                    secondaryValue = bmiShortStatusLabel(liveBmiFloat),
                    modifier = Modifier.weight(1f)
                )
            }

            Spacer(Modifier.height(8.dp))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                WatchMetricTile(
                    label = "体脂率",
                    primaryValue = "${String.format(Locale.CHINA, "%.1f", wearable.bodyFatPct)} %",
                    secondaryValue = "体脂均衡",
                    modifier = Modifier.weight(1f)
                )
                WatchMetricTile(
                    label = "骨骼肌率",
                    primaryValue = "${String.format(Locale.CHINA, "%.1f", wearable.musclePct)} %",
                    secondaryValue = "肌力稳健",
                    modifier = Modifier.weight(1f)
                )
            }
        }

        // 弹窗 1：定时提醒
        if (showReminderDialog) {
            ReminderQuickDialog(
                reminders = reminders.filter { it.status != "cancelled" },
                onAddReminder = { timeText, contentText ->
                    scope.launch {
                        val updated = repo.createReminder(timeText, contentText, "strong")
                        reminders.clear()
                        reminders.addAll(updated)
                        BaizeToast.show("已添加定时提醒")
                    }
                },
                onToggleReminder = { rem ->
                    val isDoneNow = rem.status in setOf("completed", "acknowledged")
                    val nextStatus = if (isDoneNow) "pending" else "acknowledged"
                    scope.launch {
                        val updated = repo.updateReminderStatus(rem.id, nextStatus)
                        reminders.clear()
                        reminders.addAll(updated)
                    }
                },
                onDeleteReminder = { rem ->
                    scope.launch {
                        val updated = repo.updateReminderStatus(rem.id, "cancelled")
                        reminders.clear()
                        reminders.addAll(updated)
                    }
                },
                onDismiss = { showReminderDialog = false }
            )
        }

        // 弹窗 2：同步待聊话题
        if (showTopicDialog) {
            SyncTopicDialog(
                stars = stars.filter { !it.isDemo && !it.starHost.isNullOrBlank() && it.summary.isNotBlank() }.take(5),
                selectedStarId = mountedStarId,
                onSelectStar = { st ->
                    scope.launch {
                        when (val result = repo.continueFromStar(st.id, "device")) {
                            is com.baize.app.data.repository.ContinueStarOutcome.PendingDevice -> {
                                mountedStarId = st.id
                                BaizeToast.show("已设为待聊话题")
                            }
                            is com.baize.app.data.repository.ContinueStarOutcome.Error ->
                                BaizeToast.show(result.message)
                            else -> Unit
                        }
                    }
                },
                onContinueInChat = {
                    val chosen = stars.firstOrNull { it.id == mountedStarId } ?: stars.firstOrNull()
                    if (chosen != null) {
                        LocalCacheStore.setActiveContinueStar(chosen)
                    }
                    showTopicDialog = false
                    onContinueStarInChat()
                },
                onDismiss = { showTopicDialog = false }
            )
        }

        // 弹窗 3：智能体脂秤同步/校准体重
        if (showScaleCalibrateDialog) {
            WeightCalibrateDialog(
                currentWeightKg = liveWeightFloat,
                onConfirmWeight = { newWeight ->
                    val roundedWeight = ((newWeight * 10f).roundToInt() / 10f).coerceIn(25f, 220f)
                    TokenManager.updateWeightFromScale(roundedWeight)
                    val syncedBmi = TokenManager.computedBmi() ?: wearable.bmi
                    persistWearable(
                        wearable.copy(
                            weightKg = roundedWeight,
                            bmi = syncedBmi,
                            updatedAt = "刚刚"
                        )
                    )
                    showScaleCalibrateDialog = false
                    BaizeToast.show("体重已同步至洞天与识人卷")
                },
                onDismiss = { showScaleCalibrateDialog = false }
            )
        }

        // 弹窗 4：桌搭实景镜头全屏大图预览
        fullscreenSnapshotUrl?.let { previewUrl ->
            val capturedLabel = telemetry.snapshotCapturedAt?.takeIf { it.isNotBlank() }
            Dialog(
                onDismissRequest = { fullscreenSnapshotUrl = null },
                properties = DialogProperties(usePlatformDefaultWidth = false)
            ) {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .background(Color(0xEB0F172A))
                        .clickable { fullscreenSnapshotUrl = null }
                        .padding(20.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Column(
                        horizontalAlignment = Alignment.CenterHorizontally,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        RemoteOrUriBitmapImage(
                            urlOrUri = previewUrl,
                            contentDescription = "桌搭镜头实景大图",
                            contentScale = ContentScale.Fit,
                            modifier = Modifier
                                .fillMaxWidth()
                                .fillMaxHeight(0.78f)
                                .clip(RoundedCornerShape(18.dp))
                        )
                        if (capturedLabel != null) {
                            Spacer(Modifier.height(12.dp))
                            Text(
                                text = "实景抓拍时间：$capturedLabel",
                                fontSize = 12.5.sp,
                                color = Color.White.copy(alpha = 0.86f),
                                fontFamily = FontFamily.SansSerif
                            )
                        }
                    }
                    IconButton(
                        onClick = { fullscreenSnapshotUrl = null },
                        modifier = Modifier
                            .align(Alignment.TopEnd)
                            .statusBarsPadding()
                            .clip(CircleShape)
                            .background(Color(0x44FFFFFF))
                    ) {
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "关闭实景大图",
                            tint = Color.White
                        )
                    }
                }
            }
        }
    }
}

private fun bmiShortStatusLabel(bmi: Float): String = when {
    bmi <= 0f -> "待同步"
    bmi < 18.5f -> "偏清瘦"
    bmi < 24.0f -> "标准区间"
    bmi < 28.0f -> "微丰盈"
    else -> "体态偏重"
}

@Composable
private fun DeskCameraPreviewPane(
    isDeviceOnline: Boolean,
    privacyCameraOn: Boolean,
    snapshotUrl: String?,
    snapshotCapturedAt: String?,
    snapPulse: Boolean,
    onEnableVisionPrivacy: () -> Unit,
    onRefreshCapture: () -> Unit,
    onPreviewFullscreen: (String) -> Unit,
    modifier: Modifier = Modifier
) {
    val activeFrameUrl = snapshotUrl?.takeIf { it.isNotBlank() }
    val hasLiveImage = privacyCameraOn && activeFrameUrl != null
    val statusBadgeText = when {
        !privacyCameraOn -> "已关"
        hasLiveImage -> "实景"
        isDeviceOnline -> "待机"
        else -> "未连接"
    }
    val statusDotColor = when {
        !privacyCameraOn -> BaizeColors.InkMuted
        hasLiveImage -> SoftSlateAccent
        isDeviceOnline -> SoftSlateAccent
        else -> BaizeColors.SwitchOffDot
    }

    Box(
        modifier = modifier
            .clip(RoundedCornerShape(16.dp))
            .background(if (snapPulse) Color(0xB8FFFFFF) else Color(0x88FFFFFF))
    ) {
        if (!privacyCameraOn) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(horizontal = 12.dp, vertical = 10.dp),
                verticalArrangement = Arrangement.SpaceBetween
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "桌搭镜头",
                        fontSize = 11.5.sp,
                        fontWeight = FontWeight.Medium,
                        color = BaizeColors.InkSecondary,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                    CameraStatusMicroTag(label = statusBadgeText, dotColor = statusDotColor, lightOnDark = false)
                }

                Text(
                    text = "镜头已关闭",
                    fontSize = 12.sp,
                    color = BaizeColors.InkMuted,
                    fontFamily = FontFamily.SansSerif,
                    textAlign = TextAlign.Center,
                    maxLines = 1,
                    modifier = Modifier.fillMaxWidth()
                )

                Text(
                    text = "开启 ›",
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Medium,
                    color = SoftSlateAccent,
                    fontFamily = FontFamily.SansSerif,
                    maxLines = 1,
                    modifier = Modifier
                        .align(Alignment.End)
                        .clip(RoundedCornerShape(999.dp))
                        .clickable(onClick = onEnableVisionPrivacy)
                        .padding(horizontal = 6.dp, vertical = 2.dp)
                )
            }
        } else {
            if (hasLiveImage && activeFrameUrl != null) {
                RemoteOrUriBitmapImage(
                    urlOrUri = activeFrameUrl,
                    contentDescription = "桌搭实时镜头画面",
                    contentScale = ContentScale.Crop,
                    modifier = Modifier
                        .fillMaxSize()
                        .clickable { onPreviewFullscreen(activeFrameUrl) }
                )
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .background(
                            Brush.verticalGradient(
                                colors = listOf(
                                    Color(0x580F172A),
                                    Color.Transparent,
                                    Color(0x6E0F172A)
                                )
                            )
                        )
                )
            }

            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(horizontal = 12.dp, vertical = 10.dp),
                verticalArrangement = Arrangement.SpaceBetween
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "桌搭镜头",
                        fontSize = 11.5.sp,
                        fontWeight = FontWeight.Medium,
                        color = if (hasLiveImage) Color.White else BaizeColors.InkPrimary,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                    CameraStatusMicroTag(
                        label = statusBadgeText,
                        dotColor = statusDotColor,
                        lightOnDark = hasLiveImage
                    )
                }

                if (!hasLiveImage) {
                    Text(
                        text = if (isDeviceOnline) "暂无抓拍" else "",
                        fontSize = 11.5.sp,
                        color = BaizeColors.InkMuted,
                        fontFamily = FontFamily.SansSerif,
                        textAlign = TextAlign.Center,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.fillMaxWidth()
                    )
                } else {
                    Spacer(Modifier.height(1.dp))
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    val capturedHint = when {
                        !snapshotCapturedAt.isNullOrBlank() -> snapshotCapturedAt.takeLast(8)
                        hasLiveImage -> "轻点放大"
                        else -> ""
                    }
                    Text(
                        text = capturedHint,
                        fontSize = 10.sp,
                        color = if (hasLiveImage) Color.White.copy(alpha = 0.85f) else BaizeColors.InkMuted,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f)
                    )

                    if (isDeviceOnline) Text(
                        text = "刷新 ›",
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Medium,
                        color = if (hasLiveImage) Color.White else SoftSlateAccent,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1,
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .clickable(onClick = onRefreshCapture)
                            .padding(horizontal = 6.dp, vertical = 2.dp)
                    )
                }
            }
        }
    }
}

/**
 * 安全的异步网络 / Base64 / 本地 URI 图像解码渲染组件：
 * 支持 `http://`、`https://`（及相对 `/uploads/...` 路径）、`data:image/...;base64,...`、`file://`、`content://`。
 */
@Composable
internal fun RemoteOrUriBitmapImage(
    urlOrUri: String,
    contentDescription: String?,
    contentScale: ContentScale = ContentScale.Crop,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val imageBitmap by produceState<ImageBitmap?>(initialValue = null, key1 = urlOrUri) {
        value = withContext(Dispatchers.IO) {
            decodeRemoteOrLocalBitmap(context, urlOrUri)?.asImageBitmap()
        }
    }

    val bmp = imageBitmap
    if (bmp != null) {
        Image(
            bitmap = bmp,
            contentDescription = contentDescription,
            contentScale = contentScale,
            modifier = modifier
        )
    } else {
        Box(
            modifier = modifier.background(Color(0x331E293B)),
            contentAlignment = Alignment.Center
        ) {
            Text(
                text = "实景加载中…",
                fontSize = 11.sp,
                color = Color.White.copy(alpha = 0.82f),
                fontFamily = FontFamily.SansSerif
            )
        }
    }
}

private fun decodeRemoteOrLocalBitmap(context: Context, raw: String): Bitmap? {
    val trimmed = raw.trim()
    if (trimmed.isEmpty()) return null
    return runCatching {
        when {
            trimmed.startsWith("data:image", ignoreCase = true) -> {
                val base64Part = trimmed.substringAfter("base64,", "").trim()
                if (base64Part.isEmpty()) return@runCatching null
                val bytes = Base64.decode(base64Part, Base64.DEFAULT)
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
            }
            trimmed.startsWith("http://", ignoreCase = true) ||
                trimmed.startsWith("https://", ignoreCase = true) ||
                trimmed.startsWith("/") && !trimmed.startsWith("/data/") && !trimmed.startsWith("/storage/") -> {
                val resolvedUrl = BaizeRealtimeClient.resolveServerMediaUrl(trimmed) ?: trimmed
                val viaOkHttp = runCatching {
                    val req = Request.Builder().url(resolvedUrl).build()
                    ApiClient.okHttpClient.newCall(req).execute().use { resp ->
                        if (!resp.isSuccessful) return@use null
                        val bytes = resp.body?.bytes() ?: return@use null
                        BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                    }
                }.getOrNull()
                viaOkHttp ?: URL(resolvedUrl).openStream().use { stream ->
                    BitmapFactory.decodeStream(stream)
                }
            }
            trimmed.startsWith("content://", ignoreCase = true) ||
                trimmed.startsWith("file://", ignoreCase = true) -> {
                val uri = Uri.parse(trimmed)
                context.contentResolver.openInputStream(uri)?.use { stream ->
                    BitmapFactory.decodeStream(stream)
                } ?: BitmapFactory.decodeFile(trimmed.removePrefix("file://"))
            }
            else -> {
                BitmapFactory.decodeFile(trimmed)
            }
        }
    }.getOrNull()
}

@Composable
private fun CameraStatusMicroTag(
    label: String,
    dotColor: Color,
    lightOnDark: Boolean = false
) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp)
    ) {
        Box(
            modifier = Modifier
                .size(5.dp)
                .clip(CircleShape)
                .background(dotColor)
        )
        Text(
            text = label,
            fontSize = 10.5.sp,
            color = if (lightOnDark) Color.White.copy(alpha = 0.92f) else BaizeColors.InkSecondary,
            fontFamily = FontFamily.SansSerif,
            maxLines = 1
        )
    }
}

@Composable
private fun WeightCalibrateDialog(
    currentWeightKg: Float,
    onConfirmWeight: (Float) -> Unit,
    onDismiss: () -> Unit
) {
    var weightInput by remember(currentWeightKg) {
        mutableStateOf(String.format(Locale.CHINA, "%.1f", currentWeightKg))
    }

    fun stepWeight(delta: Float) {
        val base = weightInput.toFloatOrNull() ?: currentWeightKg
        val next = ((base + delta) * 10f).roundToInt() / 10f
        weightInput = String.format(Locale.CHINA, "%.1f", next.coerceIn(25f, 220f))
    }

    val previewWeight = weightInput.toFloatOrNull()?.coerceIn(25f, 220f) ?: currentWeightKg
    val heightCmFloat = remember { TokenManager.heightCm().toFloatOrNull()?.takeIf { it in 60f..250f } ?: 168f }
    val previewBmi = remember(previewWeight, heightCmFloat) {
        val hm = heightCmFloat / 100f
        ((previewWeight / (hm * hm)) * 10f).roundToInt() / 10f
    }

    Dialog(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(20.dp))
                .background(Color.White)
                .padding(20.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "校准体重",
                    fontSize = 16.5.sp,
                    fontWeight = FontWeight.SemiBold,
                    fontFamily = FontFamily.SansSerif,
                    color = BaizeColors.InkPrimary
                )
                IconButton(onClick = onDismiss, modifier = Modifier.size(28.dp)) {
                    Icon(Icons.Default.Close, contentDescription = "关闭", tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
                }
            }

            Spacer(Modifier.height(14.dp))

            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                listOf(-0.5f to "-0.5", -0.1f to "-0.1").forEach { (delta, txt) ->
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(8.dp))
                            .background(Color(0xFFF3F6F9))
                            .clickable { stepWeight(delta) }
                            .padding(horizontal = 9.dp, vertical = 8.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Text(txt, fontSize = 12.sp, fontWeight = FontWeight.Medium, color = SoftSlateAccent, fontFamily = FontFamily.SansSerif)
                    }
                }

                Box(
                    modifier = Modifier
                        .weight(1f)
                        .height(40.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(Color(0xFFF7F9FB)),
                    contentAlignment = Alignment.Center
                ) {
                    BasicTextField(
                        value = weightInput,
                        onValueChange = { raw ->
                            weightInput = raw.filter { it.isDigit() || it == '.' }.take(5)
                        },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                        cursorBrush = SolidColor(SoftSlateAccent),
                        textStyle = TextStyle(
                            color = BaizeColors.InkPrimary,
                            fontSize = 16.sp,
                            fontWeight = FontWeight.SemiBold,
                            fontFamily = FontFamily.SansSerif,
                            textAlign = TextAlign.Center
                        ),
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 8.dp)
                    )
                }

                listOf(0.1f to "+0.1", 0.5f to "+0.5").forEach { (delta, txt) ->
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(8.dp))
                            .background(Color(0xFFF3F6F9))
                            .clickable { stepWeight(delta) }
                            .padding(horizontal = 9.dp, vertical = 8.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Text(txt, fontSize = 12.sp, fontWeight = FontWeight.Medium, color = SoftSlateAccent, fontFamily = FontFamily.SansSerif)
                    }
                }
            }

            Spacer(Modifier.height(10.dp))

            Text(
                text = "当前 BMI $previewBmi · ${bmiShortStatusLabel(previewBmi)}",
                fontSize = 12.sp,
                color = BaizeColors.InkMuted,
                fontFamily = FontFamily.SansSerif
            )

            Spacer(Modifier.height(14.dp))

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.End
            ) {
                Box(
                    modifier = Modifier
                        .height(34.dp)
                        .clip(RoundedCornerShape(999.dp))
                        .background(SoftSlateAccent)
                        .clickable { onConfirmWeight(previewWeight) }
                        .padding(horizontal = 18.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Text("保存", fontSize = 12.5.sp, fontWeight = FontWeight.Medium, color = Color.White, fontFamily = FontFamily.SansSerif)
                }
            }
        }
    }
}

@Composable
private fun DeskTogglePill(
    iconKind: String,
    label: String,
    enabled: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    canClick: Boolean = true
) {
    val bg by animateColorAsState(
        targetValue = if (enabled) Color(0xCCFFFFFF) else Color(0x6EFFFFFF),
        animationSpec = tween(180),
        label = "toggle_bg"
    )
    val dotColor by animateColorAsState(
        targetValue = if (enabled) SoftSlateAccent else BaizeColors.SwitchOffDot,
        animationSpec = tween(180),
        label = "toggle_dot"
    )

    Row(
        modifier = modifier
            .height(42.dp)
            .clip(RoundedCornerShape(14.dp))
            .background(bg)
            .clickable(
                enabled = canClick,
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = onClick
            )
            .padding(horizontal = 13.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier.weight(1f)
        ) {
            MiniDeviceLineIcon(
                kind = iconKind,
                color = if (enabled) SoftSlateAccent else BaizeColors.InkMuted,
                modifier = Modifier.size(16.dp)
            )
            Spacer(Modifier.width(8.dp))
            Text(
                text = label,
                fontSize = 13.sp,
                fontWeight = if (enabled) FontWeight.Medium else FontWeight.Normal,
                color = if (enabled) BaizeColors.InkPrimary else BaizeColors.InkMuted,
                fontFamily = FontFamily.SansSerif,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
        Box(
            modifier = Modifier
                .size(7.dp)
                .clip(CircleShape)
                .background(dotColor)
        )
    }
}

@Composable
private fun DeskActionPill(
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier
) {
    Box(
        modifier = modifier
            .height(32.dp)
            .clip(RoundedCornerShape(999.dp))
            .background(Color(0x96FFFFFF))
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp),
        contentAlignment = Alignment.Center
    ) {
        Text(
            text = label,
            fontSize = 12.sp,
            fontWeight = FontWeight.Medium,
            color = SoftSlateAccent,
            fontFamily = FontFamily.SansSerif,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

@Composable
private fun WatchMetricTile(
    label: String,
    primaryValue: String,
    secondaryValue: String,
    modifier: Modifier = Modifier
) {
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(14.dp))
            .background(Color(0x80FFFFFF))
            .padding(horizontal = 14.dp, vertical = 11.dp)
    ) {
        Text(
            text = label,
            fontSize = 11.5.sp,
            color = BaizeColors.InkMuted,
            fontFamily = FontFamily.SansSerif,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
        Spacer(Modifier.height(3.dp))
        Text(
            text = primaryValue,
            fontSize = 16.sp,
            fontWeight = FontWeight.SemiBold,
            fontFamily = FontFamily.SansSerif,
            color = BaizeColors.InkPrimary,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
        Spacer(Modifier.height(2.dp))
        Text(
            text = secondaryValue,
            fontSize = 11.sp,
            color = BaizeColors.InkSecondary,
            fontFamily = FontFamily.SansSerif,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

@Composable
private fun ReminderQuickDialog(
    reminders: List<ReminderDto>,
    onAddReminder: (String, String) -> Unit,
    onToggleReminder: (ReminderDto) -> Unit,
    onDeleteReminder: (ReminderDto) -> Unit,
    onDismiss: () -> Unit
) {
    var remTime by remember { mutableStateOf("今晚 21:30") }
    var remText by remember { mutableStateOf("") }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)
    ) {
        Box(
            modifier = Modifier
                .fillMaxSize()
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = onDismiss
                )
                .imePadding(),
            contentAlignment = Alignment.Center
        ) {
            Column(
                modifier = Modifier
                    .padding(horizontal = 24.dp)
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(20.dp))
                    .background(Color.White)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .padding(20.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "定时提醒",
                        fontSize = 16.5.sp,
                        fontWeight = FontWeight.SemiBold,
                        fontFamily = FontFamily.SansSerif,
                        color = BaizeColors.InkPrimary
                    )
                    IconButton(onClick = onDismiss, modifier = Modifier.size(28.dp)) {
                        Icon(Icons.Default.Close, contentDescription = "关闭", tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
                    }
                }

                Spacer(Modifier.height(10.dp))

                if (reminders.isEmpty()) {
                    Text(
                        text = "暂无定时提醒",
                        fontSize = 13.sp,
                        color = BaizeColors.InkMuted,
                        fontFamily = FontFamily.SansSerif
                    )
                } else {
                    reminders.take(4).forEach { rem ->
                        val done = rem.status in setOf("completed", "acknowledged")
                        val displayTime = if (rem.triggerTime.length >= 16 && rem.triggerTime.contains("T")) {
                            rem.triggerTime.substring(5, 16).replace("T", " ")
                        } else {
                            rem.triggerTime
                        }
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(vertical = 3.dp)
                                .clip(RoundedCornerShape(10.dp))
                                .background(Color(0xFFF6F8FA))
                                .clickable { onToggleReminder(rem) }
                                .padding(horizontal = 10.dp, vertical = 8.dp)
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(17.dp)
                                    .clip(CircleShape)
                                    .background(if (done) SoftSlateAccent else Color.Transparent)
                                    .border(
                                        1.2.dp,
                                        if (done) SoftSlateAccent else BaizeColors.InkMuted,
                                        CircleShape
                                    ),
                                contentAlignment = Alignment.Center
                            ) {
                                if (done) {
                                    Icon(Icons.Default.Check, contentDescription = null, tint = Color.White, modifier = Modifier.size(11.dp))
                                }
                            }
                            Spacer(Modifier.width(10.dp))
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    text = displayTime,
                                    fontSize = 11.sp,
                                    color = SoftSlateAccent,
                                    fontFamily = FontFamily.SansSerif,
                                    maxLines = 1
                                )
                                Text(
                                    text = rem.text.substringBefore("（").substringBefore("("),
                                    fontSize = 13.sp,
                                    color = if (done) BaizeColors.InkMuted else BaizeColors.InkPrimary,
                                    fontFamily = FontFamily.SansSerif,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                            IconButton(
                                onClick = { onDeleteReminder(rem) },
                                modifier = Modifier.size(26.dp)
                            ) {
                                Icon(
                                    imageVector = Icons.Default.DeleteOutline,
                                    contentDescription = "删除提醒",
                                    tint = BaizeColors.InkMuted,
                                    modifier = Modifier.size(15.dp)
                                )
                            }
                        }
                    }
                }

                Spacer(Modifier.height(12.dp))

                BasicTextField(
                    value = remTime,
                    onValueChange = { remTime = it.take(20) },
                    singleLine = true,
                    cursorBrush = SolidColor(SoftSlateAccent),
                    textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 13.sp, fontFamily = FontFamily.SansSerif),
                    decorationBox = { innerTextField ->
                        Box(
                            modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp),
                            contentAlignment = Alignment.CenterStart
                        ) {
                            if (remTime.isEmpty()) {
                                Text("触发时间，如：今晚 21:30", fontSize = 12.5.sp, color = BaizeColors.InkMuted, fontFamily = FontFamily.SansSerif, maxLines = 1)
                            }
                            innerTextField()
                        }
                    },
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(40.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(Color(0xFFF6F8FA))
                )

                Spacer(Modifier.height(8.dp))

                BasicTextField(
                    value = remText,
                    onValueChange = { remText = it.take(40) },
                    singleLine = true,
                    cursorBrush = SolidColor(SoftSlateAccent),
                    textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 13.sp, fontFamily = FontFamily.SansSerif),
                    decorationBox = { innerTextField ->
                        Box(
                            modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp),
                            contentAlignment = Alignment.CenterStart
                        ) {
                            if (remText.isEmpty()) {
                                Text("输入提醒内容，如：温水泡脚十分钟", fontSize = 12.5.sp, color = BaizeColors.InkMuted, fontFamily = FontFamily.SansSerif, maxLines = 1)
                            }
                            innerTextField()
                        }
                    },
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(40.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(Color(0xFFF6F8FA))
                )

                Spacer(Modifier.height(14.dp))

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.End
                ) {
                    Box(
                        modifier = Modifier
                            .height(34.dp)
                            .clip(RoundedCornerShape(999.dp))
                            .background(SoftSlateAccent)
                            .clickable {
                                val content = remText.trim().ifBlank { "起身活动肩颈，喝一杯温水" }
                                onAddReminder(remTime.trim().ifBlank { "今晚 21:30" }, content)
                                remText = ""
                            }
                            .padding(horizontal = 18.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Text("添加", fontSize = 12.5.sp, fontWeight = FontWeight.Medium, color = Color.White, fontFamily = FontFamily.SansSerif)
                    }
                }
            }
            BaizeToastWindowHost(bottomOffset = 32.dp)
        }
    }
}

@Composable
private fun SyncTopicDialog(
    stars: List<com.baize.app.data.model.StarDto>,
    selectedStarId: String?,
    onSelectStar: (com.baize.app.data.model.StarDto) -> Unit,
    onContinueInChat: () -> Unit,
    onDismiss: () -> Unit
) {
    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)
    ) {
        Box(
            modifier = Modifier
                .fillMaxSize()
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = onDismiss
                ),
            contentAlignment = Alignment.Center
        ) {
            Column(
                modifier = Modifier
                    .padding(horizontal = 24.dp)
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(20.dp))
                    .background(Color.White)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .padding(20.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "同步待聊话题",
                        fontSize = 16.5.sp,
                        fontWeight = FontWeight.SemiBold,
                        fontFamily = FontFamily.SansSerif,
                        color = BaizeColors.InkPrimary
                    )
                    IconButton(onClick = onDismiss, modifier = Modifier.size(28.dp)) {
                        Icon(Icons.Default.Close, contentDescription = "关闭", tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
                    }
                }

                Spacer(Modifier.height(10.dp))

                if (stars.isEmpty()) {
                    Text(
                        text = "暂无历史话题记录",
                        fontSize = 13.sp,
                        color = BaizeColors.InkMuted,
                        fontFamily = FontFamily.SansSerif
                    )
                } else {
                    stars.forEach { st ->
                        val selected = st.id == selectedStarId
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween,
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(vertical = 3.dp)
                                .clip(RoundedCornerShape(10.dp))
                                .background(if (selected) SoftSlateTint else Color(0xFFF6F8FA))
                                .clickable { onSelectStar(st) }
                                .padding(horizontal = 12.dp, vertical = 9.dp)
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    text = st.title.substringBefore("（").substringBefore("("),
                                    fontSize = 13.5.sp,
                                    fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                                    color = BaizeColors.InkPrimary,
                                    fontFamily = FontFamily.SansSerif,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                                if (!st.starHost.isNullOrBlank()) {
                                    Spacer(Modifier.height(2.dp))
                                    Text(
                                        text = st.starHost,
                                        fontSize = 11.sp,
                                        color = BaizeColors.InkMuted,
                                        fontFamily = FontFamily.SansSerif,
                                        maxLines = 1
                                    )
                                }
                            }
                            if (selected) {
                                Text(
                                    text = "已选",
                                    fontSize = 11.5.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = SoftSlateAccent,
                                    fontFamily = FontFamily.SansSerif,
                                    maxLines = 1
                                )
                            }
                        }
                    }
                }

                Spacer(Modifier.height(14.dp))

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.End
                ) {
                    Box(
                        modifier = Modifier
                            .height(34.dp)
                            .clip(RoundedCornerShape(999.dp))
                            .background(SoftSlateAccent)
                            .clickable(onClick = onContinueInChat)
                            .padding(horizontal = 18.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Text("手机续谈", fontSize = 12.5.sp, fontWeight = FontWeight.Medium, color = Color.White, fontFamily = FontFamily.SansSerif)
                    }
                }
            }
            BaizeToastWindowHost(bottomOffset = 32.dp)
        }
    }
}

@Composable
private fun MiniDeviceLineIcon(
    kind: String,
    color: Color,
    modifier: Modifier = Modifier,
    strokeDp: Dp = 1.7.dp
) {
    val paths = remember(kind) {
        when (kind) {
            "lamp" -> listOf(
                "M8 2h8l4 10H4L8 2Z",
                "M12 12v6",
                "M8 22v-2c0-1.1.9-2 2-2h4a2 2 0 0 1 2 2v2H8Z"
            )
            "camera" -> listOf(
                "M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z",
                "M12 10a3 3 0 1 0 0 6 3 3 0 1 0 0-6z"
            )
            "moon" -> listOf("M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z")
            else -> listOf(
                "M9 18V5l12-2v13",
                "M6 15a3 3 0 1 0 0 6 3 3 0 1 0 0-6z",
                "M18 13a3 3 0 1 0 0 6 3 3 0 1 0 0-6z"
            )
        }.map { PathParser().parsePathString(it).toPath() }
    }

    Canvas(modifier = modifier) {
        val sw = strokeDp.toPx()
        val stroke = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)
        val sx = size.width / 24f
        val sy = size.height / 24f
        paths.forEach { srcPath ->
            val scaled = Path().apply {
                addPath(srcPath)
                transform(Matrix().apply { scale(sx, sy) })
            }
            drawPath(scaled, color = color, style = stroke)
        }
    }
}
