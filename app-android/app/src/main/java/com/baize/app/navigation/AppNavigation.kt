package com.baize.app.navigation

import android.graphics.BlurMaskFilter
import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import com.baize.app.data.model.DiaryEntryDto
import com.baize.app.feature.starfield.StarDialogueHistoryScreen
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.*
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.vector.PathParser
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.*
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.BaizeRealtimeClient
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.data.model.StarDto
import com.baize.app.feature.auth.AuthAndOnboardingFlow
import com.baize.app.feature.diary.MultimodalDiaryScreen
import com.baize.app.feature.lingjing.LingjingDeviceHubScreen
import com.baize.app.feature.profile.ProfileScreen
import com.baize.app.feature.settings.SettingsScreen
import com.baize.app.feature.spirit.ChatCabinScreen
import com.baize.app.feature.spirit.FiveToneAudioSheet
import com.baize.app.feature.spirit.SpiritScreen
import com.baize.app.feature.starfield.StarfieldScreen
import com.baize.app.ui.components.BaizeToast
import com.baize.app.ui.components.GlassStyle
import com.baize.app.ui.components.LingjingWatercolorBackground
import com.baize.app.ui.components.LocalBackdropGlass
import com.baize.app.ui.components.baizeGlass
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlin.math.max
import kotlin.math.roundToInt

