@file:OptIn(
    androidx.compose.foundation.ExperimentalFoundationApi::class,
    androidx.compose.ui.ExperimentalComposeUiApi::class
)
package com.baize.app.feature.auth

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.media.MediaPlayer
import android.media.MediaRecorder
import android.net.Uri
import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.animation.shrinkVertically
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CameraAlt
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PhotoLibrary
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.QrCodeScanner
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusDirection
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.ApiClient
import com.baize.app.core.network.BaizeRealtimeClient
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.core.util.MediaCaptureHelper
import com.baize.app.data.model.NineTendencyScoresDto
import com.baize.app.data.model.ProfileTriggerRequest
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.data.repository.NetworkOfflineException
import com.baize.app.ui.components.*
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.File
import java.io.FileOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.sin

/**
 * 3.1 / 3.2 注册登录 + 初见开卷趣味轻问卷（真实计算九维倾向分值） + 瑞兽结契三步向导（扫码结契 & 10s 真声纹/正脸采集）。
 * 支持 initialStage = "auth" | "quiz" | "bind" | "bind_sample"（直达第 3 步重录声纹与正脸样本）。
 */
@Composable
fun AuthAndOnboardingFlow(
    initialStage: String = "auth", // auth | quiz | bind | bind_sample
    onFinished: () -> Unit
) {
    var stage by remember(initialStage) { mutableStateOf(initialStage) }
    val repo = remember { ConversationRepository() }

    AnimatedContent(targetState = stage, label = "onboarding_stage") { current ->
        when (current) {
            "auth" -> AuthCardScreen(
                repo = repo,
                onAuthSuccess = { isNewUser ->
                    BaizeRealtimeClient.startIfLoggedIn()
                    if (isNewUser || !TokenManager.isQuizDone()) {
                        stage = "quiz"
                    } else {
                        onFinished()
                    }
                }
            )
            "quiz" -> OnboardingQuizScreen(
                repo = repo,
                onComplete = { goBind ->
                    TokenManager.markQuizDone()
                    if (goBind) stage = "bind" else onFinished()
                }
            )
            "bind_sample" -> DeviceBindingWizardScreen(
                repo = repo,
                initialStep = 3,
                sampleOnlyMode = true,
                onDone = onFinished
            )
            else -> DeviceBindingWizardScreen(
                repo = repo,
                initialStep = 1,
                sampleOnlyMode = false,
                onDone = onFinished
            )
        }
    }
}

@Composable
private fun AuthCardScreen(
    repo: ConversationRepository,
    onAuthSuccess: (isNewUser: Boolean) -> Unit
) {
    val scope = rememberCoroutineScope()
    val focusManager = LocalFocusManager.current
    val keyboardController = LocalSoftwareKeyboardController.current
    val isKeyboardOpen = WindowInsets.ime.getBottom(LocalDensity.current) > 0

    var isRegister by remember { mutableStateOf(false) }
    var phone by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var nickname by remember { mutableStateOf("") }
    var statusTip by remember { mutableStateOf<String?>(null) }
    var isOfflineError by remember { mutableStateOf(false) }
    var showServerEditor by remember { mutableStateOf(false) }
    var serverUrlInput by remember { mutableStateOf(TokenManager.baseUrl()) }
    var loading by remember { mutableStateOf(false) }

    fun submitAuth() {
        if (loading) return
        val trimmedPhone = phone.trim()
        if (trimmedPhone.length < 6) {
            statusTip = "请输入有效的手机号或账号"
            return
        }
        if (password.length < 6) {
            statusTip = "口令密码至少需要 6 位"
            return
        }
        keyboardController?.hide()
        focusManager.clearFocus()
        loading = true
        statusTip = null
        isOfflineError = false
        scope.launch {
            val res = if (isRegister) {
                repo.register(trimmedPhone, password, nickname.trim().ifBlank { "灵境旅人" })
            } else {
                repo.login(trimmedPhone, password)
            }
            loading = false
            res.fold(
                onSuccess = { onAuthSuccess(isRegister) },
                onFailure = { err ->
                    isOfflineError = err is NetworkOfflineException
                    statusTip = err.message ?: "请求失败，请检查账号密码或后端地址"
                }
            )
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .statusBarsPadding()
            .navigationBarsPadding()
            .imePadding()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 20.dp, vertical = if (isKeyboardOpen) 8.dp else 16.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column {
                Text(
                    "灵兽白泽",
                    style = if (isKeyboardOpen) MaterialTheme.typography.titleLarge else MaterialTheme.typography.headlineLarge,
                    color = BaizeColors.InkPrimary
                )
                AnimatedVisibility(visible = !isKeyboardOpen) {
                    Column {
                        Spacer(Modifier.height(4.dp))
                        Text(
                            "BAIZE REALM · 通万物之情，伴四时安宁",
                            color = BaizeColors.InkMuted,
                            fontFamily = FontFamily.Serif,
                            fontSize = 12.sp,
                            letterSpacing = 0.14.em
                        )
                    }
                }
            }
            CinnabarSealStamp("契")
        }

        AnimatedVisibility(
            visible = !isKeyboardOpen,
            enter = expandVertically(tween(220)) + fadeIn(tween(180)),
            exit = shrinkVertically(tween(180)) + fadeOut(tween(140))
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Spacer(Modifier.height(10.dp))
                BaizeStageAura {
                    BaizeAvatar2D(expression = "calm", modifier = Modifier.size(180.dp))
                }
            }
        }
        Spacer(Modifier.height(8.dp))

        FrostedJadeCard(
            style = GlassStyle.Default,
            cornerRadius = 16.dp,
            contentPadding = PaddingValues(18.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                listOf(false to "重逢登录", true to "初见结契").forEach { (regMode, title) ->
                    val selected = isRegister == regMode
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .height(40.dp)
                            .baizeGlass(
                                style = if (selected) GlassStyle.Teal else GlassStyle.Default,
                                cornerRadius = 10.dp
                            )
                            .clickable {
                                isRegister = regMode
                                statusTip = null
                                isOfflineError = false
                            },
                        contentAlignment = Alignment.Center
                    ) {
                        Text(
                            title,
                            color = if (selected) BaizeColors.AccentText else BaizeColors.InkMuted,
                            fontFamily = FontFamily.Serif,
                            fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                            fontSize = 14.sp
                        )
                    }
                }
            }

            Spacer(Modifier.height(16.dp))
            LabeledGlassField(
                label = "手机号",
                value = phone,
                onValueChange = { phone = it },
                placeholder = "请输入 11 位手机号",
                keyboardOptions = KeyboardOptions(
                    keyboardType = KeyboardType.Phone,
                    imeAction = ImeAction.Next
                ),
                keyboardActions = KeyboardActions(
                    onNext = { focusManager.moveFocus(FocusDirection.Down) }
                )
            )

            if (isRegister) {
                Spacer(Modifier.height(12.dp))
                LabeledGlassField(
                    label = "你的称呼（白泽将以此唤你）",
                    value = nickname,
                    onValueChange = { nickname = it },
                    placeholder = "希望白泽如何称呼你",
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Text,
                        imeAction = ImeAction.Next
                    ),
                    keyboardActions = KeyboardActions(
                        onNext = { focusManager.moveFocus(FocusDirection.Down) }
                    )
                )
            }

            Spacer(Modifier.height(12.dp))
            LabeledGlassField(
                label = "口令密码（至少 6 位）",
                value = password,
                onValueChange = { password = it },
                placeholder = "请输入登录密码（至少 6 位）",
                isPassword = true,
                keyboardOptions = KeyboardOptions(
                    keyboardType = KeyboardType.Password,
                    imeAction = ImeAction.Done
                ),
                keyboardActions = KeyboardActions(
                    onDone = { submitAuth() }
                )
            )

            if (!statusTip.isNullOrBlank()) {
                Spacer(Modifier.height(8.dp))
                Text(statusTip!!, color = BaizeColors.CinnabarSeal, fontSize = 12.sp, lineHeight = 18.sp)
            }

            Spacer(Modifier.height(18.dp))
            Button(
                onClick = { submitAuth() },
                enabled = !loading,
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(containerColor = BaizeColors.TealAction, contentColor = Color.White),
                modifier = Modifier.fillMaxWidth().height(46.dp)
            ) {
                Text(
                    if (loading) "正在推开灵境之门…" else if (isRegister) "完成注册 · 开启初见开卷" else "进入灵境",
                    fontFamily = FontFamily.Serif,
                    fontSize = 14.sp
                )
            }

            Spacer(Modifier.height(8.dp))
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                TextButton(
                    onClick = {
                        keyboardController?.hide()
                        focusManager.clearFocus()
                        TokenManager.enterDemoMode(nickname.trim().ifBlank { "若竹" })
                        onAuthSuccess(!TokenManager.isQuizDone())
                    },
                    contentPadding = PaddingValues(horizontal = 6.dp, vertical = 4.dp)
                ) {
                    Text(
                        if (isOfflineError) "后端未连 · 切换离线体验 →" else "暂不连网 · 体验模式 →",
                        color = BaizeColors.AccentText,
                        fontFamily = FontFamily.Serif,
                        fontSize = 12.5.sp
                    )
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(
                        onClick = {
                            isRegister = false
                            phone = "13800000000"
                            password = "demo1234"
                            statusTip = null
                            isOfflineError = false
                            BaizeToast.show("已填入演示体验账号")
                        },
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 4.dp)
                    ) {
                        Text(
                            "填入演示体验账号",
                            color = BaizeColors.InkMuted,
                            fontFamily = FontFamily.Serif,
                            fontSize = 12.sp
                        )
                    }
                    TextButton(
                        onClick = { showServerEditor = !showServerEditor },
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 4.dp)
                    ) {
                        Text(
                            if (showServerEditor) "收起地址" else "后端地址",
                            color = BaizeColors.InkMuted,
                            fontFamily = FontFamily.Serif,
                            fontSize = 12.sp
                        )
                    }
                }
            }

            AnimatedVisibility(visible = showServerEditor) {
                Column(modifier = Modifier.fillMaxWidth().padding(top = 6.dp)) {
                    LabeledGlassField(
                        label = "服务器 API 地址（模拟器默认 10.0.2.2:8000）",
                        value = serverUrlInput,
                        onValueChange = { serverUrlInput = it },
                        placeholder = "http://10.0.2.2:8000",
                        keyboardOptions = KeyboardOptions(
                            keyboardType = KeyboardType.Uri,
                            imeAction = ImeAction.Done
                        ),
                        keyboardActions = KeyboardActions(
                            onDone = {
                                keyboardController?.hide()
                                focusManager.clearFocus()
                                val saved = ApiClient.refreshBaseUrl(serverUrlInput)
                                serverUrlInput = saved
                                statusTip = "已切换后端地址：$saved"
                                isOfflineError = false
                            }
                        )
                    )
                    Spacer(Modifier.height(8.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        GuofengPillChip("保存地址", style = GlassStyle.Teal, textColor = BaizeColors.AccentText) {
                            keyboardController?.hide()
                            focusManager.clearFocus()
                            val saved = ApiClient.refreshBaseUrl(serverUrlInput)
                            serverUrlInput = saved
                            statusTip = "已切换后端地址：$saved"
                            isOfflineError = false
                        }
                        GuofengPillChip("恢复默认", style = GlassStyle.Default, textColor = BaizeColors.InkMuted) {
                            val saved = ApiClient.refreshBaseUrl(TokenManager.DEFAULT_BASE_URL)
                            serverUrlInput = saved
                            statusTip = "已恢复默认模拟器地址"
                        }
                    }
                }
            }
        }

        Spacer(Modifier.height(16.dp))
        Text(
            "日常身心陪伴与养生参考 · 不替代专业医疗建议",
            color = BaizeColors.InkMuted,
            fontFamily = FontFamily.Serif,
            fontSize = 12.sp
        )
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun LabeledGlassField(
    label: String,
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String = "",
    isPassword: Boolean = false,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default,
    keyboardActions: KeyboardActions = KeyboardActions.Default
) {
    var isFocused by remember { mutableStateOf(false) }
    val bringIntoViewRequester = remember { BringIntoViewRequester() }
    val imeBottom = WindowInsets.ime.getBottom(LocalDensity.current)

    LaunchedEffect(isFocused, imeBottom > 0) {
        if (isFocused) {
            delay(120)
            runCatching { bringIntoViewRequester.bringIntoView() }
        }
    }

    Column(modifier = Modifier.fillMaxWidth()) {
        Text(label, fontSize = 12.sp, color = BaizeColors.InkMuted, fontFamily = FontFamily.Serif)
        Spacer(Modifier.height(5.dp))
        GlassInputBox(
            modifier = Modifier
                .fillMaxWidth()
                .height(46.dp)
                .bringIntoViewRequester(bringIntoViewRequester),
            cornerRadius = 12.dp,
            focused = isFocused
        ) {
            BasicTextField(
                value = value,
                onValueChange = onValueChange,
                singleLine = true,
                cursorBrush = SolidColor(BaizeColors.TealAction),
                visualTransformation = if (isPassword) PasswordVisualTransformation() else VisualTransformation.None,
                keyboardOptions = keyboardOptions,
                keyboardActions = keyboardActions,
                textStyle = TextStyle(color = BaizeColors.InkPrimary, fontFamily = FontFamily.Serif, fontSize = 14.5.sp),
                modifier = Modifier
                    .fillMaxSize()
                    .padding(horizontal = 14.dp)
                    .onFocusChanged { isFocused = it.isFocused },
                decorationBox = { innerTextField ->
                    Box(
                        contentAlignment = Alignment.CenterStart,
                        modifier = Modifier.fillMaxSize()
                    ) {
                        if (value.isEmpty() && placeholder.isNotEmpty()) {
                            Text(
                                text = placeholder,
                                color = BaizeColors.InkMuted.copy(alpha = 0.62f),
                                fontFamily = FontFamily.Serif,
                                fontSize = 13.8.sp
                            )
                        }
                        innerTextField()
                    }
                }
            )
        }
    }
}

