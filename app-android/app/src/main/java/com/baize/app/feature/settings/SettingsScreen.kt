@file:OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
package com.baize.app.feature.settings

import com.baize.app.core.network.BaizeRealtimeClient

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.media.MediaPlayer
import android.media.MediaRecorder
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ArrowBack
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.VolumeUp
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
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
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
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
import com.baize.app.core.audio.BAIZE_VOICE_OPTIONS
import com.baize.app.core.audio.BaizeTtsManager
import com.baize.app.core.audio.resolveVoiceOption
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.ApiClient
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.core.util.MediaCaptureHelper
import com.baize.app.core.util.SolarTermCalculator
import com.baize.app.data.model.DeviceDto
import com.baize.app.data.model.MemoryDto
import com.baize.app.data.model.PrivacyConsentDto
import com.baize.app.data.model.ReminderDto
import com.baize.app.data.model.UserConfigDto
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.ui.components.*
import com.baize.app.ui.theme.BaizeColors
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlin.math.sin

// ==================== 洞天子页面路由常量 ====================
private object DongtianSubPage {
    const val PROFILE = "profile"
    const val MEMORIES = "memories"
    const val REMINDERS = "reminders"
    const val DEVICES = "devices"
    const val PERSONA_VOICE = "persona_voice"
    const val SKIN_SOLAR = "skin_solar"
    const val TABOOS = "taboos"
    const val CARE_DND = "care_dnd"
    const val PRIVACY_COCARE = "privacy_cocare"
    const val GENERAL = "general"
}

private val LocalInDongtianSubPage = compositionLocalOf { false }

private data class MoodPresetOption(val label: String, val illustration: Int)

private val moodOptions = listOf(
    MoodPresetOption("平和安宁", R.drawable.mood_calm),
    MoodPresetOption("满怀欢欣", R.drawable.mood_joy),
    MoodPresetOption("专注投入", R.drawable.mood_focus),
    MoodPresetOption("今晚早睡", R.drawable.mood_sleep),
    MoodPresetOption("需要静静", R.drawable.mood_quiet),
    MoodPresetOption("放慢呼吸", R.drawable.mood_breath)
)

/**
 * 3.5 版面四：【洞天 · 个人中心与万象定制】
 *
 * 交互架构重构：
 * 1. 主屏对标微信「我」的信息架构与新中式清透毛玻璃美学：
 *    - 顶部个人名片（独立点击头像预览/更换相册/拍照；独立点击「+ 心境状态」胶囊切换状态；
 *      点击名片其余区域进入【个人信息与健康基础档案】二级页）；
 *    - 下方三组干净利落的单行功能列表（54dp 行高、0.6dp 细分割线、柔和彩色线性图标 + 简洁标题 + 简短状态值 + 右箭头），主屏零废话堆砌。
 * 2. 10 个独立推入式二级子页面（支持顶部返回与系统返回手势），100% 落齐 3.5 与 4.3 全套定制与隐私可控能力。
 */
@Composable
fun SettingsScreen(
    modifier: Modifier = Modifier,
    onOpenBindWizard: () -> Unit = {},
    onOpenVoiceFaceSampleWizard: () -> Unit = {},
    onNavigateToLingjingDevices: () -> Unit = {},
    onOpenDiary: () -> Unit = {},
    onOpenProfile: () -> Unit = {},
    onRetakeQuiz: () -> Unit = {},
    onLogout: () -> Unit = {}
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val repo = remember { ConversationRepository() }

    // 核心业务状态
    var config by remember { mutableStateOf(LocalCacheStore.loadConfig()) }
    var privacyConsent by remember { mutableStateOf(LocalCacheStore.loadPrivacyConsent()) }
    val devices = remember { mutableStateListOf(*LocalCacheStore.loadDevices().toTypedArray()) }
    val reminders = remember { mutableStateListOf(*LocalCacheStore.loadReminders().toTypedArray()) }
    val memories = remember { mutableStateListOf(*LocalCacheStore.loadMemories().toTypedArray()) }
    val diaries = remember { mutableStateListOf(*LocalCacheStore.loadDiaries().toTypedArray()) }
    val pendingFoods = remember { mutableStateListOf(*LocalCacheStore.loadPendingFoodSuggestions().toTypedArray()) }

    // 响应式个人资料状态（与 TokenManager 双向同步，含体脂秤实时联动）
    val liveWeightFlow by TokenManager.weightKgFlow.collectAsState()
    var nickname by remember { mutableStateOf(TokenManager.nickname()) }
    var avatarUri by remember { mutableStateOf(TokenManager.avatarUri()) }
    var statusMood by remember { mutableStateOf(TokenManager.statusMood()) }
    var signature by remember { mutableStateOf(TokenManager.signature()) }
    var gender by remember { mutableStateOf(TokenManager.gender()) }
    var birthday by remember { mutableStateOf(TokenManager.birthday()) }
    var heightCm by remember { mutableStateOf(TokenManager.heightCm()) }
    var weightKg by remember { mutableStateOf(TokenManager.weightKg()) }

    LaunchedEffect(liveWeightFlow) {
        if (liveWeightFlow.isNotBlank() && liveWeightFlow != weightKg) {
            weightKg = liveWeightFlow
        }
    }

    // 二级子页面导航与主屏轻量弹层状态
    var activeSubPage by remember { mutableStateOf<String?>(null) }
    var showAvatarModal by remember { mutableStateOf(false) }
    var showMoodPopup by remember { mutableStateOf(false) }
    var showQrCardDialog by remember { mutableStateOf(false) }

    // 相机拍照临时 URI
    var pendingCameraUri by remember { mutableStateOf<Uri?>(null) }

    // 处理新选中/新拍摄头像：持久化至应用私有目录防权限过期 + 同步上传后端
    fun applyCustomAvatarUri(sourceUri: Uri) {
        scope.launch {
            val savedLocalUri = persistAvatarToInternalFiles(context, sourceUri) ?: sourceUri.toString()
            TokenManager.setAvatarCustomUri(savedLocalUri)
            avatarUri = savedLocalUri
            runCatching { repo.uploadUriMedia(context, sourceUri, "avatar") }
            BaizeToast.show("个人头像已更新")
        }
    }

    val photoPickerLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.PickVisualMedia()
    ) { uri ->
        if (uri != null) {
            applyCustomAvatarUri(uri)
        }
    }

    val cameraCaptureLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.TakePicture()
    ) { success ->
        val captured = pendingCameraUri
        if (success && captured != null) {
            applyCustomAvatarUri(captured)
        }
    }

    val cameraPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            val (_, tempUri) = MediaCaptureHelper.createTempMediaUri(context, "avatar_capture", "jpg")
            pendingCameraUri = tempUri
            cameraCaptureLauncher.launch(tempUri)
        } else {
            BaizeToast.show("未授予相机权限，可从相册选择图片")
        }
    }

    fun launchCameraForAvatar() {
        val granted = ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
        if (granted) {
            val (_, tempUri) = MediaCaptureHelper.createTempMediaUri(context, "avatar_capture", "jpg")
            pendingCameraUri = tempUri
            cameraCaptureLauncher.launch(tempUri)
        } else {
            cameraPermissionLauncher.launch(Manifest.permission.CAMERA)
        }
    }

    // 二级页系统返回拦截
    BackHandler(enabled = activeSubPage != null) {
        activeSubPage = null
    }

    // 进入页面时同步真后端与本地最新状态
    LaunchedEffect(Unit) {
        nickname = TokenManager.nickname()
        avatarUri = TokenManager.avatarUri()
        statusMood = TokenManager.statusMood()
        signature = TokenManager.signature()
        gender = TokenManager.gender()
        birthday = TokenManager.birthday()
        heightCm = TokenManager.heightCm()
        weightKg = TokenManager.weightKg()
        privacyConsent = LocalCacheStore.loadPrivacyConsent()

        diaries.clear()
        diaries.addAll(LocalCacheStore.loadDiaries())

        val freshCfg = repo.fetchUserConfig()
        config = freshCfg

        val freshDevs = repo.fetchDevices()
        devices.clear()
        devices.addAll(freshDevs)

        val freshMems = repo.fetchMemories()
        memories.clear()
        memories.addAll(freshMems)

        val freshRems = repo.fetchReminders()
        reminders.clear()
        reminders.addAll(freshRems)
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

    fun persistConfig(updated: UserConfigDto) {
        config = updated
        scope.launch { repo.saveUserConfig(updated) }
    }

    fun persistPrivacy(updated: PrivacyConsentDto) {
        privacyConsent = updated
        LocalCacheStore.savePrivacyConsent(updated)
    }

    Box(modifier = modifier.fillMaxSize()) {
        AnimatedContent(
            targetState = activeSubPage,
            transitionSpec = {
                if (targetState != null) {
                    (slideInHorizontally(tween(220)) { it / 4 } + fadeIn(tween(200))) togetherWith
                        (slideOutHorizontally(tween(180)) { -it / 8 } + fadeOut(tween(150)))
                } else {
                    (slideInHorizontally(tween(200)) { -it / 6 } + fadeIn(tween(180))) togetherWith
                        (slideOutHorizontally(tween(180)) { it / 4 } + fadeOut(tween(150)))
                }
            },
            label = "dongtian_subpage_nav",
            modifier = Modifier.fillMaxSize()
        ) { page ->
            when (page) {
                null -> DongtianMainHome(
                    nickname = nickname,
                    phone = TokenManager.phone(),
                    avatarUri = avatarUri,
                    statusMood = statusMood,
                    diaryCount = diaries.size,
                    memoryCount = memories.size,
                    pendingReminderCount = reminders.count { it.status !in setOf("completed", "acknowledged", "cancelled") },
                    primaryDevice = devices.firstOrNull { it.onlineStatus == "online" } ?: devices.firstOrNull(),
                    config = config,
                    privacyConsent = privacyConsent,
                    onClickAvatar = { showAvatarModal = true },
                    onClickMoodPill = { showMoodPopup = true },
                    onClickQrIcon = { showQrCardDialog = true },
                    onOpenProfilePage = { activeSubPage = DongtianSubPage.PROFILE },
                    onOpenPortraitReport = onOpenProfile,
                    onOpenDiary = onOpenDiary,
                    onOpenSubPage = { target -> activeSubPage = target }
                )

                DongtianSubPage.PROFILE -> PersonalProfileSubPage(
                    avatarUri = avatarUri,
                    nickname = nickname,
                    phone = TokenManager.phone(),
                    statusMood = statusMood,
                    signature = signature,
                    gender = gender,
                    birthday = birthday,
                    heightCm = heightCm,
                    weightKg = weightKg,
                    onOpenAvatarModal = { showAvatarModal = true },
                    onOpenMoodModal = { showMoodPopup = true },
                    onOpenQrModal = { showQrCardDialog = true },
                    onSaveProfile = { newNick, newSig, newGender, newBirth, newH, newW ->
                        TokenManager.updatePersonalProfile(
                            nickname = newNick,
                            signature = newSig,
                            gender = newGender,
                            birthday = newBirth,
                            heightCm = newH,
                            weightKg = newW
                        )
                        nickname = TokenManager.nickname()
                        signature = TokenManager.signature()
                        gender = TokenManager.gender()
                        birthday = TokenManager.birthday()
                        heightCm = TokenManager.heightCm()
                        weightKg = TokenManager.weightKg()
                        val wFloat = weightKg.toFloatOrNull()?.takeIf { it in 20f..250f }
                        if (wFloat != null) {
                            val curSnap = LocalCacheStore.loadWearableSnapshot()
                            val nextBmi = TokenManager.computedBmi() ?: curSnap.bmi
                            LocalCacheStore.saveWearableSnapshot(
                                curSnap.copy(weightKg = wFloat, bmi = nextBmi, updatedAt = "刚刚")
                            )
                        }
                        BaizeToast.show("已保存个人与健康基础档案")
                    },
                    onRetakeQuiz = onRetakeQuiz,
                    onBack = { activeSubPage = null }
                )

                DongtianSubPage.MEMORIES -> LongTermMemorySubPage(
                    memories = memories,
                    onCreateMemory = { type, content ->
                        scope.launch {
                            val updated = repo.createMemory(type, content)
                            memories.clear()
                            memories.addAll(updated)
                            BaizeToast.show("已添加至长期记忆库")
                        }
                    },
                    onEditMemory = { memId, newContent ->
                        scope.launch {
                            val updated = repo.updateMemory(memId, newContent)
                            memories.clear()
                            memories.addAll(updated)
                            BaizeToast.show("记忆内容已更新")
                        }
                    },
                    onDeleteMemory = { memId ->
                        scope.launch {
                            val updated = repo.deleteMemory(memId)
                            memories.clear()
                            memories.addAll(updated)
                            BaizeToast.show("已移除该条记忆")
                        }
                    },
                    onBack = { activeSubPage = null }
                )

                DongtianSubPage.REMINDERS -> RemindersSubPage(
                    reminders = reminders,
                    onCreateReminder = { isoTime, text ->
                        scope.launch {
                            val updated = repo.createReminder(isoTime, text, "strong")
                            reminders.clear()
                            reminders.addAll(updated)
                            BaizeToast.show("已新建定时提醒")
                        }
                    },
                    onEditReminder = { remId, newIsoTime, newText ->
                        scope.launch {
                            val updated = repo.updateReminderTextAndTime(remId, newIsoTime, newText)
                            reminders.clear()
                            reminders.addAll(updated)
                            BaizeToast.show("提醒时间与内容已更新")
                        }
                    },
                    onToggleStatus = { remId, targetStatus ->
                        scope.launch {
                            val updated = repo.updateReminderStatus(remId, targetStatus)
                            reminders.clear()
                            reminders.addAll(updated)
                        }
                    },
                    onDeleteReminder = { remId ->
                        scope.launch {
                            val updated = repo.updateReminderStatus(remId, "cancelled")
                            reminders.clear()
                            reminders.addAll(updated)
                            BaizeToast.show("已删除提醒事项")
                        }
                    },
                    onBack = { activeSubPage = null }
                )

                DongtianSubPage.DEVICES -> DevicesAndCoOwnersSubPage(
                    devices = devices,
                    repo = repo,
                    config = config,
                    onNavigateToLingjingDevices = onNavigateToLingjingDevices,
                    onOpenBindWizard = onOpenBindWizard,
                    onOpenVoiceFaceSampleWizard = onOpenVoiceFaceSampleWizard,
                    onUnbindDevice = { devId ->
                        scope.launch {
                            val updated = repo.unbindDeskDevice(devId)
                            if (updated == null) {
                                BaizeToast.show("暂时无法解除绑定")
                                return@launch
                            }
                            devices.clear()
                            devices.addAll(updated)
                            BaizeToast.show("已解除设备绑定")
                        }
                    },
                    onBack = { activeSubPage = null }
                )

                DongtianSubPage.PERSONA_VOICE -> PersonaAndVoiceSubPage(
                    config = config,
                    repo = repo,
                    onPersistConfig = { persistConfig(it) },
                    onBack = { activeSubPage = null }
                )

                DongtianSubPage.SKIN_SOLAR -> SkinAndSolarSubPage(
                    config = config,
                    onPersistConfig = { updated ->
                        TokenManager.setChatBackgroundMode(updated.chatBackgroundMode)
                        persistConfig(updated)
                    },
                    onBack = { activeSubPage = null }
                )

                DongtianSubPage.TABOOS -> TaboosAndTopicsSubPage(
                    config = config,
                    pendingFoodSuggestions = pendingFoods,
                    onConfirmPendingFood = { item ->
                        val clean = item.substringBefore("（").trim()
                        val nextPending = pendingFoods.filterNot { it == item }
                        pendingFoods.clear()
                        pendingFoods.addAll(nextPending)
                        LocalCacheStore.savePendingFoodSuggestions(nextPending)
                        persistConfig(config.copy(ignoreFoods = (config.ignoreFoods + clean).distinct()))
                    },
                    onDismissPendingFood = { item ->
                        val nextPending = pendingFoods.filterNot { it == item }
                        pendingFoods.clear()
                        pendingFoods.addAll(nextPending)
                        LocalCacheStore.savePendingFoodSuggestions(nextPending)
                    },
                    onPersistConfig = { persistConfig(it) },
                    onBack = { activeSubPage = null }
                )

                DongtianSubPage.CARE_DND -> CareAndDndSubPage(
                    config = config,
                    onPersistConfig = { persistConfig(it) },
                    onBack = { activeSubPage = null }
                )

                DongtianSubPage.PRIVACY_COCARE -> PrivacyAndCoCareSubPage(
                    config = config,
                    privacyConsent = privacyConsent,
                    onPersistConfig = { persistConfig(it) },
                    onPersistPrivacy = { persistPrivacy(it) },
                    onBack = { activeSubPage = null }
                )

                DongtianSubPage.GENERAL -> GeneralSettingsSubPage(
                    onRetakeQuiz = {
                        activeSubPage = null
                        onRetakeQuiz()
                    },
                    onLogout = onLogout,
                    onBack = { activeSubPage = null }
                )
            }
        }

        // 弹窗 A：高清头像查看与更换弹窗（相册 / 相机 / 恢复默认头像）
        if (showAvatarModal) {
            AvatarPreviewAndChangeModal(
                avatarUri = avatarUri,
                onPickFromGallery = {
                    showAvatarModal = false
                    photoPickerLauncher.launch(
                        PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)
                    )
                },
                onTakePhoto = {
                    showAvatarModal = false
                    launchCameraForAvatar()
                },
                onRestoreDefault = {
                    TokenManager.setAvatarCustomUri(null)
                    avatarUri = null
                    BaizeToast.show("已恢复默认头像")
                },
                onDismiss = { showAvatarModal = false }
            )
        }

        // 弹窗 B：微信同款「+ 心境状态」快速气泡选择浮层
        if (showMoodPopup) {
            MoodStatusPickerModal(
                currentMood = statusMood,
                onSelectMood = { selected ->
                    TokenManager.setStatusMood(selected)
                    statusMood = selected
                    showMoodPopup = false
                },
                onDismiss = { showMoodPopup = false }
            )
        }

        // 弹窗 C：个人专属真实名片二维码大图展示
        if (showQrCardDialog) {
            PersonalQrCodeDialog(
                nickname = nickname,
                phone = TokenManager.phone(),
                signature = signature,
                avatarUri = avatarUri,
                onDismiss = { showQrCardDialog = false }
            )
        }
    }
}