@Composable
fun AppNavigation() {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    remember {
        TokenManager.init(context)
        LocalCacheStore.init(context)
        BaizeRealtimeClient.init(context)
        true
    }

    var loggedIn by remember { mutableStateOf(TokenManager.isLoggedInOrDemo()) }
    var onboardingStage by remember { mutableStateOf<String?>(if (!loggedIn) "auth" else null) }
    // 五大主页面：companion(伴聊) | starfield(星野) | profile(识人卷) | lingjing(灵境) | settings(洞天)
    // 独立沉浸全屏页：chat(全模态对话舱) | diary(灵犀生活手札)
    var route by remember { mutableStateOf("companion") }
    var prevMainTab by remember { mutableStateOf("companion") }
    var condensedToastStar by remember { mutableStateOf<StarDto?>(null) }
    var archiveSource by remember { mutableStateOf<StarDto?>(null) }
    var diaryFromStar by remember { mutableStateOf<DiaryEntryDto?>(null) }
    var returnToStarId by remember { mutableStateOf<String?>(null) }
    var showSharedFiveToneModal by remember { mutableStateOf(false) }

    // 【星野】竖屏温柔引导弹窗：严格仅在用户点击「横屏推门入星野」按钮后才横屏进入
    var showStarfieldPrompt by remember { mutableStateOf(false) }
    var fadingToStarfield by remember { mutableStateOf(false) }
    var homeInlineChatActive by remember { mutableStateOf(false) }

    val density = LocalDensity.current
    val imeVisible = WindowInsets.ime.getBottom(density) > 0
    val strongBanner by BaizeRealtimeClient.strongReminderBanner.collectAsState()

    LaunchedEffect(loggedIn) {
        if (loggedIn && !TokenManager.get().isNullOrBlank()) {
            BaizeRealtimeClient.startIfLoggedIn()
        } else {
            BaizeRealtimeClient.stop()
        }
    }

    // M08 监听双端配置更新 WS 事件自动拉取最新云端配置
    LaunchedEffect(Unit) {
        val repo = com.baize.app.data.repository.ConversationRepository()
        BaizeRealtimeClient.configUpdatedEvents.collect {
            if (!TokenManager.get().isNullOrBlank()) {
                repo.fetchUserConfig()
            }
        }
    }

    LaunchedEffect(Unit) {
        TokenManager.unauthorizedEvents.collect {
            BaizeRealtimeClient.stop()
            TokenManager.logout()
            LocalCacheStore.clearUserData()
            loggedIn = false
            onboardingStage = "auth"
            BaizeToast.show("登录态已过期，请重新登录", isLong = true)
        }
    }

    fun requestEnterStarfield(fromTab: String = route) {
        if (fromTab in listOf("companion", "profile", "lingjing", "settings")) {
            prevMainTab = fromTab
        }
        showStarfieldPrompt = true
    }

    fun confirmRotateToStarfield() {
        if (fadingToStarfield) return
        showStarfieldPrompt = false
        fadingToStarfield = true
        scope.launch {
            delay(220)
            route = "starfield"
            fadingToStarfield = false
        }
    }

    if (onboardingStage != null) {
        LingjingWatercolorBackground {
            AuthAndOnboardingFlow(
                initialStage = onboardingStage!!,
                onFinished = {
                    loggedIn = true
                    onboardingStage = null
                }
            )
        }
        return
    }

    // 独立全屏横屏【星野】
    if (route == "starfield") {
        StarfieldScreen(
            modifier = Modifier.fillMaxSize(),
            onExitToHome = { returnToStarId = null; route = prevMainTab },
            focusStarId = returnToStarId,
            onOpenSource = { star ->
                returnToStarId = star.id
                archiveSource = star
                diaryFromStar = LocalCacheStore.loadDiaries().firstOrNull { it.starId == star.id }
                route = if (diaryFromStar != null) "star_diary" else "star_dialogue"
            }
        )
        return
    }

    if (route == "star_dialogue") {
        archiveSource?.let { star -> StarDialogueHistoryScreen(star, onBack = { route = "starfield" }) }
        return
    }
    if (route == "star_diary") {
        LingjingWatercolorBackground {
            MultimodalDiaryScreen(onBack = { route = "starfield" }, initialEntry = diaryFromStar)
        }
        return
    }

    // 独立全屏【全模态对话舱】
    if (route == "chat") {
        Box(modifier = Modifier.fillMaxSize()) {
            ChatCabinScreen(
                onBackKeepDraft = { route = "companion" },
                onCondenseSuccess = { star ->
                    condensedToastStar = star
                    route = "companion"
                },
                onOpenFiveToneSheet = { showSharedFiveToneModal = true },
                onOpenWellnessArticles = {
                    LocalCacheStore.setPendingOpenWellnessHub(true)
                    prevMainTab = "profile"
                    route = "profile"
                }
            )
            if (showSharedFiveToneModal) {
                FiveToneAudioSheet(onDismiss = { showSharedFiveToneModal = false })
            }
        }
        return
    }

    // 独立全屏【灵犀手札 · 多模态生活日记】
    if (route == "diary") {
        LingjingWatercolorBackground {
            MultimodalDiaryScreen(
                onBack = { route = prevMainTab },
                onNavigateToStarfield = { starId ->
                    returnToStarId = starId
                    route = prevMainTab
                    requestEnterStarfield(prevMainTab)
                }
            )
        }
        return
    }

    // 全局唯一水彩底图 + 五大核心主页面 + 绝对贴底悬浮五栏 Lucide 毛玻璃导航
    LingjingWatercolorBackground {
        AnimatedContent(
            targetState = route,
            transitionSpec = {
                (fadeIn(tween(200)) + slideInVertically(tween(200)) { 18 }) togetherWith
                    (fadeOut(tween(180)) + slideOutVertically(tween(180)) { -12 })
            },
            label = "page_switch",
            modifier = Modifier.fillMaxSize()
        ) { currentRoute ->
            when (currentRoute) {
                "companion" -> SpiritScreen(
                    modifier = Modifier.fillMaxSize(),
                    condensedToastStar = condensedToastStar,
                    onDismissCondensedToast = { condensedToastStar = null },
                    onOpenChat = {
                        homeInlineChatActive = false
                        LocalCacheStore.setPendingChatOpenMode("new")
                        route = "chat"
                    },
                    onResumeLatestChat = {
                        homeInlineChatActive = false
                        LocalCacheStore.setPendingChatOpenMode("resume")
                        route = "chat"
                    },
                    onOpenDiary = {
                        homeInlineChatActive = false
                        prevMainTab = "companion"
                        route = "diary"
                    },
                    onNavigateToLingjingDevices = {
                        homeInlineChatActive = false
                        route = "lingjing"
                    },
                    onInlineCondensed = { condensedToastStar = it },
                    onStarCondensedToStarfield = { starId ->
                        returnToStarId = starId
                        homeInlineChatActive = false
                        requestEnterStarfield("companion")
                    },
                    onInlineChatActiveChanged = { active ->
                        homeInlineChatActive = active
                    }
                )
                "profile" -> ProfileScreen(
                    modifier = Modifier.fillMaxSize(),
                    onNavigateToRetakeQuiz = { onboardingStage = "quiz" },
                    onNavigateToStarfield = { requestEnterStarfield("profile") },
                    onOpenDiary = {
                        prevMainTab = "profile"
                        route = "diary"
                    }
                )
                "lingjing" -> LingjingDeviceHubScreen(
                    modifier = Modifier.fillMaxSize(),
                    onOpenBindWizard = { onboardingStage = "bind" },
                    onContinueStarInChat = { route = "chat" },
                    onOpenFiveToneModal = { showSharedFiveToneModal = true }
                )
                "settings" -> SettingsScreen(
                    modifier = Modifier.fillMaxSize(),
                    onOpenBindWizard = { onboardingStage = "bind" },
                    onOpenVoiceFaceSampleWizard = { onboardingStage = "bind_sample" },
                    onNavigateToLingjingDevices = { route = "lingjing" },
                    onOpenDiary = {
                        prevMainTab = "settings"
                        route = "diary"
                    },
                    onRetakeQuiz = { onboardingStage = "quiz" },
                    onLogout = {
                        BaizeRealtimeClient.stop()
                        TokenManager.logout()
                        LocalCacheStore.clearUserData()
                        loggedIn = false
                        onboardingStage = "auth"
                    }
                )
            }
        }

        // 强提醒超时转推手机横幅（2.3）
        strongBanner?.let { ev ->
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .align(Alignment.TopCenter)
                    .statusBarsPadding()
                    .padding(horizontal = 16.dp, vertical = 10.dp)
                    .fillMaxWidth()
                    .baizeGlass(style = GlassStyle.Strong, cornerRadius = 16.dp)
                    .padding(horizontal = 14.dp, vertical = 12.dp)
            ) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "定时提醒",
                        color = BaizeColors.CinnabarSeal,
                        fontFamily = FontFamily.Serif,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 12.sp
                    )
                    Spacer(Modifier.height(3.dp))
                    Text(
                        text = ev.text,
                        color = BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontSize = 13.5.sp
                    )
                }
                TextButton(onClick = { BaizeRealtimeClient.dismissBanner() }) {
                    Text("知道了", color = BaizeColors.AccentText, fontSize = 12.5.sp)
                }
            }
        }

        // 绝对悬浮贴底清透毛玻璃五栏导航（软键盘弹起或伴聊内联轻聊激活时平滑退隐，消除底部空隙）
        val hideBottomNav = imeVisible || (route == "companion" && homeInlineChatActive)
        AnimatedVisibility(
            visible = !hideBottomNav,
            enter = fadeIn(tween(180)) + slideInVertically(tween(200)) { it / 2 },
            exit = fadeOut(tween(150)) + slideOutVertically(tween(180)) { it / 2 },
            modifier = Modifier.align(Alignment.BottomCenter)
        ) {
            FloatingGlassBottomNav(
                currentRoute = route,
                onSelectRoute = { target ->
                    if (target == "starfield") {
                        requestEnterStarfield(route)
                    } else {
                        prevMainTab = target
                        route = target
                    }
                }
            )
        }

        if (showSharedFiveToneModal) {
            FiveToneAudioSheet(onDismiss = { showSharedFiveToneModal = false })
        }

        AnimatedVisibility(
            visible = showStarfieldPrompt,
            enter = fadeIn(tween(200)),
            exit = fadeOut(tween(180))
        ) {
            StarfieldOrientationPromptOverlay(
                onConfirmRotate = { confirmRotateToStarfield() },
                onCancel = { showStarfieldPrompt = false }
            )
        }

        AnimatedVisibility(
            visible = fadingToStarfield,
            enter = fadeIn(tween(200)),
            exit = fadeOut(tween(180))
        ) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(Color(0xFF0E2442)),
                contentAlignment = Alignment.Center
            ) {
                Text(
                    text = "星野推门中 · 请横握手机",
                    color = Color(0xFFE8F4FF),
                    fontFamily = FontFamily.Serif,
                    fontSize = 15.sp,
                    letterSpacing = 0.14.em
                )
            }
        }
    }
}