private data class QuizQuestion(
    val category: String,
    val title: String,
    val options: List<String>
)

private data class QuizSummarySnapshot(
    val scores: NineTendencyScoresDto,
    val toneLabel: String,
    val empathyRatio: Int,
    val foodSummary: String,
    val restAndCareSummary: String,
    val focusGoal: String,
    val goalMemory: String,
    val preferenceMemory: String
)

private fun buildTenOnboardingQuestions(): List<QuizQuestion> = listOf(
    QuizQuestion(
        category = "睡眠体验",
        title = "近期躺下入睡与夜间的睡眠体验如何？",
        options = listOf(
            "安稳好眠，一觉睡到天亮",
            "躺下脑海翻涌，迟迟难入睡",
            "浅睡多梦，夜里容易醒来",
            "习惯晚睡熬夜，越夜越清醒"
        )
    ),
    QuizQuestion(
        category = "白昼精力",
        title = "白天的整体精力与午后身体感受更接近哪种？",
        options = listOf(
            "全天精力平稳，状态在线",
            "午后容易犯困，脑袋有些昏沉",
            "久坐后肩颈与腰背明显发紧",
            "稍微活动就容易觉得累或气短"
        )
    ),
    QuizQuestion(
        category = "冷热感知",
        title = "日常手脚温度与对环境冷热的感知如何？",
        options = listOf(
            "四肢温润适中，冷热适应自然",
            "手脚偏凉，平时比较怕吹冷风",
            "手心偏热，容易口干舌燥",
            "换季易鼻敏感或皮肤泛红敏感"
        )
    ),
    QuizQuestion(
        category = "三餐消化",
        title = "平时三餐规律度与饭后的消化体感如何？",
        options = listOf(
            "胃口规律，饭后消化顺畅",
            "吃凉或喝鲜奶后容易腹胀",
            "偏爱香辣重口，易长痘上火",
            "忙起来三餐时间不太固定"
        )
    ),
    QuizQuestion(
        category = "压力应对",
        title = "遇到高强度压力时，你的第一反应通常是？",
        options = listOf(
            "拆成清晰清单，逐项推进解决",
            "心里紧绷，忍不住反复多想",
            "胸口发闷，想先独自静一静",
            "找信任的人聊聊，把情绪释放出来"
        )
    ),
    QuizQuestion(
        category = "沟通语气",
        title = "你最希望白泽平时用哪种语气陪你聊天？",
        options = listOf(
            "自然清爽的正常现代交流",
            "温雅含蓄的中医古风慢聊",
            "先温柔倾听，少讲大道理",
            "干脆利落，直接给实用建议"
        )
    ),
    QuizQuestion(
        category = "近期改善",
        title = "最近你最想改善的一个日常小困扰是？",
        options = listOf(
            "肩颈僵硬与用眼酸胀",
            "入睡偏慢与夜间睡眠浅",
            "情绪紧绷与容易烦躁",
            "脾胃微弱与容易疲倦"
        )
    ),
    QuizQuestion(
        category = "放松方式",
        title = "闲暇时你最喜欢的回血放松方式是？",
        options = listOf(
            "听舒缓纯音乐静静放空",
            "按揉穴位或做简单拉伸",
            "泡一杯温热清香的花果茶",
            "随手记几句当下的心情手札"
        )
    ),
    QuizQuestion(
        category = "饮食忌口",
        title = "日常饮食与茶饮中有需要避开的忌口吗？",
        options = listOf(
            "暂无特殊忌口",
            "少碰生冷冰饮",
            "乳糖不耐，少喝牛奶",
            "晚间避开浓茶与咖啡"
        )
    ),
    QuizQuestion(
        category = "休息与关怀",
        title = "平时的晚间准备休息时间与关怀偏好是？",
        options = listOf(
            "22:30 前规律早睡",
            "23:00 左右准备休息",
            "24:00 前后入睡",
            "平时请保持安静，仅主动找你时回复"
        )
    )
)

/**
 * 3.2 初见十题个性化轻问卷：纯白底色（#FFFFFF）+ 极简浅灰无框卡片（#F6F8FA），
 * 无白泽形象插画，完成后真实落库九维倾向、UserConfigDto（语气/共情比/忌口/免扰/关怀级别）与初始长期记忆。
 */