// ============================================================================
// 一、【洞天】主页面（清透微信式个人名片 + 三组极简单行列表）
// ============================================================================
@Composable
private fun DongtianMainHome(
    nickname: String,
    phone: String,
    avatarUri: String?,
    statusMood: String,
    diaryCount: Int,
    memoryCount: Int,
    pendingReminderCount: Int,
    primaryDevice: DeviceDto?,
    config: UserConfigDto,
    privacyConsent: PrivacyConsentDto,
    onClickAvatar: () -> Unit,
    onClickMoodPill: () -> Unit,
    onClickQrIcon: () -> Unit,
    onOpenProfilePage: () -> Unit,
    onOpenPortraitReport: () -> Unit,
    onOpenDiary: () -> Unit,
    onOpenSubPage: (String) -> Unit
) {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .statusBarsPadding()
            .verticalScroll(rememberScrollState())
            .padding(start = 16.dp, end = 16.dp, top = 14.dp, bottom = 108.dp)
    ) {
        // 1. 顶部精致个人名片区（参考微信「我」顶部布局 + 新中式清透毛玻璃，去左上角冗余页名）
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 20.dp,
            contentPadding = PaddingValues(horizontal = 18.dp, vertical = 18.dp),
            onClick = onOpenProfilePage,
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth()
            ) {
                // 左侧 68dp 圆角矩形头像（独立点击打开头像查看与更换）
                UserAvatarThumb(
                    avatarUri = avatarUri,
                    size = 68.dp,
                    cornerRadius = 16.dp,
                    onClick = onClickAvatar
                )

                Spacer(Modifier.width(16.dp))

                // 中间昵称 + 灵契号 + 微信同款「+ 心境状态」胶囊
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = nickname,
                        color = BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 20.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = "账号：$phone",
                        color = BaizeColors.InkMuted,
                        fontSize = 12.5.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                    Spacer(Modifier.height(8.dp))
                    MoodStatusCapsule(
                        statusMood = statusMood,
                        onClick = onClickMoodPill
                    )
                }

                Spacer(Modifier.width(8.dp))

                // 右侧二维码小图标 + > 箭头
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .size(30.dp)
                            .clip(RoundedCornerShape(8.dp))
                            .clickable(
                                interactionSource = remember { MutableInteractionSource() },
                                indication = null,
                                onClick = onClickQrIcon
                            ),
                        contentAlignment = Alignment.Center
                    ) {
                        DongtianLinearIcon(
                            iconKey = "qrcode",
                            tint = BaizeColors.InkMuted,
                            modifier = Modifier.size(18.dp)
                        )
                    }
                    Icon(
                        imageVector = Icons.Default.ChevronRight,
                        contentDescription = "进入个人信息",
                        tint = BaizeColors.InkMuted,
                        modifier = Modifier.size(19.dp)
                    )
                }
            }
        }

        Spacer(Modifier.height(14.dp))

        // 2. 第一组：记录与心事档案（含识人卷画像与双风格健康周报入口）
        DongtianListGroupCard {
            DongtianSingleLineRow(
                iconKey = "persona",
                iconTint = Color(0xFF2B7A78),
                title = "白泽识人卷 · 健康周报",
                valueText = "画像与体征",
                onClick = onOpenPortraitReport
            )
            DongtianRowDivider()
            DongtianSingleLineRow(
                iconKey = "diary",
                iconTint = Color(0xFFB8833D),
                title = "随心手札与相册",
                valueText = "$diaryCount 篇",
                onClick = onOpenDiary
            )
            DongtianRowDivider()
            DongtianSingleLineRow(
                iconKey = "memory",
                iconTint = Color(0xFF476A82),
                title = "长期记忆",
                valueText = "$memoryCount 条",
                onClick = { onOpenSubPage(DongtianSubPage.MEMORIES) }
            )
            DongtianRowDivider()
            DongtianSingleLineRow(
                iconKey = "reminder",
                iconTint = Color(0xFF357C68),
                title = "定时提醒",
                valueText = "$pendingReminderCount 项",
                onClick = { onOpenSubPage(DongtianSubPage.REMINDERS) }
            )
        }

        Spacer(Modifier.height(12.dp))

        // 3. 第二组：白泽陪伴与界面外观
        val deviceShortStatus = remember(primaryDevice) {
            if (primaryDevice == null) {
                "未绑定"
            } else {
                val shortName = (primaryDevice.name ?: primaryDevice.deviceId)
                    .substringBefore("·")
                    .substringBefore("（")
                    .substringBefore("(")
                    .trim()
                    .take(4)
                    .ifBlank { "白泽" }
                val statePrefix = if (primaryDevice.onlineStatus == "online") "已连" else "离线"
                "$statePrefix · $shortName"
            }
        }
        val liveVoiceId by TokenManager.voiceIdFlow.collectAsState()
        val voiceShort = voiceShortLabel(resolveVoiceOption(liveVoiceId.ifBlank { TokenManager.voiceId() }).id)
        val personaSummary = "${shortPersonaName(config.personalityTone)} · $voiceShort"
        val liveBgMode by TokenManager.chatBgModeFlow.collectAsState()
        val skinSummary = if (liveBgMode == "subtle_watercolor") "柔雾水彩" else "纯净白底"

        DongtianListGroupCard {
            DongtianSingleLineRow(
                iconKey = "device",
                iconTint = Color(0xFF2E7D8F),
                title = "设备管理",
                valueText = deviceShortStatus,
                onClick = { onOpenSubPage(DongtianSubPage.DEVICES) }
            )
            DongtianRowDivider()
            DongtianSingleLineRow(
                iconKey = "persona",
                iconTint = Color(0xFF3E638C),
                title = "回复风格",
                valueText = personaSummary,
                onClick = { onOpenSubPage(DongtianSubPage.PERSONA_VOICE) }
            )
            DongtianRowDivider()
            DongtianSingleLineRow(
                iconKey = "skin",
                iconTint = Color(0xFF565A86),
                title = "界面外观",
                valueText = skinSummary,
                onClick = { onOpenSubPage(DongtianSubPage.SKIN_SOLAR) }
            )
        }

        Spacer(Modifier.height(12.dp))

        // 4. 第三组：饮食忌口、免打扰与通用设置
        val totalTaboos = config.ignoreFoods.size + config.sensitiveTopics.size
        val careSummary = "${careLevelShortLabel(config.careLevel)} · ${config.dndStart}-${config.dndEnd}"
        val privacySummary = if (config.visionPrivacy) "镜头已开" else "镜头已关"

        DongtianListGroupCard {
            DongtianSingleLineRow(
                iconKey = "taboo",
                iconTint = Color(0xFFB8833D),
                title = "饮食忌口",
                valueText = if (totalTaboos > 0) "$totalTaboos 项" else "未设置",
                onClick = { onOpenSubPage(DongtianSubPage.TABOOS) }
            )
            DongtianRowDivider()
            DongtianSingleLineRow(
                iconKey = "dnd",
                iconTint = Color(0xFF4A6392),
                title = "关怀与免打扰",
                valueText = careSummary,
                onClick = { onOpenSubPage(DongtianSubPage.CARE_DND) }
            )
            DongtianRowDivider()
            DongtianSingleLineRow(
                iconKey = "privacy",
                iconTint = Color(0xFF32796E),
                title = "隐私与权限",
                valueText = privacySummary,
                onClick = { onOpenSubPage(DongtianSubPage.PRIVACY_COCARE) }
            )
            DongtianRowDivider()
            DongtianSingleLineRow(
                iconKey = "general",
                iconTint = Color(0xFF4B657C),
                title = "通用设置",
                valueText = "协议与账号",
                onClick = { onOpenSubPage(DongtianSubPage.GENERAL) }
            )
        }

        Spacer(Modifier.height(22.dp))
        Text(
            text = "灵兽白泽 · 日常温暖陪伴",
            color = BaizeColors.InkMuted.copy(alpha = 0.78f),
            fontFamily = FontFamily.Serif,
            fontSize = 11.5.sp,
            letterSpacing = 0.14.em,
            textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth()
        )
    }
}

// ============================================================================
// 二、10 个完备清爽的二级子页面
// ============================================================================

/**
 * 子页 1：【个人信息与健康基础档案】
 */
@Composable
private fun PersonalProfileSubPage(
    avatarUri: String?,
    nickname: String,
    phone: String,
    statusMood: String,
    signature: String,
    gender: String,
    birthday: String,
    heightCm: String,
    weightKg: String,
    onOpenAvatarModal: () -> Unit,
    onOpenMoodModal: () -> Unit,
    onOpenQrModal: () -> Unit,
    onSaveProfile: (
        nickname: String,
        signature: String,
        gender: String,
        birthday: String,
        heightCm: String,
        weightKg: String
    ) -> Unit,
    onRetakeQuiz: () -> Unit,
    onBack: () -> Unit
) {
    var editNick by remember(nickname) { mutableStateOf(nickname) }
    var editSig by remember(signature) { mutableStateOf(signature) }
    var editGender by remember(gender) { mutableStateOf(gender) }
    var editBirth by remember(birthday) { mutableStateOf(birthday) }
    var editHeight by remember(heightCm) { mutableStateOf(heightCm) }
    var editWeight by remember(weightKg) { mutableStateOf(weightKg) }
    var showBirthdayPicker by remember { mutableStateOf(false) }

    val liveBmi = remember(editHeight, editWeight) {
        val h = editHeight.toFloatOrNull()?.takeIf { it in 60f..250f }
        val w = editWeight.toFloatOrNull()?.takeIf { it in 20f..250f }
        if (h != null && w != null) {
            val hm = h / 100f
            ((w / (hm * hm)) * 10f).toInt() / 10f
        } else null
    }

    val bmiRangeDesc = remember(liveBmi) {
        when {
            liveBmi == null -> "填写身高与体重后自动计算"
            liveBmi < 18.5f -> "偏清瘦 · 宜规律温补脾胃"
            liveBmi < 24.0f -> "体态匀称 · 处于标准区间"
            liveBmi < 28.0f -> "微丰盈 · 宜晚饭后散步舒展"
            else -> "体态偏重 · 宜循序运动与规律饮食"
        }
    }

    DongtianSubPageScaffold(
        title = "个人信息与健康档案",
        rightActionText = "保存",
        onRightAction = {
            onSaveProfile(editNick, editSig, editGender, editBirth, editHeight, editWeight)
        },
        onBack = onBack
    ) {
        // 1. 头像、状态与二维码名片卡
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 18.dp,
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 6.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(72.dp)
                    .clickable(onClick = onOpenAvatarModal)
            ) {
                Text("头像", fontSize = 15.sp, color = BaizeColors.InkPrimary, fontFamily = FontFamily.Serif)
                Spacer(Modifier.weight(1f))
                UserAvatarThumb(
                    avatarUri = avatarUri,
                    size = 52.dp,
                    cornerRadius = 12.dp,
                    onClick = onOpenAvatarModal
                )
                Spacer(Modifier.width(8.dp))
                Icon(Icons.Default.ChevronRight, contentDescription = null, tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
            }
            DongtianRowDivider(startIndent = 0.dp)
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(52.dp)
                    .clickable(onClick = onOpenMoodModal)
            ) {
                Text("心境状态", fontSize = 15.sp, color = BaizeColors.InkPrimary, fontFamily = FontFamily.Serif)
                Spacer(Modifier.weight(1f))
                MoodStatusCapsule(statusMood = statusMood, onClick = onOpenMoodModal)
                Spacer(Modifier.width(6.dp))
                Icon(Icons.Default.ChevronRight, contentDescription = null, tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
            }
            DongtianRowDivider(startIndent = 0.dp)
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(52.dp)
                    .clickable(onClick = onOpenQrModal)
            ) {
                Text("我的个人名片码", fontSize = 15.sp, color = BaizeColors.InkPrimary, fontFamily = FontFamily.Serif)
                Spacer(Modifier.weight(1f))
                Text("点击展开扫码", fontSize = 12.5.sp, color = BaizeColors.InkMuted)
                Spacer(Modifier.width(8.dp))
                DongtianLinearIcon("qrcode", tint = BaizeColors.AccentIcon, modifier = Modifier.size(17.dp))
                Spacer(Modifier.width(4.dp))
                Icon(Icons.Default.ChevronRight, contentDescription = null, tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
            }
        }

        Spacer(Modifier.height(14.dp))

        // 2. 个人基本资料卡
        SubSectionLabel("基础个人资料")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 18.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            InlineProfileEditField(
                label = "昵称",
                value = editNick,
                placeholder = "白泽如何称呼你",
                onValueChange = { editNick = it.take(16) }
            )
            Spacer(Modifier.height(10.dp))
            DongtianRowDivider(startIndent = 0.dp)
            Spacer(Modifier.height(10.dp))

            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("登录账号", fontSize = 14.sp, color = BaizeColors.InkMuted, modifier = Modifier.width(76.dp))
                Text(phone, fontSize = 14.sp, color = BaizeColors.InkPrimary)
                Spacer(Modifier.weight(1f))
                SmallStatusBadge(
                    text = "当前登录",
                    tint = BaizeColors.AccentText
                )
            }

            Spacer(Modifier.height(10.dp))
            DongtianRowDivider(startIndent = 0.dp)
            Spacer(Modifier.height(10.dp))

            InlineProfileEditField(
                label = "个性签名",
                value = editSig,
                placeholder = "写一句当下心境寄语",
                onValueChange = { editSig = it.take(40) }
            )

            Spacer(Modifier.height(12.dp))
            DongtianRowDivider(startIndent = 0.dp)
            Spacer(Modifier.height(12.dp))

            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("性别", fontSize = 14.sp, color = BaizeColors.InkMuted, modifier = Modifier.width(76.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf("女", "男", "保密").forEach { opt ->
                        val selected = editGender == opt
                        CompactSelectChip(
                            text = opt,
                            selected = selected,
                            onClick = { editGender = opt }
                        )
                    }
                }
            }

            Spacer(Modifier.height(12.dp))
            DongtianRowDivider(startIndent = 0.dp)
            Spacer(Modifier.height(12.dp))

            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { showBirthdayPicker = true }
            ) {
                Text("出生日期", fontSize = 14.sp, color = BaizeColors.InkMuted, modifier = Modifier.width(76.dp))
                Text(
                    text = editBirth.ifBlank { "点击选择出生年月日" },
                    fontSize = 14.sp,
                    color = BaizeColors.InkPrimary,
                    modifier = Modifier.weight(1f)
                )
                Text("选择", fontSize = 12.5.sp, color = BaizeColors.AccentText)
                Icon(Icons.Default.ChevronRight, contentDescription = null, tint = BaizeColors.InkMuted, modifier = Modifier.size(17.dp))
            }
        }

        Spacer(Modifier.height(14.dp))

        // 3. 健康基础数据
        SubSectionLabel("健康基础数据")
        FrostedJadeCard(
            style = GlassStyle.Jade,
            cornerRadius = 18.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text("身高 cm", fontSize = 12.sp, color = BaizeColors.InkMuted)
                    Spacer(Modifier.height(6.dp))
                    GlassInputBox(modifier = Modifier.fillMaxWidth().height(42.dp)) {
                        BasicTextField(
                            value = editHeight,
                            onValueChange = { raw -> editHeight = raw.filter { it.isDigit() || it == '.' }.take(5) },
                            singleLine = true,
                            cursorBrush = SolidColor(BaizeColors.TealAction),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                            textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold),
                            decorationBox = { innerTextField ->
                                Box(
                                    modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp),
                                    contentAlignment = Alignment.CenterStart
                                ) {
                                    if (editHeight.isEmpty()) {
                                        Text("如 168", fontSize = 13.5.sp, color = BaizeColors.InkMuted)
                                    }
                                    innerTextField()
                                }
                            },
                            modifier = Modifier.fillMaxSize()
                        )
                    }
                }
                Column(modifier = Modifier.weight(1f)) {
                    Text("体重 kg", fontSize = 12.sp, color = BaizeColors.InkMuted)
                    Spacer(Modifier.height(6.dp))
                    GlassInputBox(modifier = Modifier.fillMaxWidth().height(42.dp)) {
                        BasicTextField(
                            value = editWeight,
                            onValueChange = { raw -> editWeight = raw.filter { it.isDigit() || it == '.' }.take(5) },
                            singleLine = true,
                            cursorBrush = SolidColor(BaizeColors.TealAction),
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                            textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 15.sp, fontWeight = FontWeight.SemiBold),
                            decorationBox = { innerTextField ->
                                Box(
                                    modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp),
                                    contentAlignment = Alignment.CenterStart
                                ) {
                                    if (editWeight.isEmpty()) {
                                        Text("如 58.0", fontSize = 13.5.sp, color = BaizeColors.InkMuted)
                                    }
                                    innerTextField()
                                }
                            },
                            modifier = Modifier.fillMaxSize()
                        )
                    }
                }
            }

            Spacer(Modifier.height(12.dp))
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .baizeGlass(style = GlassStyle.Default, cornerRadius = 12.dp)
                    .padding(horizontal = 14.dp, vertical = 10.dp)
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text("身体质量指数 BMI", fontSize = 12.sp, color = BaizeColors.InkMuted)
                    Spacer(Modifier.height(2.dp))
                    Text(bmiRangeDesc, fontSize = 12.sp, color = BaizeColors.InkSecondary)
                }
                Text(
                    text = liveBmi?.toString() ?: "--",
                    fontSize = 22.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = BaizeColors.AccentText,
                    fontFamily = FontFamily.Serif
                )
            }

            Spacer(Modifier.height(14.dp))
            Button(
                onClick = { onSaveProfile(editNick, editSig, editGender, editBirth, editHeight, editWeight) },
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(containerColor = BaizeColors.TealAction, contentColor = Color.White),
                modifier = Modifier.fillMaxWidth().height(44.dp)
            ) {
                Text("保存个人与健康档案", fontFamily = FontFamily.Serif, fontSize = 14.sp)
            }
        }

        Spacer(Modifier.height(14.dp))

        // 4. 重测初见问卷入口
        FrostedJadeCard(
            style = GlassStyle.Teal,
            cornerRadius = 18.dp,
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 14.dp),
            onClick = onRetakeQuiz,
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "重测初见问卷",
                        fontSize = 15.sp,
                        fontFamily = FontFamily.Serif,
                        fontWeight = FontWeight.SemiBold,
                        color = BaizeColors.AccentText
                    )
                    Spacer(Modifier.height(3.dp))
                    Text(
                        text = "重新更新个人状态与陪伴偏好",
                        fontSize = 12.sp,
                        color = BaizeColors.InkSecondary
                    )
                }
                Icon(Icons.Default.ChevronRight, contentDescription = null, tint = BaizeColors.AccentText)
            }
        }
    }

    if (showBirthdayPicker) {
        BirthdayPickerModal(
            initialDate = editBirth,
            onConfirm = { picked ->
                editBirth = picked
                showBirthdayPicker = false
            },
            onDismiss = { showBirthdayPicker = false }
        )
    }
}