/**
 * 五栏底部导航栏（严格复刻官方 lucide-react 矢量路径与国风毛玻璃规范）：
 * - 五个栏目与配文：伴聊(MessageCircle)、星野(Orbit)、识人卷(Leaf)、灵境(Flower2)、洞天(UserRound)
 * - 字体：Serif 12sp；未选中 #5F6D82 字重 400 线宽 1.5；选中 #34364B 字重 600 线宽 2.2
 * - 颜色与线宽过渡时长 200ms；无多余背景色块/滑块
 */
@Composable
private fun FloatingGlassBottomNav(
    currentRoute: String,
    onSelectRoute: (String) -> Unit,
    modifier: Modifier = Modifier
) {
    val spec = LocalBackdropGlass.current
    val density = LocalDensity.current
    var posInRoot by remember { mutableStateOf(Offset.Zero) }

    val topLinePx = with(density) { 1.dp.toPx() }
    val shadowBlurPx = with(density) { 20.dp.toPx() }
    val shadowUpPx = with(density) { 6.dp.toPx() }

    val tabs = remember {
        listOf(
            "companion" to "伴聊",
            "starfield" to "星野",
            "profile" to "识人卷",
            "lingjing" to "灵境",
            "settings" to "洞天"
        )
    }

    Column(
        modifier = modifier
            .fillMaxWidth()
            .onGloballyPositioned { posInRoot = it.positionInRoot() }
            .drawBehind {
                drawIntoCanvas { canvas ->
                    val paint = Paint().also { p ->
                        val fw = p.asFrameworkPaint()
                        fw.isAntiAlias = true
                        fw.color = android.graphics.Color.argb((0.06f * 255).roundToInt(), 54, 94, 120)
                        fw.maskFilter = BlurMaskFilter(shadowBlurPx, BlurMaskFilter.Blur.NORMAL)
                    }
                    canvas.drawRect(0f, -shadowUpPx, size.width, size.height, paint)
                }
            }
            .drawWithContent {
                val bmp = spec.blurredSaturatedBitmap
                if (bmp != null && spec.rootWidthPx > 0 && spec.rootHeightPx > 0) {
                    val scale = max(
                        spec.rootWidthPx.toFloat() / bmp.width.toFloat(),
                        spec.rootHeightPx.toFloat() / bmp.height.toFloat()
                    )
                    val scaledW = bmp.width * scale
                    val scaledH = bmp.height * scale
                    val cropLeft = (scaledW - spec.rootWidthPx) * 0.5f
                    val cropTop = (scaledH - spec.rootHeightPx) * 0.5f

                    val srcX = ((posInRoot.x + cropLeft) / scale).roundToInt().coerceIn(0, bmp.width - 1)
                    val srcY = ((posInRoot.y + cropTop) / scale).roundToInt().coerceIn(0, bmp.height - 1)
                    val srcW = (size.width / scale).roundToInt().coerceAtLeast(1).coerceAtMost(bmp.width - srcX)
                    val srcH = (size.height / scale).roundToInt().coerceAtLeast(1).coerceAtMost(bmp.height - srcY)

                    drawImage(
                        image = bmp,
                        srcOffset = IntOffset(srcX, srcY),
                        srcSize = IntSize(srcW, srcH),
                        dstOffset = IntOffset.Zero,
                        dstSize = IntSize(size.width.roundToInt(), size.height.roundToInt())
                    )
                }
                drawRect(color = Color(0x66FFFFFF))
                drawContent()
                drawLine(
                    color = Color(0xBFFFFFFF),
                    start = Offset(0f, topLinePx * 0.5f),
                    end = Offset(size.width, topLinePx * 0.5f),
                    strokeWidth = topLinePx
                )
            }
            .navigationBarsPadding()
            .padding(top = 6.dp, start = 8.dp, end = 8.dp, bottom = 8.dp),
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceAround,
            verticalAlignment = Alignment.CenterVertically
        ) {
            tabs.forEach { (key, label) ->
                val selected = currentRoute == key
                val tint by animateColorAsState(
                    targetValue = if (selected) Color(0xFF34364B) else Color(0xFF5F6D82),
                    animationSpec = tween(durationMillis = 200),
                    label = "nav_color_$key"
                )
                val strokeUnits by animateFloatAsState(
                    targetValue = if (selected) 2.2f else 1.5f,
                    animationSpec = tween(durationMillis = 200),
                    label = "nav_stroke_$key"
                )
                var isFocused by remember { mutableStateOf(false) }

                Column(
                    modifier = Modifier
                        .defaultMinSize(minWidth = 60.dp, minHeight = 54.dp)
                        .then(
                            if (isFocused) {
                                Modifier.border(2.dp, Color(0xFF5CB5CE), RoundedCornerShape(10.dp))
                            } else {
                                Modifier
                            }
                        )
                        .onFocusChanged { isFocused = it.isFocused }
                        .clickable(
                            interactionSource = remember { MutableInteractionSource() },
                            indication = null
                        ) { onSelectRoute(key) }
                        .padding(vertical = 4.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center
                ) {
                    LucideExactNavIcon(
                        tabKey = key,
                        color = tint,
                        strokeUnits = strokeUnits,
                        modifier = Modifier.size(20.dp)
                    )
                    Spacer(Modifier.height(4.dp))
                    Text(
                        text = label,
                        color = tint,
                        fontFamily = FontFamily.Serif,
                        fontSize = 12.sp,
                        fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal
                    )
                }
            }
        }
    }
}