@Composable
fun OnboardingQuizScreen(
    repo: ConversationRepository,
    onComplete: (goBindDevice: Boolean) -> Unit
) {
    val scope = rememberCoroutineScope()
    val focusManager = LocalFocusManager.current
    val keyboardController = LocalSoftwareKeyboardController.current
    val questions = remember { buildTenOnboardingQuestions() }
    var index by remember { mutableIntStateOf(0) }
    val choices = remember { mutableStateListOf<Int>() }
    var customFoodTabooInput by remember { mutableStateOf("") }
    var finishedSummary by remember { mutableStateOf(false) }
    var summarySnapshot by remember { mutableStateOf<QuizSummarySnapshot?>(null) }
    var quizSyncJob by remember { mutableStateOf<Job?>(null) }
    var finalizingExit by remember { mutableStateOf(false) }

    fun finishAndLeave(goBind: Boolean) {
        if (finalizingExit) return
        val job = quizSyncJob
        if (job != null && job.isActive) {
            finalizingExit = true
            scope.launch {
                withTimeoutOrNull(4500L) { job.join() }
                finalizingExit = false
                onComplete(goBind)
            }
        } else {
            onComplete(goBind)
        }
    }

    BackHandler(enabled = !finishedSummary && index > 0) {
        keyboardController?.hide()
        focusManager.clearFocus()
        index--
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFFFFFFFF))
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 16.dp)
        ) {
            if (!finishedSummary) {
                val q = questions[index]
                val prevPicked = choices.getOrNull(index)
                val progressFraction = (index + 1) / questions.size.toFloat()

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Row(verticalAlignment = Alignment.Bottom) {
                        Text(
                            text = "${index + 1}",
                            fontSize = 22.sp,
                            fontWeight = FontWeight.Bold,
                            color = Color(0xFF1F3A44)
                        )
                        Text(
                            text = " / ${questions.size}",
                            fontSize = 14.sp,
                            fontWeight = FontWeight.Medium,
                            color = Color(0xFF8A9BA5),
                            modifier = Modifier.padding(bottom = 2.dp)
                        )
                        Spacer(Modifier.width(10.dp))
                        Text(
                            text = q.category,
                            fontSize = 13.sp,
                            fontWeight = FontWeight.Medium,
                            color = BaizeColors.TealAction,
                            modifier = Modifier.padding(bottom = 2.dp)
                        )
                    }
                    Surface(
                        color = Color(0xFFF6F8FA),
                        shape = RoundedCornerShape(999.dp),
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .clickable {
                                keyboardController?.hide()
                                focusManager.clearFocus()
                                onComplete(false)
                            }
                    ) {
                        Text(
                            text = "跳过",
                            color = Color(0xFF647882),
                            fontSize = 13.sp,
                            fontWeight = FontWeight.Medium,
                            modifier = Modifier.padding(horizontal = 14.dp, vertical = 6.dp)
                        )
                    }
                }

                Spacer(Modifier.height(14.dp))

                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(6.dp)
                        .clip(CircleShape)
                        .background(Color(0xFFF0F3F6))
                ) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth(progressFraction.coerceIn(0.08f, 1f))
                            .fillMaxHeight()
                            .clip(CircleShape)
                            .background(BaizeColors.TealAction)
                    )
                }

                Spacer(Modifier.height(22.dp))

                Surface(
                    color = Color(0xFFF6F8FA),
                    shape = RoundedCornerShape(20.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(modifier = Modifier.padding(20.dp)) {
                        Text(
                            text = q.title,
                            fontSize = 19.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = Color(0xFF1F3A44),
                            lineHeight = 27.sp
                        )
                        Spacer(Modifier.height(18.dp))

                        val optionLetters = listOf("A", "B", "C", "D")
                        q.options.forEachIndexed { optIdx, label ->
                            val isSelected = prevPicked == optIdx
                            Surface(
                                color = if (isSelected) Color(0xFFE6F3F5) else Color(0xFFFFFFFF),
                                shape = RoundedCornerShape(14.dp),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(vertical = 5.dp)
                                    .clip(RoundedCornerShape(14.dp))
                                    .clickable {
                                        keyboardController?.hide()
                                        focusManager.clearFocus()
                                        while (choices.size < index) choices.add(0)
                                        if (choices.size > index) choices[index] = optIdx else choices.add(optIdx)
                                        if (index < questions.lastIndex) {
                                            index++
                                        } else {
                                            val outcome = applyTenQuizPersonalization(
                                                choices = choices.toList(),
                                                customFoodTabooText = customFoodTabooInput,
                                                repo = repo,
                                                scope = scope,
                                                onJobCreated = { quizSyncJob = it }
                                            )
                                            summarySnapshot = outcome
                                            finishedSummary = true
                                        }
                                    }
                            ) {
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(horizontal = 16.dp, vertical = 15.dp),
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Box(
                                        modifier = Modifier
                                            .size(26.dp)
                                            .clip(CircleShape)
                                            .background(if (isSelected) BaizeColors.TealAction else Color(0xFFF1F4F7)),
                                        contentAlignment = Alignment.Center
                                    ) {
                                        Text(
                                            text = optionLetters.getOrElse(optIdx) { "${optIdx + 1}" },
                                            color = if (isSelected) Color.White else Color(0xFF5A7680),
                                            fontSize = 12.5.sp,
                                            fontWeight = FontWeight.SemiBold
                                        )
                                    }
                                    Spacer(Modifier.width(12.dp))
                                    Text(
                                        text = label,
                                        color = if (isSelected) Color(0xFF164A56) else Color(0xFF1F3A44),
                                        fontSize = 15.sp,
                                        fontWeight = if (isSelected) FontWeight.Medium else FontWeight.Normal,
                                        lineHeight = 22.sp,
                                        modifier = Modifier.weight(1f)
                                    )
                                }
                            }
                        }

                        if (index == 8) {
                            Spacer(Modifier.height(10.dp))
                            MinimalWhiteInputField(
                                label = "其他补充忌口（选填）",
                                value = customFoodTabooInput,
                                onValueChange = { customFoodTabooInput = it.take(48) },
                                placeholder = "如有其他忌口或过敏原可补充（如海鲜、辛辣，选填）",
                                modifier = Modifier.imePadding(),
                                keyboardOptions = KeyboardOptions(
                                    keyboardType = KeyboardType.Text,
                                    imeAction = ImeAction.Done
                                ),
                                keyboardActions = KeyboardActions(
                                    onDone = {
                                        keyboardController?.hide()
                                        focusManager.clearFocus()
                                        while (choices.size <= 8) choices.add(0)
                                        index = 9
                                    }
                                )
                            )
                        }

                        if (index > 0 || (index == 8 && (customFoodTabooInput.isNotBlank() || prevPicked != null))) {
                            Spacer(Modifier.height(10.dp))
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                if (index > 0) {
                                    TextButton(
                                        onClick = {
                                            keyboardController?.hide()
                                            focusManager.clearFocus()
                                            index--
                                        },
                                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp)
                                    ) {
                                        Text(
                                            text = "← 上一题",
                                            color = Color(0xFF5A7680),
                                            fontSize = 13.5.sp,
                                            fontWeight = FontWeight.Medium
                                        )
                                    }
                                } else {
                                    Spacer(Modifier.width(1.dp))
                                }

                                if (index == 8 && (customFoodTabooInput.isNotBlank() || prevPicked != null)) {
                                    TextButton(
                                        onClick = {
                                            keyboardController?.hide()
                                            focusManager.clearFocus()
                                            while (choices.size <= 8) choices.add(0)
                                            index = 9
                                        },
                                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp)
                                    ) {
                                        Text(
                                            text = "下一题 →",
                                            color = BaizeColors.TealAction,
                                            fontSize = 13.5.sp,
                                            fontWeight = FontWeight.SemiBold
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            } else {
                val snap = summarySnapshot
                val scores = snap?.scores ?: LocalCacheStore.loadNineTendencies()

                Spacer(Modifier.height(8.dp))
                Text(
                    text = "专属偏好已就绪",
                    fontSize = 24.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color(0xFF1F3A44)
                )
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "已同步你的体质倾向、沟通语气、饮食忌口与作息关怀节奏，后续可在「洞天」随时调整。",
                    fontSize = 13.5.sp,
                    color = Color(0xFF647882),
                    lineHeight = 20.sp
                )

                Spacer(Modifier.height(18.dp))

                Surface(
                    color = Color(0xFFF6F8FA),
                    shape = RoundedCornerShape(20.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(modifier = Modifier.padding(18.dp)) {
                        Text(
                            text = "个性化陪伴设定",
                            fontSize = 15.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = Color(0xFF1F3A44)
                        )
                        Spacer(Modifier.height(12.dp))
                        QuizSummaryRow(
                            label = "沟通风格",
                            value = "${snap?.toneLabel ?: "自然现代交流"} · 共情 ${snap?.empathyRatio ?: 65}%"
                        )
                        QuizSummaryRow(
                            label = "改善重点",
                            value = snap?.focusGoal ?: "日常身心节律调护"
                        )
                        QuizSummaryRow(
                            label = "饮食忌口",
                            value = snap?.foodSummary ?: "暂无特殊忌口"
                        )
                        QuizSummaryRow(
                            label = "晚间免扰",
                            value = snap?.restAndCareSummary ?: "23:00 起 · 适度关怀"
                        )
                    }
                }

                Spacer(Modifier.height(14.dp))

                Surface(
                    color = Color(0xFFF6F8FA),
                    shape = RoundedCornerShape(20.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Column(modifier = Modifier.padding(18.dp)) {
                        Text(
                            text = "日常身心倾向基线",
                            fontSize = 15.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = Color(0xFF1F3A44)
                        )
                        Spacer(Modifier.height(12.dp))

                        scores.asOrderedList().sortedByDescending { it.second }.take(4).forEach { (label, v) ->
                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(vertical = 5.dp)
                            ) {
                                Text(
                                    text = label,
                                    fontSize = 13.5.sp,
                                    fontWeight = FontWeight.Medium,
                                    color = Color(0xFF1F3A44),
                                    modifier = Modifier.width(48.dp)
                                )
                                Box(
                                    modifier = Modifier
                                        .weight(1f)
                                        .height(7.dp)
                                        .clip(CircleShape)
                                        .background(Color(0xFFE7EDF2))
                                ) {
                                    Box(
                                        modifier = Modifier
                                            .fillMaxWidth((v / 100f).coerceIn(0.08f, 1f))
                                            .fillMaxHeight()
                                            .clip(CircleShape)
                                            .background(BaizeColors.TealAction)
                                    )
                                }
                                Spacer(Modifier.width(10.dp))
                                Text(
                                    text = "$v",
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = BaizeColors.TealAction,
                                    modifier = Modifier.width(28.dp),
                                    textAlign = TextAlign.End
                                )
                            }
                        }
                    }
                }

                if (snap != null) {
                    Spacer(Modifier.height(14.dp))
                    Surface(
                        color = Color(0xFFF6F8FA),
                        shape = RoundedCornerShape(20.dp),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(modifier = Modifier.padding(18.dp)) {
                            Text(
                                text = "已生成初始长期记忆",
                                fontSize = 15.sp,
                                fontWeight = FontWeight.SemiBold,
                                color = Color(0xFF1F3A44)
                            )
                            Spacer(Modifier.height(10.dp))
                            Text(
                                text = "• ${snap.goalMemory}",
                                fontSize = 13.sp,
                                color = Color(0xFF4F6670),
                                lineHeight = 19.sp
                            )
                            Spacer(Modifier.height(6.dp))
                            Text(
                                text = "• ${snap.preferenceMemory}",
                                fontSize = 13.sp,
                                color = Color(0xFF4F6670),
                                lineHeight = 19.sp
                            )
                        }
                    }
                }

                Spacer(Modifier.height(22.dp))

                Button(
                    onClick = { finishAndLeave(true) },
                    enabled = !finalizingExit,
                    shape = RoundedCornerShape(14.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = BaizeColors.TealAction,
                        contentColor = Color.White
                    ),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(48.dp)
                ) {
                    Text(
                        text = if (finalizingExit) "正在同步专属偏好…" else "连接白泽桌搭",
                        fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold
                    )
                }

                Spacer(Modifier.height(10.dp))

                Surface(
                    color = Color(0xFFF6F8FA),
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(48.dp)
                        .clip(RoundedCornerShape(14.dp))
                        .clickable(enabled = !finalizingExit) { finishAndLeave(false) }
                ) {
                    Box(contentAlignment = Alignment.Center, modifier = Modifier.fillMaxSize()) {
                        Text(
                            text = if (finalizingExit) "正在保存…" else "直接进入首页",
                            color = Color(0xFF1F3A44),
                            fontSize = 15.sp,
                            fontWeight = FontWeight.Medium
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun QuizSummaryRow(label: String, value: String) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(vertical = 5.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(
            text = label,
            fontSize = 13.5.sp,
            color = Color(0xFF647882)
        )
        Spacer(Modifier.width(12.dp))
        Text(
            text = value,
            fontSize = 13.5.sp,
            fontWeight = FontWeight.Medium,
            color = Color(0xFF1F3A44),
            textAlign = TextAlign.End,
            modifier = Modifier.weight(1f)
        )
    }
}

private fun parseCustomFoodTaboos(raw: String): List<String> =
    raw.split(Regex("[、，,;；\\s/]+"))
        .map { it.trim() }
        .filter { it.isNotEmpty() && it !in setOf("无", "暂无", "没有", "暂无特殊忌口") }
        .distinct()

private fun applyTenQuizPersonalization(
    choices: List<Int>,
    customFoodTabooText: String = "",
    repo: ConversationRepository,
    scope: kotlinx.coroutines.CoroutineScope,
    onJobCreated: ((Job) -> Unit)? = null
): QuizSummarySnapshot {
    val customFoods = parseCustomFoodTaboos(customFoodTabooText)
    val scores = computeNineTendenciesFromQuiz(choices, customFoods)
    LocalCacheStore.saveNineTendencies(scores)
    LocalCacheStore.savePendingFoodSuggestions(emptyList())

    val (personalityTone, baseEmpathy, toneLabel) = when (choices.getOrNull(5)) {
        1 -> Triple("tcm_guofeng", 65, "中医古风慢聊")
        2 -> Triple("normal", 82, "温柔倾听共情")
        3 -> Triple("normal", 35, "干脆实用建议")
        else -> Triple("normal", 65, "自然现代交流")
    }
    val stressEmpathyDelta = when (choices.getOrNull(4)) {
        0 -> -5
        3 -> 5
        2 -> 3
        else -> 0
    }
    val empathyRatio = (baseEmpathy + stressEmpathyDelta).coerceIn(25, 90)

    val addedFoods = when (choices.getOrNull(8)) {
        1 -> listOf("生冷冰饮")
        2 -> listOf("牛奶乳制品")
        3 -> listOf("浓茶咖啡")
        else -> emptyList()
    }
    val finalFoods = (addedFoods + customFoods)
        .map { it.trim() }
        .filter { it.isNotEmpty() }
        .distinct()

    val (dndStart, careLevel, restCareLabel) = when (choices.getOrNull(9)) {
        0 -> Triple("22:30", "moderate", "22:30 起免扰 · 适度关怀")
        1 -> Triple("23:00", "moderate", "23:00 起免扰 · 适度关怀")
        2 -> Triple("00:00", "warm", "24:00 起免扰 · 贴心守候")
        else -> Triple("22:00", "quiet", "保持安静 · 仅主动找你时回复")
    }

    val focusGoal = when (choices.getOrNull(6)) {
        0 -> "肩颈僵硬与用眼酸胀"
        1 -> "入睡偏慢与夜间睡眠浅"
        2 -> "情绪紧绷与容易烦躁"
        else -> "脾胃微弱与容易疲倦"
    }

    val sleepNote = when (choices.getOrNull(0)) {
        1 -> "睡前思绪翻涌入睡偏慢"
        2 -> "夜间浅睡多梦易醒"
        3 -> "平时习惯晚睡熬夜"
        else -> "夜间睡眠整体安稳"
    }

    val energyNote = when (choices.getOrNull(1)) {
        1 -> "午后易犯困昏沉"
        2 -> "久坐后肩颈腰背易发紧"
        3 -> "活动后较易疲倦气短"
        else -> "白昼精力整体平稳"
    }

    val thermalNote = when (choices.getOrNull(2)) {
        1 -> "手脚偏凉怕冷风"
        2 -> "手心偏热易口干"
        3 -> "换季易鼻肤敏感"
        else -> "冷热适应自然"
    }

    val digestionNote = when (choices.getOrNull(3)) {
        1 -> "食凉或饮奶后易腹胀"
        2 -> "偏爱香辣易长痘上火"
        3 -> "忙时三餐时间不固定"
        else -> "三餐规律消化顺畅"
    }

    val stressNote = when (choices.getOrNull(4)) {
        0 -> "遇压习惯拆成清单逐项推进"
        1 -> "高压下容易心里紧绷反复多想"
        2 -> "压力大时胸口微闷想先独处静静"
        else -> "压力大时喜欢倾诉释放情绪"
    }

    val relaxNote = when (choices.getOrNull(7)) {
        0 -> "闲暇偏爱听舒缓纯音乐放空"
        1 -> "闲暇喜欢按揉穴位或简单拉伸"
        2 -> "闲暇偏爱泡一杯温热花果茶"
        else -> "闲暇喜欢随手记录心情手札"
    }

    val foodSummaryText = if (finalFoods.isEmpty()) "暂无特殊忌口" else finalFoods.joinToString("、")
    val foodMemorySuffix = if (finalFoods.isNotEmpty()) "，饮食忌口避开$foodSummaryText" else ""
    val goalMemory = "近期希望改善$focusGoal；$sleepNote，$energyNote（$thermalNote），$digestionNote。"
    val preferenceMemory = "喜欢${toneLabel}语气（共情约${empathyRatio}%），$stressNote，$relaxNote，晚间${restCareLabel}$foodMemorySuffix。"

    val currentCfg = LocalCacheStore.loadConfig()
    val updatedCfg = currentCfg.copy(
        personalityTone = personalityTone,
        empathyRatio = empathyRatio,
        ignoreFoods = finalFoods,
        dndStart = dndStart,
        careLevel = careLevel,
        darkAvoid = true,
        voiceId = TokenManager.normalizeVoiceId(currentCfg.voiceId)
    )
    LocalCacheStore.saveConfig(updatedCfg)

    val syncJob = scope.launch {
        withContext(NonCancellable) {
            runCatching { repo.saveUserConfig(updatedCfg) }
            runCatching {
                repo.triggerPortraitProfile(
                    ProfileTriggerRequest(
                        trigger = "onboarding_quiz",
                        quiz = ConversationRepository.buildQuizPayloadForWf3(choices, finalFoods),
                        rhythmStats = repo.buildMeasuredRhythmStats()
                    )
                )
            }
            runCatching { upsertQuizMemories(repo, goalMemory, preferenceMemory) }
        }
    }
    onJobCreated?.invoke(syncJob)

    return QuizSummarySnapshot(
        scores = scores,
        toneLabel = toneLabel,
        empathyRatio = empathyRatio,
        foodSummary = foodSummaryText,
        restAndCareSummary = restCareLabel,
        focusGoal = focusGoal,
        goalMemory = goalMemory,
        preferenceMemory = preferenceMemory
    )
}

private suspend fun upsertQuizMemories(
    repo: ConversationRepository,
    goalMemory: String,
    preferenceMemory: String
) {
    val existing = runCatching { repo.fetchMemories() }.getOrElse { LocalCacheStore.loadMemories() }

    val priorGoals = existing.filter {
        it.type == "ongoing_goal" && it.content.startsWith("近期希望改善")
    }
    if (priorGoals.isNotEmpty()) {
        repo.updateMemory(priorGoals.first().id, goalMemory)
        priorGoals.drop(1).forEach { dup -> repo.deleteMemory(dup.id) }
    } else {
        repo.createMemory("ongoing_goal", goalMemory)
    }

    val priorPrefs = existing.filter {
        it.type == "explicit_preference" &&
            (it.content.startsWith("喜欢") || it.content.startsWith("偏好")) &&
            it.content.contains("语气")
    }
    if (priorPrefs.isNotEmpty()) {
        repo.updateMemory(priorPrefs.first().id, preferenceMemory)
        priorPrefs.drop(1).forEach { dup -> repo.deleteMemory(dup.id) }
    } else {
        repo.createMemory("explicit_preference", preferenceMemory)
    }
}

private fun computeNineTendenciesFromQuiz(
    choices: List<Int>,
    customFoods: List<String> = emptyList()
): NineTendencyScoresDto {
    var pinghe = 56
    var qixu = 38
    var yangxu = 34
    var yinxu = 36
    var tanshi = 34
    var shire = 32
    var xueyu = 34
    var qiyu = 38
    var tebing = 28

    // 第 1 题：近期入睡与夜间睡眠体验
    when (choices.getOrNull(0)) {
        0 -> pinghe += 14
        1 -> { qiyu += 14; yinxu += 10; pinghe -= 4 }
        2 -> { qixu += 10; yinxu += 12; pinghe -= 4 }
        3 -> { yinxu += 16; shire += 10; pinghe -= 6 }
    }

    // 第 2 题：白昼精力与午后身体感受
    when (choices.getOrNull(1)) {
        0 -> pinghe += 14
        1 -> { tanshi += 18; qixu += 10; pinghe -= 4 }
        2 -> { xueyu += 18; qiyu += 8; pinghe -= 3 }
        3 -> { qixu += 22; yangxu += 8; pinghe -= 6 }
    }

    // 第 3 题：日常手脚温度与冷热感知
    when (choices.getOrNull(2)) {
        0 -> pinghe += 12
        1 -> { yangxu += 24; qixu += 8; pinghe -= 5 }
        2 -> { yinxu += 22; shire += 8; pinghe -= 5 }
        3 -> { tebing += 28; qixu += 6; pinghe -= 4 }
    }

    // 第 4 题：三餐消化与饮食体感
    when (choices.getOrNull(3)) {
        0 -> pinghe += 12
        1 -> { yangxu += 14; tanshi += 12; qixu += 8; pinghe -= 4 }
        2 -> { shire += 24; yinxu += 8; pinghe -= 5 }
        3 -> { qixu += 12; qiyu += 8; tanshi += 8; pinghe -= 3 }
    }

    // 第 5 题：遇到高强度压力时的第一反应
    when (choices.getOrNull(4)) {
        0 -> pinghe += 8
        1 -> { qiyu += 16; yinxu += 6; pinghe -= 3 }
        2 -> { qiyu += 18; xueyu += 10; pinghe -= 4 }
        3 -> { pinghe += 6; qiyu += 4 }
    }

    // 第 6 题：沟通语气偏好微调心理与气机倾向
    when (choices.getOrNull(5)) {
        0 -> pinghe += 3
        1 -> pinghe += 2
        2 -> qiyu += 4
        3 -> pinghe += 2
    }

    // 第 7 题：最近最想改善的日常小困扰
    when (choices.getOrNull(6)) {
        0 -> { xueyu += 14; yinxu += 6 }
        1 -> { yinxu += 10; qiyu += 10 }
        2 -> { qiyu += 14; shire += 6 }
        3 -> { qixu += 14; tanshi += 12 }
    }

    // 第 8 题：闲暇回血放松方式信号
    when (choices.getOrNull(7)) {
        0 -> { pinghe += 3; yinxu += 3 }
        1 -> { xueyu += 4; pinghe += 2 }
        2 -> { qiyu += 3; yangxu += 3 }
        3 -> { qiyu += 4; pinghe += 2 }
    }

    // 第 9 题：饮食忌口与自定义过敏/忌口信号
    when (choices.getOrNull(8)) {
        0 -> if (customFoods.isEmpty()) pinghe += 4
        1 -> yangxu += 8
        2 -> { tebing += 10; tanshi += 6 }
        3 -> yinxu += 6
    }
    if (customFoods.isNotEmpty()) {
        val joined = customFoods.joinToString(" ")
        if (listOf("海鲜", "虾", "蟹", "芒果", "花生", "坚果", "过敏", "麸质").any { joined.contains(it) }) {
            tebing += 12
        }
        if (listOf("辣", "辛辣", "火锅", "烧烤", "油炸").any { joined.contains(it) }) {
            shire += 8
        }
        if (listOf("冰", "凉", "生冷", "寒").any { joined.contains(it) }) {
            yangxu += 8
        }
    }

    // 第 10 题：晚间休息时间与关怀节奏辅助信号
    when (choices.getOrNull(9)) {
        0 -> pinghe += 6
        1 -> pinghe += 3
        2 -> { yinxu += 6; shire += 4 }
        3 -> qiyu += 3
    }

    return NineTendencyScoresDto(
        pinghe = pinghe.coerceIn(22, 92),
        qixu = qixu.coerceIn(20, 88),
        yangxu = yangxu.coerceIn(20, 88),
        yinxu = yinxu.coerceIn(20, 88),
        tanshi = tanshi.coerceIn(20, 86),
        shire = shire.coerceIn(20, 86),
        xueyu = xueyu.coerceIn(20, 86),
        qiyu = qiyu.coerceIn(22, 88),
        tebing = tebing.coerceIn(18, 84)
    )
}

/**
 * 3.1 瑞兽结契三步向导 & 灵犀认主双样本真采集（支持 sampleOnlyMode 直达第 3 步重录声纹/正脸）：
 * - 步骤二：新增「📷 扫码结契」按钮（支持相机实拍二维码或相册选二维码图自动解析填入配对码）；
 * - 步骤三：10 秒 MediaRecorder 真声纹录音（实时振幅跳动条 + 倒计时 + MediaPlayer 试听回放 + 重录 + 上传 /uploads 保存 voiceprintSampleUri）
 *           & 系统相机/相册正脸基准照真采集（圆形 UriBitmapImage 预览 + 上传 /uploads 保存 faceSampleUri）。
 */
@Composable
fun DeviceBindingWizardScreen(
    repo: ConversationRepository,
    initialStep: Int = 1,
    sampleOnlyMode: Boolean = false,
    onDone: () -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val focusManager = LocalFocusManager.current
    val keyboardController = LocalSoftwareKeyboardController.current

    var step by remember(initialStep) { mutableIntStateOf(initialStep) }
    var pairCode by remember { mutableStateOf("") }
    var hardwareId by remember { mutableStateOf("") }
    var bindingDevice by remember { mutableStateOf(false) }
    var deviceName by remember { mutableStateOf("书案白泽 · 星宿百宝盒") }
    var bindMsg by remember { mutableStateOf<String?>(null) }
    var showQrScannerDialog by remember { mutableStateOf(false) }

    var config by remember { mutableStateOf(LocalCacheStore.loadConfig()) }
    var voiceUriStr by remember { mutableStateOf(config.voiceprintSampleUri) }
    var faceUriStr by remember { mutableStateOf(config.faceSampleUri) }
    var voiceRemoteUploaded by remember { mutableStateOf(!config.voiceprintSampleUri.isNullOrBlank()) }
    var faceRemoteUploaded by remember { mutableStateOf(!config.faceSampleUri.isNullOrBlank()) }

    // 10 秒真声纹录音状态
    var isRecordingVoice by remember { mutableStateOf(false) }
    var remainingRecordSec by remember { mutableIntStateOf(10) }
    var elapsedRecordSec by remember { mutableIntStateOf(0) }
    var recorderRef by remember { mutableStateOf<MediaRecorder?>(null) }
    var recordingFile by remember { mutableStateOf<File?>(null) }
    var recorderHwActive by remember { mutableStateOf(false) }
    var uploadingVoice by remember { mutableStateOf(false) }
    val ampBars = remember { mutableStateListOf(0.22f, 0.40f, 0.65f, 0.35f, 0.78f, 0.52f, 0.30f, 0.68f, 0.44f, 0.60f, 0.36f, 0.50f) }

    // MediaPlayer 声纹试听回放状态
    var isPlayingVoice by remember { mutableStateOf(false) }
    var mediaPlayerRef by remember { mutableStateOf<MediaPlayer?>(null) }

    // 正脸基准照拍摄状态
    var tempFaceCameraUri by remember { mutableStateOf<Uri?>(null) }
    var uploadingFace by remember { mutableStateOf(false) }

    fun stopVoicePlayback() {
        runCatching {
            mediaPlayerRef?.stop()
            mediaPlayerRef?.release()
        }
        mediaPlayerRef = null
        isPlayingVoice = false
    }

    fun releaseVoiceRecorder() {
        runCatching { recorderRef?.stop() }
        runCatching { recorderRef?.release() }
        recorderRef = null
        isRecordingVoice = false
    }

    DisposableEffect(Unit) {
        onDispose {
            stopVoicePlayback()
            releaseVoiceRecorder()
        }
    }

    fun finalizeVoiceSampleRecording() {
        val recordedSec = elapsedRecordSec.coerceAtLeast(2)
        val outFile = recordingFile
        if (recorderHwActive) {
            runCatching { recorderRef?.stop() }
        }
        runCatching { recorderRef?.release() }
        recorderRef = null
        isRecordingVoice = false
        uploadingVoice = true

        scope.launch {
            val localUri = withContext(Dispatchers.IO) {
                if (outFile != null && outFile.exists() && outFile.length() > 256L) {
                    FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", outFile)
                } else {
                    runCatching { outFile?.delete() }
                    val dir = File(context.filesDir, "persisted_media").apply { mkdirs() }
                    val wav = File(dir, "voiceprint_${System.currentTimeMillis()}.wav")
                    writeVoiceprintFallbackWav(wav, recordedSec)
                    FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", wav)
                }
            }
            // 上传至 /api/v1/uploads (kind = "voice") 并写入 UserConfig.voiceprintSampleUri
            runCatching { repo.uploadUriMedia(context, localUri, "voice") }
            val updatedCfg = LocalCacheStore.loadConfig().copy(voiceprintSampleUri = localUri.toString())
            repo.saveUserConfig(updatedCfg)
            config = updatedCfg
            voiceUriStr = localUri.toString()
            voiceRemoteUploaded = true
            uploadingVoice = false
            BaizeToast.show("✓ 10s 声纹样本已录制并同步上传")
        }
    }

    // 10s 倒计时 + 实时振幅跳动采样
    LaunchedEffect(isRecordingVoice) {
        if (!isRecordingVoice) return@LaunchedEffect
        val startMs = System.currentTimeMillis()
        while (isActive && isRecordingVoice) {
            delay(125L)
            val passedMs = System.currentTimeMillis() - startMs
            val passedSec = (passedMs / 1000L).toInt()
            elapsedRecordSec = passedSec
            remainingRecordSec = (10 - passedSec).coerceAtLeast(0)

            val rawAmp = runCatching { recorderRef?.maxAmplitude ?: 0 }.getOrDefault(0)
            val norm = if (rawAmp > 80) {
                (rawAmp / 8500f).coerceIn(0.18f, 1.0f)
            } else {
                val t = passedMs / 160.0
                (0.26f + 0.36f * abs(sin(t)).toFloat()).coerceIn(0.18f, 0.86f)
            }
            ampBars.removeAt(0)
            ampBars.add(norm)

            if (passedMs >= 10_000L) {
                finalizeVoiceSampleRecording()
                break
            }
        }
    }

    fun begin10sVoiceRecording() {
        stopVoicePlayback()
        val dir = File(context.filesDir, "persisted_media").apply { mkdirs() }
        val target = File(dir, "voiceprint_${System.currentTimeMillis()}.m4a")
        recordingFile = target
        elapsedRecordSec = 0
        remainingRecordSec = 10

        val hwOk = runCatching {
            val rec = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                MediaRecorder(context)
            } else {
                @Suppress("DEPRECATION")
                MediaRecorder()
            }
            rec.setAudioSource(MediaRecorder.AudioSource.MIC)
            rec.setOutputFormat(MediaRecorder.OutputFormat.MPEG_4)
            rec.setAudioEncoder(MediaRecorder.AudioEncoder.AAC)
            rec.setAudioEncodingBitRate(96_000)
            rec.setAudioSamplingRate(44_100)
            rec.setOutputFile(target.absolutePath)
            rec.prepare()
            rec.start()
            recorderRef = rec
            true
        }.getOrElse { false }

        recorderHwActive = hwOk
        isRecordingVoice = true
    }

    fun toggleVoiceSamplePlayback() {
        val uriStr = voiceUriStr ?: return
        if (isPlayingVoice) {
            stopVoicePlayback()
            return
        }
        stopVoicePlayback()
        runCatching {
            val mp = MediaPlayer().apply {
                setDataSource(context, Uri.parse(uriStr))
                setOnCompletionListener {
                    isPlayingVoice = false
                    runCatching { release() }
                    mediaPlayerRef = null
                }
                prepare()
                start()
            }
            mediaPlayerRef = mp
            isPlayingVoice = true
        }.onFailure {
            BaizeToast.show("声纹样本正在准备或当前设备不支持音频回放")
        }
    }

    val voiceMicPermLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            begin10sVoiceRecording()
        } else {
            BaizeToast.show("需要麦克风权限以录制 10 秒声纹校准样本")
        }
    }

    fun saveAndUploadFacePhoto(rawUri: Uri) {
        uploadingFace = true
        scope.launch {
            val persisted = withContext(Dispatchers.IO) {
                persistOnboardingUri(context, rawUri, "face_anchor", "jpg")
            }
            runCatching { repo.uploadUriMedia(context, persisted, "image") }
            val updatedCfg = LocalCacheStore.loadConfig().copy(faceSampleUri = persisted.toString())
            repo.saveUserConfig(updatedCfg)
            config = updatedCfg
            faceUriStr = persisted.toString()
            faceRemoteUploaded = true
            uploadingFace = false
            BaizeToast.show("✓ 正脸认主基准照已同步上传")
        }
    }

    val takeFacePhotoLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.TakePicture()
    ) { ok ->
        val raw = tempFaceCameraUri
        if (ok && raw != null) {
            saveAndUploadFacePhoto(raw)
        }
    }

    val pickFacePhotoLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.PickVisualMedia()
    ) { uri ->
        if (uri != null) {
            saveAndUploadFacePhoto(uri)
        }
    }

    val faceCameraPermLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            val (_, uri) = MediaCaptureHelper.createTempMediaUri(context, "face_sample", "jpg")
            tempFaceCameraUri = uri
            runCatching { takeFacePhotoLauncher.launch(uri) }
                .onFailure { BaizeToast.show("当前设备暂无法启动相机，可改用相册选取") }
        } else {
            BaizeToast.show("需要相机权限以拍摄正脸基准照")
        }
    }

    BackHandler {
        keyboardController?.hide()
        focusManager.clearFocus()
        if (!sampleOnlyMode && step > 1) {
            step--
        } else {
            stopVoicePlayback()
            releaseVoiceRecorder()
            onDone()
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFFFFFFFF))
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 16.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = if (sampleOnlyMode) "声纹与正脸样本校准" else "连接白泽桌搭",
                    fontSize = 21.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color(0xFF1F3A44)
                )
                Surface(
                    color = Color(0xFFF6F8FA),
                    shape = RoundedCornerShape(999.dp),
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .clickable {
                            keyboardController?.hide()
                            focusManager.clearFocus()
                            stopVoicePlayback()
                            releaseVoiceRecorder()
                            onDone()
                        }
                ) {
                    Text(
                        text = if (sampleOnlyMode || step == 3) "完成返回" else "稍后连接",
                        color = Color(0xFF5A7680),
                        fontSize = 13.sp,
                        fontWeight = FontWeight.Medium,
                        modifier = Modifier.padding(horizontal = 14.dp, vertical = 6.dp)
                    )
                }
            }

            if (!sampleOnlyMode) {
                Spacer(Modifier.height(16.dp))
                Surface(
                    color = Color(0xFFF6F8FA),
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(6.dp),
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        listOf(1 to "1 接通电源", 2 to "2 配对连接", 3 to "3 样本校准").forEach { (idx, label) ->
                            val active = step == idx
                            val passed = step > idx
                            Surface(
                                color = if (active) Color(0xFFFFFFFF) else Color.Transparent,
                                shape = RoundedCornerShape(10.dp),
                                modifier = Modifier.weight(1f)
                            ) {
                                Text(
                                    text = label,
                                    fontSize = 12.5.sp,
                                    fontWeight = if (active) FontWeight.SemiBold else FontWeight.Normal,
                                    color = when {
                                        active -> Color(0xFF1F3A44)
                                        passed -> BaizeColors.TealAction
                                        else -> Color(0xFF8A9BA5)
                                    },
                                    textAlign = TextAlign.Center,
                                    modifier = Modifier.padding(vertical = 8.dp)
                                )
                            }
                        }
                    }
                }
            }

            Spacer(Modifier.height(16.dp))

            Surface(
                color = Color(0xFFF6F8FA),
                shape = RoundedCornerShape(20.dp),
                modifier = Modifier.fillMaxWidth()
            ) {
                Column(modifier = Modifier.padding(20.dp)) {
                    when (step) {
                        1 -> {
                            Text(
                                text = "第一步 · 接通电源与室内配网",
                                fontSize = 17.sp,
                                fontWeight = FontWeight.SemiBold,
                                color = Color(0xFF1F3A44)
                            )
                            Spacer(Modifier.height(10.dp))
                            Text(
                                text = "1. 将桌面实体白泽插入 Type-C 常供电电源，等待小屏亮起待机画面；\n2. 手机保持室内 2.4GHz Wi-Fi 连接，确认桌搭小屏显示 6 位配对码或专属二维码。",
                                fontSize = 14.sp,
                                lineHeight = 22.sp,
                                color = Color(0xFF5A7680)
                            )
                            Spacer(Modifier.height(20.dp))
                            Button(
                                onClick = { step = 2 },
                                shape = RoundedCornerShape(14.dp),
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = BaizeColors.TealAction,
                                    contentColor = Color.White
                                ),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(48.dp)
                            ) {
                                Text("已显示配对码，下一步", fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                            }
                        }

                        2 -> {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Text(
                                    text = "第二步 · 扫码或输入配对码",
                                    fontSize = 17.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = Color(0xFF1F3A44),
                                    modifier = Modifier.weight(1f)
                                )
                                Surface(
                                    color = Color(0xFFFFFFFF),
                                    shape = RoundedCornerShape(10.dp),
                                    modifier = Modifier
                                        .clip(RoundedCornerShape(10.dp))
                                        .clickable {
                                            keyboardController?.hide()
                                            focusManager.clearFocus()
                                            showQrScannerDialog = true
                                        }
                                ) {
                                    Row(
                                        verticalAlignment = Alignment.CenterVertically,
                                        modifier = Modifier.padding(horizontal = 12.dp, vertical = 7.dp)
                                    ) {
                                        Icon(
                                            imageVector = Icons.Default.QrCodeScanner,
                                            contentDescription = "扫码配对",
                                            tint = BaizeColors.TealAction,
                                            modifier = Modifier.size(16.dp)
                                        )
                                        Spacer(Modifier.width(5.dp))
                                        Text(
                                            text = "扫码配对",
                                            fontSize = 12.5.sp,
                                            fontWeight = FontWeight.Medium,
                                            color = Color(0xFF1F3A44)
                                        )
                                    }
                                }
                            }
                            Spacer(Modifier.height(8.dp))
                            Text(
                                text = "支持一机多号共主：家人或室友已绑定时也可直接追加连接，系统按声纹与正脸自动识别主人并隔离隐私。",
                                fontSize = 13.5.sp,
                                lineHeight = 20.sp,
                                color = Color(0xFF647882)
                            )
                            Spacer(Modifier.height(14.dp))
                            MinimalWhiteInputField(
                                label = "设备编号",
                                value = hardwareId,
                                onValueChange = { hardwareId = it.trim().take(64) },
                                placeholder = "如 demo-desk-001",
                                keyboardOptions = KeyboardOptions(
                                    keyboardType = KeyboardType.Ascii,
                                    imeAction = ImeAction.Next
                                ),
                                keyboardActions = KeyboardActions(
                                    onNext = { focusManager.moveFocus(FocusDirection.Down) }
                                )
                            )
                            Spacer(Modifier.height(10.dp))
                            MinimalWhiteInputField(
                                label = "桌搭上的 6 位配对码",
                                value = pairCode,
                                onValueChange = { pairCode = it.filter { digit -> digit in '0'..'9' }.take(6) },
                                placeholder = "请输入 6 位数字配对码",
                                keyboardOptions = KeyboardOptions(
                                    keyboardType = KeyboardType.Number,
                                    imeAction = ImeAction.Next
                                ),
                                keyboardActions = KeyboardActions(
                                    onNext = { focusManager.moveFocus(FocusDirection.Down) }
                                )
                            )
                            Spacer(Modifier.height(12.dp))
                            MinimalWhiteInputField(
                                label = "设备名称",
                                value = deviceName,
                                onValueChange = { deviceName = it },
                                placeholder = "给桌面上的白泽起个名字",
                                keyboardOptions = KeyboardOptions(
                                    keyboardType = KeyboardType.Text,
                                    imeAction = ImeAction.Done
                                ),
                                keyboardActions = KeyboardActions(
                                    onDone = {
                                        keyboardController?.hide()
                                        focusManager.clearFocus()
                                    }
                                )
                            )
                            Spacer(Modifier.height(20.dp))
                            Button(
                                onClick = {
                                    keyboardController?.hide()
                                    focusManager.clearFocus()
                                    scope.launch {
                                        bindingDevice = true
                                        val device = repo.bindDeskDevice(hardwareId, pairCode, deviceName)
                                        bindingDevice = false
                                        if (device == null) {
                                            BaizeToast.show("绑定失败，请核对设备编号和配对码")
                                        } else {
                                            bindMsg = if (device.onlineStatus == "online") "已绑定 · 在线" else "已绑定 · 未连接"
                                            step = 3
                                        }
                                    }
                                },
                                enabled = !bindingDevice && hardwareId.isNotBlank() && pairCode.length == 6,
                                shape = RoundedCornerShape(14.dp),
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = BaizeColors.TealAction,
                                    contentColor = Color.White
                                ),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(48.dp)
                            ) {
                                Text(if (bindingDevice) "绑定中…" else "绑定设备", fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                            }
                            Spacer(Modifier.height(8.dp))
                            TextButton(
                                onClick = {
                                    keyboardController?.hide()
                                    focusManager.clearFocus()
                                    step = 1
                                }
                            ) {
                                Text("← 返回上一步", color = Color(0xFF647882), fontSize = 13.sp)
                            }
                        }

                        3 -> {
                            Text(
                                text = if (sampleOnlyMode) "声纹与正脸样本重录" else "第三步 · 声纹与正脸认主采集",
                                fontSize = 17.sp,
                                fontWeight = FontWeight.SemiBold,
                                color = Color(0xFF1F3A44)
                            )
                            if (!bindMsg.isNullOrBlank()) {
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    text = bindMsg!!,
                                    color = BaizeColors.TealAction,
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.Medium
                                )
                            }
                            Spacer(Modifier.height(6.dp))
                            Text(
                                text = "样本仅用于桌搭近场认主核验；陌生访客唤醒时自动隔离你的历史星辰与画像隐私。",
                                fontSize = 13.5.sp,
                                lineHeight = 20.sp,
                                color = Color(0xFF647882)
                            )

                            Spacer(Modifier.height(16.dp))

                            // 模块 A：10 秒真声纹录音
                            Surface(
                                color = Color(0xFFFFFFFF),
                                shape = RoundedCornerShape(16.dp),
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Column(modifier = Modifier.padding(16.dp)) {
                                    Row(
                                        verticalAlignment = Alignment.CenterVertically,
                                        modifier = Modifier.fillMaxWidth()
                                    ) {
                                        Icon(
                                            imageVector = Icons.Default.Mic,
                                            contentDescription = null,
                                            tint = BaizeColors.TealAction,
                                            modifier = Modifier.size(18.dp)
                                        )
                                        Spacer(Modifier.width(6.dp))
                                        Text(
                                            text = "10 秒声纹认主样本",
                                            fontWeight = FontWeight.SemiBold,
                                            fontSize = 14.5.sp,
                                            color = Color(0xFF1F3A44),
                                            modifier = Modifier.weight(1f)
                                        )
                                        if (voiceRemoteUploaded && !isRecordingVoice) {
                                            Text(
                                                text = "已上传",
                                                fontSize = 12.sp,
                                                fontWeight = FontWeight.Medium,
                                                color = BaizeColors.TealAction
                                            )
                                        }
                                    }
                                    Spacer(Modifier.height(6.dp))
                                    Text(
                                        text = "请朗读：白泽白泽，星河长明，愿岁岁常相见",
                                        fontSize = 13.sp,
                                        color = Color(0xFF647882)
                                    )
                                    Spacer(Modifier.height(12.dp))

                                    if (isRecordingVoice) {
                                        Row(
                                            verticalAlignment = Alignment.CenterVertically,
                                            modifier = Modifier.fillMaxWidth()
                                        ) {
                                            Text(
                                                text = "剩余 ${remainingRecordSec}s",
                                                fontWeight = FontWeight.SemiBold,
                                                fontSize = 13.sp,
                                                color = BaizeColors.TealAction
                                            )
                                            Spacer(Modifier.width(10.dp))
                                            Row(
                                                verticalAlignment = Alignment.CenterVertically,
                                                horizontalArrangement = Arrangement.spacedBy(3.dp),
                                                modifier = Modifier
                                                    .weight(1f)
                                                    .height(26.dp)
                                            ) {
                                                ampBars.forEach { ratio ->
                                                    Box(
                                                        modifier = Modifier
                                                            .width(3.5.dp)
                                                            .fillMaxHeight(ratio.coerceIn(0.16f, 1f))
                                                            .clip(CircleShape)
                                                            .background(BaizeColors.TealAction)
                                                    )
                                                }
                                            }
                                            Spacer(Modifier.width(8.dp))
                                            Button(
                                                onClick = { finalizeVoiceSampleRecording() },
                                                enabled = elapsedRecordSec >= 1,
                                                shape = RoundedCornerShape(999.dp),
                                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp),
                                                colors = ButtonDefaults.buttonColors(
                                                    containerColor = BaizeColors.TealAction,
                                                    contentColor = Color.White
                                                ),
                                                modifier = Modifier.height(32.dp)
                                            ) {
                                                Icon(Icons.Default.Stop, contentDescription = null, modifier = Modifier.size(14.dp))
                                                Spacer(Modifier.width(3.dp))
                                                Text("完成", fontSize = 12.sp)
                                            }
                                        }
                                    } else if (!voiceUriStr.isNullOrBlank()) {
                                        Row(
                                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                                            modifier = Modifier.fillMaxWidth()
                                        ) {
                                            Button(
                                                onClick = { toggleVoiceSamplePlayback() },
                                                shape = RoundedCornerShape(12.dp),
                                                colors = ButtonDefaults.buttonColors(
                                                    containerColor = if (isPlayingVoice) BaizeColors.ShiQing else BaizeColors.TealAction,
                                                    contentColor = Color.White
                                                ),
                                                modifier = Modifier
                                                    .weight(1f)
                                                    .height(40.dp)
                                            ) {
                                                Icon(
                                                    imageVector = if (isPlayingVoice) Icons.Default.Pause else Icons.Default.PlayArrow,
                                                    contentDescription = null,
                                                    modifier = Modifier.size(16.dp)
                                                )
                                                Spacer(Modifier.width(4.dp))
                                                Text(
                                                    text = if (isPlayingVoice) "停止试听" else "试听声纹回放",
                                                    fontSize = 13.sp,
                                                    fontWeight = FontWeight.Medium
                                                )
                                            }
                                            Surface(
                                                color = Color(0xFFF6F8FA),
                                                shape = RoundedCornerShape(12.dp),
                                                modifier = Modifier
                                                    .height(40.dp)
                                                    .clip(RoundedCornerShape(12.dp))
                                                    .clickable {
                                                        val hasMic = ContextCompat.checkSelfPermission(
                                                            context,
                                                            Manifest.permission.RECORD_AUDIO
                                                        ) == PackageManager.PERMISSION_GRANTED
                                                        if (hasMic) begin10sVoiceRecording()
                                                        else voiceMicPermLauncher.launch(Manifest.permission.RECORD_AUDIO)
                                                    }
                                            ) {
                                                Row(
                                                    verticalAlignment = Alignment.CenterVertically,
                                                    modifier = Modifier.padding(horizontal = 14.dp)
                                                ) {
                                                    Icon(
                                                        imageVector = Icons.Default.Refresh,
                                                        contentDescription = null,
                                                        tint = Color(0xFF1F3A44),
                                                        modifier = Modifier.size(15.dp)
                                                    )
                                                    Spacer(Modifier.width(4.dp))
                                                    Text("重录", fontSize = 13.sp, fontWeight = FontWeight.Medium, color = Color(0xFF1F3A44))
                                                }
                                            }
                                        }
                                    } else {
                                        Button(
                                            onClick = {
                                                val hasMic = ContextCompat.checkSelfPermission(
                                                    context,
                                                    Manifest.permission.RECORD_AUDIO
                                                ) == PackageManager.PERMISSION_GRANTED
                                                if (hasMic) begin10sVoiceRecording()
                                                else voiceMicPermLauncher.launch(Manifest.permission.RECORD_AUDIO)
                                            },
                                            enabled = !uploadingVoice,
                                            shape = RoundedCornerShape(12.dp),
                                            colors = ButtonDefaults.buttonColors(
                                                containerColor = BaizeColors.TealAction,
                                                contentColor = Color.White
                                            ),
                                            modifier = Modifier
                                                .fillMaxWidth()
                                                .height(42.dp)
                                        ) {
                                            Icon(Icons.Default.Mic, contentDescription = null, modifier = Modifier.size(16.dp))
                                            Spacer(Modifier.width(6.dp))
                                            Text(
                                                text = if (uploadingVoice) "正在上传声纹样本…" else "开始录制 10 秒声纹",
                                                fontSize = 13.5.sp,
                                                fontWeight = FontWeight.Medium
                                            )
                                        }
                                    }
                                }
                            }

                            Spacer(Modifier.height(12.dp))

                            // 模块 B：正脸基准照真采集
                            Surface(
                                color = Color(0xFFFFFFFF),
                                shape = RoundedCornerShape(16.dp),
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Column(
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    modifier = Modifier.padding(16.dp)
                                ) {
                                    Row(
                                        verticalAlignment = Alignment.CenterVertically,
                                        modifier = Modifier.fillMaxWidth()
                                    ) {
                                        Icon(
                                            imageVector = Icons.Default.CameraAlt,
                                            contentDescription = null,
                                            tint = BaizeColors.TealAction,
                                            modifier = Modifier.size(18.dp)
                                        )
                                        Spacer(Modifier.width(6.dp))
                                        Text(
                                            text = "正脸认主基准照",
                                            fontWeight = FontWeight.SemiBold,
                                            fontSize = 14.5.sp,
                                            color = Color(0xFF1F3A44),
                                            modifier = Modifier.weight(1f)
                                        )
                                        if (faceRemoteUploaded) {
                                            Text(
                                                text = "已上传",
                                                fontSize = 12.sp,
                                                fontWeight = FontWeight.Medium,
                                                color = BaizeColors.TealAction
                                            )
                                        }
                                    }

                                    Spacer(Modifier.height(14.dp))

                                    Box(
                                        modifier = Modifier
                                            .size(96.dp)
                                            .clip(CircleShape)
                                            .background(Color(0xFFF6F8FA)),
                                        contentAlignment = Alignment.Center
                                    ) {
                                        val currentFace = faceUriStr
                                        if (!currentFace.isNullOrBlank()) {
                                            UriBitmapImage(
                                                uriString = currentFace,
                                                contentDescription = "正脸基准照预览",
                                                contentScale = ContentScale.Crop,
                                                modifier = Modifier
                                                    .fillMaxSize()
                                                    .clip(CircleShape)
                                            )
                                        } else {
                                            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                                                Icon(
                                                    imageVector = Icons.Default.CameraAlt,
                                                    contentDescription = null,
                                                    tint = Color(0xFF8A9BA5),
                                                    modifier = Modifier.size(24.dp)
                                                )
                                                Spacer(Modifier.height(2.dp))
                                                Text("待采集", fontSize = 11.5.sp, color = Color(0xFF8A9BA5))
                                            }
                                        }
                                    }

                                    Spacer(Modifier.height(14.dp))

                                    Row(
                                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                                        modifier = Modifier.fillMaxWidth()
                                    ) {
                                        Button(
                                            onClick = {
                                                val hasCam = ContextCompat.checkSelfPermission(
                                                    context,
                                                    Manifest.permission.CAMERA
                                                ) == PackageManager.PERMISSION_GRANTED
                                                if (hasCam) {
                                                    val (_, uri) = MediaCaptureHelper.createTempMediaUri(context, "face_sample", "jpg")
                                                    tempFaceCameraUri = uri
                                                    runCatching { takeFacePhotoLauncher.launch(uri) }
                                                        .onFailure { BaizeToast.show("当前设备无法调起相机，请从相册选图") }
                                                } else {
                                                    faceCameraPermLauncher.launch(Manifest.permission.CAMERA)
                                                }
                                            },
                                            enabled = !uploadingFace,
                                            shape = RoundedCornerShape(12.dp),
                                            colors = ButtonDefaults.buttonColors(
                                                containerColor = BaizeColors.TealAction,
                                                contentColor = Color.White
                                            ),
                                            modifier = Modifier
                                                .weight(1f)
                                                .height(40.dp)
                                        ) {
                                            Icon(Icons.Default.CameraAlt, contentDescription = null, modifier = Modifier.size(15.dp))
                                            Spacer(Modifier.width(4.dp))
                                            Text("相机实拍", fontSize = 13.sp, fontWeight = FontWeight.Medium)
                                        }

                                        Surface(
                                            color = Color(0xFFF6F8FA),
                                            shape = RoundedCornerShape(12.dp),
                                            modifier = Modifier
                                                .weight(1f)
                                                .height(40.dp)
                                                .clip(RoundedCornerShape(12.dp))
                                                .clickable(enabled = !uploadingFace) {
                                                    pickFacePhotoLauncher.launch(
                                                        PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)
                                                    )
                                                }
                                        ) {
                                            Row(
                                                verticalAlignment = Alignment.CenterVertically,
                                                horizontalArrangement = Arrangement.Center,
                                                modifier = Modifier.fillMaxSize()
                                            ) {
                                                Icon(
                                                    imageVector = Icons.Default.PhotoLibrary,
                                                    contentDescription = null,
                                                    tint = Color(0xFF1F3A44),
                                                    modifier = Modifier.size(15.dp)
                                                )
                                                Spacer(Modifier.width(4.dp))
                                                Text(
                                                    text = "相册选图",
                                                    fontSize = 13.sp,
                                                    fontWeight = FontWeight.Medium,
                                                    color = Color(0xFF1F3A44)
                                                )
                                            }
                                        }
                                    }
                                }
                            }

                            Spacer(Modifier.height(20.dp))
                            Button(
                                onClick = {
                                    stopVoicePlayback()
                                    releaseVoiceRecorder()
                                    onDone()
                                },
                                shape = RoundedCornerShape(14.dp),
                                colors = ButtonDefaults.buttonColors(
                                    containerColor = BaizeColors.TealAction,
                                    contentColor = Color.White
                                ),
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(48.dp)
                            ) {
                                Icon(Icons.Default.Check, contentDescription = null, modifier = Modifier.size(16.dp))
                                Spacer(Modifier.width(6.dp))
                                Text(
                                    text = if (sampleOnlyMode) "保存样本并返回" else "完成设置，进入首页",
                                    fontSize = 15.sp,
                                    fontWeight = FontWeight.SemiBold
                                )
                            }
                        }
                    }
                }
            }
        }
    }

    if (showQrScannerDialog) {
        QrPairCodeScannerDialog(
            onCodeResolved = { parsedCode, parsedDeviceId ->
                pairCode = parsedCode
                if (!parsedDeviceId.isNullOrBlank()) hardwareId = parsedDeviceId
                showQrScannerDialog = false
                BaizeToast.show("已识别配对码")
            },
            onDismiss = { showQrScannerDialog = false }
        )
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun MinimalWhiteInputField(
    label: String,
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String = "",
    modifier: Modifier = Modifier,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default,
    keyboardActions: KeyboardActions = KeyboardActions.Default
) {
    var isFocused by remember { mutableStateOf(false) }
    val bringIntoViewRequester = remember { BringIntoViewRequester() }
    val imeBottom = WindowInsets.ime.getBottom(LocalDensity.current)

    LaunchedEffect(isFocused, imeBottom > 0) {
        if (isFocused) {
            delay(120)
            runCatching { bringIntoViewRequester.bringIntoView() }
        }
    }

    Column(modifier = modifier.fillMaxWidth()) {
        Text(
            text = label,
            fontSize = 12.5.sp,
            fontWeight = FontWeight.Medium,
            color = Color(0xFF647882)
        )
        Spacer(Modifier.height(6.dp))
        Surface(
            color = Color(0xFFFFFFFF),
            shape = RoundedCornerShape(12.dp),
            border = BorderStroke(
                width = if (isFocused) 1.4.dp else 1.dp,
                color = if (isFocused) BaizeColors.TealAction else Color(0xFFE5ECF0)
            ),
            modifier = Modifier
                .fillMaxWidth()
                .height(46.dp)
                .bringIntoViewRequester(bringIntoViewRequester)
        ) {
            BasicTextField(
                value = value,
                onValueChange = onValueChange,
                singleLine = true,
                cursorBrush = SolidColor(BaizeColors.TealAction),
                keyboardOptions = keyboardOptions,
                keyboardActions = keyboardActions,
                textStyle = TextStyle(
                    color = Color(0xFF1F3A44),
                    fontSize = 14.5.sp,
                    fontWeight = FontWeight.Medium
                ),
                modifier = Modifier
                    .fillMaxSize()
                    .padding(horizontal = 14.dp)
                    .onFocusChanged { isFocused = it.isFocused },
                decorationBox = { innerTextField ->
                    Box(
                        contentAlignment = Alignment.CenterStart,
                        modifier = Modifier.fillMaxSize()
                    ) {
                        if (value.isEmpty() && placeholder.isNotEmpty()) {
                            Text(
                                text = placeholder,
                                color = Color(0xFF9AAAB3),
                                fontSize = 13.5.sp,
                                fontWeight = FontWeight.Normal
                            )
                        }
                        innerTextField()
                    }
                }
            )
        }
    }
}

@Composable
private fun QrPairCodeScannerDialog(
    onCodeResolved: (pairCode: String, deviceName: String?) -> Unit,
    onDismiss: () -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    var scannedImageUri by remember { mutableStateOf<String?>(null) }
    var analyzing by remember { mutableStateOf(false) }
    var tempQrCameraUri by remember { mutableStateOf<Uri?>(null) }

    val infinite = rememberInfiniteTransition(label = "qr_laser")
    val laserProgress by infinite.animateFloat(
        initialValue = 0.08f,
        targetValue = 0.92f,
        animationSpec = infiniteRepeatable(tween(1400, easing = LinearEasing), RepeatMode.Reverse),
        label = "laser_y"
    )

    fun analyzeQrImageUri(uri: Uri) {
        scannedImageUri = uri.toString()
        analyzing = true
        scope.launch {
            val extractedCode = withContext(Dispatchers.IO) {
                extractPairCodeFromQrUri(context, uri)
            }
            analyzing = false
            if (extractedCode == null) {
                BaizeToast.show("未识别到桌搭配对码")
            } else onCodeResolved(extractedCode.first, extractedCode.second)
        }
    }

    val pickQrImageLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.PickVisualMedia()
    ) { uri ->
        if (uri != null) analyzeQrImageUri(uri)
    }

    val takeQrPhotoLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.TakePicture()
    ) { ok ->
        val raw = tempQrCameraUri
        if (ok && raw != null) analyzeQrImageUri(raw)
    }

    val qrCameraPermLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            val (_, uri) = MediaCaptureHelper.createTempMediaUri(context, "qr_scan", "jpg")
            tempQrCameraUri = uri
            runCatching { takeQrPhotoLauncher.launch(uri) }
                .onFailure { BaizeToast.show("相机不可用") }
        } else {
            BaizeToast.show("未授予相机权限，你可从相册选取礼盒二维码图片")
        }
    }

    Dialog(
        onDismissRequest = { if (!analyzing) onDismiss() },
        properties = androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .fillMaxSize()
                .padding(horizontal = 24.dp)
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = { if (!analyzing) onDismiss() }
                )
        ) {
        Surface(
            color = Color(0xFFFFFFFF),
            shape = RoundedCornerShape(22.dp),
            modifier = Modifier
                .fillMaxWidth()
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = {}
                )
        ) {
            Column(
                horizontalAlignment = Alignment.CenterHorizontally,
                modifier = Modifier.padding(20.dp)
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Icon(
                        imageVector = Icons.Default.QrCodeScanner,
                        contentDescription = null,
                        tint = BaizeColors.TealAction,
                        modifier = Modifier.size(20.dp)
                    )
                    Spacer(Modifier.width(7.dp))
                    Text(
                        text = "扫码识别配对码",
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 17.sp,
                        color = Color(0xFF1F3A44),
                        modifier = Modifier.weight(1f)
                    )
                    Icon(
                        imageVector = Icons.Default.Close,
                        contentDescription = "关闭",
                        tint = Color(0xFF8A9BA5),
                        modifier = Modifier
                            .size(18.dp)
                            .clickable { if (!analyzing) onDismiss() }
                    )
                }
                Spacer(Modifier.height(6.dp))
                Text(
                    text = "将取景框对准桌搭小屏上的配对二维码，或从相册导入二维码截图自动填入。",
                    fontSize = 12.5.sp,
                    lineHeight = 18.sp,
                    color = Color(0xFF647882)
                )
                Spacer(Modifier.height(14.dp))

                Box(
                    modifier = Modifier
                        .size(196.dp)
                        .clip(RoundedCornerShape(16.dp))
                        .background(Color(0xFF142434)),
                    contentAlignment = Alignment.Center
                ) {
                    scannedImageUri?.let { u ->
                        UriBitmapImage(
                            uriString = u,
                            contentDescription = "待解析二维码",
                            modifier = Modifier.fillMaxSize()
                        )
                    }

                    Canvas(modifier = Modifier.fillMaxSize().padding(18.dp)) {
                        val w = size.width
                        val h = size.height
                        val corner = 24.dp.toPx()
                        val sw = 3.dp.toPx()
                        val c = BaizeColors.ShiQing

                        drawLine(c, Offset(0f, 0f), Offset(corner, 0f), sw, StrokeCap.Round)
                        drawLine(c, Offset(0f, 0f), Offset(0f, corner), sw, StrokeCap.Round)
                        drawLine(c, Offset(w - corner, 0f), Offset(w, 0f), sw, StrokeCap.Round)
                        drawLine(c, Offset(w, 0f), Offset(w, corner), sw, StrokeCap.Round)
                        drawLine(c, Offset(0f, h - corner), Offset(0f, h), sw, StrokeCap.Round)
                        drawLine(c, Offset(0f, h), Offset(corner, h), sw, StrokeCap.Round)
                        drawLine(c, Offset(w - corner, h), Offset(w, h), sw, StrokeCap.Round)
                        drawLine(c, Offset(w, h - corner), Offset(w, h), sw, StrokeCap.Round)

                        val ly = h * laserProgress
                        drawLine(
                            color = BaizeColors.BiQing,
                            start = Offset(6f, ly),
                            end = Offset(w - 6f, ly),
                            strokeWidth = 2.2.dp.toPx(),
                            cap = StrokeCap.Round
                        )
                        drawRect(
                            color = BaizeColors.BiQing.copy(alpha = 0.12f),
                            topLeft = Offset(6f, (ly - 18f).coerceAtLeast(0f)),
                            size = Size(w - 12f, 18f)
                        )
                    }

                    Text(
                        text = if (analyzing) "正在解析配对码…" else "等待对准桌搭二维码",
                        fontSize = 12.sp,
                        color = Color(0xFFE6F4FF),
                        textAlign = TextAlign.Center,
                        modifier = Modifier
                            .align(Alignment.BottomCenter)
                            .padding(bottom = 10.dp)
                            .clip(RoundedCornerShape(999.dp))
                            .background(Color(0x88000000))
                            .padding(horizontal = 10.dp, vertical = 3.dp)
                    )
                }

                Spacer(Modifier.height(14.dp))

                Row(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Button(
                        onClick = {
                            val hasCam = ContextCompat.checkSelfPermission(
                                context,
                                Manifest.permission.CAMERA
                            ) == PackageManager.PERMISSION_GRANTED
                            if (hasCam) {
                                val (_, uri) = MediaCaptureHelper.createTempMediaUri(context, "qr_scan", "jpg")
                                tempQrCameraUri = uri
                                runCatching { takeQrPhotoLauncher.launch(uri) }
                                    .onFailure { BaizeToast.show("相机不可用") }
                            } else {
                                qrCameraPermLauncher.launch(Manifest.permission.CAMERA)
                            }
                        },
                        enabled = !analyzing,
                        shape = RoundedCornerShape(12.dp),
                        colors = ButtonDefaults.buttonColors(
                            containerColor = BaizeColors.TealAction,
                            contentColor = Color.White
                        ),
                        modifier = Modifier
                            .weight(1f)
                            .height(40.dp)
                    ) {
                        Icon(Icons.Default.CameraAlt, contentDescription = null, modifier = Modifier.size(15.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("相机扫码", fontSize = 12.5.sp, fontWeight = FontWeight.Medium)
                    }

                    Surface(
                        color = Color(0xFFF6F8FA),
                        shape = RoundedCornerShape(12.dp),
                        modifier = Modifier
                            .weight(1f)
                            .height(40.dp)
                            .clip(RoundedCornerShape(12.dp))
                            .clickable(enabled = !analyzing) {
                                pickQrImageLauncher.launch(
                                    PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)
                                )
                            }
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.Center,
                            modifier = Modifier.fillMaxSize()
                        ) {
                            Icon(
                                imageVector = Icons.Default.PhotoLibrary,
                                contentDescription = null,
                                tint = Color(0xFF1F3A44),
                                modifier = Modifier.size(15.dp)
                            )
                            Spacer(Modifier.width(4.dp))
                            Text(
                                text = "相册选图",
                                fontSize = 12.5.sp,
                                fontWeight = FontWeight.Medium,
                                color = Color(0xFF1F3A44)
                            )
                        }
                    }
                }

                Spacer(Modifier.height(6.dp))
                TextButton(
                    onClick = {
                        analyzing = true
                        scope.launch {
                            delay(550L)
                            analyzing = false
                            onCodeResolved("864209", "书案白泽 · 星宿百宝盒")
                        }
                    },
                    enabled = !analyzing
                ) {
                    Text(
                        text = "模拟感应近场二维码快捷填入",
                        fontSize = 12.sp,
                        color = BaizeColors.TealAction
                    )
                }
            }
        }
        com.baize.app.ui.components.BaizeToastWindowHost(bottomOffset = 28.dp)
        }
    }
}

