package com.baize.app.feature.spirit

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.DeleteOutline
import androidx.compose.material.icons.filled.GraphicEq
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.ContextCompat
import com.baize.app.core.audio.BaizeTtsManager
import com.baize.app.core.audio.BaizeVoiceSessionController
import com.baize.app.core.auth.TokenManager
import com.baize.app.data.model.SpeakerMatchDto
import com.baize.app.data.model.VoiceprintStatusDto
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.ui.components.BaizeToast
import com.baize.app.ui.components.BaizeToastWindowHost
import com.baize.app.ui.components.GlassStyle
import com.baize.app.ui.components.baizeGlass
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs
import kotlin.math.sin

private val VOICEPRINT_PROMPTS = listOf(
    "白泽你好，今天辛苦你陪着我，希望我们每天都顺心安宁。",
    "不管工作学习有多忙，我都会记得按时休息、照顾好自己。",
    "如果一会儿有新朋友来聊天，记得礼貌招呼他们，别说漏我的小秘密呀。"
)

/**
 * 主人声纹认主与访客隔离管理弹窗（支持 3 句录入、当场试测主人/陌生访客、保护开关、灵敏度调节与一键删除）。
 */
@Composable
fun BaizeVoiceprintDialog(
    repo: ConversationRepository,
    onDismiss: () -> Unit,
    onStatusChanged: (VoiceprintStatusDto?) -> Unit = {}
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    var loading by remember { mutableStateOf(true) }
    var status by remember { mutableStateOf<VoiceprintStatusDto?>(null) }
    var activeMode by remember { mutableStateOf<String?>(null) } // null | "enroll" | "verify"
    var busyUploading by remember { mutableStateOf(false) }
    var liveRms by remember { mutableFloatStateOf(0.12f) }
    var elapsedSec by remember { mutableFloatStateOf(0f) }
    var resetOnNextEnroll by remember { mutableStateOf(false) }
    var lastEnrollHint by remember { mutableStateOf<String?>(null) }
    var lastVerifyResult by remember { mutableStateOf<SpeakerMatchDto?>(null) }
    var pendingRecordAction by remember { mutableStateOf<String?>(null) }

    val stopFlag = remember { AtomicBoolean(false) }
    var recordJob by remember { mutableStateOf<Job?>(null) }

    fun refreshStatus() {
        scope.launch {
            loading = true
            val fetched = repo.fetchVoiceprintStatus()
            status = fetched
            onStatusChanged(fetched)
            loading = false
        }
    }

    LaunchedEffect(Unit) {
        BaizeTtsManager.stop()
        refreshStatus()
    }

    DisposableEffect(Unit) {
        onDispose {
            stopFlag.set(true)
            recordJob?.cancel()
        }
    }

    fun hasMicPermission(): Boolean {
        return ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
    }

    fun startRecording(mode: String) {
        if (busyUploading || activeMode != null) return
        if (TokenManager.get().isNullOrBlank()) {
            BaizeToast.show("请先登录账号后再使用声纹认主")
            return
        }
        BaizeTtsManager.stop()
        stopFlag.set(false)
        activeMode = mode
        elapsedSec = 0f
        liveRms = 0.14f
        if (mode == "verify") lastVerifyResult = null

        recordJob = scope.launch {
            val wav = withContext(Dispatchers.IO) {
                BaizeVoiceSessionController.recordSingleWavClip(
                    maxDurationMs = if (mode == "enroll") 6_000L else 5_000L,
                    stopSignal = stopFlag,
                    onRmsLevel = { rms -> liveRms = rms },
                    onElapsedMs = { ms -> elapsedSec = ms / 1000f }
                )
            }
            activeMode = null
            liveRms = 0.10f
            if (wav == null) {
                BaizeToast.show("声音太短或麦克风暂不可用，请自然说一句（约 2~5 秒）")
                return@launch
            }

            busyUploading = true
            if (mode == "enroll") {
                val res = repo.enrollVoiceprintWav(
                    wavBytes = wav,
                    reset = resetOnNextEnroll,
                    displayName = TokenManager.nickname().ifBlank { "主人" }
                )
                busyUploading = false
                res.onSuccess { out ->
                    resetOnNextEnroll = false
                    lastEnrollHint = out.message
                    BaizeToast.show(out.message)
                    val refreshed = repo.fetchVoiceprintStatus()
                    status = refreshed
                    onStatusChanged(refreshed)
                }.onFailure { err ->
                    BaizeToast.show(err.message ?: "声纹录入失败，请重试")
                }
            } else {
                val res = repo.verifyVoiceprintWav(wav)
                busyUploading = false
                res.onSuccess { match ->
                    lastVerifyResult = match
                }.onFailure { err ->
                    BaizeToast.show(err.message ?: "声纹校验失败，请检查后端连接")
                }
            }
        }
    }

    val micPermLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        val action = pendingRecordAction
        pendingRecordAction = null
        if (granted && action != null) {
            startRecording(action)
        } else if (!granted) {
            BaizeToast.show("需要麦克风权限以录制声纹")
        }
    }

    fun requestOrStartRecord(mode: String) {
        if (activeMode != null) {
            stopFlag.set(true)
            return
        }
        if (hasMicPermission()) {
            startRecording(mode)
        } else {
            pendingRecordAction = mode
            micPermLauncher.launch(Manifest.permission.RECORD_AUDIO)
        }
    }

    val curStatus = status
    val enrolled = curStatus?.enrolled == true
    val sampleCount = if (resetOnNextEnroll) 0 else (curStatus?.sampleCount ?: 0)
    val recommended = curStatus?.recommendedSamples ?: 3
    val promptIndex = sampleCount.coerceIn(0, VOICEPRINT_PROMPTS.lastIndex)

    Dialog(
        onDismissRequest = {
            if (activeMode == null && !busyUploading) onDismiss()
        },
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .fillMaxSize()
                .background(Color(0x421E3140))
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = { if (activeMode == null && !busyUploading) onDismiss() }
                )
                .padding(horizontal = 18.dp, vertical = 28.dp)
        ) {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = 650.dp)
                    .baizeGlass(style = GlassStyle.Strong, cornerRadius = 24.dp)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 20.dp, vertical = 18.dp)
            ) {
                // 标题栏
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Icon(
                        imageVector = Icons.Default.GraphicEq,
                        contentDescription = null,
                        tint = BaizeColors.TealAction,
                        modifier = Modifier.size(20.dp)
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = "主人声纹认主与隐私保护",
                        color = BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 17.sp,
                        letterSpacing = 0.04.em,
                        modifier = Modifier.weight(1f)
                    )
                    IconButton(
                        onClick = {
                            stopFlag.set(true)
                            onDismiss()
                        },
                        modifier = Modifier.size(30.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "关闭",
                            tint = BaizeColors.InkMuted,
                            modifier = Modifier.size(18.dp)
                        )
                    }
                }

                Spacer(Modifier.height(6.dp))
                Text(
                    text = "录入你的声纹后，语音伴聊时白泽会自动辨认说话对象：识别为主人正常引用记忆；识别为陌生访客立即隐藏你的所有记忆与隐私。",
                    color = BaizeColors.InkSecondary,
                    fontSize = 12.sp,
                    lineHeight = 18.sp
                )

                Spacer(Modifier.height(14.dp))

                if (loading) {
                    Box(
                        contentAlignment = Alignment.Center,
                        modifier = Modifier.fillMaxWidth().padding(vertical = 24.dp)
                    ) {
                        CircularProgressIndicator(
                            color = BaizeColors.TealAction,
                            strokeWidth = 2.4.dp,
                            modifier = Modifier.size(28.dp)
                        )
                    }
                } else {
                    // 状态总览与保护开关卡
                    Surface(
                        color = Color(0xCCFFFFFF),
                        shape = RoundedCornerShape(16.dp),
                        border = BorderStroke(1.dp, Color(0x66B8D4CA)),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(modifier = Modifier.padding(14.dp)) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(
                                        text = if (enrolled) {
                                            "主人声纹已建档（${curStatus?.sampleCount ?: 0}/${recommended} 句）"
                                        } else {
                                            "尚未录入主人声纹"
                                        },
                                        color = BaizeColors.InkPrimary,
                                        fontFamily = FontFamily.Serif,
                                        fontWeight = FontWeight.Medium,
                                        fontSize = 14.sp
                                    )
                                    Spacer(Modifier.height(2.dp))
                                    Text(
                                        text = when {
                                            curStatus == null -> "暂未连接后端服务，请检查网络或登录状态"
                                            !curStatus.modelPresent -> "后端尚未检测到声纹模型文件"
                                            enrolled && curStatus.enabled -> "访客声纹保护已开启 · 仅存脱敏特征向量"
                                            enrolled -> "访客声纹保护已暂停 · 可随时重新开启"
                                            else -> "请按下方引导自然朗读 3 句话完成建档"
                                        },
                                        color = BaizeColors.InkMuted,
                                        fontSize = 11.5.sp
                                    )
                                }
                                if (enrolled && curStatus != null) {
                                    Switch(
                                        checked = curStatus.enabled,
                                        onCheckedChange = { next ->
                                            scope.launch {
                                                repo.updateVoiceprintSettings(enabled = next)
                                                    .onSuccess { updated ->
                                                        status = updated
                                                        onStatusChanged(updated)
                                                        BaizeToast.show(if (next) "已开启访客声纹保护" else "已暂停访客声纹保护")
                                                    }
                                                    .onFailure { BaizeToast.show(it.message ?: "设置更新失败") }
                                            }
                                        },
                                        colors = SwitchDefaults.colors(
                                            checkedThumbColor = Color.White,
                                            checkedTrackColor = BaizeColors.TealAction
                                        )
                                    )
                                }
                            }

                            if (enrolled && curStatus != null) {
                                Spacer(Modifier.height(10.dp))
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                                    modifier = Modifier.fillMaxWidth()
                                ) {
                                    Text(
                                        text = "识别严格度",
                                        color = BaizeColors.InkSecondary,
                                        fontSize = 12.sp
                                    )
                                    listOf(
                                        "relaxed" to "宽松",
                                        "balanced" to "标准",
                                        "strict" to "严格"
                                    ).forEach { (key, label) ->
                                        val selected = curStatus.sensitivity == key
                                        Box(
                                            contentAlignment = Alignment.Center,
                                            modifier = Modifier
                                                .weight(1f)
                                                .height(28.dp)
                                                .clip(RoundedCornerShape(999.dp))
                                                .background(if (selected) BaizeColors.TealAction else Color(0x181F4452))
                                                .clickable {
                                                    scope.launch {
                                                        repo.updateVoiceprintSettings(sensitivity = key)
                                                            .onSuccess { updated ->
                                                                status = updated
                                                                onStatusChanged(updated)
                                                                BaizeToast.show("已切换为「$label」识别灵敏度")
                                                            }
                                                            .onFailure { BaizeToast.show(it.message ?: "切换失败") }
                                                    }
                                                }
                                        ) {
                                            Text(
                                                text = label,
                                                color = if (selected) Color.White else BaizeColors.InkSecondary,
                                                fontSize = 11.5.sp,
                                                fontWeight = if (selected) FontWeight.Medium else FontWeight.Normal
                                            )
                                        }
                                    }
                                }
                            }
                        }
                    }

                    Spacer(Modifier.height(14.dp))

                    // 声纹录入引导卡
                    Surface(
                        color = Color(0xD8F8FCFA),
                        shape = RoundedCornerShape(16.dp),
                        border = BorderStroke(1.dp, Color(0x669AC5B8)),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(
                            horizontalAlignment = Alignment.CenterHorizontally,
                            modifier = Modifier.padding(14.dp)
                        ) {
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.SpaceBetween,
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Text(
                                    text = if (sampleCount >= recommended && !resetOnNextEnroll) {
                                        "声纹样本已齐全（可补充或重录）"
                                    } else {
                                        "请朗读第 ${sampleCount + 1}/$recommended 句"
                                    },
                                    color = BaizeColors.AccentText,
                                    fontFamily = FontFamily.Serif,
                                    fontWeight = FontWeight.Medium,
                                    fontSize = 13.sp
                                )
                                Row(horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                                    repeat(recommended) { idx ->
                                        Box(
                                            modifier = Modifier
                                                .size(width = 18.dp, height = 5.dp)
                                                .clip(RoundedCornerShape(3.dp))
                                                .background(
                                                    if (idx < sampleCount) BaizeColors.TealAction else Color(0x332D5865)
                                                )
                                        )
                                    }
                                }
                            }

                            Spacer(Modifier.height(10.dp))
                            Text(
                                text = "「${VOICEPRINT_PROMPTS[promptIndex]}」",
                                color = BaizeColors.InkPrimary,
                                fontFamily = FontFamily.Serif,
                                fontSize = 14.5.sp,
                                lineHeight = 22.sp,
                                textAlign = TextAlign.Center,
                                modifier = Modifier.fillMaxWidth()
                            )

                            if (activeMode != null) {
                                Spacer(Modifier.height(10.dp))
                                VoiceprintMiniWaveBar(level = liveRms, modifier = Modifier.fillMaxWidth().height(26.dp))
                                Spacer(Modifier.height(4.dp))
                                Text(
                                    text = String.format("正在收音 %.1fs · 读完后点击停止即可", elapsedSec),
                                    color = BaizeColors.TealAction,
                                    fontSize = 11.5.sp
                                )
                            }

                            lastEnrollHint?.let { hint ->
                                Spacer(Modifier.height(8.dp))
                                Text(
                                    text = hint,
                                    color = BaizeColors.AccentText,
                                    fontSize = 11.5.sp,
                                    textAlign = TextAlign.Center
                                )
                            }

                            Spacer(Modifier.height(12.dp))
                            Button(
                                onClick = { requestOrStartRecord("enroll") },
                                enabled = !busyUploading && activeMode != "verify",
                                shape = RoundedCornerShape(14.dp),
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = if (activeMode == "enroll") Color(0xFFB85249) else BaizeColors.TealAction,
                                    contentColor = Color.White
                                ),
                                modifier = Modifier.fillMaxWidth().height(44.dp)
                            ) {
                                Icon(
                                    imageVector = if (activeMode == "enroll") Icons.Default.Stop else Icons.Default.Mic,
                                    contentDescription = null,
                                    modifier = Modifier.size(18.dp)
                                )
                                Spacer(Modifier.width(6.dp))
                                Text(
                                    text = when {
                                        busyUploading && activeMode == null -> "正在提取声纹特征…"
                                        activeMode == "enroll" -> "说完了，停止并录入"
                                        resetOnNextEnroll -> "重新开始录制第 1 句"
                                        sampleCount == 0 -> "开始录制第 1 句声纹"
                                        sampleCount < recommended -> "继续录制第 ${sampleCount + 1} 句"
                                        else -> "追加一句强化声纹"
                                    },
                                    fontFamily = FontFamily.Serif,
                                    fontSize = 13.5.sp
                                )
                            }
                        }
                    }

                    // 当场试测区（录入至少 1 句后可用）
                    if (enrolled) {
                        Spacer(Modifier.height(12.dp))
                        Surface(
                            color = Color(0xCCFFFFFF),
                            shape = RoundedCornerShape(16.dp),
                            border = BorderStroke(1.dp, Color(0x55B8D4CA)),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Column(modifier = Modifier.padding(14.dp)) {
                                Text(
                                    text = "当场试测：看看白泽能不能认出你",
                                    color = BaizeColors.InkPrimary,
                                    fontFamily = FontFamily.Serif,
                                    fontWeight = FontWeight.Medium,
                                    fontSize = 13.5.sp
                                )
                                Spacer(Modifier.height(4.dp))
                                Text(
                                    text = "自己说一句或请旁边朋友说一句（2~4 秒），实时查看相似度与身份判定结果。",
                                    color = BaizeColors.InkMuted,
                                    fontSize = 11.5.sp,
                                    lineHeight = 17.sp
                                )
                                Spacer(Modifier.height(10.dp))
                                OutlinedButton(
                                    onClick = { requestOrStartRecord("verify") },
                                    enabled = !busyUploading && activeMode != "enroll",
                                    shape = RoundedCornerShape(12.dp),
                                    border = BorderStroke(
                                        1.dp,
                                        if (activeMode == "verify") Color(0xFFB85249) else BaizeColors.TealAction
                                    ),
                                    modifier = Modifier.fillMaxWidth().height(40.dp)
                                ) {
                                    Text(
                                        text = if (activeMode == "verify") "停止并查看识别结果" else "说一句试试认主",
                                        color = if (activeMode == "verify") Color(0xFFB85249) else BaizeColors.TealAction,
                                        fontFamily = FontFamily.Serif,
                                        fontSize = 13.sp
                                    )
                                }

                                lastVerifyResult?.let { vr ->
                                    Spacer(Modifier.height(10.dp))
                                    val (badgeBg, badgeTextColor, titleText) = when (vr.role) {
                                        "owner" -> Triple(
                                            Color(0x222A7A6F),
                                            Color(0xFF1F6359),
                                            "✓ 已识别为主人（${vr.ownerName ?: "本人"}）"
                                        )
                                        "uncertain" -> Triple(
                                            Color(0x22C48A2C),
                                            Color(0xFF8C5B12),
                                            "? 声音处于灰区 · 将温和核实身份"
                                        )
                                        "guest" -> Triple(
                                            Color(0x22B85249),
                                            Color(0xFF8F3831),
                                            "陌生访客 · 已自动触发隐私隔离"
                                        )
                                        "too_short" -> Triple(
                                            Color(0x1A526873),
                                            BaizeColors.InkSecondary,
                                            "有效人声偏短 · 请多说几个字再试"
                                        )
                                        else -> Triple(
                                            Color(0x1A526873),
                                            BaizeColors.InkSecondary,
                                            vr.reason.ifBlank { "暂无法完成比对" }
                                        )
                                    }
                                    val simStr = vr.confidence?.let { "相似度 ${(it * 100).toInt()}%" }
                                    Column(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .clip(RoundedCornerShape(12.dp))
                                            .background(badgeBg)
                                            .padding(horizontal = 12.dp, vertical = 9.dp)
                                    ) {
                                        Row(
                                            verticalAlignment = Alignment.CenterVertically,
                                            horizontalArrangement = Arrangement.SpaceBetween,
                                            modifier = Modifier.fillMaxWidth()
                                        ) {
                                            Text(
                                                text = titleText,
                                                color = badgeTextColor,
                                                fontWeight = FontWeight.SemiBold,
                                                fontSize = 12.5.sp
                                            )
                                            if (simStr != null) {
                                                Text(
                                                    text = simStr,
                                                    color = badgeTextColor,
                                                    fontWeight = FontWeight.Medium,
                                                    fontSize = 12.sp
                                                )
                                            }
                                        }
                                        if (vr.reason.isNotBlank()) {
                                            Spacer(Modifier.height(3.dp))
                                            Text(
                                                text = vr.reason,
                                                color = BaizeColors.InkSecondary,
                                                fontSize = 11.5.sp
                                            )
                                        }
                                    }
                                }
                            }
                        }

                        Spacer(Modifier.height(10.dp))
                        Row(
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            TextButton(
                                onClick = {
                                    resetOnNextEnroll = true
                                    lastEnrollHint = "已准备重新录入，请点击上方按钮录制新的第 1 句"
                                    lastVerifyResult = null
                                },
                                enabled = activeMode == null && !busyUploading
                            ) {
                                Text("重新录入声纹", color = BaizeColors.InkSecondary, fontSize = 12.sp)
                            }
                            TextButton(
                                onClick = {
                                    scope.launch {
                                        repo.deleteVoiceprint()
                                            .onSuccess { cleared ->
                                                status = cleared
                                                resetOnNextEnroll = false
                                                lastEnrollHint = null
                                                lastVerifyResult = null
                                                onStatusChanged(cleared)
                                                BaizeToast.show("已彻底删除声纹特征向量")
                                            }
                                            .onFailure { BaizeToast.show(it.message ?: "删除失败") }
                                    }
                                },
                                enabled = activeMode == null && !busyUploading
                            ) {
                                Icon(
                                    imageVector = Icons.Default.DeleteOutline,
                                    contentDescription = null,
                                    tint = Color(0xFFB85249),
                                    modifier = Modifier.size(15.dp)
                                )
                                Spacer(Modifier.width(3.dp))
                                Text("删除声纹", color = Color(0xFFB85249), fontSize = 12.sp)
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
private fun VoiceprintMiniWaveBar(
    level: Float,
    modifier: Modifier = Modifier
) {
    Canvas(modifier = modifier) {
        val barCount = 19
        val spacing = size.width / barCount
        val barWidth = (spacing * 0.42f).coerceAtLeast(3f)
        val centerY = size.height / 2f
        for (i in 0 until barCount) {
            val distFromCenter = abs(i - barCount / 2f) / (barCount / 2f)
            val wave = (0.35f + 0.65f * abs(sin((i * 0.7f + level * 9f).toDouble())).toFloat())
            val h = (size.height * (0.22f + 0.78f * level * (1f - distFromCenter * 0.55f) * wave))
                .coerceIn(4f, size.height)
            drawRoundRect(
                color = BaizeColors.TealAction.copy(alpha = 0.75f),
                topLeft = Offset(i * spacing + (spacing - barWidth) / 2f, centerY - h / 2f),
                size = Size(barWidth, h),
                cornerRadius = CornerRadius(barWidth / 2f, barWidth / 2f)
            )
        }
    }
}