@Composable
private fun LucideExactNavIcon(
    tabKey: String,
    color: Color,
    strokeUnits: Float,
    modifier: Modifier = Modifier
) {
    val parsedPaths = remember(tabKey) {
        val svgPaths = when (tabKey) {
            "companion" -> listOf(
                "M7.9 20A9 9 0 1 0 4 16.1L2 22Z"
            )
            "starfield" -> listOf(
                "M10.4 21.9a10 10 0 0 0 9.941-15.416",
                "M13.5 2.1a10 10 0 0 0-9.841 15.416"
            )
            "profile" -> listOf(
                "M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10Z",
                "M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12"
            )
            "lingjing" -> listOf(
                "M12 5a3 3 0 1 1 3 3m-3-3a3 3 0 1 0-3 3m3-3v1M9 8a3 3 0 1 0 3 3M9 8h1m5 0a3 3 0 1 1-3 3m3-3h-1m-2 3v-1",
                "M12 10v12",
                "M12 22c4.2 0 7-1.667 7-5-4.2 0-7 1.667-7 5Z",
                "M12 22c-4.2 0-7-1.667-7-5 4.2 0 7 1.667 7 5Z"
            )
            else -> listOf(
                "M20 21a8 8 0 0 0-16 0"
            )
        }
        svgPaths.map { PathParser().parsePathString(it).toPath() }
    }

    Canvas(modifier = modifier) {
        val unitScale = size.width / 24f
        val sw = strokeUnits * unitScale
        val stroke = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)

        parsedPaths.forEach { raw ->
            val p = Path().apply {
                addPath(raw)
                transform(Matrix().apply { scale(unitScale, size.height / 24f) })
            }
            drawPath(path = p, color = color, style = stroke)
        }

        when (tabKey) {
            "starfield" -> {
                drawCircle(color = color, radius = 3f * unitScale, center = Offset(12f * unitScale, 12f * unitScale), style = stroke)
                drawCircle(color = color, radius = 2f * unitScale, center = Offset(19f * unitScale, 5f * unitScale), style = stroke)
                drawCircle(color = color, radius = 2f * unitScale, center = Offset(5f * unitScale, 19f * unitScale), style = stroke)
            }
            "lingjing" -> {
                drawCircle(color = color, radius = 2f * unitScale, center = Offset(12f * unitScale, 8f * unitScale), style = stroke)
            }
            "settings" -> {
                drawCircle(color = color, radius = 5f * unitScale, center = Offset(12f * unitScale, 8f * unitScale), style = stroke)
            }
        }
    }
}