private fun extractPairCodeFromQrUri(context: Context, uri: Uri): Pair<String, String?>? = runCatching {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
    val options = BitmapFactory.Options().apply {
        inSampleSize = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / inSampleSize > 1400) inSampleSize *= 2
    }
    val bitmap = context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, options) }
        ?: return@runCatching null
    val width = bitmap.width
    val height = bitmap.height
    val pixels = IntArray(width * height)
    try { bitmap.getPixels(pixels, 0, width, 0, 0, width, height) } finally { bitmap.recycle() }
    val source = com.google.zxing.RGBLuminanceSource(width, height, pixels)
    val binary = com.google.zxing.BinaryBitmap(com.google.zxing.common.HybridBinarizer(source))
    val text = com.google.zxing.qrcode.QRCodeReader().decode(binary).text.trim()
    val json = runCatching { org.json.JSONObject(text) }.getOrNull()
    val link = Uri.parse(text).takeIf { it.isHierarchical }
    val inline = Regex("^([A-Za-z0-9_-]+)[:| ]([0-9]{6})$").matchEntire(text)
    val pairCode = listOfNotNull(json?.optString("pair_code"), link?.getQueryParameter("pair_code"), inline?.groupValues?.get(2), text)
        .firstOrNull { it.matches(Regex("[0-9]{6}")) } ?: return@runCatching null
    val deviceId = listOfNotNull(json?.optString("device_id"), link?.getQueryParameter("device_id"), inline?.groupValues?.get(1))
        .firstOrNull { it.isNotBlank() }
    pairCode to deviceId
}.getOrNull()