/**
 * 子页 2：【长期记忆管理（M03）】
 */
@Composable
private fun LongTermMemorySubPage(
    memories: List<MemoryDto>,
    onCreateMemory: (type: String, content: String) -> Unit,
    onEditMemory: (memoryId: String, newContent: String) -> Unit,
    onDeleteMemory: (memoryId: String) -> Unit,
    onBack: () -> Unit
) {
    val filterOptions = remember {
        listOf(
            "all" to "全部",
            "ongoing_goal" to "持续目标",
            "ongoing_stress" to "持续压力",
            "explicit_preference" to "明确偏好",
            "repeated_event" to "反复事件"
        )
    }
    var selectedFilter by remember { mutableStateOf("all") }
    var showCreateModal by remember { mutableStateOf(false) }
    var editingMemory by remember { mutableStateOf<MemoryDto?>(null) }
    var editingText by remember { mutableStateOf("") }

    val filteredList = remember(memories.toList(), selectedFilter) {
        if (selectedFilter == "all") memories.toList()
        else memories.filter { it.type == selectedFilter }
    }

    DongtianSubPageScaffold(
        title = "长期记忆",
        rightActionText = "+ 新增",
        onRightAction = { showCreateModal = true },
        onBack = onBack
    ) {
        // 单行胶囊筛选
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier
                .fillMaxWidth()
                .horizontalScroll(rememberScrollState())
        ) {
            filterOptions.forEach { (key, label) ->
                CompactSelectChip(
                    text = label,
                    selected = selectedFilter == key,
                    onClick = { selectedFilter = key }
                )
            }
        }

        Spacer(Modifier.height(14.dp))

        if (filteredList.isEmpty()) {
            FrostedJadeCard(
                style = GlassStyle.Default,
                cornerRadius = 18.dp,
                contentPadding = PaddingValues(24.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(
                    text = "暂无记录，点击右上角新增",
                    fontSize = 13.5.sp,
                    color = BaizeColors.InkMuted,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth()
                )
            }
        } else {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                filteredList.forEach { mem ->
                    val (typeLabel, badgeColor) = memoryTypeMeta(mem.type)
                    FrostedJadeCard(
                        style = GlassStyle.Default,
                        cornerRadius = 16.dp,
                        contentPadding = PaddingValues(15.dp),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            SmallStatusBadge(text = typeLabel, tint = badgeColor)
                            Spacer(Modifier.width(8.dp))
                            Text(
                                text = mem.createdAt.take(10),
                                fontSize = 11.5.sp,
                                color = BaizeColors.InkMuted,
                                modifier = Modifier.weight(1f)
                            )
                            IconButton(
                                onClick = {
                                    editingMemory = mem
                                    editingText = mem.content
                                },
                                modifier = Modifier.size(30.dp)
                            ) {
                                Icon(Icons.Default.Edit, contentDescription = "编辑", tint = BaizeColors.AccentIcon, modifier = Modifier.size(16.dp))
                            }
                            IconButton(
                                onClick = { onDeleteMemory(mem.id) },
                                modifier = Modifier.size(30.dp)
                            ) {
                                Icon(Icons.Default.DeleteOutline, contentDescription = "删除", tint = BaizeColors.InkMuted, modifier = Modifier.size(17.dp))
                            }
                        }
                        Spacer(Modifier.height(6.dp))
                        Text(
                            text = mem.content,
                            fontSize = 14.sp,
                            lineHeight = 22.sp,
                            color = BaizeColors.InkPrimary
                        )
                    }
                }
            }
        }
    }

    // 新增长期记忆弹窗
    if (showCreateModal) {
        var newType by remember { mutableStateOf("explicit_preference") }
        var newContent by remember { mutableStateOf("") }
        SettingsModalShell(
            title = "新增长期记忆",
            confirmText = "保存记忆",
            onConfirm = {
                if (newContent.isNotBlank()) {
                    onCreateMemory(newType, newContent.trim())
                    showCreateModal = false
                } else {
                    BaizeToast.show("请输入记忆内容")
                }
            },
            onDismiss = { showCreateModal = false }
        ) {
            Text("选择记忆分类", fontSize = 12.sp, color = BaizeColors.InkMuted)
            Spacer(Modifier.height(8.dp))
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                listOf(
                    "ongoing_goal" to "持续目标",
                    "ongoing_stress" to "持续压力",
                    "explicit_preference" to "明确偏好",
                    "repeated_event" to "反复事件"
                ).forEach { (k, label) ->
                    CompactSelectChip(
                        text = label,
                        selected = newType == k,
                        onClick = { newType = k }
                    )
                }
            }
            Spacer(Modifier.height(12.dp))
            GlassInputBox(modifier = Modifier.fillMaxWidth().heightIn(min = 88.dp)) {
                Box(modifier = Modifier.fillMaxWidth().padding(12.dp)) {
                    if (newContent.isEmpty()) {
                        Text(
                            "例如：每天晚上十一点前放下手机早睡；焦虑时喜欢先听羽调古琴……",
                            fontSize = 13.sp,
                            color = BaizeColors.InkMuted
                        )
                    }
                    BasicTextField(
                        value = newContent,
                        onValueChange = { newContent = it },
                        textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 14.sp, lineHeight = 21.sp),
                        modifier = Modifier.fillMaxWidth()
                    )
                }
            }
        }
    }

    // 编辑长期记忆弹窗
    editingMemory?.let { target ->
        SettingsModalShell(
            title = "编辑长期记忆",
            confirmText = "保存修改",
            onConfirm = {
                if (editingText.isNotBlank()) {
                    onEditMemory(target.id, editingText.trim())
                }
                editingMemory = null
            },
            onDismiss = { editingMemory = null }
        ) {
            GlassInputBox(modifier = Modifier.fillMaxWidth().heightIn(min = 92.dp)) {
                BasicTextField(
                    value = editingText,
                    onValueChange = { editingText = it },
                    textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 14.sp, lineHeight = 22.sp),
                    modifier = Modifier.fillMaxWidth().padding(12.dp)
                )
            }
        }
    }
}

/**
 * 子页 3：【约定提醒待办匣（3.5.2）】
 */
@Composable
private fun RemindersSubPage(
    reminders: List<ReminderDto>,
    onCreateReminder: (isoTime: String, text: String) -> Unit,
    onEditReminder: (reminderId: String, newIsoTime: String, newText: String) -> Unit,
    onToggleStatus: (reminderId: String, targetStatus: String) -> Unit,
    onDeleteReminder: (reminderId: String) -> Unit,
    onBack: () -> Unit
) {
    var tab by remember { mutableStateOf("pending") } // pending | history
    var showCreateOrEdit by remember { mutableStateOf(false) }
    var editingTarget by remember { mutableStateOf<ReminderDto?>(null) }

    val pendingItems = remember(reminders.toList()) {
        reminders.filter { it.status == "pending" }
    }
    val historyItems = remember(reminders.toList()) {
        reminders.filter { it.status != "pending" }
    }
    val currentItems = if (tab == "pending") pendingItems else historyItems

    DongtianSubPageScaffold(
        title = "定时提醒",
        rightActionText = "+ 新建",
        onRightAction = {
            editingTarget = null
            showCreateOrEdit = true
        },
        onBack = onBack
    ) {
        // 顶部双栏胶囊切换
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            CompactSelectChip(
                text = "待提醒 ${pendingItems.size}",
                selected = tab == "pending",
                modifier = Modifier.weight(1f),
                onClick = { tab = "pending" }
            )
            CompactSelectChip(
                text = "历史记录 ${historyItems.size}",
                selected = tab == "history",
                modifier = Modifier.weight(1f),
                onClick = { tab = "history" }
            )
        }

        Spacer(Modifier.height(12.dp))

        if (currentItems.isEmpty()) {
            FrostedJadeCard(
                style = GlassStyle.Default,
                cornerRadius = 18.dp,
                contentPadding = PaddingValues(22.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Text(
                    text = if (tab == "pending") {
                        "暂无待提醒事项，点击右上角新建"
                    } else {
                        "暂无历史提醒记录"
                    },
                    fontSize = 13.sp,
                    color = BaizeColors.InkMuted,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth()
                )
            }
        } else {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                currentItems.forEach { rem ->
                    val isDone = rem.status in setOf("completed", "acknowledged")
                    val isTimeoutPushed = rem.status == "timeout_pushed_app"
                    val sourceBadge = when {
                        rem.type == "surprise" -> "AI 关怀生成" to BaizeColors.ShiQing
                        rem.id == "rem-1" || rem.text.contains("语音") || rem.text.contains("口头") -> "口头约定" to BaizeColors.AccentIcon
                        else -> "手动新建" to BaizeColors.AccentText
                    }

                    FrostedJadeCard(
                        style = GlassStyle.Default,
                        cornerRadius = 16.dp,
                        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 12.dp),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Checkbox(
                                checked = isDone,
                                onCheckedChange = { checked ->
                                    onToggleStatus(rem.id, if (checked) "acknowledged" else "pending")
                                },
                                colors = CheckboxDefaults.colors(checkedColor = BaizeColors.TealAction)
                            )
                            Column(modifier = Modifier.weight(1f)) {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                                ) {
                                    SmallStatusBadge(text = sourceBadge.first, tint = sourceBadge.second)
                                    if (isTimeoutPushed) {
                                        SmallStatusBadge(text = "超时转推手机", tint = Color(0xFFB8833D))
                                    }
                                    Text(
                                        text = formatReminderTime(rem.triggerTime),
                                        fontSize = 12.sp,
                                        color = BaizeColors.AccentText,
                                        fontWeight = FontWeight.SemiBold
                                    )
                                }
                                Spacer(Modifier.height(4.dp))
                                Text(
                                    text = rem.text,
                                    fontSize = 14.sp,
                                    color = if (isDone) BaizeColors.InkMuted else BaizeColors.InkPrimary,
                                    lineHeight = 20.sp
                                )
                            }
                            IconButton(
                                onClick = {
                                    editingTarget = rem
                                    showCreateOrEdit = true
                                },
                                modifier = Modifier.size(32.dp)
                            ) {
                                Icon(Icons.Default.Edit, contentDescription = "编辑", tint = BaizeColors.AccentIcon, modifier = Modifier.size(16.dp))
                            }
                            IconButton(
                                onClick = { onDeleteReminder(rem.id) },
                                modifier = Modifier.size(32.dp)
                            ) {
                                Icon(Icons.Default.DeleteOutline, contentDescription = "删除", tint = BaizeColors.InkMuted, modifier = Modifier.size(17.dp))
                            }
                        }
                    }
                }
            }
        }

        Spacer(Modifier.height(14.dp))
        Text(
            text = "重要提醒不受夜间免打扰限制，桌搭未响应时将自动推送至手机。",
            fontSize = 11.5.sp,
            color = BaizeColors.InkMuted,
            lineHeight = 18.sp
        )
    }

    if (showCreateOrEdit) {
        ReminderEditorModal(
            initialReminder = editingTarget,
            onSave = { isoTime, text ->
                val target = editingTarget
                if (target == null) {
                    onCreateReminder(isoTime, text)
                } else {
                    onEditReminder(target.id, isoTime, text)
                }
                showCreateOrEdit = false
                editingTarget = null
            },
            onDismiss = {
                showCreateOrEdit = false
                editingTarget = null
            }
        )
    }
}

/**
 * 子页 4：【结契设备与多主人管理（3.5.1）】
 */
@Composable
private fun DevicesAndCoOwnersSubPage(
    devices: List<DeviceDto>,
    repo: ConversationRepository,
    config: UserConfigDto,
    onNavigateToLingjingDevices: () -> Unit,
    onOpenBindWizard: () -> Unit,
    onOpenVoiceFaceSampleWizard: () -> Unit,
    onUnbindDevice: (String) -> Unit,
    onBack: () -> Unit
) {
    var devicePendingUnbind by remember { mutableStateOf<DeviceDto?>(null) }

    DongtianSubPageScaffold(
        title = "设备与成员管理",
        rightActionText = "+ 添加",
        onRightAction = onOpenBindWizard,
        onBack = onBack
    ) {
        // 1. 当前设备卡片
        SubSectionLabel("已绑定设备")
        if (devices.isEmpty()) {
            FrostedJadeCard(
                style = GlassStyle.Default,
                cornerRadius = 18.dp,
                contentPadding = PaddingValues(20.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    BaizeAvatar2D(expression = "calm", modifier = Modifier.size(56.dp))
                    Spacer(Modifier.width(14.dp))
                    Column(modifier = Modifier.weight(1f)) {
                        Text("暂未添加白泽桌搭", fontSize = 16.sp, fontFamily = FontFamily.Serif, fontWeight = FontWeight.SemiBold, color = BaizeColors.InkPrimary)
                        Spacer(Modifier.height(4.dp))
                        Text("输入设备屏幕上的 6 位配对码即可完成连接", fontSize = 12.sp, color = BaizeColors.InkMuted)
                    }
                }
                Spacer(Modifier.height(14.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Button(
                        onClick = onOpenBindWizard,
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(containerColor = BaizeColors.TealAction, contentColor = Color.White),
                        modifier = Modifier.weight(1f).height(42.dp)
                    ) {
                        Text("添加新设备", fontFamily = FontFamily.Serif, fontSize = 13.5.sp)
                    }
                    OutlinedButton(
                        onClick = onNavigateToLingjingDevices,
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier.weight(1f).height(42.dp)
                    ) {
                        Text("前往灵境", fontFamily = FontFamily.Serif, fontSize = 13.5.sp, color = BaizeColors.AccentText)
                    }
                }
            }
        } else {
            devices.forEach { dev ->
                val isOnline = dev.onlineStatus == "online"
                FrostedJadeCard(
                    style = GlassStyle.Teal,
                    cornerRadius = 18.dp,
                    contentPadding = PaddingValues(16.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Box(
                            modifier = Modifier
                                .size(56.dp)
                                .clip(RoundedCornerShape(14.dp))
                                .background(Color(0x80FFFFFF)),
                            contentAlignment = Alignment.Center
                        ) {
                            BaizeAvatar2D(expression = "proud", modifier = Modifier.size(46.dp))
                        }
                        Spacer(Modifier.width(14.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = (dev.name ?: dev.deviceId).substringBefore("（").substringBefore("("),
                                fontSize = 16.sp,
                                fontFamily = FontFamily.Serif,
                                fontWeight = FontWeight.SemiBold,
                                color = BaizeColors.InkPrimary
                            )
                            Spacer(Modifier.height(4.dp))
                            Text(
                                text = listOfNotNull("编号 ${dev.deviceId}", dev.firmwareVersion?.takeIf { it.isNotBlank() }?.let { "固件 $it" }).joinToString(" · "),
                                fontSize = 12.sp,
                                color = BaizeColors.InkMuted
                            )
                        }
                        SmallStatusBadge(
                            text = if (isOnline) "● 在线" else "○ 离线",
                            tint = if (isOnline) Color(0xFF2E8B6E) else BaizeColors.InkMuted
                        )
                    }

                    Spacer(Modifier.height(14.dp))
                    DongtianRowDivider(startIndent = 0.dp)
                    Spacer(Modifier.height(12.dp))

                    Row(
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Button(
                            onClick = onNavigateToLingjingDevices,
                            shape = RoundedCornerShape(11.dp),
                            colors = ButtonDefaults.buttonColors(containerColor = BaizeColors.TealAction, contentColor = Color.White),
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 0.dp),
                            modifier = Modifier.weight(1f).height(40.dp)
                        ) {
                            Text("前往灵境控制", fontFamily = FontFamily.Serif, fontSize = 13.sp)
                        }
                        CompactActionPill(text = "添加设备", onClick = onOpenBindWizard)
                        CompactActionPill(
                            text = "解除绑定",
                            textColor = BaizeColors.InkSecondary,
                            onClick = { devicePendingUnbind = dev }
                        )
                    }
                    DeviceMembers(repo, dev.deviceId, isOnline)
                }
                Spacer(Modifier.height(10.dp))
            }
        }

        Spacer(Modifier.height(8.dp))

        Spacer(Modifier.height(14.dp))

        // 3. 声纹与面容识别样本
        SubSectionLabel("声纹与面容识别样本")
        FrostedJadeCard(
            style = GlassStyle.Jade,
            cornerRadius = 18.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                SampleStatusTile(
                    title = "声纹识别样本",
                    status = if (!config.voiceprintSampleUri.isNullOrBlank()) "已录入" else "未录入",
                    modifier = Modifier.weight(1f)
                )
                SampleStatusTile(
                    title = "面容识别照片",
                    status = if (!config.faceSampleUri.isNullOrBlank()) "已录入" else "未录入",
                    modifier = Modifier.weight(1f)
                )
            }
            Spacer(Modifier.height(12.dp))
            Text(
                text = "用于桌搭识别你的声音与面容，其他人对话时将自动隐藏你的个人记录。",
                fontSize = 12.sp,
                color = BaizeColors.InkSecondary,
                lineHeight = 18.sp
            )
            Spacer(Modifier.height(12.dp))
            Button(
                onClick = onOpenVoiceFaceSampleWizard,
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(containerColor = BaizeColors.TealAction, contentColor = Color.White),
                modifier = Modifier.fillMaxWidth().height(44.dp)
            ) {
                Text("更新声纹与面容样本", fontFamily = FontFamily.Serif, fontSize = 14.sp)
            }
        }
    }

    // 解除设备绑定二次确认弹窗
    devicePendingUnbind?.let { targetDev ->
        ConfirmActionModal(
            title = "解除设备绑定",
            message = "确认解除与「${(targetDev.name ?: targetDev.deviceId).substringBefore("（").substringBefore("(")}」的绑定吗？\n解绑后历史星辰与记忆仍安全保留在你的账号中。",
            confirmText = "确认解绑",
            isDanger = true,
            onConfirm = {
                onUnbindDevice(targetDev.deviceId)
                devicePendingUnbind = null
            },
            onDismiss = { devicePendingUnbind = null }
        )
    }
}