@Composable
private fun StarfieldOrientationPromptOverlay(
    onConfirmRotate: () -> Unit,
    onCancel: () -> Unit
) {
    val infinite = rememberInfiniteTransition(label = "phone_tilt")
    val tiltDeg by infinite.animateFloat(
        initialValue = 0f,
        targetValue = -90f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 1500, delayMillis = 350, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Reverse
        ),
        label = "tilt_deg"
    )
    val starPulse by infinite.animateFloat(
        initialValue = 0.45f,
        targetValue = 1.0f,
        animationSpec = infiniteRepeatable(tween(900), RepeatMode.Reverse),
        label = "star_pulse"
    )

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0x4045465E))
            .clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = onCancel
            )
            .padding(horizontal = 28.dp),
        contentAlignment = Alignment.Center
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
                .padding(24.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            Box(
                modifier = Modifier
                    .size(76.dp)
                    .baizeGlass(style = GlassStyle.Teal, cornerRadius = 999.dp),
                contentAlignment = Alignment.Center
            ) {
                Canvas(modifier = Modifier.size(46.dp)) {
                    val sw = 2.dp.toPx()
                    drawCircle(
                        color = BaizeColors.ShiYangJin.copy(alpha = starPulse),
                        radius = 3.5.dp.toPx(),
                        center = Offset(size.width * 0.86f, size.height * 0.18f)
                    )
                    drawCircle(
                        color = BaizeColors.BiQing.copy(alpha = starPulse),
                        radius = 2.8.dp.toPx(),
                        center = Offset(size.width * 0.14f, size.height * 0.80f)
                    )
                    rotate(degrees = tiltDeg, pivot = center) {
                        val pw = size.width * 0.44f
                        val ph = size.height * 0.76f
                        drawRoundRect(
                            color = BaizeColors.AccentText,
                            topLeft = Offset((size.width - pw) / 2f, (size.height - ph) / 2f),
                            size = Size(pw, ph),
                            cornerRadius = CornerRadius(4.dp.toPx(), 4.dp.toPx()),
                            style = Stroke(width = sw)
                        )
                        drawCircle(
                            color = BaizeColors.AccentIcon,
                            radius = 1.6.dp.toPx(),
                            center = Offset(size.width / 2f, (size.height + ph) / 2f - 4.dp.toPx())
                        )
                    }
                }
            }

            Spacer(Modifier.height(14.dp))
            Text(
                text = "横握手机 · 步入观星图谱",
                color = BaizeColors.InkPrimary,
                fontFamily = FontFamily.Serif,
                fontWeight = FontWeight.SemiBold,
                fontSize = 18.sp,
                letterSpacing = 0.08.em
            )
            Spacer(Modifier.height(8.dp))
            Text(
                text = "四象二十八星宿长卷将以全屏横幅沉浸展开，点击下方按钮即可横屏推门赏星。",
                color = BaizeColors.InkSecondary,
                fontFamily = FontFamily.Serif,
                fontSize = 13.5.sp,
                lineHeight = 22.sp,
                textAlign = TextAlign.Center
            )
            Spacer(Modifier.height(18.dp))
            Button(
                onClick = onConfirmRotate,
                shape = RoundedCornerShape(12.dp),
                colors = ButtonDefaults.buttonColors(
                    containerColor = BaizeColors.TealAction,
                    contentColor = Color.White
                ),
                modifier = Modifier.fillMaxWidth().height(44.dp)
            ) {
                Text(
                    text = "横屏推门入星野",
                    fontFamily = FontFamily.Serif,
                    fontSize = 14.sp
                )
            }
            Spacer(Modifier.height(4.dp))
            TextButton(onClick = onCancel) {
                Text(
                    text = "暂留本页",
                    color = BaizeColors.InkMuted,
                    fontFamily = FontFamily.Serif,
                    fontSize = 12.5.sp
                )
            }
        }
    }
}