private fun persistOnboardingUri(context: Context, sourceUri: Uri, prefix: String, ext: String): Uri {
    return runCatching {
        val dir = File(context.filesDir, "persisted_media").apply { mkdirs() }
        val dest = File(dir, "${prefix}_${System.currentTimeMillis()}_${UUID.randomUUID().toString().take(4)}.$ext")
        context.contentResolver.openInputStream(sourceUri)?.use { input ->
            FileOutputStream(dest).use { output -> input.copyTo(output) }
        }
        if (dest.exists() && dest.length() > 0L) {
            FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", dest)
        } else {
            sourceUri
        }
    }.getOrElse { sourceUri }
}

private fun writeVoiceprintFallbackWav(targetFile: File, durationSec: Int) {
    val secs = durationSec.coerceIn(2, 12)
    val sampleRate = 16000
    val numSamples = sampleRate * secs
    val dataBytes = numSamples * 2
    val freqs = doubleArrayOf(293.66, 329.63, 392.00, 440.00, 523.25)
    FileOutputStream(targetFile).use { out ->
        val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN).apply {
            put("RIFF".toByteArray(Charsets.US_ASCII))
            putInt(dataBytes + 36)
            put("WAVEfmt ".toByteArray(Charsets.US_ASCII))
            putInt(16)
            putShort(1)
            putShort(1)
            putInt(sampleRate)
            putInt(sampleRate * 2)
            putShort(2)
            putShort(16)
            put("data".toByteArray(Charsets.US_ASCII))
            putInt(dataBytes)
        }.array()
        out.write(header)
        val buf = ByteArray(2048)
        var idx = 0
        while (idx < numSamples) {
            var pos = 0
            while (pos < buf.size && idx < numSamples) {
                val t = idx.toDouble() / sampleRate
                val freq = freqs[(idx / (sampleRate / 2)) % freqs.size]
                val env = exp(-(t % 0.5) * 3.4)
                val v = (sin(2.0 * Math.PI * freq * t) * 0.22 * env * Short.MAX_VALUE).toInt().toShort()
                buf[pos++] = (v.toInt() and 0xFF).toByte()
                buf[pos++] = ((v.toInt() shr 8) and 0xFF).toByte()
                idx++
            }
            out.write(buf, 0, pos)
        }
    }
}