/**
 * 子页 5：【回复风格与陪伴音色（严格对齐后端 user_configs.personality_tone / empathy_ratio / wake_word / voice_id）】
 */
@Composable
private fun PersonaAndVoiceSubPage(
    config: UserConfigDto,
    @Suppress("UNUSED_PARAMETER") repo: ConversationRepository,
    onPersistConfig: (UserConfigDto) -> Unit,
    onBack: () -> Unit
) {
    val context = LocalContext.current
    var sliderRatio by remember(config.empathyRatio) { mutableFloatStateOf(config.empathyRatio.toFloat()) }
    var wakeWordInput by remember(config.wakeWord) { mutableStateOf(config.wakeWord) }

    val ttsEnabled by TokenManager.ttsEnabledFlow.collectAsState()
    val liveVoiceId by TokenManager.voiceIdFlow.collectAsState()
    val activeVoiceId = resolveVoiceOption(liveVoiceId.ifBlank { TokenManager.voiceId() }).id

    DisposableEffect(Unit) {
        onDispose {
            BaizeTtsManager.stop()
        }
    }

    val normalizedTone = if (config.personalityTone == "tcm_guofeng") "tcm_guofeng" else "normal"

    DongtianSubPageScaffold(
        title = "回复风格",
        onBack = onBack
    ) {
        SubSectionLabel("白泽陪伴音色（萝莉 / 正太）")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 18.dp,
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 10.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            JadeSwitchRow(
                title = "回复自动语音播报",
                subtitle = "开启后白泽陪伴回复将以所选萝莉或正太音色实时朗读",
                checked = ttsEnabled,
                onCheckedChange = { enabled ->
                    TokenManager.setTtsEnabled(enabled)
                    if (!enabled) {
                        BaizeTtsManager.stop()
                    }
                }
            )

            DongtianRowDivider(startIndent = 0.dp)
            Spacer(Modifier.height(10.dp))

            val isSpeaking by BaizeTtsManager.isSpeaking.collectAsState()
            val speakingId by BaizeTtsManager.speakingMessageId.collectAsState()

            Column(verticalArrangement = Arrangement.spacedBy(9.dp)) {
                BAIZE_VOICE_OPTIONS.forEachIndexed { idx, opt ->
                    val (voiceTitle, tagLabel, voiceDesc) = voiceDisplayMeta(idx, opt.id)
                    val isSelected = activeVoiceId == opt.id
                    val isAuditioningThis = isSpeaking && speakingId == "audition_${opt.id}"
                    val tagTint = if (tagLabel == "萝莉") Color(0xFFB85C7E) else Color(0xFF2E7D8F)
                    val itemShape = RoundedCornerShape(14.dp)

                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(itemShape)
                            .background(if (isSelected) Color(0x222E7D8F) else Color(0x88F8FAFC))
                            .border(
                                width = 1.dp,
                                color = if (isSelected) BaizeColors.TealAction.copy(alpha = 0.52f) else Color(0x26CBD5E1),
                                shape = itemShape
                            )
                            .clickable {
                                TokenManager.setVoiceId(opt.id)
                                val updated = config.copy(voiceId = opt.id)
                                onPersistConfig(updated)
                                BaizeToast.show("已切换音色「$voiceTitle」")
                            }
                            .padding(horizontal = 13.dp, vertical = 11.dp)
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(7.dp)
                            ) {
                                Text(
                                    text = voiceTitle,
                                    fontSize = 14.5.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = BaizeColors.InkPrimary,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                                SmallStatusBadge(text = tagLabel, tint = tagTint)
                            }
                            Spacer(Modifier.height(3.dp))
                            Text(
                                text = voiceDesc,
                                fontSize = 11.5.sp,
                                color = BaizeColors.InkSecondary,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }

                        Spacer(Modifier.width(8.dp))

                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(4.dp),
                            modifier = Modifier
                                .clip(RoundedCornerShape(999.dp))
                                .background(if (isAuditioningThis) BaizeColors.TealAction else Color(0xEBFFFFFF))
                                .border(0.8.dp, BaizeColors.TealAction.copy(alpha = 0.30f), RoundedCornerShape(999.dp))
                                .clickable {
                                    if (isAuditioningThis) {
                                        BaizeTtsManager.stop()
                                    } else {
                                        BaizeTtsManager.audition(context, opt.id)
                                    }
                                }
                                .padding(horizontal = 10.dp, vertical = 5.dp)
                        ) {
                            Icon(
                                imageVector = if (isAuditioningThis) Icons.Default.Close else Icons.Default.VolumeUp,
                                contentDescription = "试听$voiceTitle",
                                tint = if (isAuditioningThis) Color.White else BaizeColors.TealAction,
                                modifier = Modifier.size(14.dp)
                            )
                            Text(
                                text = if (isAuditioningThis) "停止" else "试听",
                                fontSize = 11.5.sp,
                                fontWeight = FontWeight.SemiBold,
                                color = if (isAuditioningThis) Color.White else BaizeColors.TealAction,
                                maxLines = 1
                            )
                        }

                        Spacer(Modifier.width(8.dp))

                        RadioIndicatorDot(selected = isSelected)
                    }
                }
            }
            Spacer(Modifier.height(6.dp))
        }

        Spacer(Modifier.height(18.dp))

        SubSectionLabel("对话语气")
        val personas = remember {
            listOf(
                Triple("normal", "正常回复", "自然平和的现代日常交流，简洁清晰"),
                Triple("tcm_guofeng", "中医古风回复", "融入节气草木意象的温雅古风交流")
            )
        }
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            personas.forEach { (id, title, desc) ->
                val selected = normalizedTone == id
                FrostedJadeCard(
                    style = if (selected) GlassStyle.Teal else GlassStyle.Default,
                    cornerRadius = 16.dp,
                    contentPadding = PaddingValues(horizontal = 16.dp, vertical = 14.dp),
                    onClick = { onPersistConfig(config.copy(personalityTone = id)) },
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(title, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = BaizeColors.InkPrimary)
                            Spacer(Modifier.height(3.dp))
                            Text(desc, fontSize = 12.sp, color = BaizeColors.InkSecondary)
                        }
                        RadioIndicatorDot(selected = selected)
                    }
                }
            }
        }

        Spacer(Modifier.height(18.dp))

        SubSectionLabel("倾听与建议倾向")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            val curRatio = sliderRatio.roundToInt()
            Row(
                horizontalArrangement = Arrangement.SpaceBetween,
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("倾听安慰 $curRatio%", fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = BaizeColors.AccentText)
                Text("行动建议 ${100 - curRatio}%", fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = BaizeColors.InkSecondary)
            }
            Slider(
                value = sliderRatio,
                onValueChange = { sliderRatio = it },
                onValueChangeFinished = {
                    onPersistConfig(config.copy(empathyRatio = sliderRatio.roundToInt()))
                },
                valueRange = 0f..100f,
                colors = SliderDefaults.colors(
                    thumbColor = BaizeColors.TealAction,
                    activeTrackColor = BaizeColors.TealAction,
                    inactiveTrackColor = Color(0xFFE2E8F0)
                )
            )
            val previewQuote = remember(curRatio, normalizedTone) {
                if (normalizedTone == "tcm_guofeng") {
                    if (curRatio >= 55) "「今日奔忙辛苦，且放宽心绪歇息片刻，有我在旁静听。」"
                    else "「心绪微绷之时，不妨温饮陈皮水，轻揉双腕神门穴两分钟以舒神。」"
                } else {
                    if (curRatio >= 55) "「听得出来今天挺不容易的，先松一口气，我陪你慢慢聊。」"
                    else "「我们先做三次慢呼吸稳住节奏，再挑出今晚最轻松的一件小事收尾。」"
                }
            }
            Text(
                text = previewQuote,
                fontSize = 12.5.sp,
                lineHeight = 19.sp,
                color = BaizeColors.InkSecondary
            )
        }

        Spacer(Modifier.height(18.dp))

        SubSectionLabel("桌搭唤醒词")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                GlassInputBox(modifier = Modifier.weight(1f).height(42.dp)) {
                    BasicTextField(
                        value = wakeWordInput,
                        onValueChange = { wakeWordInput = it.take(10) },
                        singleLine = true,
                        cursorBrush = SolidColor(BaizeColors.TealAction),
                        textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 14.sp),
                        decorationBox = { innerTextField ->
                            Box(
                                modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp),
                                contentAlignment = Alignment.CenterStart
                            ) {
                                if (wakeWordInput.isEmpty()) {
                                    Text("输入唤醒词，如：白泽白泽", fontSize = 13.sp, color = BaizeColors.InkMuted)
                                }
                                innerTextField()
                            }
                        },
                        modifier = Modifier.fillMaxSize()
                    )
                }
                CompactActionPill(
                    text = "保存",
                    onClick = {
                        val safe = wakeWordInput.trim().ifBlank { "白泽白泽" }
                        wakeWordInput = safe
                        onPersistConfig(config.copy(wakeWord = safe))
                        BaizeToast.show("已保存唤醒词「$safe」")
                    }
                )
            }
        }
    }
}

/**
 * 子页 6：【界面外观（统一控制对话舱、手札、识人卷详情页与洞天全部二级页底色）】
 */
@Composable
private fun SkinAndSolarSubPage(
    config: UserConfigDto,
    onPersistConfig: (UserConfigDto) -> Unit,
    onBack: () -> Unit
) {
    val todayTerm = remember { SolarTermCalculator.computeToday() }
    val liveBgMode by TokenManager.chatBgModeFlow.collectAsState()

    DongtianSubPageScaffold(
        title = "界面外观",
        onBack = onBack
    ) {
        SubSectionLabel("全局页面底色")
        Row(
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            listOf(
                Triple("pure_white", "纯净白底", "对话舱、手札、识人卷与洞天详情页统一纯白极简底色"),
                Triple("subtle_watercolor", "柔雾水彩", "对话舱与所有二级页面统一铺设淡雅柔雾水彩底色")
            ).forEach { (mode, title, desc) ->
                val selected = liveBgMode == mode
                FrostedJadeCard(
                    style = if (selected) GlassStyle.Teal else GlassStyle.Default,
                    cornerRadius = 16.dp,
                    contentPadding = PaddingValues(14.dp),
                    onClick = {
                        TokenManager.setChatBackgroundMode(mode)
                        onPersistConfig(config.copy(chatBackgroundMode = mode))
                    },
                    modifier = Modifier.weight(1f)
                ) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(62.dp)
                            .clip(RoundedCornerShape(12.dp))
                            .background(
                                if (mode == "pure_white") Color(0xFFFFFFFF)
                                else Color(0xFFE3F2F5)
                            ),
                        contentAlignment = Alignment.Center
                    ) {
                        Text(
                            text = if (mode == "pure_white") "Aa 纯净白底" else "Aa 柔雾水彩",
                            fontSize = 12.5.sp,
                            fontWeight = FontWeight.Medium,
                            color = BaizeColors.InkPrimary
                        )
                    }
                    Spacer(Modifier.height(10.dp))
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(title, fontSize = 14.5.sp, fontWeight = FontWeight.SemiBold, color = BaizeColors.InkPrimary, modifier = Modifier.weight(1f))
                        RadioIndicatorDot(selected = selected)
                    }
                    Spacer(Modifier.height(4.dp))
                    Text(desc, fontSize = 11.5.sp, color = BaizeColors.InkMuted, lineHeight = 16.sp)
                }
            }
        }

        Spacer(Modifier.height(18.dp))

        SubSectionLabel("桌搭小屏皮肤与音量联动")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Text("实体桌搭舞台皮肤", fontSize = 14.sp, fontWeight = FontWeight.Medium, color = BaizeColors.InkPrimary)
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                listOf(
                    "pixel_classic" to "经典像素",
                    "ink_wash" to "水墨丹青",
                    "chibi_cute" to "奶萌团子"
                ).forEach { (skinKey, skinLabel) ->
                    val isSel = config.skinId == skinKey
                    GuofengPillChip(
                        text = skinLabel,
                        style = if (isSel) GlassStyle.Teal else GlassStyle.Default,
                        textColor = if (isSel) BaizeColors.AccentText else BaizeColors.InkPrimary
                    ) {
                        onPersistConfig(config.copy(skinId = skinKey))
                        BaizeToast.show("已同步桌搭皮肤：$skinLabel")
                    }
                }
            }
            Spacer(Modifier.height(14.dp))
            DongtianRowDivider(startIndent = 0.dp)
            Spacer(Modifier.height(10.dp))
            var volSlider by remember(config.deviceVolume) { mutableFloatStateOf(config.deviceVolume.coerceIn(0, 100).toFloat()) }
            Text("桌搭扬声器音量：${volSlider.toInt()}%", fontSize = 13.5.sp, color = BaizeColors.InkSecondary)
            Slider(
                value = volSlider,
                onValueChange = { volSlider = it },
                onValueChangeFinished = {
                    onPersistConfig(config.copy(deviceVolume = volSlider.toInt()))
                    BaizeToast.show("已同步桌搭外放音量：${volSlider.toInt()}%")
                },
                valueRange = 0f..100f
            )
        }

        Spacer(Modifier.height(18.dp))

        SubSectionLabel("节气问候")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            JadeSwitchRow(
                title = "二十四节气自动问候",
                subtitle = "随当日节气切换首页问候语与起居提示",
                checked = config.solarTermAuto,
                onCheckedChange = { onPersistConfig(config.copy(solarTermAuto = it)) }
            )
            Spacer(Modifier.height(8.dp))
            DongtianRowDivider(startIndent = 0.dp)
            Spacer(Modifier.height(8.dp))
            Text(
                text = "${todayTerm.dateText} · ${todayTerm.solarTerm}",
                fontSize = 12.5.sp,
                fontWeight = FontWeight.SemiBold,
                color = BaizeColors.AccentText
            )
            Spacer(Modifier.height(2.dp))
            Text(
                text = todayTerm.healthTip,
                fontSize = 12.sp,
                color = BaizeColors.InkSecondary
            )
        }
    }
}

/**
 * 子页 7：【忌口与敏感雷区（3.5.3 ④）】
 */
@Composable
private fun TaboosAndTopicsSubPage(
    config: UserConfigDto,
    pendingFoodSuggestions: List<String>,
    onConfirmPendingFood: (String) -> Unit,
    onDismissPendingFood: (String) -> Unit,
    onPersistConfig: (UserConfigDto) -> Unit,
    onBack: () -> Unit
) {
    var foodInput by remember { mutableStateOf("") }
    var topicInput by remember { mutableStateOf("") }

    DongtianSubPageScaffold(
        title = "饮食忌口与偏好",
        onBack = onBack
    ) {
        Text(
            text = "白泽在推荐日常舒缓动作与聊天时，会自动避开以下饮食忌口与不愿提及的话题。",
            fontSize = 12.5.sp,
            color = BaizeColors.InkMuted,
            lineHeight = 19.sp
        )

        if (pendingFoodSuggestions.isNotEmpty()) {
            Spacer(Modifier.height(12.dp))
            FrostedJadeCard(
                style = GlassStyle.Teal,
                cornerRadius = 16.dp,
                contentPadding = PaddingValues(14.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Text("近期倾谈识别待确认忌口", fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, color = BaizeColors.AccentText)
                Spacer(Modifier.height(8.dp))
                pendingFoodSuggestions.forEach { item ->
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp)
                    ) {
                        Text(item.substringBefore("（").substringBefore("(").trim(), fontSize = 13.sp, color = BaizeColors.InkPrimary, modifier = Modifier.weight(1f))
                        CompactActionPill("加入忌口", onClick = { onConfirmPendingFood(item) })
                        Spacer(Modifier.width(6.dp))
                        IconButton(onClick = { onDismissPendingFood(item) }, modifier = Modifier.size(26.dp)) {
                            Icon(Icons.Default.Close, contentDescription = "忽略", tint = BaizeColors.InkMuted, modifier = Modifier.size(15.dp))
                        }
                    }
                }
            }
        }

        Spacer(Modifier.height(14.dp))

        // 1. 饮食忌口与过敏原
        SubSectionLabel("饮食忌口与过敏原 ${config.ignoreFoods.size}")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 18.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            if (config.ignoreFoods.isEmpty()) {
                Text("暂未设置饮食忌口", fontSize = 13.sp, color = BaizeColors.InkMuted)
            } else {
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    config.ignoreFoods.forEach { food ->
                        RemovableTagChip(
                            text = food,
                            style = GlassStyle.Pink,
                            onRemove = { onPersistConfig(config.copy(ignoreFoods = config.ignoreFoods - food)) }
                        )
                    }
                }
            }

            Spacer(Modifier.height(12.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                GlassInputBox(modifier = Modifier.weight(1f).height(42.dp)) {
                    BasicTextField(
                        value = foodInput,
                        onValueChange = { foodInput = it.take(16) },
                        singleLine = true,
                        cursorBrush = SolidColor(BaizeColors.TealAction),
                        textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 13.5.sp),
                        decorationBox = { innerTextField ->
                            Box(
                                modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp),
                                contentAlignment = Alignment.CenterStart
                            ) {
                                if (foodInput.isEmpty()) {
                                    Text(
                                        text = "输入忌口，如：乳糖不耐、海鲜过敏",
                                        fontSize = 12.5.sp,
                                        color = BaizeColors.InkMuted,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis
                                    )
                                }
                                innerTextField()
                            }
                        },
                        modifier = Modifier.fillMaxSize()
                    )
                }
                CompactActionPill(
                    text = "+ 添加",
                    onClick = {
                        val clean = foodInput.trim()
                        if (clean.isNotEmpty()) {
                            onPersistConfig(config.copy(ignoreFoods = (config.ignoreFoods + clean).distinct()))
                            foodInput = ""
                        }
                    }
                )
            }

            Spacer(Modifier.height(10.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf("乳糖不耐", "海鲜过敏", "抗拒苦味中药", "辛辣刺激", "睡前咖啡因")
                    .filter { it !in config.ignoreFoods }
                    .forEach { quick ->
                        QuickPresetChip("+ $quick") {
                            onPersistConfig(config.copy(ignoreFoods = (config.ignoreFoods + quick).distinct()))
                        }
                    }
            }
        }

        Spacer(Modifier.height(16.dp))

        // 2. 不愿提及的话题
        SubSectionLabel("不愿提及的话题 ${config.sensitiveTopics.size}")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 18.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            if (config.sensitiveTopics.isEmpty()) {
                Text("暂未设置回避话题", fontSize = 13.sp, color = BaizeColors.InkMuted)
            } else {
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    config.sensitiveTopics.forEach { topic ->
                        RemovableTagChip(
                            text = topic,
                            style = GlassStyle.Teal,
                            onRemove = { onPersistConfig(config.copy(sensitiveTopics = config.sensitiveTopics - topic)) }
                        )
                    }
                }
            }

            Spacer(Modifier.height(12.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                GlassInputBox(modifier = Modifier.weight(1f).height(42.dp)) {
                    BasicTextField(
                        value = topicInput,
                        onValueChange = { topicInput = it.take(16) },
                        singleLine = true,
                        cursorBrush = SolidColor(BaizeColors.TealAction),
                        textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 13.5.sp),
                        decorationBox = { innerTextField ->
                            Box(
                                modifier = Modifier.fillMaxSize().padding(horizontal = 12.dp),
                                contentAlignment = Alignment.CenterStart
                            ) {
                                if (topicInput.isEmpty()) {
                                    Text(
                                        text = "输入不想被提及的话题词",
                                        fontSize = 12.5.sp,
                                        color = BaizeColors.InkMuted,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis
                                    )
                                }
                                innerTextField()
                            }
                        },
                        modifier = Modifier.fillMaxSize()
                    )
                }
                CompactActionPill(
                    text = "+ 添加",
                    onClick = {
                        val clean = topicInput.trim()
                        if (clean.isNotEmpty()) {
                            onPersistConfig(config.copy(sensitiveTopics = (config.sensitiveTopics + clean).distinct()))
                            topicInput = ""
                        }
                    }
                )
            }

            Spacer(Modifier.height(10.dp))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                listOf("绩点排名对比", "催婚相亲", "外貌身材评判", "同辈秋招焦虑")
                    .filter { it !in config.sensitiveTopics }
                    .forEach { quick ->
                        QuickPresetChip("+ $quick") {
                            onPersistConfig(config.copy(sensitiveTopics = (config.sensitiveTopics + quick).distinct()))
                        }
                    }
            }
        }
    }
}

/**
 * 子页 8：【主动关怀与双重免打扰（3.5.3 ④）】
 */
@Composable
private fun CareAndDndSubPage(
    config: UserConfigDto,
    onPersistConfig: (UserConfigDto) -> Unit,
    onBack: () -> Unit
) {
    var pickingTarget by remember { mutableStateOf<String?>(null) } // "start" | "end"

    DongtianSubPageScaffold(
        title = "关怀与免打扰",
        onBack = onBack
    ) {
        // 1. 主动问候频率
        SubSectionLabel("主动问候频率")
        val levels = remember {
            listOf(
                Triple("off", "关闭", "完全静默，仅在你主动唤醒时回应"),
                Triple("quiet", "静谧", "极低频问候，仅在重要节点轻声提醒"),
                Triple("moderate", "适中", "推荐档位：重要提醒前后适度问候"),
                Triple("warm", "暖心", "结合早晚起居节律提供日常温情问候")
            )
        }
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            levels.forEach { (key, title, desc) ->
                val selected = config.careLevel == key
                FrostedJadeCard(
                    style = if (selected) GlassStyle.Teal else GlassStyle.Default,
                    cornerRadius = 15.dp,
                    contentPadding = PaddingValues(horizontal = 15.dp, vertical = 11.dp),
                    onClick = { onPersistConfig(config.copy(careLevel = key)) },
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(title, fontSize = 14.5.sp, fontFamily = FontFamily.Serif, fontWeight = FontWeight.SemiBold, color = BaizeColors.InkPrimary)
                            Text(desc, fontSize = 12.sp, color = BaizeColors.InkSecondary)
                        }
                        RadioIndicatorDot(selected = selected)
                    }
                }
            }
        }

        Spacer(Modifier.height(16.dp))

        // 2. 夜间免打扰起止时间选择器
        SubSectionLabel("夜间免打扰时段")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 18.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth()
            ) {
                TimeSelectTile(
                    label = "免打扰开始",
                    hhmm = config.dndStart,
                    onClick = { pickingTarget = "start" },
                    modifier = Modifier.weight(1f)
                )
                Text("至", fontSize = 13.sp, color = BaizeColors.InkMuted)
                TimeSelectTile(
                    label = "次日结束",
                    hhmm = config.dndEnd,
                    onClick = { pickingTarget = "end" },
                    modifier = Modifier.weight(1f)
                )
            }

            Spacer(Modifier.height(14.dp))
            DongtianRowDivider(startIndent = 0.dp)
            Spacer(Modifier.height(8.dp))

            // 3. 关灯自动免打扰开关
            JadeSwitchRow(
                title = "关灯自动免打扰",
                subtitle = "室内关灯变暗时自动静音日常问候，重要定时提醒照常响起",
                checked = config.darkAvoid,
                onCheckedChange = { onPersistConfig(config.copy(darkAvoid = it)) }
            )
        }
    }

    pickingTarget?.let { which ->
        HourMinutePickerModal(
            title = if (which == "start") "选择夜间免打扰开始时间" else "选择免打扰结束时间",
            initialHhMm = if (which == "start") config.dndStart else config.dndEnd,
            onConfirm = { picked ->
                if (which == "start") {
                    onPersistConfig(config.copy(dndStart = picked))
                } else {
                    onPersistConfig(config.copy(dndEnd = picked))
                }
                pickingTarget = null
            },
            onDismiss = { pickingTarget = null }
        )
    }
}

/**
 * 子页 9：【隐私与权限（严格对齐真实后端 user_configs.vision_privacy 与本机分项授权）】
 */
@Composable
private fun PrivacyAndCoCareSubPage(
    config: UserConfigDto,
    privacyConsent: PrivacyConsentDto,
    onPersistConfig: (UserConfigDto) -> Unit,
    onPersistPrivacy: (PrivacyConsentDto) -> Unit,
    onBack: () -> Unit
) {
    DongtianSubPageScaffold(
        title = "隐私与权限",
        onBack = onBack
    ) {
        SubSectionLabel("桌搭硬件权限")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(16.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            JadeSwitchRow(
                title = "桌搭镜头感知",
                subtitle = "关闭后桌搭不再识别面容与表情，仅保留语音交互",
                checked = config.visionPrivacy,
                onCheckedChange = { onPersistConfig(config.copy(visionPrivacy = it)) }
            )
        }

        Spacer(Modifier.height(16.dp))

        SubSectionLabel("本机健康与记录授权")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            JadeSwitchRow(
                title = "睡眠时长数据",
                subtitle = "用于识人卷睡眠节律展示",
                checked = privacyConsent.allowWearableSleep,
                onCheckedChange = { onPersistPrivacy(privacyConsent.copy(allowWearableSleep = it)) }
            )
            DongtianRowDivider(startIndent = 0.dp)
            JadeSwitchRow(
                title = "心率与压力数据",
                subtitle = "用于呼吸放松对比与日常心率展示",
                checked = privacyConsent.allowWearableHeartStress,
                onCheckedChange = { onPersistPrivacy(privacyConsent.copy(allowWearableHeartStress = it)) }
            )
            DongtianRowDivider(startIndent = 0.dp)
            JadeSwitchRow(
                title = "步数与体态数据",
                subtitle = "用于日常活跃度与身体指标展示",
                checked = privacyConsent.allowWearableStepsBody,
                onCheckedChange = { onPersistPrivacy(privacyConsent.copy(allowWearableStepsBody = it)) }
            )
            DongtianRowDivider(startIndent = 0.dp)
            JadeSwitchRow(
                title = "手札事项识别",
                subtitle = "从手札中识别待办与长期记忆候选，保存前需本人确认",
                checked = privacyConsent.allowDiaryMultimodalExtract,
                onCheckedChange = { onPersistPrivacy(privacyConsent.copy(allowDiaryMultimodalExtract = it)) }
            )
        }
    }
}

/**
 * 子页 10：【通用设置（去开发者联调地址，提供正式法律合同协议、问卷重测、缓存清理与账号退出）】
 */
@Composable
private fun GeneralSettingsSubPage(
    onRetakeQuiz: () -> Unit,
    onLogout: () -> Unit,
    onBack: () -> Unit
) {
    val context = LocalContext.current
    var cacheSizeLabel by remember { mutableStateOf(computeTempCacheSizeText(context)) }
    var showLogoutConfirm by remember { mutableStateOf(false) }
    var activeLegalDoc by remember { mutableStateOf<String?>(null) } // "terms" | "privacy"
    var serverUrlDraft by remember { mutableStateOf(TokenManager.baseUrl()) }

    DongtianSubPageScaffold(
        title = "通用设置",
        onBack = onBack
    ) {
        SubSectionLabel("后端服务连接地址（真机与桌搭同热点选 192.168.137.1）")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            OutlinedTextField(
                value = serverUrlDraft,
                onValueChange = { serverUrlDraft = it },
                singleLine = true,
                modifier = Modifier.fillMaxWidth()
            )
            Spacer(Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                GuofengPillChip("电脑热点 192.168.137.1", style = GlassStyle.Default, textColor = BaizeColors.InkPrimary) {
                    val saved = com.baize.app.core.network.ApiClient.refreshBaseUrl(TokenManager.HOTSPOT_BASE_URL)
                    serverUrlDraft = saved
                    BaizeRealtimeClient.stop()
                    BaizeRealtimeClient.startIfLoggedIn()
                    BaizeToast.show("已切至电脑热点：$saved")
                }
            }
            Spacer(Modifier.height(6.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                GuofengPillChip("保存并重连", style = GlassStyle.Teal, textColor = BaizeColors.AccentText) {
                    val saved = com.baize.app.core.network.ApiClient.refreshBaseUrl(serverUrlDraft)
                    serverUrlDraft = saved
                    BaizeRealtimeClient.stop()
                    BaizeRealtimeClient.startIfLoggedIn()
                    BaizeToast.show("已更新后端地址并重连：$saved")
                }
                GuofengPillChip("模拟器 10.0.2.2", style = GlassStyle.Default, textColor = BaizeColors.InkMuted) {
                    val saved = com.baize.app.core.network.ApiClient.refreshBaseUrl(TokenManager.DEFAULT_BASE_URL)
                    serverUrlDraft = saved
                    BaizeRealtimeClient.stop()
                    BaizeRealtimeClient.startIfLoggedIn()
                    BaizeToast.show("已切至模拟器地址：$saved")
                }
            }
        }

        Spacer(Modifier.height(16.dp))

        SubSectionLabel("协议与隐私说明")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 4.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(52.dp)
                    .clickable { activeLegalDoc = "terms" }
            ) {
                Text("用户服务协议与免责声明", fontSize = 14.5.sp, color = BaizeColors.InkPrimary, modifier = Modifier.weight(1f))
                Icon(Icons.Default.ChevronRight, contentDescription = null, tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
            }
            DongtianRowDivider(startIndent = 0.dp)
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(52.dp)
                    .clickable { activeLegalDoc = "privacy" }
            ) {
                Text("个人信息与隐私保护指引", fontSize = 14.5.sp, color = BaizeColors.InkPrimary, modifier = Modifier.weight(1f))
                Icon(Icons.Default.ChevronRight, contentDescription = null, tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
            }
        }

        Spacer(Modifier.height(16.dp))

        SubSectionLabel("偏好与存储")
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 4.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(52.dp)
                    .clickable(onClick = onRetakeQuiz)
            ) {
                Text("重测初见问卷", fontSize = 14.5.sp, color = BaizeColors.InkPrimary, modifier = Modifier.weight(1f))
                Text("更新基础状态", fontSize = 12.5.sp, color = BaizeColors.InkMuted)
                Spacer(Modifier.width(4.dp))
                Icon(Icons.Default.ChevronRight, contentDescription = null, tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
            }
            DongtianRowDivider(startIndent = 0.dp)
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .fillMaxWidth()
                    .height(52.dp)
                    .clickable {
                        clearTempCacheFiles(context)
                        cacheSizeLabel = computeTempCacheSizeText(context)
                        BaizeToast.show("已清理临时缓存")
                    }
            ) {
                Text("清理临时缓存", fontSize = 14.5.sp, color = BaizeColors.InkPrimary, modifier = Modifier.weight(1f))
                Text(cacheSizeLabel, fontSize = 12.5.sp, color = BaizeColors.AccentText)
                Spacer(Modifier.width(4.dp))
                Icon(Icons.Default.ChevronRight, contentDescription = null, tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
            }
            DongtianRowDivider(startIndent = 0.dp)
            Row(
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth().height(50.dp)
            ) {
                Text("当前版本", fontSize = 14.5.sp, color = BaizeColors.InkPrimary)
                Text("v1.0.0", fontSize = 12.5.sp, color = BaizeColors.InkMuted)
            }
        }

        Spacer(Modifier.height(22.dp))

        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(vertical = 14.dp),
            onClick = { showLogoutConfirm = true },
            modifier = Modifier.fillMaxWidth()
        ) {
            Text(
                text = "退出当前账号",
                color = BaizeColors.InkSecondary,
                fontWeight = FontWeight.SemiBold,
                fontSize = 15.sp,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth()
            )
        }
    }

    activeLegalDoc?.let { docKey ->
        LegalDocumentReaderModal(
            docKey = docKey,
            onDismiss = { activeLegalDoc = null }
        )
    }

    if (showLogoutConfirm) {
        ConfirmActionModal(
            title = "退出当前账号",
            message = "退出后将返回登录页，本机暂存的会话缓存将被清理，云端记忆与历史记录安全保留。",
            confirmText = "确认退出",
            isDanger = false,
            onConfirm = {
                showLogoutConfirm = false
                onLogout()
            },
            onDismiss = { showLogoutConfirm = false }
        )
    }
}

@Composable
private fun LegalDocumentReaderModal(
    docKey: String,
    onDismiss: () -> Unit
) {
    val isTerms = docKey == "terms"
    val title = if (isTerms) "用户服务协议与免责声明" else "个人信息与隐私保护指引"
    val paragraphs = remember(isTerms) {
        if (isTerms) {
            listOf(
                "生效日期：2026年12月01日\n欢迎您使用「灵兽白泽」身心陪伴与日常调养应用及相关智能终端服务。请您在开始使用前仔细阅读并充分理解本协议各条款，尤其是服务性质界定与健康安全免责条款。",
                "一、服务定位与适用范围\n1.1 本产品致力于为用户提供日常情绪倾听、生活手札记录、节气起居参考、经络穴位科普与轻度舒缓练习等生活陪伴服务。\n1.2 本产品中的对话生成内容、状态评分、体质饮食倾向、穴位按揉提示及健康报告均基于用户主动记录与通用健康科普知识生成，仅供日常自我觉察与生活参考。",
                "二、非医疗服务与重要免责声明\n2.1 本产品不属于医疗器械，亦不具备执业医师诊疗资质。应用内展示的任何文字、图表、音频、动作卡片及调养建议，均不构成医学诊断、中医辨证处方、药物剂量指导或疗效承诺，不可替代正规医疗机构的专业诊断与治疗。\n2.2 若您出现持续情绪低落、严重失眠、突发胸痛胸闷、呼吸困难、剧烈头痛或任何身心急性不适症状，请立即停止使用本产品的普通放松建议，第一时间前往正规医院就诊或拨打120急救电话；如遇心理危机，请及时拨打全国24小时心理援助热线 400-161-9995 或 12356。",
                "三、账号使用与智能硬件协同规范\n3.1 您应对注册账号下的操作行为负责，妥善保管登录凭证。通过一次性配对码绑定桌面智能终端时，设备采用独立硬件凭证鉴权。\n3.2 多成员共用同一桌面终端时，未通过本人声纹或面容校验的交互将自动进入访客隔离状态，系统不读取、不归档且不展示账号主人的历史记忆与饮食偏好。",
                "四、知识产权与协议变更\n4.1 本产品的界面设计、灵兽白泽美术形象、音频素材及软件代码依法受著作权及相关法律法规保护。\n4.2 我们可能根据法律法规变化及功能迭代适时修订本协议，并在应用内显著位置予以公示。"
            )
        } else {
            listOf(
                "更新日期：2026年12月01日\n「灵兽白泽」深知个人信息与情绪健康记录对您的重要性。我们将按照合法、正当、必要和诚信原则收集、存储与保护您的个人信息，并保障您对个人数据的完整控制权。",
                "一、我们如何收集与使用信息\n1.1 账号基础信息：注册登录时收集手机号码与昵称，用于创建唯一身份标识与多端数据同步。\n1.2 倾谈与手札记录：当您使用伴聊与随心手札功能时，相关文本、语音转写与所选图片仅用于为您生成情绪星辰与个人回顾档案。\n1.3 硬件音视频与生物特征边界：桌面终端不会向云端持续上传原始录音录像；仅在您主动开启「桌搭镜头感知」或录入识别样本时，用于认主校验与表情感知，您可随时在「隐私与权限」中一键关闭。",
                "二、健康与穿戴数据的端侧保护\n2.1 睡眠时长、静息心率、步数与身体质量指数等健康指标均实行分项独立授权，您可在「隐私与权限」中随时开启或撤回任一单项权限。\n2.2 撤回授权后，应用将立即停止在识人卷中读取与统计对应维度的指标数据。",
                "三、您对个人数据的查询、更正与删除权\n3.1 长期记忆透明可控：系统提取的持续目标、压力事项与明确偏好均在「长期记忆」页面完整公开，您可随时逐条查看、修改或永久删除。\n3.2 忌口与提醒自主管理：您可随时增删饮食忌口、回避话题、定时提醒及免打扰时段，修改后即时在对话与推荐逻辑中生效。\n3.3 缓存清理与账号退出：您可在「通用设置」中随时清理本地临时媒体缓存，或退出当前账号清理本机暂存会话数据。",
                "四、数据安全措施与未成年人保护\n4.1 我们采用传输加密、双轨凭证隔离与软删除审计机制防止数据泄露、篡改或越权访问。\n4.2 若您为未满18周岁的未成年人，请在父母或其他监护人的陪同与指导下阅读本指引并使用本服务。"
            )
        }
    }

    DongtianSubPageScaffold(
        title = title,
        onBack = onDismiss
    ) {
        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(18.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            paragraphs.forEachIndexed { idx, block ->
                if (idx > 0) Spacer(Modifier.height(14.dp))
                Text(
                    text = block,
                    fontSize = 13.5.sp,
                    lineHeight = 22.sp,
                    color = BaizeColors.InkPrimary
                )
            }
        }
    }
}

// ============================================================================
// 三、精选弹窗组件（头像查看更换 / 心境气泡 / 二维码名片 / 提醒与时间选择器）
// ============================================================================

@Composable
private fun AvatarPreviewAndChangeModal(
    avatarUri: String?,
    onPickFromGallery: () -> Unit,
    onTakePhoto: () -> Unit,
    onRestoreDefault: () -> Unit,
    onDismiss: () -> Unit
) {
    SettingsModalShell(
        title = "个人头像查看与更换",
        confirmText = "完成",
        onDismiss = onDismiss
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            modifier = Modifier.fillMaxWidth()
        ) {
            // 高清大图预览
            UserAvatarThumb(
                avatarUri = avatarUri,
                size = 156.dp,
                cornerRadius = 24.dp,
                onClick = {}
            )

            Spacer(Modifier.height(18.dp))

            // 相册与拍照双按钮
            Row(
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Button(
                    onClick = onPickFromGallery,
                    shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = BaizeColors.TealAction, contentColor = Color.White),
                    modifier = Modifier.weight(1f).height(42.dp)
                ) {
                    Text("从相册选择", fontFamily = FontFamily.Serif, fontSize = 13.5.sp)
                }
                Button(
                    onClick = onTakePhoto,
                    shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = BaizeColors.AccentIcon, contentColor = Color.White),
                    modifier = Modifier.weight(1f).height(42.dp)
                ) {
                    Text("拍照更换", fontFamily = FontFamily.Serif, fontSize = 13.5.sp)
                }
            }

            if (!avatarUri.isNullOrBlank()) {
                Spacer(Modifier.height(12.dp))
                Text(
                    text = "恢复默认头像",
                    fontSize = 12.5.sp,
                    color = BaizeColors.InkMuted,
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .clickable(onClick = onRestoreDefault)
                        .padding(horizontal = 14.dp, vertical = 6.dp)
                )
            }
        }
    }
}

@Composable
private fun MoodStatusPickerModal(
    currentMood: String,
    onSelectMood: (String) -> Unit,
    onDismiss: () -> Unit
) {
    SettingsModalShell(
        title = "当下心境状态",
        confirmText = "完成",
        onDismiss = onDismiss
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(9.dp)) {
            moodOptions.chunked(2).forEach { options ->
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(9.dp)) {
                    options.forEach { option ->
                        val selected = currentMood.contains(option.label)
                        val shape = RoundedCornerShape(14.dp)
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                            modifier = Modifier.weight(1f).heightIn(min = 51.dp).clip(shape)
                                .background(if (selected) Color(0xFFE0EEE7) else Color(0xFFF4F8F6))
                                .border(1.dp, if (selected) Color(0xFF9EBEB0) else Color.Transparent, shape)
                                .selectable(selected, role = Role.RadioButton) { onSelectMood(option.label) }
                                .padding(horizontal = 7.dp, vertical = 6.dp)
                        ) {
                            Image(painterResource(option.illustration), null, Modifier.size(29.dp))
                            Text(
                                text = option.label,
                                fontSize = 13.sp,
                                color = if (selected) Color(0xFF355F54) else Color(0xFF394B47),
                                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PersonalQrCodeDialog(
    nickname: String,
    phone: String,
    signature: String,
    avatarUri: String?,
    onDismiss: () -> Unit
) {
    val context = LocalContext.current
    val palette = rememberSubPagePalette()
    val effectiveMood = signature.ifBlank { "岁岁常安宁" }
    val qrPayload = remember(nickname, phone, effectiveMood) {
        "BAIZE-CARD\n昵称：$nickname\n账号：$phone\n心境：$effectiveMood"
    }

    val qrBitmap: Bitmap? = remember(qrPayload) {
        runCatching {
            val sizePx = 560
            val hints = mapOf(
                EncodeHintType.CHARACTER_SET to "UTF-8",
                EncodeHintType.MARGIN to 1,
                EncodeHintType.ERROR_CORRECTION to ErrorCorrectionLevel.M
            )
            val matrix = QRCodeWriter().encode(
                qrPayload,
                BarcodeFormat.QR_CODE,
                sizePx,
                sizePx,
                hints
            )
            val w = matrix.width
            val h = matrix.height
            val pixels = IntArray(w * h)
            val darkInk = android.graphics.Color.parseColor("#1F3A44")
            val pureWhite = android.graphics.Color.WHITE
            for (y in 0 until h) {
                val rowOffset = y * w
                for (x in 0 until w) {
                    pixels[rowOffset + x] = if (matrix.get(x, y)) darkInk else pureWhite
                }
            }
            Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).apply {
                setPixels(pixels, 0, w, 0, 0, w, h)
            }
        }.getOrNull()
    }

    SettingsModalShell(
        title = "个人名片码",
        confirmText = "关闭名片",
        onDismiss = onDismiss
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier.fillMaxWidth()
            ) {
                UserAvatarThumb(
                    avatarUri = avatarUri,
                    size = 52.dp,
                    cornerRadius = 12.dp,
                    onClick = {}
                )
                Spacer(Modifier.width(12.dp))
                Column(modifier = Modifier.weight(1f)) {
                    Text(nickname, fontSize = 17.sp, fontWeight = FontWeight.SemiBold, color = BaizeColors.InkPrimary)
                    Text("账号：$phone", fontSize = 12.sp, color = BaizeColors.InkMuted)
                }
            }

            Spacer(Modifier.height(16.dp))

            // 100% 真实可扫描标准二维码矩阵（ZXing 生成）
            Box(
                modifier = Modifier
                    .size(208.dp)
                    .clip(RoundedCornerShape(18.dp))
                    .background(Color.White)
                    .border(1.dp, Color(0xFFE6EEF2), RoundedCornerShape(18.dp))
                    .padding(12.dp),
                contentAlignment = Alignment.Center
            ) {
                if (qrBitmap != null) {
                    Image(
                        bitmap = qrBitmap.asImageBitmap(),
                        contentDescription = "个人名片真实二维码",
                        contentScale = ContentScale.Fit,
                        modifier = Modifier.fillMaxSize()
                    )
                } else {
                    Text("二维码生成中", fontSize = 12.sp, color = BaizeColors.InkMuted)
                }
            }

            Spacer(Modifier.height(10.dp))
            Text(
                text = signature.ifBlank { "微信或系统相机扫一扫即可读取个人名片信息" },
                fontSize = 12.sp,
                color = BaizeColors.InkMuted,
                textAlign = TextAlign.Center
            )

            Spacer(Modifier.height(14.dp))

            // 便捷交互：复制名片号 + 保存名片到相册
            Row(
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .height(38.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(palette.chipBg)
                        .clickable {
                            val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                            cm?.setPrimaryClip(ClipData.newPlainText("白泽个人名片", qrPayload))
                            BaizeToast.show("已复制名片信息")
                        },
                    contentAlignment = Alignment.Center
                ) {
                    Text("复制名片号", fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, color = BaizeColors.AccentText)
                }

                Box(
                    modifier = Modifier
                        .weight(1f)
                        .height(38.dp)
                        .clip(RoundedCornerShape(10.dp))
                        .background(palette.accentSoftBg)
                        .clickable {
                            val ok = qrBitmap?.let { bmp ->
                                savePersonalQrCardToGallery(context, nickname, phone, effectiveMood, bmp)
                            } ?: false
                            val msg = if (ok) "名片已保存到系统相册" else "保存失败，请稍后重试"
                            BaizeToast.show(msg)
                        },
                    contentAlignment = Alignment.Center
                ) {
                    Text("保存名片到相册", fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, color = BaizeColors.AccentText)
                }
            }
        }
    }
}

private fun savePersonalQrCardToGallery(
    context: Context,
    nickname: String,
    phone: String,
    moodText: String,
    qrBitmap: Bitmap
): Boolean = runCatching {
    val cardW = 720
    val cardH = 920
    val outBmp = Bitmap.createBitmap(cardW, cardH, Bitmap.Config.ARGB_8888)
    val canvas = android.graphics.Canvas(outBmp)
    canvas.drawColor(android.graphics.Color.parseColor("#FAFDFD"))

    val borderPaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
        style = android.graphics.Paint.Style.STROKE
        strokeWidth = 3f
        color = android.graphics.Color.parseColor("#D5E7ED")
    }
    canvas.drawRoundRect(24f, 24f, cardW - 24f, cardH - 24f, 36f, 36f, borderPaint)

    val titlePaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
        color = android.graphics.Color.parseColor("#1F3A44")
        textSize = 40f
        isFakeBoldText = true
        textAlign = android.graphics.Paint.Align.CENTER
    }
    val subPaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
        color = android.graphics.Color.parseColor("#5A7680")
        textSize = 26f
        textAlign = android.graphics.Paint.Align.CENTER
    }

    canvas.drawText(nickname, cardW / 2f, 118f, titlePaint)
    canvas.drawText("账号：$phone", cardW / 2f, 164f, subPaint)

    val qrTargetSize = 500
    val qrLeft = (cardW - qrTargetSize) / 2f
    val qrTop = 216f
    val dstRect = android.graphics.RectF(qrLeft, qrTop, qrLeft + qrTargetSize, qrTop + qrTargetSize)
    canvas.drawBitmap(qrBitmap, null, dstRect, null)

    canvas.drawText(moodText, cardW / 2f, 786f, subPaint)
    val footPaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
        color = android.graphics.Color.parseColor("#3A8DA3")
        textSize = 22f
        textAlign = android.graphics.Paint.Align.CENTER
    }
    canvas.drawText("灵兽白泽 · 个人名片码", cardW / 2f, 846f, footPaint)

    val fileName = "baize_card_${System.currentTimeMillis()}.png"
    val values = ContentValues().apply {
        put(MediaStore.Images.Media.DISPLAY_NAME, fileName)
        put(MediaStore.Images.Media.MIME_TYPE, "image/png")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            put(MediaStore.Images.Media.RELATIVE_PATH, "${Environment.DIRECTORY_PICTURES}/BaiZe")
            put(MediaStore.Images.Media.IS_PENDING, 1)
        }
    }
    val resolver = context.contentResolver
    val uri = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values) ?: return@runCatching false
    resolver.openOutputStream(uri)?.use { stream ->
        outBmp.compress(Bitmap.CompressFormat.PNG, 100, stream)
    } ?: return@runCatching false

    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
        val doneValues = ContentValues().apply { put(MediaStore.Images.Media.IS_PENDING, 0) }
        resolver.update(uri, doneValues, null, null)
    }
    true
}.getOrDefault(false)

@Composable
private fun ReminderEditorModal(
    initialReminder: ReminderDto?,
    onSave: (isoTime: String, text: String) -> Unit,
    onDismiss: () -> Unit
) {
    val parsedInitial = remember(initialReminder) {
        val raw = initialReminder?.triggerTime.orEmpty()
        if (raw.length >= 16 && raw.contains("T")) {
            val hm = raw.substring(11, 16)
            val p = hm.split(":")
            (p.getOrNull(0)?.toIntOrNull() ?: 21) to (p.getOrNull(1)?.toIntOrNull() ?: 30)
        } else 21 to 30
    }

    var dayOffset by remember { mutableIntStateOf(0) }
    var hour by remember { mutableIntStateOf(parsedInitial.first.coerceIn(0, 23)) }
    var minute by remember { mutableIntStateOf(parsedInitial.second.coerceIn(0, 59)) }
    var text by remember { mutableStateOf(initialReminder?.text.orEmpty()) }

    SettingsModalShell(
        title = if (initialReminder == null) "新建定时提醒" else "编辑定时提醒",
        confirmText = "保存提醒",
        onConfirm = {
            if (text.isNotBlank()) {
                val hhmm = String.format(Locale.CHINA, "%02d:%02d", hour, minute)
                val iso = buildIsoTriggerTime(dayOffset, hhmm)
                onSave(iso, text.trim())
            } else {
                BaizeToast.show("请输入提醒事项内容")
            }
        },
        onDismiss = onDismiss
    ) {
        Text("触发日期", fontSize = 12.sp, color = BaizeColors.InkMuted)
        Spacer(Modifier.height(6.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf(0 to "今日", 1 to "明日", 2 to "后日").forEach { (offset, label) ->
                CompactSelectChip(
                    text = label,
                    selected = dayOffset == offset,
                    onClick = { dayOffset = offset }
                )
            }
        }

        Spacer(Modifier.height(12.dp))
        Text("提醒时间", fontSize = 12.sp, color = BaizeColors.InkMuted)
        Spacer(Modifier.height(6.dp))
        HourMinuteStepperRow(
            hour = hour,
            minute = minute,
            onHourChange = { hour = it },
            onMinuteChange = { minute = it }
        )

        Spacer(Modifier.height(8.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            listOf("08:30", "12:30", "17:30", "21:30", "22:45").forEach { preset ->
                QuickPresetChip(preset) {
                    val parts = preset.split(":")
                    hour = parts[0].toInt()
                    minute = parts[1].toInt()
                }
            }
        }

        Spacer(Modifier.height(12.dp))
        GlassInputBox(modifier = Modifier.fillMaxWidth().heightIn(min = 68.dp)) {
            Box(Modifier.fillMaxWidth().padding(12.dp)) {
                if (text.isEmpty()) {
                    Text("输入提醒事项，如：泡温陈皮水歇眼睛三分钟", fontSize = 13.sp, color = BaizeColors.InkMuted)
                }
                BasicTextField(
                    value = text,
                    onValueChange = { text = it.take(60) },
                    textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 14.sp, lineHeight = 20.sp),
                    modifier = Modifier.fillMaxWidth()
                )
            }
        }
    }
}

@Composable
private fun HourMinutePickerModal(
    title: String,
    initialHhMm: String,
    onConfirm: (String) -> Unit,
    onDismiss: () -> Unit
) {
    val parts = initialHhMm.split(":")
    var hour by remember { mutableIntStateOf(parts.getOrNull(0)?.toIntOrNull()?.coerceIn(0, 23) ?: 23) }
    var minute by remember { mutableIntStateOf(parts.getOrNull(1)?.toIntOrNull()?.coerceIn(0, 59) ?: 0) }

    SettingsModalShell(
        title = title,
        confirmText = "确定时间",
        onConfirm = {
            onConfirm(String.format(Locale.CHINA, "%02d:%02d", hour, minute))
        },
        onDismiss = onDismiss
    ) {
        HourMinuteStepperRow(
            hour = hour,
            minute = minute,
            onHourChange = { hour = it },
            onMinuteChange = { minute = it }
        )
        Spacer(Modifier.height(10.dp))
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf("22:00", "22:30", "23:00", "23:30", "07:30", "08:00", "08:30").forEach { preset ->
                QuickPresetChip(preset) {
                    val p = preset.split(":")
                    hour = p[0].toInt()
                    minute = p[1].toInt()
                }
            }
        }
    }
}

@Composable
private fun BirthdayPickerModal(
    initialDate: String,
    onConfirm: (String) -> Unit,
    onDismiss: () -> Unit
) {
    val parts = initialDate.split("-")
    var year by remember { mutableIntStateOf(parts.getOrNull(0)?.toIntOrNull()?.coerceIn(1950, 2024) ?: 2004) }
    var month by remember { mutableIntStateOf(parts.getOrNull(1)?.toIntOrNull()?.coerceIn(1, 12) ?: 9) }
    var day by remember { mutableIntStateOf(parts.getOrNull(2)?.toIntOrNull()?.coerceIn(1, 31) ?: 16) }

    SettingsModalShell(
        title = "选择出生日期",
        confirmText = "确认日期",
        onConfirm = {
            val maxDay = when (month) {
                2 -> if ((year % 4 == 0 && year % 100 != 0) || year % 400 == 0) 29 else 28
                4, 6, 9, 11 -> 30
                else -> 31
            }
            onConfirm(String.format(Locale.CHINA, "%04d-%02d-%02d", year, month, day.coerceAtMost(maxDay)))
        },
        onDismiss = onDismiss
    ) {
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            NumberStepperBox(
                label = "年",
                valueText = "$year",
                onMinus = { year = (year - 1).coerceAtLeast(1950) },
                onPlus = { year = (year + 1).coerceAtMost(2024) },
                modifier = Modifier.weight(1.2f)
            )
            NumberStepperBox(
                label = "月",
                valueText = String.format(Locale.CHINA, "%02d", month),
                onMinus = { month = if (month <= 1) 12 else month - 1 },
                onPlus = { month = if (month >= 12) 1 else month + 1 },
                modifier = Modifier.weight(1f)
            )
            NumberStepperBox(
                label = "日",
                valueText = String.format(Locale.CHINA, "%02d", day),
                onMinus = { day = if (day <= 1) 31 else day - 1 },
                onPlus = { day = if (day >= 31) 1 else day + 1 },
                modifier = Modifier.weight(1f)
            )
        }
    }
}

@Composable
private fun ConfirmActionModal(
    title: String,
    message: String,
    confirmText: String,
    @Suppress("UNUSED_PARAMETER") isDanger: Boolean = false,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit
) {
    val palette = rememberSubPagePalette()
    Dialog(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(22.dp))
                .background(Color.White)
                .padding(22.dp)
        ) {
            Text(title, fontWeight = FontWeight.SemiBold, fontSize = 17.sp, color = palette.inkPrimary)
            Spacer(Modifier.height(10.dp))
            Text(message, fontSize = 13.5.sp, lineHeight = 21.sp, color = palette.inkSecondary)
            Spacer(Modifier.height(18.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp), modifier = Modifier.fillMaxWidth()) {
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .height(42.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(palette.chipBg)
                        .clickable(onClick = onDismiss),
                    contentAlignment = Alignment.Center
                ) {
                    Text("取消", color = palette.inkSecondary, fontSize = 14.sp)
                }
                Button(
                    onClick = onConfirm,
                    shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = BaizeColors.TealAction,
                        contentColor = Color.White
                    ),
                    modifier = Modifier.weight(1f).height(42.dp)
                ) {
                    Text(confirmText, fontSize = 14.sp)
                }
            }
        }
    }
}

// ============================================================================
// 四、洞天基础通用原子组件与无框自适应卡片底座
// ============================================================================

@Composable
private fun FrostedJadeCard(
    modifier: Modifier = Modifier,
    style: GlassStyle = GlassStyle.Default,
    cornerRadius: Dp = 16.dp,
    contentPadding: PaddingValues = PaddingValues(16.dp),
    onClick: (() -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit
) {
    val inSubPage = LocalInDongtianSubPage.current
    val palette = rememberSubPagePalette()
    val shape = RoundedCornerShape(cornerRadius)
    val bg = if (inSubPage) {
        if (style == GlassStyle.Teal) palette.accentSoftBg else palette.cardBg
    } else {
        Color(0xB8FFFFFF)
    }
    Column(
        modifier = modifier
            .clip(shape)
            .background(bg)
            .then(
                if (onClick != null) {
                    Modifier.clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = onClick
                    )
                } else Modifier
            )
            .padding(contentPadding),
        content = content
    )
}

@Composable
private fun GlassInputBox(
    modifier: Modifier = Modifier,
    cornerRadius: Dp = 10.dp,
    content: @Composable BoxScope.() -> Unit
) {
    val palette = rememberSubPagePalette()
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(cornerRadius))
            .background(if (palette.isPureWhite) Color(0xFFFFFFFF) else palette.elevatedBg),
        content = content
    )
}

@Composable
private fun DongtianSubPageScaffold(
    title: String,
    rightActionText: String? = null,
    onRightAction: (() -> Unit)? = null,
    onBack: () -> Unit,
    content: @Composable ColumnScope.() -> Unit
) {
    Dialog(
        onDismissRequest = onBack,
        properties = DialogProperties(
            usePlatformDefaultWidth = false,
            decorFitsSystemWindows = false
        )
    ) {
        Box(modifier = Modifier.fillMaxSize()) {
            SubPageThemeContainer { palette ->
                CompositionLocalProvider(LocalInDongtianSubPage provides true) {
                    Column(
                        modifier = Modifier
                            .fillMaxSize()
                            .statusBarsPadding()
                            .navigationBarsPadding()
                            .imePadding()
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(54.dp)
                                .padding(horizontal = 12.dp)
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(38.dp)
                                    .clip(CircleShape)
                                    .clickable(onClick = onBack),
                                contentAlignment = Alignment.Center
                            ) {
                                Icon(
                                    imageVector = Icons.Default.ArrowBack,
                                    contentDescription = "返回洞天",
                                    tint = palette.inkPrimary,
                                    modifier = Modifier.size(20.dp)
                                )
                            }
                            Spacer(Modifier.width(6.dp))
                            Text(
                                text = title,
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 17.5.sp,
                                color = palette.inkPrimary,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.weight(1f)
                            )

                            if (rightActionText != null && onRightAction != null) {
                                Box(
                                    modifier = Modifier
                                        .clip(RoundedCornerShape(999.dp))
                                        .background(palette.accentSoftBg)
                                        .clickable(onClick = onRightAction)
                                        .padding(horizontal = 13.dp, vertical = 6.dp)
                                ) {
                                    Text(
                                        text = rightActionText,
                                        fontSize = 12.5.sp,
                                        fontWeight = FontWeight.SemiBold,
                                        color = palette.accent
                                    )
                                }
                            }
                        }

                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(0.8.dp)
                                .background(palette.divider)
                        )

                        Column(
                            modifier = Modifier
                                .weight(1f)
                                .fillMaxWidth()
                                .verticalScroll(rememberScrollState())
                                .padding(start = 18.dp, end = 18.dp, top = 16.dp, bottom = 36.dp),
                            content = content
                        )
                    }
                }
            }
            BaizeToastWindowHost(bottomOffset = 32.dp)
        }
    }
}

@Composable
private fun DongtianListGroupCard(
    content: @Composable ColumnScope.() -> Unit
) {
    FrostedJadeCard(
        style = GlassStyle.Default,
        cornerRadius = 18.dp,
        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 2.dp),
        modifier = Modifier.fillMaxWidth(),
        content = content
    )
}

@Composable
private fun DongtianSingleLineRow(
    iconKey: String,
    iconTint: Color,
    title: String,
    valueText: String,
    onClick: () -> Unit
) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .fillMaxWidth()
            .height(54.dp)
            .clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = onClick
            )
    ) {
        Box(
            modifier = Modifier
                .size(30.dp)
                .clip(RoundedCornerShape(8.dp))
                .background(iconTint.copy(alpha = 0.12f)),
            contentAlignment = Alignment.Center
        ) {
            DongtianLinearIcon(
                iconKey = iconKey,
                tint = iconTint,
                modifier = Modifier.size(17.dp)
            )
        }
        Spacer(Modifier.width(13.dp))
        Text(
            text = title,
            color = BaizeColors.InkPrimary,
            fontFamily = FontFamily.Serif,
            fontSize = 15.sp,
            maxLines = 1,
            modifier = Modifier.weight(1f)
        )
        Spacer(Modifier.width(8.dp))
        Text(
            text = valueText,
            color = BaizeColors.InkMuted,
            fontSize = 12.5.sp,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
        Spacer(Modifier.width(4.dp))
        Icon(
            imageVector = Icons.Default.ChevronRight,
            contentDescription = null,
            tint = BaizeColors.InkMuted.copy(alpha = 0.72f),
            modifier = Modifier.size(18.dp)
        )
    }
}

@Composable
private fun DongtianRowDivider(startIndent: Dp = 43.dp) {
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .padding(start = startIndent)
            .height(0.6.dp)
            .background(Color(0x2845465E))
    )
}

@Composable
private fun UserAvatarThumb(
    avatarUri: String?,
    size: Dp,
    cornerRadius: Dp,
    onClick: () -> Unit
) {
    val shape = RoundedCornerShape(cornerRadius)
    Box(
        modifier = Modifier
            .size(size)
            .clip(shape)
            .background(
                Brush.linearGradient(
                    colors = listOf(
                        Color(0xFF96D6E4),
                        Color(0xFF56A7BC)
                    )
                )
            )
            .border(1.dp, Color(0x88FFFFFF), shape)
            .clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = onClick
            ),
        contentAlignment = Alignment.Center
    ) {
        if (!avatarUri.isNullOrBlank()) {
            UriBitmapImage(
                uriString = avatarUri,
                contentDescription = "个人头像",
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize()
            )
        } else {
            Canvas(modifier = Modifier.fillMaxSize()) {
                val w = this.size.width
                val h = this.size.height

                // 顶部柔和微光晕
                drawCircle(
                    brush = Brush.radialGradient(
                        colors = listOf(Color(0x38FFFFFF), Color.Transparent),
                        center = Offset(w * 0.35f, h * 0.25f),
                        radius = w * 0.58f
                    ),
                    radius = w * 0.58f,
                    center = Offset(w * 0.35f, h * 0.25f)
                )

                // 圆润人物头部剪影
                drawCircle(
                    color = Color(0xF5FFFFFF),
                    radius = w * 0.175f,
                    center = Offset(w * 0.50f, h * 0.38f)
                )

                // 圆润人物肩颈半身剪影
                val shoulderPath = Path().apply {
                    moveTo(w * 0.20f, h * 0.90f)
                    cubicTo(
                        w * 0.22f, h * 0.65f,
                        w * 0.36f, h * 0.60f,
                        w * 0.50f, h * 0.60f
                    )
                    cubicTo(
                        w * 0.64f, h * 0.60f,
                        w * 0.78f, h * 0.65f,
                        w * 0.80f, h * 0.90f
                    )
                    close()
                }
                drawPath(path = shoulderPath, color = Color(0xEBFFFFFF))
            }
        }
    }
}

@Composable
private fun MoodStatusCapsule(
    statusMood: String,
    onClick: () -> Unit
) {
    val mood = remember(statusMood) { moodOptions.firstOrNull { statusMood.contains(it.label) } ?: moodOptions.first() }
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
        modifier = Modifier
            .clip(CircleShape)
            .background(Color(0x88FFFFFF))
            .clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = onClick
            )
            .padding(horizontal = 10.dp, vertical = 4.dp)
    ) {
        Image(painterResource(mood.illustration), null, Modifier.size(18.dp))
        Text(
            text = mood.label,
            fontSize = 11.5.sp,
            color = BaizeColors.AccentText,
            maxLines = 1
        )
    }
}

@Composable
private fun DongtianLinearIcon(
    iconKey: String,
    tint: Color,
    modifier: Modifier = Modifier
) {
    Canvas(modifier = modifier) {
        val sw = 1.65.dp.toPx()
        val stroke = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)
        val w = size.width
        val h = size.height

        when (iconKey) {
            "qrcode" -> {
                val box = w * 0.34f
                val r = w * 0.06f
                drawRoundRect(tint, Offset(w * 0.10f, h * 0.10f), Size(box, box), CornerRadius(r, r), stroke)
                drawRoundRect(tint, Offset(w * 0.56f, h * 0.10f), Size(box, box), CornerRadius(r, r), stroke)
                drawRoundRect(tint, Offset(w * 0.10f, h * 0.56f), Size(box, box), CornerRadius(r, r), stroke)
                drawCircle(tint, radius = sw * 0.65f, center = Offset(w * 0.64f, h * 0.64f))
                drawLine(tint, Offset(w * 0.82f, h * 0.60f), Offset(w * 0.82f, h * 0.88f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.60f, h * 0.84f), Offset(w * 0.86f, h * 0.84f), sw, StrokeCap.Round)
            }
            "diary" -> {
                val r = w * 0.12f
                drawRoundRect(tint, Offset(w * 0.18f, h * 0.12f), Size(w * 0.64f, h * 0.76f), CornerRadius(r, r), stroke)
                drawLine(tint, Offset(w * 0.34f, h * 0.36f), Offset(w * 0.66f, h * 0.36f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.34f, h * 0.54f), Offset(w * 0.66f, h * 0.54f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.34f, h * 0.70f), Offset(w * 0.52f, h * 0.70f), sw, StrokeCap.Round)
            }
            "memory" -> {
                val p = Path().apply {
                    moveTo(w * 0.50f, h * 0.84f)
                    cubicTo(w * 0.14f, h * 0.60f, w * 0.12f, h * 0.24f, w * 0.34f, h * 0.20f)
                    cubicTo(w * 0.44f, h * 0.18f, w * 0.50f, h * 0.28f, w * 0.50f, h * 0.32f)
                    cubicTo(w * 0.50f, h * 0.28f, w * 0.56f, h * 0.18f, w * 0.66f, h * 0.20f)
                    cubicTo(w * 0.88f, h * 0.24f, w * 0.86f, h * 0.60f, w * 0.50f, h * 0.84f)
                }
                drawPath(p, tint, style = stroke)
            }
            "reminder" -> {
                drawArc(tint, 180f, 180f, false, Offset(w * 0.22f, h * 0.16f), Size(w * 0.56f, h * 0.54f), style = stroke)
                drawLine(tint, Offset(w * 0.22f, h * 0.43f), Offset(w * 0.16f, h * 0.70f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.78f, h * 0.43f), Offset(w * 0.84f, h * 0.70f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.14f, h * 0.70f), Offset(w * 0.86f, h * 0.70f), sw, StrokeCap.Round)
                drawArc(tint, 20f, 140f, false, Offset(w * 0.40f, h * 0.72f), Size(w * 0.20f, h * 0.16f), style = stroke)
            }
            "device" -> {
                val r = w * 0.14f
                drawRoundRect(tint, Offset(w * 0.16f, h * 0.22f), Size(w * 0.68f, h * 0.58f), CornerRadius(r, r), stroke)
                drawCircle(tint, radius = sw * 0.7f, center = Offset(w * 0.38f, h * 0.50f))
                drawCircle(tint, radius = sw * 0.7f, center = Offset(w * 0.62f, h * 0.50f))
                drawLine(tint, Offset(w * 0.36f, h * 0.12f), Offset(w * 0.42f, h * 0.22f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.64f, h * 0.12f), Offset(w * 0.58f, h * 0.22f), sw, StrokeCap.Round)
            }
            "persona" -> {
                drawLine(tint, Offset(w * 0.20f, h * 0.38f), Offset(w * 0.20f, h * 0.62f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.38f, h * 0.22f), Offset(w * 0.38f, h * 0.78f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.58f, h * 0.14f), Offset(w * 0.58f, h * 0.86f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.78f, h * 0.32f), Offset(w * 0.78f, h * 0.68f), sw, StrokeCap.Round)
            }
            "skin" -> {
                drawCircle(tint, radius = w * 0.36f, center = Offset(w * 0.50f, h * 0.50f), style = stroke)
                drawCircle(tint, radius = sw * 0.75f, center = Offset(w * 0.36f, h * 0.40f))
                drawCircle(tint, radius = sw * 0.75f, center = Offset(w * 0.54f, h * 0.32f))
                drawCircle(tint, radius = sw * 0.75f, center = Offset(w * 0.66f, h * 0.48f))
            }
            "taboo" -> {
                drawCircle(tint, radius = w * 0.36f, center = Offset(w * 0.50f, h * 0.50f), style = stroke)
                drawLine(tint, Offset(w * 0.26f, h * 0.26f), Offset(w * 0.74f, h * 0.74f), sw, StrokeCap.Round)
            }
            "dnd" -> {
                val moon = Path().apply {
                    moveTo(w * 0.64f, h * 0.18f)
                    cubicTo(w * 0.36f, h * 0.22f, w * 0.24f, h * 0.56f, w * 0.46f, h * 0.76f)
                    cubicTo(w * 0.62f, h * 0.88f, w * 0.82f, h * 0.78f, w * 0.84f, h * 0.64f)
                    cubicTo(w * 0.62f, h * 0.68f, w * 0.48f, h * 0.44f, w * 0.64f, h * 0.18f)
                }
                drawPath(moon, tint, style = stroke)
            }
            "privacy" -> {
                val shield = Path().apply {
                    moveTo(w * 0.50f, h * 0.12f)
                    lineTo(w * 0.82f, h * 0.24f)
                    cubicTo(w * 0.82f, h * 0.56f, w * 0.68f, h * 0.76f, w * 0.50f, h * 0.88f)
                    cubicTo(w * 0.32f, h * 0.76f, w * 0.18f, h * 0.56f, w * 0.18f, h * 0.24f)
                    close()
                }
                drawPath(shield, tint, style = stroke)
                drawLine(tint, Offset(w * 0.36f, h * 0.50f), Offset(w * 0.46f, h * 0.60f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.46f, h * 0.60f), Offset(w * 0.66f, h * 0.40f), sw, StrokeCap.Round)
            }
            else -> {
                drawLine(tint, Offset(w * 0.18f, h * 0.32f), Offset(w * 0.82f, h * 0.32f), sw, StrokeCap.Round)
                drawCircle(tint, radius = w * 0.10f, center = Offset(w * 0.38f, h * 0.32f), style = stroke)
                drawLine(tint, Offset(w * 0.18f, h * 0.68f), Offset(w * 0.82f, h * 0.68f), sw, StrokeCap.Round)
                drawCircle(tint, radius = w * 0.10f, center = Offset(w * 0.64f, h * 0.68f), style = stroke)
            }
        }
    }
}

@Composable
private fun SubSectionLabel(text: String) {
    Text(
        text = text,
        fontSize = 12.sp,
        color = BaizeColors.InkMuted,
        modifier = Modifier.padding(start = 4.dp, bottom = 8.dp)
    )
}

@Composable
private fun InlineProfileEditField(
    label: String,
    value: String,
    placeholder: String,
    keyboardType: KeyboardType = KeyboardType.Text,
    onValueChange: (String) -> Unit
) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 42.dp)
    ) {
        Text(label, fontSize = 14.sp, color = BaizeColors.InkMuted, modifier = Modifier.width(76.dp))
        BasicTextField(
            value = value,
            onValueChange = onValueChange,
            singleLine = true,
            cursorBrush = SolidColor(BaizeColors.TealAction),
            keyboardOptions = KeyboardOptions(keyboardType = keyboardType),
            textStyle = TextStyle(color = BaizeColors.InkPrimary, fontSize = 14.5.sp),
            decorationBox = { innerTextField ->
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(min = 42.dp),
                    contentAlignment = Alignment.CenterStart
                ) {
                    if (value.isEmpty()) {
                        Text(placeholder, fontSize = 14.sp, color = BaizeColors.InkMuted.copy(alpha = 0.6f))
                    }
                    innerTextField()
                }
            },
            modifier = Modifier
                .weight(1f)
                .heightIn(min = 42.dp)
        )
    }
}

@Composable
private fun CompactSelectChip(
    text: String,
    selected: Boolean,
    modifier: Modifier = Modifier,
    onClick: () -> Unit
) {
    val palette = rememberSubPagePalette()
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(999.dp))
            .background(if (selected) palette.chipSelectedBg else palette.chipBg)
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center
    ) {
        Text(
            text = text,
            fontSize = 12.5.sp,
            color = if (selected) palette.accent else palette.inkSecondary,
            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal
        )
    }
}

@Composable
private fun CompactActionPill(
    text: String,
    textColor: Color = BaizeColors.AccentText,
    onClick: () -> Unit
) {
    val palette = rememberSubPagePalette()
    Box(
        modifier = Modifier
            .clip(RoundedCornerShape(10.dp))
            .background(palette.chipBg)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center
    ) {
        Text(text = text, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold, color = textColor)
    }
}

@Composable
private fun QuickPresetChip(
    text: String,
    onClick: () -> Unit
) {
    val palette = rememberSubPagePalette()
    Box(
        modifier = Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(palette.chipBg)
            .clickable(onClick = onClick)
            .padding(horizontal = 11.dp, vertical = 6.dp)
    ) {
        Text(text = text, fontSize = 11.5.sp, color = palette.accent)
    }
}

@Composable
private fun RemovableTagChip(
    text: String,
    @Suppress("UNUSED_PARAMETER") style: GlassStyle,
    onRemove: () -> Unit
) {
    val palette = rememberSubPagePalette()
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(palette.chipBg)
            .clickable(onClick = onRemove)
            .padding(start = 12.dp, end = 9.dp, top = 7.dp, bottom = 7.dp)
    ) {
        Text(text, fontSize = 12.5.sp, color = palette.inkPrimary)
        Spacer(Modifier.width(5.dp))
        Icon(Icons.Default.Close, contentDescription = "删除标签", tint = palette.inkMuted, modifier = Modifier.size(14.dp))
    }
}

@Composable
private fun SmallStatusBadge(
    text: String,
    tint: Color
) {
    Box(
        modifier = Modifier
            .clip(RoundedCornerShape(6.dp))
            .background(tint.copy(alpha = 0.13f))
            .padding(horizontal = 7.dp, vertical = 3.dp)
    ) {
        Text(text = text, fontSize = 11.sp, fontWeight = FontWeight.SemiBold, color = tint)
    }
}

@Composable
private fun RadioIndicatorDot(selected: Boolean) {
    Box(
        modifier = Modifier
            .size(20.dp)
            .clip(CircleShape)
            .background(if (selected) Color(0x262E7D8F) else Color(0xFFE2E8F0)),
        contentAlignment = Alignment.Center
    ) {
        if (selected) {
            Box(
                modifier = Modifier
                    .size(10.dp)
                    .clip(CircleShape)
                    .background(BaizeColors.TealAction)
            )
        }
    }
}

@Composable
private fun SampleStatusTile(
    title: String,
    status: String,
    modifier: Modifier = Modifier
) {
    val palette = rememberSubPagePalette()
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(12.dp))
            .background(palette.chipBg)
            .padding(12.dp)
    ) {
        Text(title, fontSize = 12.sp, color = palette.inkMuted)
        Spacer(Modifier.height(4.dp))
        Text(status, fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold, color = palette.accent)
    }
}

@Composable
private fun TimeSelectTile(
    label: String,
    hhmm: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier
) {
    val palette = rememberSubPagePalette()
    Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        modifier = modifier
            .clip(RoundedCornerShape(14.dp))
            .background(palette.chipBg)
            .clickable(onClick = onClick)
            .padding(vertical = 12.dp, horizontal = 10.dp)
    ) {
        Text(label, fontSize = 11.5.sp, color = palette.inkMuted)
        Spacer(Modifier.height(4.dp))
        Text(hhmm, fontSize = 20.sp, fontWeight = FontWeight.SemiBold, color = palette.accent)
    }
}

@Composable
private fun HourMinuteStepperRow(
    hour: Int,
    minute: Int,
    onHourChange: (Int) -> Unit,
    onMinuteChange: (Int) -> Unit
) {
    Row(
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier.fillMaxWidth()
    ) {
        NumberStepperBox(
            label = "时",
            valueText = String.format(Locale.CHINA, "%02d", hour),
            onMinus = { onHourChange(if (hour <= 0) 23 else hour - 1) },
            onPlus = { onHourChange(if (hour >= 23) 0 else hour + 1) },
            modifier = Modifier.weight(1f)
        )
        Text(":", fontSize = 20.sp, fontWeight = FontWeight.SemiBold, color = BaizeColors.InkPrimary)
        NumberStepperBox(
            label = "分",
            valueText = String.format(Locale.CHINA, "%02d", minute),
            onMinus = { onMinuteChange(if (minute < 5) 55 else minute - 5) },
            onPlus = { onMinuteChange((minute + 5) % 60) },
            modifier = Modifier.weight(1f)
        )
    }
}

@Composable
private fun NumberStepperBox(
    label: String,
    valueText: String,
    onMinus: () -> Unit,
    onPlus: () -> Unit,
    modifier: Modifier = Modifier
) {
    val palette = rememberSubPagePalette()
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
        modifier = modifier
            .clip(RoundedCornerShape(12.dp))
            .background(palette.chipBg)
            .padding(horizontal = 8.dp, vertical = 6.dp)
    ) {
        Text(
            text = "−",
            fontSize = 18.sp,
            fontWeight = FontWeight.SemiBold,
            color = palette.accent,
            modifier = Modifier
                .clip(CircleShape)
                .clickable(onClick = onMinus)
                .padding(horizontal = 8.dp, vertical = 2.dp)
        )
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(valueText, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = palette.inkPrimary)
            Text(label, fontSize = 10.sp, color = palette.inkMuted)
        }
        Text(
            text = "+",
            fontSize = 18.sp,
            fontWeight = FontWeight.SemiBold,
            color = palette.accent,
            modifier = Modifier
                .clip(CircleShape)
                .clickable(onClick = onPlus)
                .padding(horizontal = 8.dp, vertical = 2.dp)
        )
    }
}

@Composable
private fun JadeSwitchRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit
) {
    val palette = rememberSubPagePalette()
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 8.dp)
    ) {
        Column(
            modifier = Modifier
                .weight(1f)
                .padding(end = 12.dp)
        ) {
            Text(title, fontSize = 14.5.sp, fontWeight = FontWeight.Medium, color = palette.inkPrimary)
            Spacer(Modifier.height(2.dp))
            Text(subtitle, fontSize = 11.5.sp, color = palette.inkMuted, lineHeight = 17.sp)
        }
        Switch(
            checked = checked,
            onCheckedChange = onCheckedChange,
            colors = SwitchDefaults.colors(
                checkedThumbColor = Color.White,
                checkedTrackColor = BaizeColors.TealAction,
                uncheckedThumbColor = Color.White,
                uncheckedTrackColor = Color(0xFFCBD5E1),
                uncheckedBorderColor = Color.Transparent
            )
        )
    }
}

@Composable
private fun SettingsModalShell(
    title: String,
    confirmText: String = "完成",
    onConfirm: (() -> Unit)? = null,
    onDismiss: () -> Unit,
    content: @Composable ColumnScope.() -> Unit
) {
    val palette = rememberSubPagePalette()
    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(
            usePlatformDefaultWidth = false,
            decorFitsSystemWindows = false
        )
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
                    .padding(horizontal = 24.dp, vertical = 16.dp)
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(22.dp))
                    .background(Color.White)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .verticalScroll(rememberScrollState())
                    .padding(22.dp)
            ) {
                Row(
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        text = title,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 17.sp,
                        color = palette.inkPrimary
                    )
                    IconButton(onClick = onDismiss, modifier = Modifier.size(28.dp)) {
                        Icon(Icons.Default.Close, contentDescription = "关闭", tint = palette.inkMuted, modifier = Modifier.size(18.dp))
                    }
                }
                Spacer(Modifier.height(12.dp))
                content()
                Spacer(Modifier.height(16.dp))
                Button(
                    onClick = { (onConfirm ?: onDismiss).invoke() },
                    shape = RoundedCornerShape(12.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = BaizeColors.TealAction, contentColor = Color.White),
                    modifier = Modifier.fillMaxWidth().height(44.dp)
                ) {
                    Text(confirmText)
                }
            }
            BaizeToastWindowHost(bottomOffset = 32.dp)
        }
    }
}

// ============================================================================
// 五、工具与格式化辅助函数
// ============================================================================

private fun persistAvatarToInternalFiles(context: Context, sourceUri: Uri): String? = runCatching {
    val bytes = MediaCaptureHelper.readUriBytes(context, sourceUri) ?: return@runCatching null
    if (bytes.isEmpty()) return@runCatching null
    val dir = File(context.filesDir, "avatars").apply { mkdirs() }
    dir.listFiles()?.forEach { it.delete() }
    val outFile = File(dir, "avatar_${System.currentTimeMillis()}.jpg")
    FileOutputStream(outFile).use { it.write(bytes) }
    Uri.fromFile(outFile).toString()
}.getOrNull()

private fun computeTempCacheSizeText(context: Context): String {
    val dirs = listOf(
        File(context.cacheDir, "captured_media"),
        File(context.cacheDir, "reports"),
        File(context.cacheDir, "baize_tts_cache")
    )
    val totalBytes = dirs.sumOf { dir ->
        dir.walkTopDown().filter { it.isFile }.sumOf { it.length() }
    }
    return when {
        totalBytes < 1024L -> "已净空"
        totalBytes < 1024L * 1024L -> "${totalBytes / 1024L} KB"
        else -> String.format(Locale.CHINA, "%.1f MB", totalBytes / (1024f * 1024f))
    }
}

private fun clearTempCacheFiles(context: Context) {
    listOf(
        File(context.cacheDir, "captured_media"),
        File(context.cacheDir, "reports"),
        File(context.cacheDir, "baize_tts_cache")
    ).forEach { dir ->
        if (dir.exists()) dir.deleteRecursively()
    }
}

private fun buildIsoTriggerTime(dayOffset: Int, hhmm: String): String {
    val parts = hhmm.trim().split(":")
    val hour = parts.getOrNull(0)?.toIntOrNull()?.coerceIn(0, 23) ?: 21
    val min = parts.getOrNull(1)?.toIntOrNull()?.coerceIn(0, 59) ?: 30
    val cal = Calendar.getInstance().apply {
        add(Calendar.DAY_OF_MONTH, dayOffset)
        set(Calendar.HOUR_OF_DAY, hour)
        set(Calendar.MINUTE, min)
        set(Calendar.SECOND, 0)
    }
    return SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss+08:00", Locale.CHINA).format(cal.time)
}

private fun formatReminderTime(raw: String): String {
    return if (raw.length >= 16 && raw.contains("T")) {
        raw.substring(5, 16).replace("T", " ")
    } else raw
}

private fun memoryTypeMeta(type: String): Pair<String, Color> = when (type) {
    "ongoing_goal" -> "持续目标" to BaizeColors.TealAction
    "ongoing_stress" -> "持续压力" to Color(0xFF56658A)
    "explicit_preference" -> "明确偏好" to Color(0xFF357C68)
    "repeated_event" -> "反复事件" to Color(0xFFB8833D)
    else -> type to BaizeColors.AccentText
}

private fun shortPersonaName(id: String): String = when (id) {
    "tcm_guofeng" -> "中医古风"
    else -> "正常回复"
}

private fun voiceDisplayMeta(index: Int, voiceId: String): Triple<String, String, String> {
    val lower = voiceId.lowercase(Locale.ROOT)
    return when {
        lower == "soft_loli" || lower.contains("naitang") ->
            Triple("软萌幼兽 · 奶糖", "萝莉", "软糯甜美幼兽声线，温柔安抚疲惫心绪")
        lower == "warm_shota" || lower.contains("shaonian") || lower.contains("qingfeng") ->
            Triple("清风正太 · 少年郎", "正太", "温润清朗少年声线，沉静舒缓伴读助眠")
        lower == "shota" || lower.contains("xiaobaize") || lower.contains("shota") || lower.contains("zhengtai") ->
            Triple("元气正太 · 小白泽", "正太", "清亮元气少年瑞兽音，阳光陪伴活力满满")
        lower == "loli" || lower.contains("xiaoling") ->
            Triple("灵动萝莉 · 小苓", "萝莉", "清脆灵动少女声线，轻盈倾听日常心事")
        index == 1 ->
            Triple("软萌幼兽 · 奶糖", "萝莉", "软糯甜美幼兽声线，温柔安抚疲惫心绪")
        index == 2 ->
            Triple("元气正太 · 小白泽", "正太", "清亮元气少年瑞兽音，阳光陪伴活力满满")
        index == 3 ->
            Triple("清风正太 · 少年郎", "正太", "温润清朗少年声线，沉静舒缓伴读助眠")
        else ->
            Triple("灵动萝莉 · 小苓", "萝莉", "清脆灵动少女声线，轻盈倾听日常心事")
    }
}

private fun voiceShortLabel(voiceId: String): String {
    val idx = BAIZE_VOICE_OPTIONS.indexOfFirst { it.id == voiceId }
    val lower = voiceId.lowercase(Locale.ROOT)
    return when {
        lower == "soft_loli" || lower.contains("naitang") || idx == 1 -> "奶糖"
        lower == "warm_shota" || lower.contains("shaonian") || lower.contains("qingfeng") || idx == 3 -> "少年郎"
        lower == "shota" || lower.contains("xiaobaize") || lower.contains("shota") || lower.contains("zhengtai") || idx == 2 -> "小白泽"
        else -> "小苓"
    }
}

private fun careLevelShortLabel(level: String): String = when (level) {
    "off" -> "关闭"
    "quiet" -> "静谧"
    "warm" -> "暖心"
    else -> "适中"
}

@Composable
private fun DeviceMembers(repo: ConversationRepository, deviceId: String, online: Boolean) {
    val scope = rememberCoroutineScope()
    var detail by remember(deviceId) { mutableStateOf<com.baize.app.data.model.DeviceDetailDto?>(null) }
    var loading by remember(deviceId) { mutableStateOf(true) }
    var switchingUserId by remember(deviceId) { mutableStateOf<String?>(null) }
    LaunchedEffect(deviceId, online) {
        loading = true
        detail = repo.fetchDeviceDetail(deviceId)
        loading = false
    }
    val current = detail
    Spacer(Modifier.height(12.dp))
    DongtianRowDivider(startIndent = 0.dp)
    Spacer(Modifier.height(8.dp))
    SubSectionLabel("共用设备成员")
    if (loading || current == null || current.boundUsers.isEmpty()) {
        val text = when {
            loading -> "正在读取成员…"
            current == null -> "暂时无法读取成员"
            else -> "暂无成员"
        }
        Text(text, fontSize = 12.sp, color = BaizeColors.InkMuted)
        return
    }
    val primaryUserId = current.effectiveDefaultUserId
    current.boundUsers.forEach { member ->
        val isCurrentUser = member.userId == TokenManager.userId()
        val name = member.nickname?.takeIf { it.isNotBlank() } ?: if (isCurrentUser) "我" else "成员"
        val isPrimary = member.userId == primaryUserId
        Row(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(if (isCurrentUser && name != "我") "$name（我）" else name, Modifier.weight(1f), fontSize = 14.sp, color = BaizeColors.InkPrimary)
            if (isPrimary) {
                SmallStatusBadge("默认使用", tint = BaizeColors.TealAction)
            } else {
                Text(
                    text = if (switchingUserId == member.userId) "切换中…" else "设为默认",
                    fontSize = 12.sp,
                    color = BaizeColors.AccentText,
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .clickable(enabled = switchingUserId == null) {
                            switchingUserId = member.userId
                            scope.launch {
                                val updated = repo.setDevicePrimaryUser(deviceId, member.userId)
                                switchingUserId = null
                                if (updated != null) {
                                    detail = updated
                                    BaizeToast.show("已将「$name」设为默认使用人")
                                } else {
                                    BaizeToast.show("暂时无法切换默认使用人")
                                }
                            }
                        }
                        .padding(horizontal = 8.dp, vertical = 4.dp)
                )
            }
        }
    }
}
