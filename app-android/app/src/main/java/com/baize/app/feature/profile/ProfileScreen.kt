@file:OptIn(ExperimentalLayoutApi::class)

package com.baize.app.feature.profile

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.net.Uri
import android.os.Build
import android.text.Selection
import android.text.Spannable
import android.util.TypedValue
import android.view.ActionMode
import android.view.Menu
import android.view.MenuItem
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.TextView
import androidx.activity.ComponentDialog
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Air
import androidx.compose.material.icons.outlined.CenterFocusStrong
import androidx.compose.material.icons.outlined.Close
import androidx.compose.material.icons.outlined.DirectionsWalk
import androidx.compose.material.icons.outlined.FavoriteBorder
import androidx.compose.material.icons.outlined.Groups
import androidx.compose.material.icons.outlined.NightlightRound
import androidx.compose.material.icons.outlined.SelfImprovement
import androidx.compose.material.icons.outlined.Shield
import androidx.compose.material.icons.outlined.StarOutline
import androidx.compose.material.icons.outlined.WbSunny
import androidx.compose.material.icons.outlined.LibraryMusic
import androidx.compose.material.icons.outlined.EditNote
import androidx.compose.material.icons.outlined.Search
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCompositionContext
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.ColorMatrix
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.zIndex
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import com.baize.app.R
import com.baize.app.core.auth.TokenManager
import com.baize.app.core.network.ApiClient
import com.baize.app.core.storage.LocalCacheStore
import com.baize.app.core.util.ReportExportHelper
import com.baize.app.core.util.SolarTermCalculator
import com.baize.app.data.model.BreathingRecordDto
import com.baize.app.data.model.DiaryEntryDto
import com.baize.app.data.model.NineTendencyScoresDto
import com.baize.app.data.model.PrivacyConsentDto
import com.baize.app.data.model.ProfileTriggerRequest
import com.baize.app.data.model.RemoteProfileDto
import com.baize.app.data.model.ReportOutDto
import com.baize.app.data.model.StarDto
import com.baize.app.data.model.UserConfigDto
import com.baize.app.data.model.WearableHealthSnapshotDto
import com.baize.app.data.repository.ConversationRepository
import com.baize.app.ui.components.BaizeAvatar2D
import com.baize.app.ui.components.BaizeToast
import com.baize.app.ui.components.BaizeToastWindowHost
import com.baize.app.ui.components.SubPageThemeContainer
import com.baize.app.ui.components.rememberSubPagePalette
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sin

private enum class ProfileDetailType {
    EMOTION_TREND,
    PSYCH_STATE,
    BODY_METRICS,
    CONSTITUTION_DIET,
    ACUPOINT_MAP,
    HEALTH_REPORT
}

private enum class CardIconKind {
    TREND,
    MIND,
    HEART_PULSE,
    DIET_LEAF,
    ACUPOINT,
    REPORT
}

private data class CompactFeatureCardSpec(
    val detailType: ProfileDetailType,
    val title: String,
    val summary: String,
    val tint: ProfileTint,
    val iconKind: CardIconKind
)

private data class MoodSliceItem(
    val key: String,
    val name: String,
    val count: Int,
    val percentage: Int,
    val color: Color
)

private data class MoodCurvePoint(
    val label: String,
    val value0To1: Float,
    val dotColor: Color
)

private data class PsychDimensionBarItem(
    val key: String,
    val shortAxis: String,
    val label: String,
    val score: Int,
    val statusText: String,
    val summary: String
)

private data class RelaxEnergyItem(
    val iconKey: String,
    val title: String,
    val subtitle: String,
    val tint: ProfileTint
)

private data class AcupointPinSpec(
    val name: String,
    val isBack: Boolean,
    val xRatio: Float,
    val yRatio: Float,
    val region: String,
    val meridian: String,
    val location: String,
    val benefit: String
)

private data class WellnessArticleSection(
    val heading: String,
    val body: String
)

private data class WellnessArticleItem(
    val id: String,
    val category: String,
    val title: String,
    val readDuration: String,
    val quickTip: String,
    val sections: List<WellnessArticleSection>,
    val hasAcupointLink: Boolean = false
)

private val ModernDisplayFont = FontFamily(
    android.graphics.Typeface.create("sans-serif-light", android.graphics.Typeface.NORMAL)
)
private val ModernMediumFont = FontFamily(
    android.graphics.Typeface.create("sans-serif-medium", android.graphics.Typeface.NORMAL)
)
private val ModernBodyFont = FontFamily(
    android.graphics.Typeface.create("sans-serif", android.graphics.Typeface.NORMAL)
)

private val PureCardBg = Color(0xFFF7FAFC)
private val PureCardBorder = Color(0xFFE6EEF4)
private val PureDividerColor = Color(0xFFEEF2F5)
private val InkTitleColor = Color(0xFF22303C)
private val InkSubColor = Color(0xFF788796)
private val MistAccentBlue = Color(0xFF4A6B82)
private data class ProfileTint(val surface: Color, val ink: Color, val chart: Color) {
    val paleSurface = lerp(Color.White, surface, 0.54f)
}

private val SkyTint = ProfileTint(Color(0xFFD5EDFE), Color(0xFF2B6091), Color(0xFF89B7DC))
private val LilacTint = ProfileTint(Color(0xFFE8E4FE), Color(0xFF604590), Color(0xFFA99AD6))
private val PeachTint = ProfileTint(Color(0xFFFCE8E0), Color(0xFF9B482F), Color(0xFFE5A488))
private val ButterTint = ProfileTint(Color(0xFFFBF2CD), Color(0xFF805519), Color(0xFFDBB769))
private val MintTint = ProfileTint(Color(0xFFDCF5ED), Color(0xFF256D5A), Color(0xFF89C3AB))
private val RoseTint = ProfileTint(Color(0xFFFEE2ED), Color(0xFF934365), Color(0xFFDBA0BC))
private val ProfileDetailBackground = Color(0xFFF4F8FC)
private val ProfileDividerColor = Color(0xFFDCE7F1)

@Composable
fun ProfileScreen(
    modifier: Modifier = Modifier,
    onNavigateToRetakeQuiz: () -> Unit = {},
    onNavigateToStarfield: () -> Unit = {},
    onOpenDiary: () -> Unit = {}
) {
    val scope = rememberCoroutineScope()
    val repo = remember { ConversationRepository() }

    val allStars = remember { mutableStateListOf(*LocalCacheStore.loadStars().toTypedArray()) }
    val allDiaries = remember { mutableStateListOf(*LocalCacheStore.loadDiaries().toTypedArray()) }
    var tendencies by remember { mutableStateOf(LocalCacheStore.loadNineTendencies()) }
    var remoteProfile by remember { mutableStateOf(LocalCacheStore.loadRemoteProfile()) }
    var refreshingProfile by remember { mutableStateOf(false) }
    var wearable by remember { mutableStateOf(LocalCacheStore.loadWearableSnapshot()) }
    var breathingLogs by remember { mutableStateOf(LocalCacheStore.loadBreathingLogs()) }
    val pendingFoods = remember {
        mutableStateListOf(*LocalCacheStore.loadPendingFoodSuggestions().map(::sanitizeUiText).filter { it.isNotEmpty() }.toTypedArray())
    }
    var config by remember { mutableStateOf(LocalCacheStore.loadConfig()) }
    val privacy = remember { LocalCacheStore.loadPrivacyConsent() }
    val nickname = remember { sanitizeUiText(TokenManager.nickname()).ifBlank { "旅人" } }
    val tianShi = remember { SolarTermCalculator.computeToday() }

    var activeDetail by remember { mutableStateOf<ProfileDetailType?>(null) }
    var activeArticle by remember { mutableStateOf<WellnessCatalogArticle?>(null) }
    var showAllArticlesHub by remember { mutableStateOf(false) }
    var focusArticleSearch by remember { mutableStateOf(false) }
    var articleQuery by rememberSaveable { mutableStateOf("") }
    var articleCategory by rememberSaveable { mutableStateOf("全部") }

    fun openArticleHub(focusSearch: Boolean) {
        articleQuery = ""
        articleCategory = "全部"
        focusArticleSearch = focusSearch
        showAllArticlesHub = true
    }
    var preselectedAcupointName by remember { mutableStateOf<String?>(null) }

    val liveNicknameRaw by TokenManager.nicknameFlow.collectAsState()
    val liveWeightRaw by TokenManager.weightKgFlow.collectAsState()
    val displayNickname = remember(liveNicknameRaw, nickname) {
        sanitizeUiText(liveNicknameRaw).ifBlank { nickname }
    }

    LaunchedEffect(liveWeightRaw) {
        wearable = LocalCacheStore.loadWearableSnapshot()
    }

    val isOnlineAccount = !TokenManager.isDemoMode() && !TokenManager.get().isNullOrBlank()

    fun applyRemoteProfile(fetched: RemoteProfileDto?) {
        remoteProfile = fetched
        fetched?.nineTendencies?.let { scores ->
            tendencies = scores
            LocalCacheStore.saveNineTendencies(scores)
        }
        if (fetched != null) {
            val cleaned = fetched.pendingFoodTaboos.map(::sanitizeUiText).filter { it.isNotEmpty() }
            val filtered = cleaned.filter { item ->
                config.ignoreFoods.none { ig -> item.contains(sanitizeUiText(ig)) }
            }
            pendingFoods.clear()
            pendingFoods.addAll(filtered)
            LocalCacheStore.savePendingFoodSuggestions(filtered)
        }
    }

    fun triggerManualPortraitRefresh() {
        if (refreshingProfile) return
        if (TokenManager.get().isNullOrBlank()) {
            BaizeToast.show("离线体验模式下无需连接云端画像")
            return
        }
        refreshingProfile = true
        scope.launch {
            val updated = repo.triggerPortraitProfile(
                ProfileTriggerRequest(
                    trigger = "manual",
                    rhythmStats = repo.buildMeasuredRhythmStats()
                )
            )
            refreshingProfile = false
            if (updated?.hasPortrait == true) {
                applyRemoteProfile(updated)
                BaizeToast.show("云端身心画像已更新")
            } else {
                BaizeToast.show("暂时无法更新画像，请稍后重试")
            }
        }
    }

    LaunchedEffect(Unit) {
        if (LocalCacheStore.consumePendingOpenWellnessHub()) openArticleHub(focusSearch = false)
        wearable = LocalCacheStore.loadWearableSnapshot()
        breathingLogs = LocalCacheStore.loadBreathingLogs()
        tendencies = LocalCacheStore.loadNineTendencies()
        remoteProfile = LocalCacheStore.loadRemoteProfile()
        config = LocalCacheStore.loadConfig()
        val latestDiaries = LocalCacheStore.loadDiaries()
        allDiaries.clear()
        allDiaries.addAll(latestDiaries)

        val fetchedStars = repo.getAllStars()
        allStars.clear()
        allStars.addAll(fetchedStars)

        if (!TokenManager.get().isNullOrBlank()) {
            val fetched = repo.fetchPortraitProfile()
            applyRemoteProfile(fetched)
        }
    }

    val weekStars = remember(allStars.toList()) { filterStarsByPeriod(allStars.toList(), "7d") }
    val weekDiaries = remember(allDiaries.toList()) { filterDiariesByPeriod(allDiaries.toList(), "7d") }
    val stabilityScore = remember(weekStars, weekDiaries, wearable) {
        computeEmotionStabilityScore(weekStars, weekDiaries, wearable, "7d")
    }

    // 恢复温润清透、零荧光感的柔和半透水彩粉彩六宫格配色
    val featureCards = remember(stabilityScore, wearable, remoteProfile, isOnlineAccount) {
        val bodySummary = "睡眠 ${wearable.sleepHours ?: "—"}h · 体重 ${wearable.weightKg ?: "—"}kg"
        val rhythmScore = remoteProfile?.rhythmScore
        val trendSummary = if (stabilityScore == null) "暂无综合评估" else if (rhythmScore != null) "平稳 $stabilityScore · 节律 $rhythmScore" else "平稳度 $stabilityScore 分"
        val dietSummary = if (isOnlineAccount && remoteProfile?.nineTendencies == null) "待生成云端画像" else "九种倾向与宜忌"
        listOf(
            CompactFeatureCardSpec(
                detailType = ProfileDetailType.EMOTION_TREND,
                title = "情绪趋势",
                summary = trendSummary,
                tint = SkyTint,
                iconKind = CardIconKind.TREND
            ),
            CompactFeatureCardSpec(
                detailType = ProfileDetailType.PSYCH_STATE,
                title = "心理状态",
                summary = "九维日常状态",
                tint = LilacTint,
                iconKind = CardIconKind.MIND
            ),
            CompactFeatureCardSpec(
                detailType = ProfileDetailType.BODY_METRICS,
                title = "身体指标",
                summary = bodySummary,
                tint = PeachTint,
                iconKind = CardIconKind.HEART_PULSE
            ),
            CompactFeatureCardSpec(
                detailType = ProfileDetailType.CONSTITUTION_DIET,
                title = "体质饮食",
                summary = dietSummary,
                tint = ButterTint,
                iconKind = CardIconKind.DIET_LEAF
            ),
            CompactFeatureCardSpec(
                detailType = ProfileDetailType.ACUPOINT_MAP,
                title = "人体穴位",
                summary = "全身 43 穴精准查",
                tint = MintTint,
                iconKind = CardIconKind.ACUPOINT
            ),
            CompactFeatureCardSpec(
                detailType = ProfileDetailType.HEALTH_REPORT,
                title = "健康报告",
                summary = "深度身心人格总结",
                tint = RoseTint,
                iconKind = CardIconKind.REPORT
            )
        )
    }

    val allRankedArticles = remember(wearable, tendencies, tianShi) {
        WellnessAndAcupointCatalog.buildRankedArticles(wearable, tendencies, tianShi.solarTerm)
    }
    val recommendedArticles = remember(allRankedArticles) {
        allRankedArticles.take(5)
    }

    Box(modifier = modifier.fillMaxSize()) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .verticalScroll(rememberScrollState())
                .padding(start = 20.dp, end = 20.dp, top = 14.dp, bottom = 108.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Text(
                    text = "识人卷",
                    fontSize = 25.sp,
                    fontWeight = FontWeight.SemiBold,
                    fontFamily = FontFamily.Serif,
                    color = InkTitleColor,
                    modifier = Modifier.weight(1f)
                )
                Surface(
                    onClick = { openArticleHub(focusSearch = true) },
                    color = SkyTint.paleSurface,
                    shape = RoundedCornerShape(20.dp)
                ) {
                    Row(
                        modifier = Modifier.heightIn(min = 44.dp).padding(horizontal = 14.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Icon(Icons.Outlined.Search, contentDescription = null, tint = SkyTint.ink, modifier = Modifier.size(18.dp))
                        Text("搜索资讯", color = SkyTint.ink, fontFamily = ModernMediumFont, fontSize = 13.sp)
                    }
                }
            }
            Spacer(Modifier.height(14.dp))

            // 云端 WF3 动态身心画像摘要卡（真实展示 emotion_weather、rhythm、evidence，并支持手动触发 POST /users/me/profile）
            if (remoteProfile?.hasPortrait == true) {
                val portraitSnap = remoteProfile!!
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(18.dp))
                        .background(Color(0xEBFFFFFF))
                        .border(0.8.dp, PureCardBorder, RoundedCornerShape(18.dp))
                        .padding(horizontal = 14.dp, vertical = 12.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier.weight(1f)
                        ) {
                            Text(
                                text = "身心画像摘要",
                                fontSize = 13.5.sp,
                                fontFamily = ModernMediumFont,
                                color = InkTitleColor,
                                maxLines = 1
                            )
                            portraitSnap.rhythmScore?.let { rScore ->
                                Text(
                                    text = "节律 $rScore 分",
                                    fontSize = 11.sp,
                                    fontFamily = ModernMediumFont,
                                    color = SkyTint.ink,
                                    maxLines = 1,
                                    modifier = Modifier
                                        .clip(RoundedCornerShape(999.dp))
                                        .background(SkyTint.paleSurface)
                                        .padding(horizontal = 8.dp, vertical = 2.dp)
                                )
                            }
                        }
                        if (!TokenManager.get().isNullOrBlank()) {
                            Text(
                                text = if (refreshingProfile) "更新中…" else "更新画像",
                                fontSize = 11.5.sp,
                                fontFamily = ModernMediumFont,
                                color = MistAccentBlue,
                                maxLines = 1,
                                modifier = Modifier
                                    .clip(RoundedCornerShape(999.dp))
                                    .background(SkyTint.paleSurface)
                                    .clickable(enabled = !refreshingProfile) { triggerManualPortraitRefresh() }
                                    .padding(horizontal = 10.dp, vertical = 4.dp)
                            )
                        }
                    }
                    portraitSnap.emotionWeather?.let { weather ->
                        Text(
                            text = weather,
                            fontSize = 12.5.sp,
                            fontFamily = ModernBodyFont,
                            color = InkTitleColor,
                            lineHeight = 18.5.sp
                        )
                    }
                    val subMeta = buildList {
                        portraitSnap.rhythmComment?.let { add(it) }
                        portraitSnap.breathingEffectNote?.let { add(it) }
                        val evCount = portraitSnap.evidence.orEmpty().size
                        if (evCount > 0) {
                            val sources = portraitSnap.evidence.orEmpty().map {
                                when (it.source) {
                                    "quiz" -> "问卷"
                                    "star" -> "凝星"
                                    "biometric" -> "体征"
                                    else -> "对话"
                                }
                            }.distinct().joinToString("/")
                            add("依据：$sources（${evCount}项）")
                        }
                    }.joinToString(" · ")
                    if (subMeta.isNotBlank()) {
                        Text(
                            text = subMeta,
                            fontSize = 11.5.sp,
                            fontFamily = ModernBodyFont,
                            color = InkSubColor,
                            lineHeight = 17.sp
                        )
                    }
                }
                Spacer(Modifier.height(12.dp))
            } else if (isOnlineAccount) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(16.dp))
                        .background(Color(0xEBFFFFFF))
                        .border(0.8.dp, PureCardBorder, RoundedCornerShape(16.dp))
                        .padding(horizontal = 14.dp, vertical = 11.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(
                        modifier = Modifier.weight(1f).padding(end = 10.dp),
                        verticalArrangement = Arrangement.spacedBy(2.dp)
                    ) {
                        Text(
                            text = "尚未生成云端身心画像",
                            fontSize = 13.sp,
                            fontFamily = ModernMediumFont,
                            color = InkTitleColor,
                            maxLines = 1
                        )
                        Text(
                            text = "完成初见问卷、保存凝星记录或点击右侧即可生成",
                            fontSize = 11.5.sp,
                            fontFamily = ModernBodyFont,
                            color = InkSubColor,
                            lineHeight = 16.5.sp
                        )
                    }
                    Text(
                        text = if (refreshingProfile) "生成中…" else "生成画像",
                        fontSize = 12.sp,
                        fontFamily = ModernMediumFont,
                        color = SkyTint.ink,
                        maxLines = 1,
                        modifier = Modifier
                            .clip(RoundedCornerShape(999.dp))
                            .background(SkyTint.surface)
                            .clickable(enabled = !refreshingProfile) { triggerManualPortraitRefresh() }
                            .padding(horizontal = 12.dp, vertical = 6.dp)
                    )
                }
                Spacer(Modifier.height(12.dp))
            }

            // 1. 2×3 功能卡
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                featureCards.chunked(2).forEach { rowItems ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(12.dp)
                    ) {
                        rowItems.forEach { card ->
                            PastelFeatureGridCard(
                                spec = card,
                                onClick = {
                                    if (card.detailType == ProfileDetailType.ACUPOINT_MAP) {
                                        preselectedAcupointName = null
                                    }
                                    activeDetail = card.detailType
                                },
                                modifier = Modifier.weight(1f)
                            )
                        }
                    }
                }
            }

            Spacer(Modifier.height(20.dp))

            // 2. 个性化日常养生专栏（外层精选 5 篇图文穿插视频 + 右侧「更多」查看全库）
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "日常养生",
                    fontSize = 15.5.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernMediumFont,
                    letterSpacing = 0.03.em,
                    color = InkTitleColor,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
                Row(
                    modifier = Modifier
                        .clip(RoundedCornerShape(999.dp))
                        .background(Color(0xEBFFFFFF))
                        .clickable { openArticleHub(focusSearch = false) }
                        .padding(horizontal = 11.dp, vertical = 4.5.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(2.dp)
                ) {
                    Text(
                        text = "更多",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernMediumFont,
                        letterSpacing = 0.02.em,
                        color = MistAccentBlue,
                        maxLines = 1
                    )
                    LinearChevronRight(
                        color = MistAccentBlue.copy(alpha = 0.78f),
                        modifier = Modifier.size(12.dp),
                        strokeDp = 1.35f
                    )
                }
            }

            Spacer(Modifier.height(10.dp))

            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                recommendedArticles.forEach { article ->
                    WellnessArticleStripItem(
                        article = article,
                        onClick = { activeArticle = article }
                    )
                }
            }
        }

        // ==================== 纯白全屏二级详情页 ====================
        when (activeDetail) {
            ProfileDetailType.EMOTION_TREND -> EmotionTrendDetailPage(
                allStars = allStars.toList(),
                allDiaries = allDiaries.toList(),
                wearable = wearable,
                remoteProfile = remoteProfile,
                isOnlineAccount = isOnlineAccount,
                onBack = { activeDetail = null },
                onSelectTopicKeyword = { keyword ->
                    LocalCacheStore.setPendingStarfieldSearchQuery(keyword)
                    activeDetail = null
                    onNavigateToStarfield()
                },
                onWriteMoodDiary = {
                    activeDetail = null
                    onOpenDiary()
                }
            )

            ProfileDetailType.PSYCH_STATE -> PsychStateDetailPage(
                allStars = allStars.toList(),
                allDiaries = allDiaries.toList(),
                wearable = wearable,
                tendencies = tendencies,
                config = config,
                onBack = { activeDetail = null }
            )

            ProfileDetailType.BODY_METRICS -> BodyMetricsDetailPage(
                wearable = wearable,
                privacy = privacy,
                breathingLogs = breathingLogs,
                onBack = { activeDetail = null }
            )

            ProfileDetailType.CONSTITUTION_DIET -> ConstitutionDietDetailPage(
                tendencies = tendencies,
                config = config,
                pendingFoods = pendingFoods.toList(),
                remoteProfile = remoteProfile,
                isOnlineAccount = isOnlineAccount,
                refreshingProfile = refreshingProfile,
                onRefreshProfile = { triggerManualPortraitRefresh() },
                onUpdateIgnoreFoods = { nextFoods ->
                    val updated = config.copy(ignoreFoods = nextFoods)
                    config = updated
                    LocalCacheStore.saveConfig(updated)
                    scope.launch { repo.saveUserConfig(updated) }
                },
                onRemovePendingFood = { item ->
                    pendingFoods.remove(item)
                    LocalCacheStore.savePendingFoodSuggestions(pendingFoods.toList())
                },
                onRetakeQuiz = {
                    activeDetail = null
                    onNavigateToRetakeQuiz()
                },
                onBack = { activeDetail = null }
            )

            ProfileDetailType.ACUPOINT_MAP -> AcupointDetailPage(
                initialAcupointName = preselectedAcupointName,
                onBack = { activeDetail = null }
            )

            ProfileDetailType.HEALTH_REPORT -> HealthReportDetailPage(
                nickname = displayNickname,
                allStars = allStars.toList(),
                allDiaries = allDiaries.toList(),
                breathingLogs = breathingLogs,
                tendencies = tendencies,
                wearable = wearable,
                config = config,
                repo = repo,
                remoteProfile = remoteProfile,
                isOnlineAccount = isOnlineAccount,
                onBack = { activeDetail = null }
            )

            null -> Unit
        }

        if (showAllArticlesHub && activeArticle == null) {
            AllWellnessArticlesPage(
                articles = allRankedArticles,
                query = articleQuery,
                onQueryChange = { articleQuery = it },
                category = articleCategory,
                onCategoryChange = { articleCategory = it },
                focusSearch = focusArticleSearch,
                onSearchFocused = { focusArticleSearch = false },
                onSelectArticle = { activeArticle = it },
                onBack = { showAllArticlesHub = false }
            )
        }

        activeArticle?.let { article ->
            WellnessArticleReaderPage(
                article = article,
                onBack = { activeArticle = null },
                onOpenAcupointMap = { targetPoint ->
                    activeArticle = null
                    showAllArticlesHub = false
                    preselectedAcupointName = targetPoint
                    activeDetail = ProfileDetailType.ACUPOINT_MAP
                }
            )
        }
    }
}

// ============================================================================
// 主页面组件：粉彩紧凑卡片与养生文章条目
// ============================================================================

@Composable
private fun PastelFeatureGridCard(
    spec: CompactFeatureCardSpec,
    onClick: () -> Unit,
    modifier: Modifier = Modifier
) {
    val shape = RoundedCornerShape(18.dp)
    Column(
        modifier = modifier
            .clip(shape)
            .background(spec.tint.surface)
            .clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = onClick
            )
            .padding(horizontal = 14.dp, vertical = 14.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Box(
                modifier = Modifier
                    .size(34.dp)
                    .clip(RoundedCornerShape(10.dp))
                    .background(spec.tint.ink.copy(alpha = 0.10f)),
                contentAlignment = Alignment.Center
            ) {
                FeatureVectorCanvasIcon(
                    kind = spec.iconKind,
                    tint = spec.tint.ink,
                    modifier = Modifier.size(18.dp)
                )
            }
            LinearChevronRight(
                color = spec.tint.ink.copy(alpha = 0.48f),
                modifier = Modifier.size(14.dp)
            )
        }

        Spacer(Modifier.height(10.dp))

        Text(
            text = spec.title,
            fontSize = 15.sp,
            fontWeight = FontWeight.SemiBold,
            fontFamily = ModernMediumFont,
            letterSpacing = 0.03.em,
            color = spec.tint.ink,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )

        Spacer(Modifier.height(3.dp))

        Text(
            text = spec.summary,
            fontSize = 11.5.sp,
            fontWeight = FontWeight.Normal,
            fontFamily = ModernBodyFont,
            letterSpacing = 0.02.em,
            color = spec.tint.ink.copy(alpha = 0.92f),
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

@Composable
private fun LinearChevronRight(
    color: Color,
    modifier: Modifier = Modifier,
    strokeDp: Float = 1.45f
) {
    Canvas(modifier = modifier) {
        val sw = strokeDp.dp.toPx()
        val w = size.width
        val h = size.height
        val path = Path().apply {
            moveTo(w * 0.34f, h * 0.20f)
            lineTo(w * 0.66f, h * 0.50f)
            lineTo(w * 0.34f, h * 0.80f)
        }
        drawPath(
            path = path,
            color = color,
            style = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)
        )
    }
}

@Composable
private fun FeatureVectorCanvasIcon(
    kind: CardIconKind,
    tint: Color,
    modifier: Modifier = Modifier
) {
    Canvas(modifier = modifier) {
        val sw = 1.55.dp.toPx()
        val w = size.width
        val h = size.height
        val stroke = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)

        when (kind) {
            CardIconKind.TREND -> {
                val p = Path().apply {
                    moveTo(w * 0.10f, h * 0.72f)
                    cubicTo(w * 0.30f, h * 0.68f, w * 0.36f, h * 0.36f, w * 0.54f, h * 0.44f)
                    cubicTo(w * 0.68f, h * 0.50f, w * 0.76f, h * 0.24f, w * 0.90f, h * 0.22f)
                }
                drawPath(p, color = tint, style = stroke)
                drawCircle(color = tint, radius = sw * 1.15f, center = Offset(w * 0.90f, h * 0.22f))
            }

            CardIconKind.MIND -> {
                drawCircle(
                    color = tint,
                    radius = min(w, h) * 0.40f,
                    center = Offset(w * 0.5f, h * 0.5f),
                    style = stroke
                )
                val star = Path().apply {
                    moveTo(w * 0.50f, h * 0.26f)
                    lineTo(w * 0.56f, h * 0.44f)
                    lineTo(w * 0.74f, h * 0.50f)
                    lineTo(w * 0.56f, h * 0.56f)
                    lineTo(w * 0.50f, h * 0.74f)
                    lineTo(w * 0.44f, h * 0.56f)
                    lineTo(w * 0.26f, h * 0.50f)
                    lineTo(w * 0.44f, h * 0.44f)
                    close()
                }
                drawPath(star, color = tint.copy(alpha = 0.85f))
            }

            CardIconKind.HEART_PULSE -> {
                val ecg = Path().apply {
                    moveTo(w * 0.08f, h * 0.54f)
                    lineTo(w * 0.30f, h * 0.54f)
                    lineTo(w * 0.42f, h * 0.22f)
                    lineTo(w * 0.56f, h * 0.80f)
                    lineTo(w * 0.68f, h * 0.44f)
                    lineTo(w * 0.92f, h * 0.44f)
                }
                drawPath(ecg, color = tint, style = stroke)
            }

            CardIconKind.DIET_LEAF -> {
                val leaf = Path().apply {
                    moveTo(w * 0.20f, h * 0.80f)
                    cubicTo(w * 0.18f, h * 0.36f, w * 0.48f, h * 0.16f, w * 0.84f, h * 0.18f)
                    cubicTo(w * 0.84f, h * 0.54f, w * 0.64f, h * 0.82f, w * 0.20f, h * 0.80f)
                }
                drawPath(leaf, color = tint, style = stroke)
                drawLine(
                    color = tint,
                    start = Offset(w * 0.20f, h * 0.80f),
                    end = Offset(w * 0.62f, h * 0.40f),
                    strokeWidth = sw,
                    cap = StrokeCap.Round
                )
            }

            CardIconKind.ACUPOINT -> {
                val c = Offset(w * 0.5f, h * 0.5f)
                drawCircle(color = tint, radius = min(w, h) * 0.38f, center = c, style = stroke)
                drawCircle(color = tint, radius = sw * 1.3f, center = c)
                drawLine(tint, Offset(w * 0.5f, h * 0.06f), Offset(w * 0.5f, h * 0.20f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.5f, h * 0.80f), Offset(w * 0.5f, h * 0.94f), sw, StrokeCap.Round)
            }

            CardIconKind.REPORT -> {
                drawRoundRect(
                    color = tint,
                    topLeft = Offset(w * 0.18f, h * 0.12f),
                    size = Size(w * 0.64f, h * 0.76f),
                    cornerRadius = CornerRadius(3.dp.toPx(), 3.dp.toPx()),
                    style = stroke
                )
                drawLine(tint, Offset(w * 0.33f, h * 0.36f), Offset(w * 0.67f, h * 0.36f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.33f, h * 0.54f), Offset(w * 0.67f, h * 0.54f), sw, StrokeCap.Round)
                drawLine(tint, Offset(w * 0.33f, h * 0.70f), Offset(w * 0.54f, h * 0.70f), sw, StrokeCap.Round)
            }
        }
    }
}

@Composable
private fun WellnessArticleStripItem(
    article: WellnessCatalogArticle,
    cardBg: Color = Color(0xEBFFFFFF),
    onClick: () -> Unit
) {
    val categoryTint = articleCategoryTint(article.category)
    val shape = RoundedCornerShape(16.dp)
    val shortSource = remember(article.sourceOrigin) {
        article.sourceOrigin.substringBefore(" · ").trim()
    }

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(shape)
            .background(cardBg)
            .clickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        Box(
            modifier = Modifier
                .width(68.dp)
                .height(52.dp)
                .clip(RoundedCornerShape(11.dp))
        ) {
            Image(
                painter = painterResource(id = article.thumbResId),
                contentDescription = article.title,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize()
            )
            if (article.videoRawResId != null) {
                Box(
                    modifier = Modifier
                        .align(Alignment.BottomEnd)
                        .padding(3.5.dp)
                        .size(20.dp)
                        .clip(CircleShape)
                        .background(Color(0x8C1E293B))
                        .border(0.7.dp, Color(0x80FFFFFF), CircleShape),
                    contentAlignment = Alignment.Center
                ) {
                    Canvas(modifier = Modifier.size(7.5.dp)) {
                        val p = Path().apply {
                            moveTo(size.width * 0.25f, size.height * 0.15f)
                            lineTo(size.width * 0.88f, size.height * 0.50f)
                            lineTo(size.width * 0.25f, size.height * 0.85f)
                            close()
                        }
                        drawPath(path = p, color = Color.White)
                    }
                }
            }
        }

        Column(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(3.5.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(6.dp))
                        .background(categoryTint.surface)
                        .padding(horizontal = 7.dp, vertical = 2.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Text(
                        text = article.category,
                        fontSize = 10.5.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernMediumFont,
                        letterSpacing = 0.02.em,
                        color = categoryTint.ink,
                        maxLines = 1
                    )
                }
                if (shortSource.isNotEmpty()) {
                    Text(
                        text = shortSource,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernBodyFont,
                        letterSpacing = 0.02.em,
                        color = MistAccentBlue,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false)
                    )
                    Text(
                        text = "·",
                        fontSize = 11.sp,
                        color = InkSubColor.copy(alpha = 0.65f),
                        fontFamily = ModernBodyFont,
                        maxLines = 1
                    )
                }
                Text(
                    text = article.readDuration,
                    fontSize = 11.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernBodyFont,
                    letterSpacing = 0.02.em,
                    color = InkSubColor,
                    maxLines = 1
                )
            }

            Text(
                text = article.title,
                fontSize = 14.sp,
                fontWeight = FontWeight.Normal,
                fontFamily = ModernMediumFont,
                letterSpacing = 0.02.em,
                color = InkTitleColor,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )

            Text(
                text = article.summary,
                fontSize = 11.5.sp,
                fontWeight = FontWeight.Normal,
                fontFamily = ModernBodyFont,
                letterSpacing = 0.02.em,
                color = InkSubColor,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }

        LinearChevronRight(
            color = InkSubColor.copy(alpha = 0.55f),
            modifier = Modifier.size(14.dp)
        )
    }
}

private fun articleCategoryTint(category: String): ProfileTint = when (category) {
    "导引", "节气" -> SkyTint
    "穴位" -> PeachTint
    "茶饮", "本草" -> MintTint
    "艾灸" -> ButterTint
    "助眠" -> LilacTint
    "修心" -> RoseTint
    else -> SkyTint
}

// ============================================================================
// 通用自适应极简全屏二级页面骨架（联动洞天「纯净白底 / 柔雾水彩」全局设置）
// ============================================================================

@Composable
private fun PureWhiteFullScreenPage(
    title: String,
    onBack: () -> Unit,
    pageBackground: Color? = null,
    rightAction: (@Composable () -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit
) {
    val page: @Composable () -> Unit = {
        SubPageThemeContainer { palette ->
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .then(if (pageBackground == null) Modifier else Modifier.background(pageBackground))
                    .statusBarsPadding()
                    .navigationBarsPadding()
                    .imePadding()
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(54.dp)
                        .padding(horizontal = 12.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Box(
                        modifier = Modifier
                            .size(38.dp)
                            .clip(CircleShape)
                            .clickable(onClick = onBack),
                        contentAlignment = Alignment.Center
                    ) {
                        Canvas(modifier = Modifier.size(18.dp)) {
                            val sw = 1.65.dp.toPx()
                            val w = size.width
                            val h = size.height
                            val arrow = Path().apply {
                                moveTo(w * 0.56f, h * 0.22f)
                                lineTo(w * 0.26f, h * 0.50f)
                                lineTo(w * 0.56f, h * 0.78f)
                            }
                            drawPath(
                                path = arrow,
                                color = palette.inkPrimary,
                                style = Stroke(width = sw, cap = StrokeCap.Round, join = StrokeJoin.Round)
                            )
                            drawLine(
                                color = palette.inkPrimary,
                                start = Offset(w * 0.28f, h * 0.50f),
                                end = Offset(w * 0.82f, h * 0.50f),
                                strokeWidth = sw,
                                cap = StrokeCap.Round
                            )
                        }
                    }
                    Spacer(Modifier.width(6.dp))
                    Text(
                        text = title,
                        fontSize = 17.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernMediumFont,
                        letterSpacing = 0.03.em,
                        color = palette.inkPrimary,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f)
                    )
                    if (rightAction != null) {
                        Spacer(Modifier.width(8.dp))
                        rightAction()
                    }
                }

                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(0.8.dp)
                        .background(palette.divider)
                )

                content()
            }
        }
    }
    if (pageBackground == null) {
        Dialog(
            onDismissRequest = onBack,
            properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)
        ) {
            Box(modifier = Modifier.fillMaxSize()) {
                page()
                BaizeToastWindowHost(bottomOffset = 32.dp)
            }
        }
    } else {
        FullscreenProfileWindow(background = pageBackground, onBack = onBack, content = page)
    }
}

@Composable
private fun FullscreenProfileWindow(background: Color, onBack: () -> Unit, content: @Composable () -> Unit) {
    val context = LocalContext.current
    val composition = rememberCompositionContext()
    val currentOnBack by rememberUpdatedState(onBack)
    val currentContent by rememberUpdatedState(content)

    DisposableEffect(context, composition, background) {
        val dialog = ComponentDialog(context, android.R.style.Theme_Material_Light_NoActionBar)
        val window = requireNotNull(dialog.window)
        val view = ComposeView(dialog.context).apply {
            setParentCompositionContext(composition)
            setContent {
                Box(modifier = Modifier.fillMaxSize()) {
                    currentContent()
                    BaizeToastWindowHost(bottomOffset = 32.dp)
                }
            }
        }
        dialog.setContentView(view, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
        ))
        dialog.setOnDismissListener { currentOnBack() }
        val backgroundArgb = background.toArgb()
        window.setBackgroundDrawable(ColorDrawable(backgroundArgb))
        window.addFlags(WindowManager.LayoutParams.FLAG_DRAWS_SYSTEM_BAR_BACKGROUNDS)
        window.clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND)
        window.statusBarColor = backgroundArgb
        window.navigationBarColor = backgroundArgb
        @Suppress("DEPRECATION")
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            window.attributes = window.attributes.apply {
                layoutInDisplayCutoutMode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
                } else WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
            }
        }
        dialog.show()
        window.setLayout(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        WindowCompat.getInsetsController(window, view).apply {
            isAppearanceLightStatusBars = true
            hide(WindowInsetsCompat.Type.navigationBars())
        }
        onDispose {
            dialog.setOnDismissListener(null)
            dialog.dismiss()
        }
    }
}

@Composable
private fun SegmentedSwitchBar(
    options: List<Pair<String, String>>,
    selectedKey: String,
    onSelect: (String) -> Unit,
    modifier: Modifier = Modifier
) {
    val palette = rememberSubPagePalette()
    Row(
        modifier = modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(palette.chipBg)
            .padding(3.dp),
        horizontalArrangement = Arrangement.spacedBy(4.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        options.forEach { (key, label) ->
            val selected = key == selectedKey
            val bg by animateColorAsState(
                targetValue = if (selected) palette.elevatedBg else Color.Transparent,
                animationSpec = tween(180),
                label = "seg_$key"
            )
            Box(
                modifier = Modifier
                    .weight(1f)
                    .height(34.dp)
                    .clip(RoundedCornerShape(9.dp))
                    .background(bg)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null
                    ) { onSelect(key) },
                contentAlignment = Alignment.Center
            ) {
                Text(
                    text = label,
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = if (selected) ModernMediumFont else ModernBodyFont,
                    letterSpacing = 0.02.em,
                    color = if (selected) palette.inkPrimary else palette.inkSecondary,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
        }
    }
}

@Composable
private fun ProfileSectionDivider(modifier: Modifier = Modifier) {
    Box(modifier.fillMaxWidth().height(1.dp).background(ProfileDividerColor))
}

@Composable
private fun ProfileTabs(
    options: List<Pair<String, String>>,
    selectedKey: String,
    onSelect: (String) -> Unit
) {
    Column {
        Row(Modifier.fillMaxWidth().selectableGroup()) {
            options.forEach { (key, label) ->
                val selected = key == selectedKey
                Box(
                    modifier = Modifier
                        .weight(1f)
                        .heightIn(min = 44.dp)
                        .selectable(selected = selected, role = Role.Tab, onClick = { onSelect(key) }),
                    contentAlignment = Alignment.Center
                ) {
                    Text(
                        text = label,
                        modifier = Modifier.padding(horizontal = 4.dp, vertical = 8.dp),
                        color = if (selected) LilacTint.ink else BaizeColors.InkMuted,
                        fontFamily = if (selected) ModernMediumFont else ModernBodyFont,
                        fontSize = 13.sp,
                        textAlign = TextAlign.Center
                    )
                    if (selected) {
                        Box(
                            Modifier.align(Alignment.BottomCenter)
                                .width(20.dp).height(2.dp).background(LilacTint.chart, CircleShape)
                        )
                    }
                }
            }
        }
        ProfileSectionDivider()
    }
}

@Composable
private fun WhiteLightSurfaceCard(
    modifier: Modifier = Modifier,
    padding: PaddingValues = PaddingValues(16.dp),
    content: @Composable ColumnScope.() -> Unit
) {
    val palette = rememberSubPagePalette()
    val shape = RoundedCornerShape(16.dp)
    Column(
        modifier = modifier
            .fillMaxWidth()
            .clip(shape)
            .background(palette.cardBg)
            .padding(padding),
        content = content
    )
}

// ============================================================================
// 详情页 1：情绪趋势
// ============================================================================

@Composable
private fun EmotionTrendDetailPage(
    allStars: List<StarDto>,
    allDiaries: List<DiaryEntryDto>,
    wearable: WearableHealthSnapshotDto,
    remoteProfile: RemoteProfileDto?,
    isOnlineAccount: Boolean,
    onBack: () -> Unit,
    onSelectTopicKeyword: (String) -> Unit,
    onWriteMoodDiary: () -> Unit
) {
    var periodKey by remember { mutableStateOf("7d") }

    val periodStars = remember(allStars, periodKey) { filterStarsByPeriod(allStars, periodKey) }
    val periodDiaries = remember(allDiaries, periodKey) { filterDiariesByPeriod(allDiaries, periodKey) }
    val moodSlices = remember(periodStars, periodDiaries, periodKey) {
        computeMoodDistribution(periodStars, periodDiaries, periodKey)
    }
    val curvePoints = remember(periodStars, periodDiaries, periodKey) {
        computeMoodTrajectory(periodStars, periodDiaries, periodKey)
    }
    val stabilityScore = remember(periodStars, periodDiaries, wearable, periodKey) {
        computeEmotionStabilityScore(periodStars, periodDiaries, wearable, periodKey)
    }
    val topicTags = remember(periodStars, periodDiaries, allStars, remoteProfile, isOnlineAccount) {
        val cloudWords = remoteProfile?.stressWords.orEmpty()
            .map { sanitizeUiText(it.word) }
            .filter { it.length in 2..12 }
        val localTags = buildTopicKeywords(
            stars = periodStars.ifEmpty { allStars }.filter { !isOnlineAccount || !it.isDemo },
            diaries = periodDiaries,
            allowFallbackDefaults = !isOnlineAccount
        )
        (cloudWords + localTags).distinct().take(8)
    }

    PureWhiteFullScreenPage(title = "情绪趋势", onBack = onBack, pageBackground = ProfileDetailBackground) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            ProfileTabs(
                options = listOf(
                    "7d" to "近 7 日",
                    "30d" to "近 30 日",
                    "month" to "本月"
                ),
                selectedKey = periodKey,
                onSelect = { periodKey = it }
            )

            // 六色心情环图与图例
            Column(Modifier.fillMaxWidth()) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "六色情绪分布",
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernMediumFont,
                        letterSpacing = 0.02.em,
                        color = InkTitleColor,
                        maxLines = 1
                    )
                    Row {
                        Text(
                            text = "平稳度",
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Normal,
                            fontFamily = ModernBodyFont,
                            letterSpacing = 0.02.em,
                            color = InkSubColor,
                            maxLines = 1,
                            modifier = Modifier.alignByBaseline()
                        )
                        Spacer(Modifier.width(4.dp))
                        Text(
                            text = stabilityScore?.toString() ?: "—",
                            fontSize = 18.sp,
                            fontWeight = FontWeight.Normal,
                            fontFamily = ModernDisplayFont,
                            color = MistAccentBlue,
                            maxLines = 1,
                            modifier = Modifier.alignByBaseline()
                        )
                        Spacer(Modifier.width(2.dp))
                        Text(
                            text = "分",
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Normal,
                            fontFamily = ModernBodyFont,
                            color = InkSubColor,
                            maxLines = 1,
                            modifier = Modifier.alignByBaseline()
                        )
                    }
                }

                Spacer(Modifier.height(14.dp))

                val dominant = moodSlices.firstOrNull()
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(18.dp)
                ) {
                    SixColorMoodDonutChart(
                        slices = moodSlices,
                        dominantName = dominant?.name ?: "平和",
                        totalRecords = periodStars.size + periodDiaries.size,
                        modifier = Modifier.size(128.dp)
                    )

                    Column(
                        modifier = Modifier.weight(1f),
                        verticalArrangement = Arrangement.spacedBy(7.dp)
                    ) {
                        moodSlices.forEach { slice ->
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.SpaceBetween
                            ) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Box(
                                        modifier = Modifier
                                            .size(8.dp)
                                            .clip(CircleShape)
                                            .background(slice.color)
                                    )
                                    Spacer(Modifier.width(8.dp))
                                    Text(
                                        text = slice.name,
                                        fontSize = 13.sp,
                                        fontWeight = FontWeight.Normal,
                                        fontFamily = ModernBodyFont,
                                        letterSpacing = 0.02.em,
                                        color = InkTitleColor,
                                        maxLines = 1
                                    )
                                }
                                Row {
                                    Text(
                                        text = "${slice.percentage}",
                                        fontSize = 13.5.sp,
                                        fontWeight = FontWeight.Normal,
                                        fontFamily = ModernDisplayFont,
                                        color = InkTitleColor,
                                        maxLines = 1,
                                        modifier = Modifier.alignByBaseline()
                                    )
                                    Text(
                                        text = "%",
                                        fontSize = 10.5.sp,
                                        fontWeight = FontWeight.Normal,
                                        fontFamily = ModernBodyFont,
                                        color = InkSubColor,
                                        maxLines = 1,
                                        modifier = Modifier.alignByBaseline()
                                    )
                                }
                            }
                        }
                    }
                }
            }

            ProfileSectionDivider()

            // 平滑贝塞尔情绪平稳曲线
            Column(Modifier.fillMaxWidth()) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "情绪平稳走势",
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernMediumFont,
                        letterSpacing = 0.02.em,
                        color = InkTitleColor,
                        maxLines = 1
                    )
                    Text(
                        text = if (periodStars.size < 5) "示例曲线" else "记录 ${periodStars.size + periodDiaries.size} 次",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernBodyFont,
                        letterSpacing = 0.02.em,
                        color = InkSubColor,
                        maxLines = 1
                    )
                }

                Spacer(Modifier.height(12.dp))

                SmoothMoodBezierChart(
                    points = curvePoints,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(148.dp)
                )
            }

            ProfileSectionDivider()

            // 近期关注词
            Column(Modifier.fillMaxWidth()) {
                Text(
                    text = "近期关注词",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernMediumFont,
                    letterSpacing = 0.02.em,
                    color = InkTitleColor,
                    maxLines = 1
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "点击词条前往星野查看关联记忆",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernBodyFont,
                    letterSpacing = 0.02.em,
                    color = InkSubColor,
                    maxLines = 1
                )
                Spacer(Modifier.height(12.dp))

                if (topicTags.isEmpty()) {
                    Text(
                        text = "暂无云端关注词记录，完成对话凝星或更新身心画像后将自动提炼。",
                        fontSize = 12.5.sp,
                        fontFamily = ModernBodyFont,
                        color = InkSubColor,
                        lineHeight = 19.sp
                    )
                } else {
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        val chipPalette = rememberSubPagePalette()
                        topicTags.forEach { keyword ->
                            Box(
                                modifier = Modifier
                                    .clip(RoundedCornerShape(999.dp))
                                    .background(chipPalette.elevatedBg)
                                    .clickable { onSelectTopicKeyword(keyword) }
                                    .padding(horizontal = 13.dp, vertical = 7.dp),
                                contentAlignment = Alignment.Center
                            ) {
                                Text(
                                    text = keyword,
                                    fontSize = 12.5.sp,
                                    fontWeight = FontWeight.Normal,
                                    fontFamily = ModernBodyFont,
                                    letterSpacing = 0.02.em,
                                    color = InkTitleColor,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                        }
                    }
                }
            }

            Box(
                modifier = Modifier
                    .align(Alignment.CenterHorizontally)
                    .heightIn(min = 44.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .background(SkyTint.paleSurface)
                    .clickable(onClick = onWriteMoodDiary)
                    .padding(horizontal = 24.dp),
                contentAlignment = Alignment.Center
            ) {
                Text(
                    text = "记录今日心情",
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernMediumFont,
                    letterSpacing = 0.03.em,
                    color = SkyTint.ink,
                    maxLines = 1
                )
            }
        }
    }
}

@Composable
private fun SixColorMoodDonutChart(
    slices: List<MoodSliceItem>,
    dominantName: String,
    totalRecords: Int,
    modifier: Modifier = Modifier
) {
    Box(modifier = modifier, contentAlignment = Alignment.Center) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val strokeW = 12.dp.toPx()
            val pad = strokeW * 0.72f
            val arcSize = Size(size.width - pad * 2f, size.height - pad * 2f)
            val topLeft = Offset(pad, pad)

            val active = slices.filter { it.percentage > 0 }
            val sumPct = active.sumOf { it.percentage }.coerceAtLeast(1)
            val gapDeg = if (active.size > 1) 7f else 0f
            val usableDeg = 360f - gapDeg * active.size

            var startDeg = -90f
            active.forEach { slice ->
                val sweep = (usableDeg * (slice.percentage.toFloat() / sumPct)).coerceAtLeast(6f)
                drawArc(
                    color = slice.color,
                    startAngle = startDeg,
                    sweepAngle = sweep,
                    useCenter = false,
                    topLeft = topLeft,
                    size = arcSize,
                    style = Stroke(width = strokeW, cap = StrokeCap.Round)
                )
                startDeg += sweep + gapDeg
            }
        }

        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Text(
                text = dominantName,
                fontSize = 15.5.sp,
                fontWeight = FontWeight.Normal,
                fontFamily = ModernMediumFont,
                letterSpacing = 0.03.em,
                color = InkTitleColor,
                maxLines = 1
            )
            Spacer(Modifier.height(1.dp))
            Text(
                text = if (totalRecords == 0) "示例" else "共 $totalRecords 条",
                fontSize = 11.sp,
                fontWeight = FontWeight.Normal,
                fontFamily = ModernBodyFont,
                letterSpacing = 0.02.em,
                color = InkSubColor,
                maxLines = 1
            )
        }
    }
}

@Composable
private fun SmoothMoodBezierChart(
    points: List<MoodCurvePoint>,
    modifier: Modifier = Modifier
) {
    if (points.size < 2) return
    Column(modifier = modifier) {
        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f)
        ) {
            val padH = 10.dp.toPx()
            val padTop = 10.dp.toPx()
            val padBottom = 8.dp.toPx()
            val baselineY = size.height - padBottom
            val usableW = (size.width - padH * 2f).coerceAtLeast(1f)
            val usableH = (baselineY - padTop).coerceAtLeast(1f)

            val dash = PathEffect.dashPathEffect(floatArrayOf(8f, 8f), 0f)
            listOf(0.2f, 0.55f, 0.9f).forEach { r ->
                val gy = padTop + usableH * r
                drawLine(
                    color = Color(0xFFE3EAF0),
                    start = Offset(padH, gy),
                    end = Offset(size.width - padH, gy),
                    strokeWidth = 1.dp.toPx(),
                    pathEffect = dash
                )
            }

            val coords = points.mapIndexed { idx, pt ->
                val x = padH + usableW * (idx.toFloat() / (points.size - 1).coerceAtLeast(1))
                val y = padTop + usableH * (1f - pt.value0To1.coerceIn(0.15f, 0.92f))
                Offset(x, y)
            }

            val curve = Path().apply {
                moveTo(coords.first().x, coords.first().y)
                for (i in 0 until coords.lastIndex) {
                    val p0 = coords[i]
                    val p1 = coords[i + 1]
                    val cx = (p0.x + p1.x) * 0.5f
                    cubicTo(cx, p0.y, cx, p1.y, p1.x, p1.y)
                }
            }

            val fill = Path().apply {
                addPath(curve)
                lineTo(coords.last().x, baselineY)
                lineTo(coords.first().x, baselineY)
                close()
            }

            drawPath(
                path = fill,
                brush = Brush.verticalGradient(
                    colors = listOf(
                        LilacTint.chart.copy(alpha = 0.23f),
                        SkyTint.chart.copy(alpha = 0.12f),
                        Color.Transparent
                    ),
                    startY = padTop,
                    endY = baselineY
                )
            )

            drawPath(
                path = curve,
                brush = Brush.horizontalGradient(
                    colors = listOf(LilacTint.chart, SkyTint.chart)
                ),
                style = Stroke(width = 2.3.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round)
            )

            coords.forEachIndexed { idx, pt ->
                val c = points[idx].dotColor
                drawCircle(color = Color.White, radius = 4.4.dp.toPx(), center = pt)
                drawCircle(color = c, radius = 3.0.dp.toPx(), center = pt)
            }
        }

        Spacer(Modifier.height(6.dp))
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 2.dp),
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            points.forEachIndexed { idx, pt ->
                val show = points.size <= 7 || idx % 2 == 0 || idx == points.lastIndex
                if (show) {
                    Text(
                        text = pt.label,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernBodyFont,
                        letterSpacing = 0.01.em,
                        color = InkSubColor,
                        maxLines = 1
                    )
                }
            }
        }
    }
}

// ============================================================================
// 详情页 2：心理状态
// ============================================================================

@Composable
private fun PsychStateDetailPage(
    allStars: List<StarDto>,
    allDiaries: List<DiaryEntryDto>,
    wearable: WearableHealthSnapshotDto,
    tendencies: NineTendencyScoresDto,
    config: UserConfigDto,
    onBack: () -> Unit
) {
    var periodKey by remember { mutableStateOf("7d") }
    var selectedDimIndex by remember { mutableIntStateOf(0) }

    val periodStars = remember(allStars, periodKey) { filterStarsByPeriod(allStars, periodKey) }
    val periodDiaries = remember(allDiaries, periodKey) { filterDiariesByPeriod(allDiaries, periodKey) }
    val dimensions = remember(periodStars, periodDiaries, wearable, tendencies, config, periodKey) {
        buildNineStateBars(periodStars, periodDiaries, wearable, tendencies, config, periodKey)
    }
    val avgScore = remember(dimensions) {
        dimensions.map { it.score }.average().takeIf { !it.isNaN() }?.roundToInt() ?: 80
    }
    val activeDim = dimensions.getOrNull(selectedDimIndex.coerceIn(0, (dimensions.size - 1).coerceAtLeast(0)))

    val relaxItems = remember {
        listOf(
            RelaxEnergyItem("walk", "户外散步", "傍晚慢走舒展肩颈", MintTint),
            RelaxEnergyItem("sleep", "规律早睡", "十一点前调暗灯光", LilacTint),
            RelaxEnergyItem("music", "音乐冥想", "配合慢呼吸平复思绪", SkyTint),
            RelaxEnergyItem("note", "记录手札", "随手记下小确幸", PeachTint)
        )
    }

    PureWhiteFullScreenPage(title = "心理状态", onBack = onBack) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            SegmentedSwitchBar(
                options = listOf(
                    "7d" to "近 7 日",
                    "30d" to "近 30 日"
                ),
                selectedKey = periodKey,
                onSelect = { periodKey = it }
            )

            // 单图整合：九维心理状态纵向柱状图 + 点选图标详情条
            WhiteLightSurfaceCard {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "九维日常状态概览",
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernMediumFont,
                        letterSpacing = 0.02.em,
                        color = InkTitleColor,
                        maxLines = 1
                    )
                    Row {
                        Text(
                            text = "综合均值",
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Normal,
                            fontFamily = ModernBodyFont,
                            letterSpacing = 0.02.em,
                            color = InkSubColor,
                            maxLines = 1,
                            modifier = Modifier.alignByBaseline()
                        )
                        Spacer(Modifier.width(4.dp))
                        Text(
                            text = "$avgScore",
                            fontSize = 17.5.sp,
                            fontWeight = FontWeight.Normal,
                            fontFamily = ModernDisplayFont,
                            color = MistAccentBlue,
                            maxLines = 1,
                            modifier = Modifier.alignByBaseline()
                        )
                        Spacer(Modifier.width(2.dp))
                        Text(
                            text = "分",
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Normal,
                            fontFamily = ModernBodyFont,
                            color = InkSubColor,
                            maxLines = 1,
                            modifier = Modifier.alignByBaseline()
                        )
                    }
                }

                Spacer(Modifier.height(12.dp))

                NineDimensionUnifiedBarChart(
                    items = dimensions,
                    selectedIndex = selectedDimIndex,
                    onSelectIndex = { selectedDimIndex = it },
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(188.dp)
                )

                activeDim?.let { dim ->
                    val tint = psychDimensionTint(dim.key)
                    Spacer(Modifier.height(12.dp))
                    val palette = rememberSubPagePalette()
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(12.dp))
                            .background(palette.elevatedBg)
                            .padding(horizontal = 12.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        Box(
                            modifier = Modifier
                                .size(32.dp)
                                .clip(RoundedCornerShape(9.dp))
                                .background(tint.surface),
                            contentAlignment = Alignment.Center
                        ) {
                            PsychMiniDimensionIcon(
                                key = dim.key,
                                tint = tint.ink,
                                modifier = Modifier.size(19.dp)
                            )
                        }
                        Column(modifier = Modifier.weight(1f)) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Text(
                                    text = dim.label,
                                    fontSize = 13.5.sp,
                                    fontWeight = FontWeight.Normal,
                                    fontFamily = ModernMediumFont,
                                    letterSpacing = 0.02.em,
                                    color = InkTitleColor,
                                    maxLines = 1
                                )
                                Row {
                                    Text(
                                        text = "${dim.score}",
                                        fontSize = 15.sp,
                                        fontWeight = FontWeight.Normal,
                                        fontFamily = ModernDisplayFont,
                                        color = InkTitleColor,
                                        maxLines = 1,
                                        modifier = Modifier.alignByBaseline()
                                    )
                                    Spacer(Modifier.width(3.dp))
                                    Text(
                                        text = "分 · ${dim.statusText}",
                                        fontSize = 11.5.sp,
                                        fontWeight = FontWeight.Normal,
                                        fontFamily = ModernBodyFont,
                                        letterSpacing = 0.02.em,
                                        color = MistAccentBlue,
                                        maxLines = 1,
                                        modifier = Modifier.alignByBaseline()
                                    )
                                }
                            }
                            Spacer(Modifier.height(2.dp))
                            Text(
                                text = dim.summary,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.Normal,
                                fontFamily = ModernBodyFont,
                                letterSpacing = 0.02.em,
                                color = InkSubColor,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }
                    }
                }
            }

            // 让你放松与充能的事
            Text(
                text = "让你放松与充能的事",
                fontSize = 15.sp,
                fontWeight = FontWeight.Normal,
                fontFamily = ModernMediumFont,
                letterSpacing = 0.02.em,
                color = InkTitleColor,
                maxLines = 1,
                modifier = Modifier.padding(top = 2.dp)
            )

            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                relaxItems.chunked(2).forEach { pair ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        pair.forEach { relax ->
                            WhiteLightSurfaceCard(
                                modifier = Modifier.weight(1f),
                                padding = PaddingValues(14.dp)
                            ) {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Box(
                                        modifier = Modifier
                                            .size(32.dp)
                                            .clip(RoundedCornerShape(9.dp))
                                            .background(relax.tint.surface),
                                        contentAlignment = Alignment.Center
                                    ) {
                                        RelaxMiniVectorIcon(
                                            iconKey = relax.iconKey,
                                            tint = relax.tint.ink,
                                            modifier = Modifier.size(18.dp)
                                        )
                                    }
                                    Spacer(Modifier.width(8.dp))
                                    Text(
                                        text = relax.title,
                                        fontSize = 14.sp,
                                        fontWeight = FontWeight.Normal,
                                        fontFamily = ModernMediumFont,
                                        letterSpacing = 0.02.em,
                                        color = InkTitleColor,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis
                                    )
                                }
                                Spacer(Modifier.height(6.dp))
                                Text(
                                    text = relax.subtitle,
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.Normal,
                                    fontFamily = ModernBodyFont,
                                    letterSpacing = 0.02.em,
                                    color = InkSubColor,
                                    lineHeight = 17.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun NineDimensionUnifiedBarChart(
    items: List<PsychDimensionBarItem>,
    selectedIndex: Int,
    onSelectIndex: (Int) -> Unit,
    modifier: Modifier = Modifier
) {
    if (items.isEmpty()) return
    Column(modifier = modifier) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .weight(1f),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalAlignment = Alignment.Bottom
        ) {
            items.forEachIndexed { idx, item ->
                val isSelected = idx == selectedIndex
                val ratio by animateFloatAsState(
                    targetValue = (item.score.coerceIn(20, 100) / 100f),
                    animationSpec = tween(360, easing = FastOutSlowInEasing),
                    label = "col_${item.key}"
                )
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxSize()
                        .clickable(
                            interactionSource = remember { MutableInteractionSource() },
                            indication = null
                        ) { onSelectIndex(idx) },
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Bottom
                ) {
                    Text(
                        text = "${item.score}",
                        fontSize = 10.5.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = if (isSelected) ModernMediumFont else ModernBodyFont,
                        color = if (isSelected) MistAccentBlue else InkSubColor,
                        maxLines = 1
                    )
                    Spacer(Modifier.height(5.dp))
                    Box(
                        modifier = Modifier
                            .width(16.dp)
                            .weight(1f)
                            .clip(RoundedCornerShape(999.dp))
                            .background(Color(0xFFEDF2F6)),
                        contentAlignment = Alignment.BottomCenter
                    ) {
                        val barColor = if (isSelected) psychDimensionTint(item.key).chart else LilacTint.surface
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .fillMaxSize(ratio)
                                .clip(RoundedCornerShape(999.dp))
                                .background(barColor)
                        )
                    }
                    Spacer(Modifier.height(7.dp))
                    Text(
                        text = item.shortAxis,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = if (isSelected) ModernMediumFont else ModernBodyFont,
                        letterSpacing = 0.02.em,
                        color = if (isSelected) InkTitleColor else InkSubColor,
                        maxLines = 1
                    )
                }
            }
        }
    }
}

private fun psychDimensionTint(key: String): ProfileTint = when (key) {
    "sleep", "interest" -> LilacTint
    "vitality" -> ButterTint
    "calm", "social" -> MintTint
    "accept" -> RoseTint
    "body", "resilience" -> PeachTint
    else -> SkyTint
}

@Composable
private fun PsychMiniDimensionIcon(key: String, tint: Color, modifier: Modifier = Modifier) {
    val icon = when (key) {
        "focus" -> Icons.Outlined.CenterFocusStrong
        "sleep" -> Icons.Outlined.NightlightRound
        "vitality" -> Icons.Outlined.WbSunny
        "calm" -> Icons.Outlined.Air
        "social" -> Icons.Outlined.Groups
        "accept" -> Icons.Outlined.FavoriteBorder
        "resilience" -> Icons.Outlined.Shield
        "interest" -> Icons.Outlined.StarOutline
        else -> Icons.Outlined.SelfImprovement
    }
    Icon(icon, contentDescription = null, tint = tint, modifier = modifier)
}

@Composable
private fun RelaxMiniVectorIcon(iconKey: String, tint: Color, modifier: Modifier = Modifier) {
    val icon = when (iconKey) {
        "walk" -> Icons.Outlined.DirectionsWalk
        "sleep" -> Icons.Outlined.NightlightRound
        "music" -> Icons.Outlined.LibraryMusic
        else -> Icons.Outlined.EditNote
    }
    Icon(icon, contentDescription = null, tint = tint, modifier = modifier)
}

// ============================================================================
// 详情页 3：身体指标（现代人文轻盈数字排印，对标 Apple Health / Oura）
// ============================================================================

@Composable
private fun BodyMetricsDetailPage(
    wearable: WearableHealthSnapshotDto,
    privacy: PrivacyConsentDto,
    breathingLogs: List<BreathingRecordDto>,
    onBack: () -> Unit
) {
    val stressState = when {
        wearable.stressIndex == null -> "暂无测量"
        (wearable.stressIndex?.let { it <= 50 } == true) -> "平稳"
        (wearable.stressIndex?.let { it <= 68 } == true) -> "偏紧"
        else -> "偏高"
    }
    val stepsFormatted = remember(wearable.steps) {
        wearable.steps?.let { String.format(Locale.US, "%,d", it) } ?: "—"
    }
    val bmiText = wearable.bmi?.let { String.format(Locale.CHINA, "%.1f", it) } ?: "—"
    val bmiState = when {
        wearable.bmi == null -> "暂无测量"
        wearable.bmi < 18.5f -> "偏瘦"
        wearable.bmi <= 23.9f -> "体态匀称"
        else -> "偏重"
    }

    val measurements = breathingLogs.filter { it.hasMeasuredHeartRate }
    val comparison = if (measurements.isEmpty()) "暂无呼吸前后心率实测" else {
        val before = measurements.map { it.preHr }.average().roundToInt()
        val after = measurements.map { it.postHr }.average().roundToInt()
        "平均心率 $before → $after 次/分"
    }

    PureWhiteFullScreenPage(title = "身体指标", onBack = onBack, pageBackground = ProfileDetailBackground) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            if (wearable.dataSource == "sandbox_demo") {
                Text("设备指标为示例", fontSize = 12.sp, color = InkSubColor)
            }
            // 2×2 现代轻盈指标网格（数字与单位 Baseline 分离，统一沉静冷墨灰主数字色）
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                CleanBodyMetricTile(
                    title = "睡眠时长",
                    primaryNumber = "${wearable.sleepHours ?: "—"}",
                    unitLabel = "小时",
                    subValue = if (privacy.allowWearableSleep) "深睡 ${wearable.deepSleepHours ?: "—"} 小时" else "可在设置中开启",
                    enabled = privacy.allowWearableSleep,
                    modifier = Modifier.weight(1f)
                )
                CleanBodyMetricTile(
                    title = "静息心率",
                    primaryNumber = "${wearable.restingHr ?: "—"}",
                    unitLabel = "次/分",
                    subValue = if (privacy.allowWearableHeartStress) "日常心率 ${wearable.currentHr ?: "—"} 次/分" else "可在设置中开启",
                    enabled = privacy.allowWearableHeartStress,
                    modifier = Modifier.weight(1f)
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                CleanBodyMetricTile(
                    title = "压力指数",
                    primaryNumber = "${wearable.stressIndex ?: "—"}",
                    unitLabel = stressState,
                    subValue = if (privacy.allowWearableHeartStress) "睡眠评分 ${wearable.sleepQualityScore ?: "—"} 分" else "可在设置中开启",
                    enabled = privacy.allowWearableHeartStress,
                    modifier = Modifier.weight(1f)
                )
                CleanBodyMetricTile(
                    title = "今日步数",
                    primaryNumber = stepsFormatted,
                    unitLabel = "步",
                    subValue = if (privacy.allowWearableStepsBody) "活跃 ${wearable.activeMinutes ?: "—"} 分钟" else "可在设置中开启",
                    enabled = privacy.allowWearableStepsBody,
                    modifier = Modifier.weight(1f)
                )
            }

            ProfileSectionDivider()

            Column(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = "体态与体脂秤指标",
                            fontSize = 14.5.sp,
                            fontWeight = FontWeight.Normal,
                            fontFamily = ModernMediumFont,
                            letterSpacing = 0.02.em,
                            color = InkTitleColor,
                            maxLines = 1
                        )
                        Spacer(Modifier.height(5.dp))
                        Text(
                            text = "体重 ${wearable.weightKg ?: "—"} kg · 体脂 ${wearable.bodyFatPct ?: "—"}% · 骨骼肌 ${wearable.musclePct ?: "—"}%",
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Normal,
                            fontFamily = ModernBodyFont,
                            letterSpacing = 0.02.em,
                            color = InkSubColor,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                    }
                    Spacer(Modifier.width(12.dp))
                    Column(horizontalAlignment = Alignment.End) {
                        Row {
                            Text(
                                text = "BMI",
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Normal,
                                fontFamily = ModernBodyFont,
                                letterSpacing = 0.04.em,
                                color = InkSubColor,
                                maxLines = 1,
                                modifier = Modifier.alignByBaseline()
                            )
                            Spacer(Modifier.width(4.dp))
                            Text(
                                text = bmiText,
                                fontSize = 24.sp,
                                fontWeight = FontWeight.Normal,
                                fontFamily = ModernDisplayFont,
                                letterSpacing = 0.01.em,
                                color = InkTitleColor,
                                maxLines = 1,
                                modifier = Modifier.alignByBaseline()
                            )
                        }
                        Text(
                            text = bmiState,
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Normal,
                            fontFamily = ModernBodyFont,
                            letterSpacing = 0.02.em,
                            color = SkyTint.ink,
                            maxLines = 1
                        )
                    }
                }
            }

            ProfileSectionDivider()

            Column(Modifier.fillMaxWidth().padding(top = 4.dp)) {
                Text(
                    text = "四七八呼吸放松效果",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernMediumFont,
                    letterSpacing = 0.02.em,
                    color = InkTitleColor,
                    maxLines = 1
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    text = comparison,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernBodyFont,
                    letterSpacing = 0.02.em,
                    color = SkyTint.ink,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )

                if (measurements.isNotEmpty()) {
                    Spacer(Modifier.height(10.dp))

                    Row(
                        horizontalArrangement = Arrangement.spacedBy(16.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        ChartLegendDot(color = LilacTint.chart, label = "呼吸前心率")
                        ChartLegendDot(color = SkyTint.chart, label = "呼吸后心率")
                    }

                    Spacer(Modifier.height(10.dp))

                    BreathingHeartRateBarChart(
                        records = measurements.takeLast(5),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(156.dp)
                    )
                }
            }
        }
    }
}

@Composable
private fun CleanBodyMetricTile(
    title: String,
    primaryNumber: String,
    unitLabel: String,
    subValue: String,
    enabled: Boolean = true,
    modifier: Modifier = Modifier
) {
    Column(modifier.padding(vertical = 6.dp)) {
        Text(
            text = title,
            fontSize = 12.5.sp,
            fontWeight = FontWeight.Normal,
            fontFamily = ModernBodyFont,
            letterSpacing = 0.03.em,
            color = InkSubColor,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
        Spacer(Modifier.height(8.dp))
        if (enabled) {
            Row {
                Text(
                    text = primaryNumber,
                    fontSize = 26.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernDisplayFont,
                    letterSpacing = 0.01.em,
                    color = SkyTint.ink,
                    maxLines = 1,
                    modifier = Modifier.alignByBaseline()
                )
                if (unitLabel.isNotEmpty()) {
                    Spacer(Modifier.width(4.dp))
                    Text(
                        text = unitLabel,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernBodyFont,
                        letterSpacing = 0.02.em,
                        color = InkSubColor,
                        maxLines = 1,
                        modifier = Modifier.alignByBaseline()
                    )
                }
            }
        } else {
            Text(
                text = "未开启",
                fontSize = 18.sp,
                fontWeight = FontWeight.Normal,
                fontFamily = ModernBodyFont,
                letterSpacing = 0.02.em,
                color = InkSubColor,
                maxLines = 1
            )
        }
        Spacer(Modifier.height(5.dp))
        Text(
            text = subValue,
            fontSize = 11.5.sp,
            fontWeight = FontWeight.Normal,
            fontFamily = ModernBodyFont,
            letterSpacing = 0.02.em,
            color = InkSubColor,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

@Composable
private fun ChartLegendDot(color: Color, label: String, labelColor: Color = InkSubColor) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(
            modifier = Modifier
                .size(8.dp)
                .clip(CircleShape)
                .background(color)
        )
        Spacer(Modifier.width(6.dp))
        Text(
            text = label,
            fontSize = 12.sp,
            fontWeight = FontWeight.Normal,
            fontFamily = ModernBodyFont,
            letterSpacing = 0.02.em,
            color = labelColor,
            maxLines = 1
        )
    }
}

@Composable
private fun BreathingHeartRateBarChart(
    records: List<BreathingRecordDto>,
    modifier: Modifier = Modifier
) {
    val density = LocalDensity.current
    val valTextPx = with(density) { 10.5.sp.toPx() }
    val dateTextPx = with(density) { 11.sp.toPx() }
    val crispSans = remember {
        android.graphics.Typeface.create("sans-serif", android.graphics.Typeface.NORMAL)
    }

    Canvas(modifier = modifier) {
        if (records.isEmpty()) return@Canvas
        val padTop = 20.dp.toPx()
        val padBottom = 22.dp.toPx()
        val chartH = (size.height - padTop - padBottom).coerceAtLeast(24f)
        val minHr = 55f
        val maxHr = 110f

        val dash = PathEffect.dashPathEffect(floatArrayOf(7f, 7f), 0f)
        listOf(75f, 95f).forEach { hr ->
            val y = padTop + chartH * (1f - (hr - minHr) / (maxHr - minHr))
            drawLine(
                color = Color(0xFFE4ECF2),
                start = Offset(0f, y),
                end = Offset(size.width, y),
                strokeWidth = 1.dp.toPx(),
                pathEffect = dash
            )
        }

        drawLine(
            color = Color(0xFFD9E2EC),
            start = Offset(0f, padTop + chartH),
            end = Offset(size.width, padTop + chartH),
            strokeWidth = 1.dp.toPx()
        )

        val groupW = size.width / records.size
        val barW = min(15.dp.toPx(), groupW * 0.25f)
        val gap = 4.dp.toPx()

        val prePaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
            textSize = valTextPx
            color = LilacTint.ink.toArgb()
            textAlign = android.graphics.Paint.Align.CENTER
            typeface = crispSans
        }
        val postPaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
            textSize = valTextPx
            color = SkyTint.ink.toArgb()
            textAlign = android.graphics.Paint.Align.CENTER
            typeface = crispSans
        }
        val datePaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
            textSize = dateTextPx
            color = android.graphics.Color.parseColor("#788796")
            textAlign = android.graphics.Paint.Align.CENTER
            typeface = crispSans
        }

        records.forEachIndexed { idx, rec ->
            val cx = groupW * (idx + 0.5f)
            val preRatio = ((rec.preHr - minHr) / (maxHr - minHr)).coerceIn(0.12f, 1f)
            val postRatio = ((rec.postHr - minHr) / (maxHr - minHr)).coerceIn(0.10f, 1f)

            val preH = chartH * preRatio
            val postH = chartH * postRatio
            val preLeft = cx - barW - gap * 0.5f
            val postLeft = cx + gap * 0.5f
            val baseY = padTop + chartH

            drawRoundRect(
                color = LilacTint.chart,
                topLeft = Offset(preLeft, baseY - preH),
                size = Size(barW, preH),
                cornerRadius = CornerRadius(6.dp.toPx(), 6.dp.toPx())
            )
            drawRoundRect(
                color = SkyTint.chart,
                topLeft = Offset(postLeft, baseY - postH),
                size = Size(barW, postH),
                cornerRadius = CornerRadius(6.dp.toPx(), 6.dp.toPx())
            )

            drawContext.canvas.nativeCanvas.drawText(
                "${rec.preHr}",
                preLeft + barW * 0.5f,
                baseY - preH - 5.dp.toPx(),
                prePaint
            )
            drawContext.canvas.nativeCanvas.drawText(
                "${rec.postHr}",
                postLeft + barW * 0.5f,
                baseY - postH - 5.dp.toPx(),
                postPaint
            )
            drawContext.canvas.nativeCanvas.drawText(
                sanitizeUiText(rec.dateLabel),
                cx,
                baseY + 15.dp.toPx(),
                datePaint
            )
        }
    }
}

// ============================================================================
// 详情页 4：体质饮食
// ============================================================================

@Composable
private fun ConstitutionDietDetailPage(
    tendencies: NineTendencyScoresDto,
    config: UserConfigDto,
    pendingFoods: List<String>,
    remoteProfile: RemoteProfileDto?,
    isOnlineAccount: Boolean,
    refreshingProfile: Boolean,
    onRefreshProfile: () -> Unit,
    onUpdateIgnoreFoods: (List<String>) -> Unit,
    onRemovePendingFood: (String) -> Unit,
    onRetakeQuiz: () -> Unit,
    onBack: () -> Unit
) {
    var newFoodInput by remember { mutableStateOf("") }

    val nineOrdered = remember(tendencies) {
        listOf(
            "平和" to tendencies.pinghe,
            "气虚" to tendencies.qixu,
            "阳虚" to tendencies.yangxu,
            "阴虚" to tendencies.yinxu,
            "痰湿" to tendencies.tanshi,
            "湿热" to tendencies.shire,
            "血瘀" to tendencies.xueyu,
            "气郁" to tendencies.qiyu,
            "特禀" to tendencies.tebing
        )
    }

    val topTwo = remember(nineOrdered) {
        nineOrdered.sortedByDescending { it.second }.take(2)
    }

    val recommendedFoods = remember(tendencies) {
        buildRecommendedFoods(tendencies)
    }

    val currentAvoidFoods = remember(config.ignoreFoods) {
        config.ignoreFoods.map(::sanitizeUiText).filter { it.isNotEmpty() }.distinct()
    }

    val presetAvoidOptions = remember(currentAvoidFoods) {
        listOf("生冷冰饮", "深夜浓茶", "辛辣油炸", "甜腻冷食")
            .filter { preset -> currentAvoidFoods.none { it == preset } }
    }

    PureWhiteFullScreenPage(title = "体质饮食", onBack = onBack, pageBackground = ProfileDetailBackground) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp)
        ) {
            // 九种体质雷达图
            Column(Modifier.fillMaxWidth()) {
                val first = topTwo.getOrNull(0) ?: ("平和" to 70)
                val second = topTwo.getOrNull(1) ?: ("气郁" to 68)

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "九种体质分布",
                        fontSize = 15.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernMediumFont,
                        letterSpacing = 0.02.em,
                        color = InkTitleColor,
                        maxLines = 1
                    )
                    Text(
                        text = "主要 ${first.first} · 次要 ${second.first}",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Normal,
                        fontFamily = ModernMediumFont,
                        letterSpacing = 0.02.em,
                        color = SkyTint.ink,
                        maxLines = 1
                    )
                }

                Spacer(Modifier.height(8.dp))

                CleanNonagonRadarChart(
                    items = nineOrdered,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(254.dp)
                )

                if (isOnlineAccount && remoteProfile?.nineTendencies == null) {
                    Spacer(Modifier.height(6.dp))
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text(
                            text = "尚未生成云端九维倾向，当前展示默认参考值",
                            fontSize = 12.sp,
                            fontFamily = ModernBodyFont,
                            color = InkSubColor,
                            modifier = Modifier.weight(1f).padding(end = 8.dp)
                        )
                        Text(
                            text = if (refreshingProfile) "生成中…" else "立即生成",
                            fontSize = 12.sp,
                            fontFamily = ModernMediumFont,
                            color = SkyTint.ink,
                            modifier = Modifier
                                .clip(RoundedCornerShape(999.dp))
                                .background(SkyTint.paleSurface)
                                .clickable(enabled = !refreshingProfile, onClick = onRefreshProfile)
                                .padding(horizontal = 10.dp, vertical = 4.dp)
                        )
                    }
                } else if (remoteProfile?.constitutionSummary != null) {
                    Spacer(Modifier.height(6.dp))
                    Text(
                        text = remoteProfile.constitutionSummary!!,
                        fontSize = 12.5.sp,
                        fontFamily = ModernBodyFont,
                        color = InkSubColor,
                        lineHeight = 19.sp
                    )
                }
            }

            remoteProfile?.careNotes?.let { notes ->
                val noteRows = listOfNotNull(
                    notes.tea?.takeIf { it.isNotBlank() }?.let { "茶饮参考" to it },
                    notes.diet?.takeIf { it.isNotBlank() }?.let { "膳食调护" to it },
                    notes.acupoint?.takeIf { it.isNotBlank() }?.let { "经穴舒缓" to it },
                    notes.routine?.takeIf { it.isNotBlank() }?.let { "起居节律" to it }
                )
                if (noteRows.isNotEmpty()) {
                    ProfileSectionDivider()
                    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(
                            text = "专属四栏调理笺",
                            fontSize = 15.sp,
                            fontFamily = ModernMediumFont,
                            color = InkTitleColor
                        )
                        noteRows.forEach { (label, text) ->
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                verticalAlignment = Alignment.Top,
                                horizontalArrangement = Arrangement.spacedBy(10.dp)
                            ) {
                                Text(
                                    text = label,
                                    fontSize = 12.sp,
                                    fontFamily = ModernMediumFont,
                                    color = SkyTint.ink,
                                    modifier = Modifier.width(64.dp)
                                )
                                Text(
                                    text = text,
                                    fontSize = 12.5.sp,
                                    fontFamily = ModernBodyFont,
                                    color = InkTitleColor,
                                    lineHeight = 19.sp,
                                    modifier = Modifier.weight(1f)
                                )
                            }
                        }
                        remoteProfile.disclaimer?.let { disc ->
                            Text(
                                text = disc,
                                fontSize = 11.sp,
                                fontFamily = ModernBodyFont,
                                color = InkSubColor,
                                lineHeight = 16.5.sp
                            )
                        }
                    }
                }
            }

            ProfileSectionDivider()

            Column(Modifier.fillMaxWidth()) {
                Text(
                    text = "推荐宜食",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernMediumFont,
                    letterSpacing = 0.02.em,
                    color = InkTitleColor,
                    maxLines = 1
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "契合当前体质的温和日常茶食",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernBodyFont,
                    letterSpacing = 0.02.em,
                    color = InkSubColor,
                    maxLines = 1
                )
                Spacer(Modifier.height(10.dp))

                Text(
                    text = recommendedFoods.joinToString("  ·  "),
                    fontSize = 13.sp,
                    color = SkyTint.ink,
                    fontFamily = ModernBodyFont,
                    lineHeight = 21.sp
                )
            }

            ProfileSectionDivider()

            Column(Modifier.fillMaxWidth()) {
                Text(
                    text = "建议少食",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernMediumFont,
                    letterSpacing = 0.02.em,
                    color = InkTitleColor,
                    maxLines = 1
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    text = "添加后日常饮食推荐将自动避开",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernBodyFont,
                    letterSpacing = 0.02.em,
                    color = InkSubColor,
                    maxLines = 1
                )

                if (pendingFoods.isNotEmpty()) {
                    Spacer(Modifier.height(10.dp))
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        pendingFoods.forEach { item ->
                            val cleanName = sanitizeUiText(item)
                            if (cleanName.isNotEmpty()) {
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .padding(vertical = 3.dp),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Text(
                                        text = "待确认：$cleanName",
                                        fontSize = 13.sp,
                                        fontWeight = FontWeight.Normal,
                                        fontFamily = ModernBodyFont,
                                        letterSpacing = 0.02.em,
                                        color = InkTitleColor,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                        modifier = Modifier.weight(1f)
                                    )
                                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                        Box(
                                            modifier = Modifier
                                                .clip(RoundedCornerShape(999.dp))
                                                .background(SkyTint.paleSurface)
                                                .clickable {
                                                    val next = (currentAvoidFoods + cleanName).distinct()
                                                    onUpdateIgnoreFoods(next)
                                                    onRemovePendingFood(item)
                                                    BaizeToast.show("已加入少食清单")
                                                }
                                                .padding(horizontal = 10.dp, vertical = 5.dp)
                                        ) {
                                            Text(
                                                text = "加入",
                                                fontSize = 11.5.sp,
                                                fontWeight = FontWeight.Normal,
                                                fontFamily = ModernMediumFont,
                                                color = SkyTint.ink,
                                                maxLines = 1
                                            )
                                        }
                                        Box(
                                            modifier = Modifier
                                                .clip(RoundedCornerShape(999.dp))
                                                .clickable { onRemovePendingFood(item) }
                                                .padding(horizontal = 9.dp, vertical = 5.dp)
                                        ) {
                                            Text(
                                                text = "忽略",
                                                fontSize = 11.5.sp,
                                                fontWeight = FontWeight.Normal,
                                                fontFamily = ModernBodyFont,
                                                color = InkSubColor,
                                                maxLines = 1
                                            )
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                Spacer(Modifier.height(12.dp))

                if (currentAvoidFoods.isNotEmpty()) {
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        currentAvoidFoods.forEach { food ->
                            Row(
                                modifier = Modifier
                                    .clip(RoundedCornerShape(999.dp))
                                    .background(LilacTint.paleSurface)
                                    .clickable {
                                        onUpdateIgnoreFoods(currentAvoidFoods.filterNot { it == food })
                                    }
                                    .padding(horizontal = 11.dp, vertical = 6.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(6.dp)
                            ) {
                                Text(
                                    text = food,
                                    fontSize = 12.5.sp,
                                    fontWeight = FontWeight.Normal,
                                    fontFamily = ModernBodyFont,
                                    letterSpacing = 0.02.em,
                                    color = LilacTint.ink,
                                    maxLines = 1
                                )
                                Text(
                                    text = "×",
                                    fontSize = 13.sp,
                                    fontWeight = FontWeight.Normal,
                                    fontFamily = ModernBodyFont,
                                    color = LilacTint.ink,
                                    maxLines = 1
                                )
                            }
                        }
                    }
                    Spacer(Modifier.height(12.dp))
                }

                // 手动添加少食项
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    BasicTextField(
                        value = newFoodInput,
                        onValueChange = { newFoodInput = it.take(12) },
                        singleLine = true,
                        textStyle = TextStyle(
                            fontSize = 13.sp,
                            color = InkTitleColor,
                            fontFamily = ModernBodyFont,
                            letterSpacing = 0.02.em
                        ),
                        cursorBrush = SolidColor(MistAccentBlue),
                        decorationBox = { innerTextField ->
                            Box(
                                modifier = Modifier
                                    .fillMaxSize()
                                    .padding(horizontal = 12.dp),
                                contentAlignment = Alignment.CenterStart
                            ) {
                                if (newFoodInput.isEmpty()) {
                                    Text(
                                        text = "输入需少吃的食物名称",
                                        fontSize = 13.sp,
                                        fontWeight = FontWeight.Normal,
                                        fontFamily = ModernBodyFont,
                                        letterSpacing = 0.02.em,
                                        color = BaizeColors.InkMuted,
                                        maxLines = 1
                                    )
                                }
                                innerTextField()
                            }
                        },
                        modifier = Modifier
                            .weight(1f)
                            .height(40.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .background(SkyTint.paleSurface)
                    )

                    Box(
                        modifier = Modifier
                            .height(40.dp)
                            .clip(RoundedCornerShape(10.dp))
                            .background(SkyTint.paleSurface)
                            .clickable {
                                val cleaned = sanitizeUiText(newFoodInput)
                                if (cleaned.isNotEmpty()) {
                                    onUpdateIgnoreFoods((currentAvoidFoods + cleaned).distinct())
                                    newFoodInput = ""
                                }
                            }
                            .padding(horizontal = 16.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Text(
                            text = "添加",
                            fontSize = 13.sp,
                            fontWeight = FontWeight.Normal,
                            fontFamily = ModernMediumFont,
                            letterSpacing = 0.02.em,
                            color = SkyTint.ink,
                            maxLines = 1
                        )
                    }
                }

                if (presetAvoidOptions.isNotEmpty()) {
                    Spacer(Modifier.height(10.dp))
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .horizontalScroll(rememberScrollState()),
                        horizontalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        presetAvoidOptions.forEach { preset ->
                            Box(
                                modifier = Modifier
                                    .clip(RoundedCornerShape(999.dp))
                                    .clickable {
                                        onUpdateIgnoreFoods((currentAvoidFoods + preset).distinct())
                                    }
                                    .padding(horizontal = 10.dp, vertical = 5.dp)
                            ) {
                                Text(
                                    text = "+ $preset",
                                    fontSize = 11.5.sp,
                                    fontWeight = FontWeight.Normal,
                                    fontFamily = ModernBodyFont,
                                    letterSpacing = 0.02.em,
                                    color = InkSubColor,
                                    maxLines = 1
                                )
                            }
                        }
                    }
                }
            }

            Box(
                modifier = Modifier
                    .align(Alignment.CenterHorizontally)
                    .heightIn(min = 44.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .clickable(onClick = onRetakeQuiz)
                    .padding(horizontal = 24.dp),
                contentAlignment = Alignment.Center
            ) {
                Text(
                    text = "重新测评体质问卷",
                    fontSize = 13.sp,
                    fontWeight = FontWeight.Normal,
                    fontFamily = ModernMediumFont,
                    letterSpacing = 0.03.em,
                    color = SkyTint.ink,
                    maxLines = 1
                )
            }
        }
    }
}

@Composable
private fun CleanNonagonRadarChart(
    items: List<Pair<String, Int>>,
    modifier: Modifier = Modifier
) {
    val density = LocalDensity.current
    val textSizePx = with(density) { 11.5.sp.toPx() }
    val labelOffsetPx = with(density) { 17.dp.toPx() }
    val top3Names = remember(items) {
        items.sortedByDescending { it.second }.take(3).map { it.first }.toSet()
    }
    val mediumSans = remember {
        android.graphics.Typeface.create("sans-serif-medium", android.graphics.Typeface.NORMAL)
    }
    val regularSans = remember {
        android.graphics.Typeface.create("sans-serif", android.graphics.Typeface.NORMAL)
    }

    Canvas(modifier = modifier) {
        if (items.isEmpty()) return@Canvas
        val n = items.size
        val cx = size.width * 0.5f
        val cy = size.height * 0.5f + 4.dp.toPx()
        val maxR = min(size.width, size.height) * 0.33f

        listOf(0.33f, 0.66f, 1.0f).forEach { ringRatio ->
            val r = maxR * ringRatio
            val gridPath = Path()
            for (i in 0 until n) {
                val rad = (-90.0 + i * (360.0 / n)) * PI / 180.0
                val px = cx + (r * cos(rad)).toFloat()
                val py = cy + (r * sin(rad)).toFloat()
                if (i == 0) gridPath.moveTo(px, py) else gridPath.lineTo(px, py)
            }
            gridPath.close()
            drawPath(
                path = gridPath,
                color = Color(0xFFD5E0EA).copy(alpha = if (ringRatio == 1f) 0.72f else 0.45f),
                style = Stroke(width = 1.dp.toPx())
            )
        }

        for (i in 0 until n) {
            val rad = (-90.0 + i * (360.0 / n)) * PI / 180.0
            val ex = cx + (maxR * cos(rad)).toFloat()
            val ey = cy + (maxR * sin(rad)).toFloat()
            drawLine(
                color = Color(0xFFE0E9F0),
                start = Offset(cx, cy),
                end = Offset(ex, ey),
                strokeWidth = 1.dp.toPx()
            )
        }

        val dataPath = Path()
        val vertices = mutableListOf<Offset>()
        items.forEachIndexed { i, (_, score) ->
            val ratio = (score.coerceIn(15, 100) / 100f)
            val r = maxR * ratio
            val rad = (-90.0 + i * (360.0 / n)) * PI / 180.0
            val vx = cx + (r * cos(rad)).toFloat()
            val vy = cy + (r * sin(rad)).toFloat()
            vertices.add(Offset(vx, vy))
            if (i == 0) dataPath.moveTo(vx, vy) else dataPath.lineTo(vx, vy)
        }
        dataPath.close()

        drawPath(
            path = dataPath,
            brush = Brush.linearGradient(
                colors = listOf(
                    LilacTint.chart.copy(alpha = 0.30f),
                    SkyTint.chart.copy(alpha = 0.30f)
                ),
                start = Offset(cx - maxR, cy - maxR),
                end = Offset(cx + maxR, cy + maxR)
            )
        )
        drawPath(
            path = dataPath,
            color = LilacTint.chart,
            style = Stroke(width = 1.8.dp.toPx(), join = StrokeJoin.Round)
        )

        vertices.forEach { v ->
            drawCircle(color = SkyTint.ink, radius = 3.8.dp.toPx(), center = v)
            drawCircle(color = LilacTint.ink, radius = 2.4.dp.toPx(), center = v)
        }

        val labelPaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
            textSize = textSizePx
        }
        items.forEachIndexed { i, (name, score) ->
            val rad = (-90.0 + i * (360.0 / n)) * PI / 180.0
            val cosV = cos(rad).toFloat()
            val sinV = sin(rad).toFloat()
            val labelR = maxR + labelOffsetPx
            val lx = cx + labelR * cosV
            val ly = cy + labelR * sinV + when {
                sinV < -0.65f -> -3.dp.toPx()
                sinV > 0.65f -> 10.dp.toPx()
                else -> 4.dp.toPx()
            }

            val highlight = name in top3Names
            labelPaint.typeface = if (highlight) mediumSans else regularSans
            labelPaint.color = if (highlight) {
                android.graphics.Color.parseColor("#22303C")
            } else {
                android.graphics.Color.parseColor("#788796")
            }
            labelPaint.textAlign = when {
                cosV > 0.22f -> android.graphics.Paint.Align.LEFT
                cosV < -0.22f -> android.graphics.Paint.Align.RIGHT
                else -> android.graphics.Paint.Align.CENTER
            }
            drawContext.canvas.nativeCanvas.drawText("$name $score", lx, ly, labelPaint)
        }
    }
}

// ============================================================================
// 详情页 5：人体穴位（清雅雾蓝灰配色，去红去脉冲特效，43 穴静态精准定位）
// ============================================================================

private val ProfileDiagramFilter = ColorFilter.colorMatrix(ColorMatrix().apply {
    setToScale(ProfileDetailBackground.red, ProfileDetailBackground.green, ProfileDetailBackground.blue, 1f)
})

@Composable
private fun AcupointDetailPage(
    initialAcupointName: String? = null,
    onBack: () -> Unit
) {
    val allPoints = WellnessAndAcupointCatalog.AllOrthodoxAcupoints
    val initPoint = remember(initialAcupointName) {
        initialAcupointName?.let { target -> allPoints.firstOrNull { it.name == target } }
    }

    var isBack by remember { mutableStateOf(initPoint?.isBack ?: false) }
    var selectedRegion by remember { mutableStateOf("全部") }
    var selectedSymptom by remember { mutableStateOf("全部调理") }

    val visiblePoints = remember(isBack, selectedRegion, selectedSymptom) {
        val filtered = allPoints.filter { pt ->
            pt.isBack == isBack &&
                (selectedRegion == "全部" || pt.region == selectedRegion) &&
                (selectedSymptom == "全部调理" || pt.symptomTag == selectedSymptom)
        }
        filtered.ifEmpty { allPoints.filter { it.isBack == isBack } }
    }

    var selectedPointName by remember { mutableStateOf(initPoint?.name ?: "神门穴") }
    val activePoint = remember(visiblePoints, selectedPointName) {
        visiblePoints.firstOrNull { it.name == selectedPointName } ?: visiblePoints.first()
    }

    LaunchedEffect(visiblePoints) {
        if (visiblePoints.none { it.name == selectedPointName }) {
            visiblePoints.firstOrNull()?.let { selectedPointName = it.name }
        }
    }

    PureWhiteFullScreenPage(title = "人体穴位图谱", onBack = onBack, pageBackground = ProfileDetailBackground) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 14.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            ProfileTabs(
                options = listOf(
                    "front" to "正面 · 22 穴",
                    "back" to "背面 · 21 穴"
                ),
                selectedKey = if (isBack) "back" else "front",
                onSelect = { isBack = (it == "back") }
            )

            Spacer(Modifier.height(10.dp))

            Row(
                modifier = Modifier.fillMaxWidth().selectableGroup(),
                horizontalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                WellnessAndAcupointCatalog.AcupointRegions.forEach { region ->
                    AcupointFilterLabel(
                        label = region,
                        selected = selectedRegion == region,
                        tint = SkyTint,
                        onSelect = { selectedRegion = region },
                        modifier = Modifier.weight(1f)
                    )
                }
            }
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).selectableGroup(),
                horizontalArrangement = Arrangement.spacedBy(6.dp)
            ) {
                WellnessAndAcupointCatalog.AcupointSymptoms.forEach { symptom ->
                    AcupointFilterLabel(
                        label = symptom,
                        selected = selectedSymptom == symptom,
                        tint = LilacTint,
                        onSelect = { selectedSymptom = symptom }
                    )
                }
            }

            Spacer(Modifier.height(8.dp))

            BoxWithConstraints(
                modifier = Modifier
                    .widthIn(max = 272.dp)
                    .fillMaxWidth()
                    .aspectRatio(848f / 1264f)
            ) {
                val boxW = maxWidth
                val boxH = maxHeight

                Image(
                    painter = painterResource(
                        id = if (isBack) R.drawable.acupoint_orthodox_back else R.drawable.acupoint_orthodox_front
                    ),
                    contentDescription = if (isBack) "背面经络穴位图" else "正面经络穴位图",
                    contentScale = ContentScale.Fit,
                    colorFilter = ProfileDiagramFilter,
                    modifier = Modifier.fillMaxSize()
                )

                visiblePoints.forEach { point ->
                    val isSelected = point.name == activePoint.name
                    val pinX = boxW * point.xRatio - 13.dp
                    val pinY = boxH * point.yRatio - 13.dp

                    Box(
                        modifier = Modifier
                            .offset(x = pinX, y = pinY)
                            .size(26.dp)
                            .zIndex(if (isSelected) 4f else 1f)
                            .clickable(
                                interactionSource = remember { MutableInteractionSource() },
                                indication = null
                            ) { selectedPointName = point.name },
                        contentAlignment = Alignment.Center
                    ) {
                        Canvas(modifier = Modifier.fillMaxSize()) {
                            if (isSelected) {
                                drawCircle(
                                    color = LilacTint.ink.copy(alpha = 0.22f),
                                    radius = 8.dp.toPx(),
                                    center = center
                                )
                                drawCircle(
                                    color = Color.White,
                                    radius = 5.6.dp.toPx(),
                                    center = center
                                )
                                drawCircle(
                                    color = LilacTint.ink,
                                    radius = 4.dp.toPx(),
                                    center = center
                                )
                            } else {
                                drawCircle(
                                    color = Color.White,
                                    radius = 4.4.dp.toPx(),
                                    center = center
                                )
                                drawCircle(
                                    color = SkyTint.ink,
                                    radius = 2.9.dp.toPx(),
                                    center = center
                                )
                            }
                        }
                    }
                }

                // 选中穴位悬浮名称与国际编码胶囊
                val pillHalfW = 36.dp
                val pillX = (boxW * activePoint.xRatio - pillHalfW).coerceIn(4.dp, (boxW - 76.dp).coerceAtLeast(4.dp))
                val pillY = if (activePoint.yRatio < 0.09f) {
                    boxH * activePoint.yRatio + 13.dp
                } else {
                    boxH * activePoint.yRatio - 30.dp
                }

                Box(
                    modifier = Modifier
                        .offset(x = pillX, y = pillY)
                        .zIndex(6f)
                        .clip(RoundedCornerShape(999.dp))
                        .background(LilacTint.paleSurface)
                        .padding(horizontal = 9.dp, vertical = 3.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Text(
                        text = "${activePoint.name} ${activePoint.code}",
                        fontSize = 10.5.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = LilacTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                }
            }

            Spacer(Modifier.height(10.dp))

            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).selectableGroup(),
                horizontalArrangement = Arrangement.spacedBy(7.dp)
            ) {
                visiblePoints.forEach { point ->
                    AcupointFilterLabel(
                        label = point.name,
                        selected = point.name == activePoint.name,
                        tint = LilacTint,
                        onSelect = { selectedPointName = point.name }
                    )
                }
            }

            ProfileSectionDivider(Modifier.padding(vertical = 12.dp))

            Column(Modifier.fillMaxWidth().padding(bottom = 10.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "${activePoint.name} · ${activePoint.code} · ${activePoint.meridian}",
                        fontSize = 15.5.sp,
                        fontWeight = FontWeight.Bold,
                        color = InkTitleColor,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f)
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = activePoint.symptomTag,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Medium,
                        color = LilacTint.ink,
                        maxLines = 1
                    )
                }

                Spacer(Modifier.height(8.dp))

                Text(
                    text = "标准定位：${activePoint.location}",
                    fontSize = 13.sp,
                    color = BaizeColors.InkMuted,
                    fontFamily = FontFamily.SansSerif,
                    lineHeight = 19.sp
                )

                Spacer(Modifier.height(6.dp))

                Text(
                    text = "按揉调理：${activePoint.benefit}",
                    fontSize = 13.5.sp,
                    fontWeight = FontWeight.Medium,
                    color = InkTitleColor,
                    fontFamily = FontFamily.SansSerif,
                    lineHeight = 20.sp
                )
            }
        }
    }
}

@Composable
private fun AcupointFilterLabel(
    label: String,
    selected: Boolean,
    tint: ProfileTint,
    onSelect: () -> Unit,
    modifier: Modifier = Modifier
) {
    Box(
        modifier = modifier
            .heightIn(min = 44.dp)
            .selectable(selected = selected, onClick = onSelect),
        contentAlignment = Alignment.Center
    ) {
        Text(
            text = label,
            modifier = Modifier
                .background(if (selected) tint.paleSurface else Color.Transparent, CircleShape)
                .padding(horizontal = 8.dp, vertical = 5.dp),
            color = if (selected) tint.ink else BaizeColors.InkMuted,
            fontSize = 12.sp,
            fontFamily = if (selected) ModernMediumFont else ModernBodyFont,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

// ============================================================================
// 详情页 6：旗舰级身心健康与人格原型深度报告（对标华为小米健康周月报 + 测测深度原型）
// ============================================================================

private data class DualPoleSpectrumSpec(
    val title: String,
    val leftLabel: String,
    val rightLabel: String,
    val leftPct: Int,
    val tint: ProfileTint
)

@Composable
private fun HealthReportDetailPage(
    nickname: String,
    allStars: List<StarDto>,
    allDiaries: List<DiaryEntryDto>,
    breathingLogs: List<BreathingRecordDto>,
    tendencies: NineTendencyScoresDto,
    wearable: WearableHealthSnapshotDto,
    config: UserConfigDto,
    repo: ConversationRepository,
    remoteProfile: RemoteProfileDto?,
    isOnlineAccount: Boolean,
    onBack: () -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    var reportPeriod by remember { mutableStateOf("weekly") }
    var exportingPdf by remember { mutableStateOf(false) }
    var exportingImage by remember { mutableStateOf(false) }
    var savedImageUri by remember { mutableStateOf<Uri?>(null) }
    var cloudReportStyle by remember { mutableStateOf("medical_reference") }
    var cloudReport by remember { mutableStateOf<ReportOutDto?>(null) }
    var generatingCloudReport by remember { mutableStateOf(false) }

    val (periodStartStr, periodEndStr) = remember(reportPeriod) {
        val sdf = SimpleDateFormat("yyyy-MM-dd", Locale.CHINA)
        val endCal = Calendar.getInstance()
        val startCal = Calendar.getInstance().apply {
            when (reportPeriod) {
                "daily" -> add(Calendar.DAY_OF_YEAR, 0)
                "weekly" -> add(Calendar.DAY_OF_YEAR, -6)
                else -> add(Calendar.DAY_OF_YEAR, -29)
            }
        }
        sdf.format(startCal.time) to sdf.format(endCal.time)
    }

    LaunchedEffect(isOnlineAccount, reportPeriod, cloudReportStyle) {
        if (isOnlineAccount) {
            cloudReport = repo.fetchLatestBackendReport(
                style = cloudReportStyle,
                periodStart = periodStartStr,
                periodEnd = periodEndStr
            )
        }
    }

    val filterKey = when (reportPeriod) {
        "daily" -> "1d"
        "weekly" -> "7d"
        else -> "30d"
    }
    val periodName = when (reportPeriod) {
        "daily" -> "日报"
        "weekly" -> "周报"
        else -> "月报"
    }

    if (!wearable.isDemo || wearable.sleepQualityScore == null || wearable.stressIndex == null ||
        wearable.deepSleepHours == null || wearable.lightSleepHours == null || wearable.sleepHours == null || wearable.sleepHours <= 0f) {
        Column(Modifier.fillMaxWidth().padding(20.dp)) {
            Text("返回", Modifier.clickable(onClick = onBack).padding(8.dp))
            Text(cloudReport?.markdownReport ?: "当前时段暂无有来源的综合评估。")
            if (isOnlineAccount) Text("生成报告", Modifier.clickable(enabled = !generatingCloudReport) {
                generatingCloudReport = true
                scope.launch {
                    repo.createBackendReport(style = cloudReportStyle, periodStart = periodStartStr, periodEnd = periodEndStr)
                        .onSuccess { cloudReport = it }
                    generatingCloudReport = false
                }
            }.padding(8.dp))
        }
        return
    }
    val reportStars = remember(allStars, filterKey) { filterStarsByPeriod(allStars, filterKey) }
    val reportDiaries = remember(allDiaries, filterKey) { filterDiariesByPeriod(allDiaries, filterKey) }
    val reportStability = remember(reportStars, reportDiaries, wearable, filterKey) {
        computeEmotionStabilityScore(reportStars, reportDiaries, wearable, filterKey)
    }

    val orderedTendencies = remember(tendencies) {
        tendencies.asOrderedList().sortedByDescending { it.second }
    }
    val primaryTendency = orderedTendencies.getOrNull(0) ?: ("平和" to 72)

    if (reportStability == null) return
    val vitalityIndex = remember(reportStability, wearable) {
        ((reportStability * 0.55f) + (wearable.sleepQualityScore * 0.30f) + ((100 - wearable.stressIndex) * 0.15f))
            .roundToInt()
            .coerceIn(68, 96)
    }

    val archetypeMeta = remember(primaryTendency, reportStars) {
        val joyRatio = reportStars.count { it.color in listOf("danzhu", "wenyu") }
        when {
            primaryTendency.first == "气郁" -> Triple(
                "清风修竹 · 内敛笃行型",
                listOf("#外柔内韧", "#夜思深远", "#目标拆解派"),
                "习惯在安静独处中消化复杂课题，对细节与他人情绪感知敏锐，一旦厘清方向便格外笃定。"
            )
            primaryTendency.first in listOf("气虚", "阳虚") -> Triple(
                "温玉藏锋 · 稳健蓄力型",
                listOf("#温和包容", "#节奏续航", "#慢热专注"),
                "不喜无谓内耗与表面喧嚣，擅长稳扎稳打推进长线任务，充足睡眠与热食能让你迅速满格回血。"
            )
            joyRatio >= 3 -> Triple(
                "暖阳晴川 · 明朗舒展型",
                listOf("#高复原力", "#行动果断", "#生活感知家"),
                "面对阶段忙碌仍能捕捉日常微小确幸，情绪弹性佳，擅长把压力转化为具体可执行的清单。"
            )
            else -> Triple(
                "静水深流 · 细腻通透型",
                listOf("#秩序感强", "#沉稳自洽", "#深度思考者"),
                "内心有稳定的锚点与节奏感，遇事习惯先观察再落子，适合在张弛有度的作息中释放创造力。"
            )
        }
    }

    val spectrumItems = remember(reportStars, reportDiaries, wearable, tendencies) {
        val introPct = (62 + reportDiaries.size * 3).coerceIn(52, 82)
        val actionPct = (66 + (100 - wearable.stressIndex) / 5).coerceIn(55, 86)
        val nightPct = if ((wearable.sleepHours?.let { it < 7.1f } == true)) 68 else 46
        val somaPct = if (tendencies.qiyu >= 55 || tendencies.qixu >= 55) 71 else 54
        listOf(
            DualPoleSpectrumSpec("情绪消化路径", "内省沉淀", "倾诉释放", introPct, SkyTint),
            DualPoleSpectrumSpec("压力应对模式", "拆解行动", "感性缓冲", actionPct, LilacTint),
            DualPoleSpectrumSpec("专注精力节律", "夜间沉思", "晨间唤醒", nightPct, SkyTint),
            DualPoleSpectrumSpec("身心敏感通道", "肩颈脾胃", "心率呼吸", somaPct, LilacTint)
        )
    }

    val avoidText = remember(config.ignoreFoods) {
        config.ignoreFoods.map(::sanitizeUiText).filter { it.isNotEmpty() }.joinToString("、").ifBlank { "暂无特殊忌口" }
    }
    val bmiText = remember(wearable.bmi) { wearable.bmi?.let { String.format(Locale.CHINA, "%.1f", it) } ?: "—" }

    fun makePayload(): ReportExportHelper.ReportExportPayload =
        ReportExportHelper.ReportExportPayload(
            periodLabel = periodName,
            nickname = nickname,
            starCount = reportStars.size,
            diaryCount = reportDiaries.size,
            tendencies = tendencies,
            wearable = wearable,
            archetypeTitle = archetypeMeta.first,
            archetypeSubtitle = archetypeMeta.third,
            archetypeTags = archetypeMeta.second.map { it.removePrefix("#") },
            overallScore = vitalityIndex,
            spectrums = spectrumItems.map { Triple(it.leftLabel, it.rightLabel, it.leftPct) }
        )

    PureWhiteFullScreenPage(
        title = "身心健康报告",
        onBack = onBack,
        pageBackground = ProfileDetailBackground
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 20.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            ProfileTabs(
                options = listOf("daily" to "日报", "weekly" to "周报", "monthly" to "月报"),
                selectedKey = reportPeriod,
                onSelect = { period ->
                    if (reportPeriod != period) savedImageUri = null
                    reportPeriod = period
                }
            )

            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(18.dp))
                    .background(Brush.linearGradient(listOf(LilacTint.paleSurface, SkyTint.paleSurface)))
                    .padding(16.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = nickname,
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Medium,
                            color = LilacTint.ink,
                            fontFamily = FontFamily.SansSerif,
                            maxLines = 1
                        )
                        Spacer(Modifier.height(6.dp))
                        Text(
                            text = archetypeMeta.first,
                            fontSize = 17.5.sp,
                            fontWeight = FontWeight.Bold,
                            color = InkTitleColor,
                            fontFamily = FontFamily.SansSerif,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = "星辰 ${reportStars.size} 颗 · 手札 ${reportDiaries.size} 篇 · 慢呼吸 ${breathingLogs.size} 次",
                            fontSize = 11.5.sp,
                            color = BaizeColors.InkMuted,
                            fontFamily = FontFamily.SansSerif,
                            maxLines = 1
                        )
                    }

                    Spacer(Modifier.width(12.dp))

                    Box(
                        modifier = Modifier.size(68.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Canvas(modifier = Modifier.fillMaxSize()) {
                            val sw = 5.5.dp.toPx()
                            drawArc(
                                color = LilacTint.surface,
                                startAngle = 0f,
                                sweepAngle = 360f,
                                useCenter = false,
                                style = Stroke(width = sw, cap = StrokeCap.Round)
                            )
                            drawArc(
                                color = LilacTint.chart,
                                startAngle = -90f,
                                sweepAngle = 360f * (vitalityIndex / 100f),
                                useCenter = false,
                                style = Stroke(width = sw, cap = StrokeCap.Round)
                            )
                        }
                        Column(horizontalAlignment = Alignment.CenterHorizontally) {
                            Text(
                                text = "$vitalityIndex",
                                fontSize = 20.sp,
                                fontWeight = FontWeight.Bold,
                                color = InkTitleColor,
                                fontFamily = FontFamily.SansSerif,
                                maxLines = 1
                            )
                            Text(
                                text = "综合活力",
                                fontSize = 9.5.sp,
                                color = BaizeColors.InkMuted,
                                fontFamily = FontFamily.SansSerif,
                                maxLines = 1
                            )
                        }
                    }
                }

                Spacer(Modifier.height(10.dp))

                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(7.dp),
                    verticalArrangement = Arrangement.spacedBy(5.dp)
                ) {
                    archetypeMeta.second.forEach { tag ->
                        Text(
                            text = tag,
                            modifier = Modifier
                                .background(Color.White.copy(alpha = 0.85f), CircleShape)
                                .padding(horizontal = 9.dp, vertical = 3.5.dp),
                            fontSize = 11.sp,
                            color = LilacTint.ink,
                            fontFamily = ModernBodyFont
                        )
                    }
                }

                Spacer(Modifier.height(10.dp))

                Text(
                    text = archetypeMeta.third,
                    fontSize = 12.5.sp,
                    color = InkTitleColor,
                    fontFamily = FontFamily.SansSerif,
                    lineHeight = 19.sp
                )
            }

            // 2. 四维心理能量光谱（MBTI / 测测双极光谱条）
            WhiteLightSurfaceCard {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "四维心理与行为光谱",
                        fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = InkTitleColor,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                    Text(
                        text = "情绪平稳度 $reportStability 分",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = SkyTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                }

                Spacer(Modifier.height(12.dp))

                Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    spectrumItems.forEach { sp ->
                        val rightPct = 100 - sp.leftPct
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Text(
                                    text = "${sp.leftLabel} ${sp.leftPct}%",
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                    color = sp.tint.ink,
                                    fontFamily = FontFamily.SansSerif,
                                    maxLines = 1
                                )
                                Text(
                                    text = sp.title,
                                    fontSize = 11.sp,
                                    color = BaizeColors.InkMuted,
                                    fontFamily = FontFamily.SansSerif,
                                    maxLines = 1
                                )
                                Text(
                                    text = "${sp.rightLabel} $rightPct%",
                                    fontSize = 12.sp,
                                    color = BaizeColors.InkMuted,
                                    fontFamily = FontFamily.SansSerif,
                                    maxLines = 1
                                )
                            }
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(8.dp)
                                    .clip(RoundedCornerShape(999.dp))
                                    .background(sp.tint.paleSurface)
                            ) {
                                Box(
                                    modifier = Modifier
                                        .fillMaxWidth(sp.leftPct / 100f)
                                        .height(8.dp)
                                        .clip(RoundedCornerShape(999.dp))
                                        .background(sp.tint.chart)
                                )
                            }
                        }
                    }
                }
            }

            // 3. 生理体征与睡眠节律交叉洞察（对标华为/小米运动健康）
            WhiteLightSurfaceCard {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "睡眠结构与体征联动分析",
                        fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = InkTitleColor,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                    Text(
                        text = "睡眠质量 ${wearable.sleepQualityScore ?: "—"} 分",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = SkyTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                }

                Spacer(Modifier.height(10.dp))

                val deepRatio = (wearable.deepSleepHours / wearable.sleepHours.coerceAtLeast(1f)).coerceIn(0f, 1f)
                val lightRatio = (wearable.lightSleepHours / wearable.sleepHours.coerceAtLeast(1f)).coerceIn(0f, 1f)
                val remainingRatio = (1f - deepRatio - lightRatio).coerceAtLeast(0f)
                val remColor = lerp(LilacTint.chart, LilacTint.surface, 0.45f)

                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(12.dp)
                        .clip(RoundedCornerShape(999.dp))
                ) {
                    if (deepRatio > 0f) Box(modifier = Modifier.weight(deepRatio).height(12.dp).background(LilacTint.chart))
                    if (lightRatio > 0f) Box(modifier = Modifier.weight(lightRatio).height(12.dp).background(SkyTint.chart))
                    if (remainingRatio > 0f) Box(modifier = Modifier.weight(remainingRatio).height(12.dp).background(remColor))
                }

                Spacer(Modifier.height(7.dp))

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    ChartLegendDot(color = LilacTint.chart, label = "深睡 ${wearable.deepSleepHours ?: "—"}h", labelColor = BaizeColors.InkMuted)
                    ChartLegendDot(color = SkyTint.chart, label = "浅睡 ${wearable.lightSleepHours ?: "—"}h", labelColor = BaizeColors.InkMuted)
                }

                Spacer(Modifier.height(12.dp))

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    ReportMetric(
                        label = "静息心率",
                        value = "${wearable.restingHr ?: "—"} 次/分",
                        hint = if (wearable.dataSource == "sandbox_demo") "示例数据" else "静息记录",
                        tint = LilacTint,
                        modifier = Modifier.weight(1f)
                    )
                    ReportMetric(
                        label = "日常步数",
                        value = "${wearable.steps ?: "—"} 步",
                        hint = "活跃 ${wearable.activeMinutes ?: "—"} 分钟",
                        tint = SkyTint,
                        modifier = Modifier.weight(1f)
                    )
                    ReportMetric(
                        label = "身体成分",
                        value = "${wearable.weightKg ?: "—"} kg",
                        hint = "BMI $bmiText · 脂${wearable.bodyFatPct ?: "—"}%",
                        tint = LilacTint,
                        modifier = Modifier.weight(1f)
                    )
                }

                Spacer(Modifier.height(10.dp))

                Text(
                    text = if (wearable.dataSource == "sandbox_demo") "睡眠、心率、步数与身体成分为示例数据。" else "呼吸练习记录：${breathingLogs.size} 次。",
                    fontSize = 12.5.sp,
                    color = InkTitleColor,
                    fontFamily = FontFamily.SansSerif,
                    lineHeight = 19.sp
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                Column(
                    modifier = Modifier.weight(1f),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    Text(
                        text = "阶段关注与压力线索",
                        fontSize = 13.5.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = LilacTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                    val stressItems = remoteProfile?.stressWords.orEmpty()
                        .map { sanitizeUiText(it.word) }
                        .filter { it.isNotBlank() }
                        .take(3)
                    if (stressItems.isNotEmpty()) {
                        stressItems.forEach { word ->
                            Text("· $word", fontSize = 12.sp, color = InkTitleColor)
                        }
                    } else if (isOnlineAccount) {
                        Text("· 暂无云端压力词记录", fontSize = 12.sp, color = InkSubColor)
                    } else {
                        Text("· 深夜连续盯屏赶进度", fontSize = 12.sp, color = InkTitleColor)
                        Text("· 久坐超两小时肩颈锁紧", fontSize = 12.sp, color = InkTitleColor)
                        Text("· 多线程待办叠加思虑", fontSize = 12.sp, color = InkTitleColor)
                    }
                }

                Column(
                    modifier = Modifier.weight(1f),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    Text(
                        text = "高响应回血开关",
                        fontSize = 13.5.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = SkyTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                    Text("· 四七八慢呼吸四轮平复", fontSize = 12.sp, color = InkTitleColor)
                    Text("· 傍晚散步微汗放空大脑", fontSize = 12.sp, color = InkTitleColor)
                    Text("· 睡前揉神门与热敷足底", fontSize = 12.sp, color = InkTitleColor)
                }
            }

            // 5. 下一周期三时段微习惯调理方案
            WhiteLightSurfaceCard {
                Text(
                    text = "三时段轻调养",
                    fontSize = 15.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = InkTitleColor
                )
                val avoidDisplay = if (avoidText == "暂无特殊忌口") avoidText else "避忌$avoidText"
                Text(
                    text = "${primaryTendency.first}倾向 · $avoidDisplay",
                    fontSize = 11.5.sp,
                    color = SkyTint.ink,
                    modifier = Modifier.padding(top = 4.dp, bottom = 12.dp)
                )

                val notes = remoteProfile?.careNotes
                val plans = if (notes != null && listOf(notes.tea, notes.diet, notes.acupoint, notes.routine).any { !it.isNullOrBlank() }) {
                    listOfNotNull(
                        notes.diet?.takeIf { it.isNotBlank() }?.let { Triple("日常膳食", it, LilacTint) },
                        notes.tea?.takeIf { it.isNotBlank() }?.let { Triple("茶饮温润", it, SkyTint) },
                        notes.acupoint?.takeIf { it.isNotBlank() }?.let { Triple("经穴放松", it, LilacTint) },
                        notes.routine?.takeIf { it.isNotBlank() }?.let { Triple("作息节律", it, SkyTint) }
                    )
                } else {
                    listOf(
                        Triple("晨起 08:00", "温白开配山药小米热粥唤醒脾胃，拉开窗帘沐浴自然晨光五分钟。", LilacTint),
                        Triple("午后 15:30", "起身做六遍两手托天理三焦，泡一杯陈皮玫瑰温饮替代冰饮，顶按风池穴。", SkyTint),
                        Triple("睡前 ${config.dndStart}", "开启免打扰与古琴宫音伴眠，左右手腕神门穴与足背太冲穴各缓揉两分钟。", LilacTint)
                    )
                }
                plans.forEachIndexed { idx, (slot, desc, tint) ->
                    if (idx > 0) Spacer(Modifier.height(9.dp))
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.Top,
                        horizontalArrangement = Arrangement.spacedBy(9.dp)
                    ) {
                        Text(
                            text = slot,
                            modifier = Modifier.widthIn(min = 78.dp),
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = tint.ink,
                            lineHeight = 18.5.sp
                        )
                        Text(
                            text = desc,
                            fontSize = 12.5.sp,
                            color = InkTitleColor,
                            fontFamily = FontFamily.SansSerif,
                            lineHeight = 18.5.sp,
                            modifier = Modifier.weight(1f)
                        )
                    }
                }
            }

            // 6. 云端 WF6 双风格身心报告（直连 POST / GET /api/v1/reports，读取 user_profiles 与周期真实记录）
            if (!TokenManager.get().isNullOrBlank()) {
                WhiteLightSurfaceCard {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "云端周期归档报告",
                                fontSize = 15.sp,
                                fontWeight = FontWeight.SemiBold,
                                color = InkTitleColor
                            )
                            Text(
                                text = "统计区间：$periodStartStr 至 $periodEndStr",
                                fontSize = 11.5.sp,
                                color = InkSubColor,
                                modifier = Modifier.padding(top = 2.dp)
                            )
                        }
                        Text(
                            text = if (generatingCloudReport) "生成中…" else "生成报告",
                            fontSize = 12.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = SkyTint.ink,
                            modifier = Modifier
                                .clip(RoundedCornerShape(999.dp))
                                .background(SkyTint.surface)
                                .clickable(enabled = !generatingCloudReport) {
                                    generatingCloudReport = true
                                    scope.launch {
                                        val res = repo.createBackendReport(
                                            style = cloudReportStyle,
                                            periodStart = periodStartStr,
                                            periodEnd = periodEndStr
                                        )
                                        generatingCloudReport = false
                                        res.onSuccess { report ->
                                            cloudReport = report
                                            BaizeToast.show(
                                                if (report.status == "ok") "云端报告已生成" else "云端报告生成降级（${report.status}）"
                                            )
                                        }.onFailure { err ->
                                            BaizeToast.show(err.message ?: "生成报告失败")
                                        }
                                    }
                                }
                                .padding(horizontal = 12.dp, vertical = 6.dp)
                        )
                    }

                    Spacer(Modifier.height(10.dp))

                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        listOf(
                            "medical_reference" to "严谨参考版",
                            "guofeng_scroll" to "国风典藏版"
                        ).forEach { (styleKey, label) ->
                            val selected = cloudReportStyle == styleKey
                            Text(
                                text = label,
                                fontSize = 12.sp,
                                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                                color = if (selected) LilacTint.ink else InkSubColor,
                                modifier = Modifier
                                    .clip(RoundedCornerShape(999.dp))
                                    .background(if (selected) LilacTint.surface else PureCardBg)
                                    .clickable { cloudReportStyle = styleKey }
                                    .padding(horizontal = 12.dp, vertical = 5.dp)
                            )
                        }
                    }

                    Spacer(Modifier.height(10.dp))

                    val currentCloud = cloudReport
                    if (currentCloud == null) {
                        Text(
                            text = "当前区间暂无已保存的云端报告，点击右上角「生成报告」可调用服务端实时汇总。",
                            fontSize = 12.sp,
                            color = InkSubColor,
                            lineHeight = 18.sp
                        )
                    } else if (currentCloud.status != "ok" && currentCloud.markdownReport.isBlank()) {
                        Text(
                            text = "最近一次报告生成未完成（状态：${currentCloud.status}），请稍后重新生成。",
                            fontSize = 12.sp,
                            color = InkSubColor,
                            lineHeight = 18.sp
                        )
                    } else {
                        Text(
                            text = currentCloud.markdownReport.trim(),
                            fontSize = 12.5.sp,
                            color = InkTitleColor,
                            lineHeight = 19.5.sp
                        )
                    }
                }
            }

            savedImageUri?.let { uri ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                            .clip(RoundedCornerShape(12.dp))
                        .clickable {
                            runCatching {
                                ReportExportHelper.launchSystemShare(
                                    context = context,
                                    uri = uri,
                                    mimeType = "image/png",
                                    title = "分享健康报告长图"
                                )
                            }
                        }
                        .padding(horizontal = 14.dp, vertical = 9.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "高清报告长图已保存至系统相册",
                        fontSize = 12.sp,
                        color = LilacTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                    Text(
                        text = "立即分享 ›",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = LilacTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                }
            }

            // 精致小巧底部双导出胶囊栏（无框，34dp 高度）
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = 2.dp, bottom = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.CenterHorizontally),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Box(
                    modifier = Modifier
                        .heightIn(min = 44.dp)
                        .clip(RoundedCornerShape(22.dp))
                        .background(SkyTint.surface)
                        .clickable {
                            if (exportingPdf) return@clickable
                            exportingPdf = true
                            scope.launch {
                                val res = ReportExportHelper.exportPdfAndShare(context, makePayload())
                                exportingPdf = false
                                res.onSuccess { uri ->
                                    BaizeToast.show("PDF 已生成，正在调起分享")
                                    runCatching {
                                        ReportExportHelper.launchSystemShare(
                                            context = context,
                                            uri = uri,
                                            mimeType = "application/pdf",
                                            title = "分享健康报告 PDF"
                                        )
                                    }
                                }.onFailure {
                                    BaizeToast.show("导出 PDF 失败，请稍后重试")
                                }
                            }
                        }
                        .padding(horizontal = 20.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Text(
                        text = if (exportingPdf) "生成中..." else "导出 PDF",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Medium,
                        color = SkyTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                }

                Box(
                    modifier = Modifier
                        .heightIn(min = 44.dp)
                        .clip(RoundedCornerShape(22.dp))
                        .clickable {
                            if (exportingImage) return@clickable
                            exportingImage = true
                            val exportedPeriod = reportPeriod
                            val payload = makePayload()
                            scope.launch {
                                val res = ReportExportHelper.exportLongImagePng(context, payload)
                                exportingImage = false
                                res.onSuccess { uri ->
                                    if (reportPeriod == exportedPeriod) savedImageUri = uri
                                    BaizeToast.show("高清长图已保存至相册")
                                    runCatching {
                                        ReportExportHelper.launchSystemShare(
                                            context = context,
                                            uri = uri,
                                            mimeType = "image/png",
                                            title = "分享健康报告长图"
                                        )
                                    }
                                }.onFailure {
                                    BaizeToast.show("保存长图失败，请稍后重试")
                                }
                            }
                        }
                        .padding(horizontal = 20.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Text(
                        text = if (exportingImage) "保存中..." else "保存高清长图",
                        fontSize = 12.sp,
                        fontWeight = FontWeight.Medium,
                        color = LilacTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                }
            }
        }
    }
}

@Composable
private fun ReportMetric(
    label: String,
    value: String,
    hint: String,
    tint: ProfileTint,
    modifier: Modifier = Modifier
) {
    Column(
        modifier = modifier.padding(vertical = 2.dp),
        verticalArrangement = Arrangement.spacedBy(2.dp)
    ) {
        Text(
            text = label,
            fontSize = 11.sp,
            color = BaizeColors.InkMuted,
            fontFamily = FontFamily.SansSerif,
            maxLines = 1
        )
        Text(
            text = value,
            fontSize = 14.5.sp,
            fontWeight = FontWeight.Bold,
            color = tint.ink,
            fontFamily = FontFamily.SansSerif,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
        Text(
            text = hint,
            fontSize = 10.5.sp,
            color = BaizeColors.InkMuted,
            fontFamily = FontFamily.SansSerif,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis
        )
    }
}

// ============================================================================
// 详情页 7：日常养生全部资讯馆（「更多」入口，支持全分类筛选与实拍配图）
// ============================================================================

@Composable
private fun AllWellnessArticlesPage(
    articles: List<WellnessCatalogArticle>,
    query: String,
    onQueryChange: (String) -> Unit,
    category: String,
    onCategoryChange: (String) -> Unit,
    focusSearch: Boolean,
    onSearchFocused: () -> Unit,
    onSelectArticle: (WellnessCatalogArticle) -> Unit,
    onBack: () -> Unit
) {
    val categories = listOf("全部", "导引", "茶饮", "穴位", "助眠", "艾灸", "本草", "节气", "修心")
    val index = remember(articles) { WellnessArticleSearch(articles) }
    val filtered = remember(index, query, category) { index.find(query, category) }

    PureWhiteFullScreenPage(title = "养生资讯", onBack = onBack) {
        val focusRequester = remember { FocusRequester() }
        val focusManager = LocalFocusManager.current
        LaunchedEffect(Unit) {
            if (focusSearch) {
                focusRequester.requestFocus()
                onSearchFocused()
            }
        }
        Column(
            modifier = Modifier.fillMaxSize().padding(horizontal = 18.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            OutlinedTextField(
                value = query,
                onValueChange = onQueryChange,
                singleLine = true,
                placeholder = { Text("搜索资讯关键词", color = BaizeColors.InkMuted) },
                leadingIcon = { Icon(Icons.Outlined.Search, contentDescription = null, tint = SkyTint.ink) },
                trailingIcon = if (query.isNotEmpty()) {{
                    IconButton(onClick = { onQueryChange("") }) {
                        Icon(Icons.Outlined.Close, contentDescription = "清空搜索", tint = SkyTint.ink)
                    }
                }} else null,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = androidx.compose.foundation.text.KeyboardActions(onSearch = { focusManager.clearFocus() }),
                shape = RoundedCornerShape(14.dp),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = SkyTint.ink,
                    unfocusedBorderColor = SkyTint.chart,
                    focusedContainerColor = Color.White,
                    unfocusedContainerColor = Color.White,
                    cursorColor = SkyTint.ink
                ),
                modifier = Modifier.fillMaxWidth().focusRequester(focusRequester)
            )
            Row(
                modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(7.dp)
            ) {
                categories.forEach { cat ->
                    val selected = cat == category
                    val tint = articleCategoryTint(cat)
                    Surface(
                        onClick = { onCategoryChange(cat) },
                        shape = RoundedCornerShape(16.dp),
                        color = if (selected) tint.surface else Color.White
                    ) {
                        Box(Modifier.heightIn(min = 36.dp).padding(horizontal = 13.dp), contentAlignment = Alignment.Center) {
                            Text(
                                cat,
                                fontSize = 12.5.sp,
                                color = if (selected) tint.ink else BaizeColors.InkMuted,
                                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                                maxLines = 1
                            )
                        }
                    }
                }
            }
            if (filtered.isEmpty()) {
                Text(
                    text = "未找到相关资讯，试试其他关键词或分类",
                    color = BaizeColors.InkMuted,
                    fontSize = 13.sp,
                    modifier = Modifier.align(Alignment.CenterHorizontally).padding(vertical = 24.dp)
                )
            } else {
                val resultScroll = rememberScrollState()
                LaunchedEffect(query, category) { resultScroll.scrollTo(0) }
                Column(
                    modifier = Modifier.fillMaxWidth().weight(1f).verticalScroll(resultScroll),
                    verticalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    filtered.forEach { item ->
                        WellnessArticleStripItem(article = item, onClick = {
                            focusManager.clearFocus()
                            onSelectArticle(item)
                        })
                    }
                }
            }
        }
    }
}

// ============================================================================
// 详情页 8：日常养生名家深度长文与原生内嵌视频阅读器
// ============================================================================

private const val MENU_ID_COPY_FULL_ARTICLE = Menu.FIRST + 108

private fun copyArticleTextToClipboard(context: Context, text: String, toastMessage: String) {
    runCatching {
        val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
        clipboard?.setPrimaryClip(ClipData.newPlainText("白泽养生资讯", text))
        BaizeToast.show(toastMessage)
    }.onFailure {
        BaizeToast.show("复制失败，请检查剪贴板权限")
    }
}

private fun applyArticleLineHeight(view: TextView, lineHeightSp: Float) {
    val targetLinePx = TypedValue.applyDimension(
        TypedValue.COMPLEX_UNIT_SP,
        lineHeightSp,
        view.resources.displayMetrics
    )
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
        view.lineHeight = targetLinePx.roundToInt()
    } else {
        val fontHeight = view.paint.getFontMetricsInt(null)
        view.setLineSpacing((targetLinePx - fontHeight).coerceAtLeast(0f), 1f)
    }
}

@Composable
private fun SelectableArticleText(
    text: String,
    fontSizeSp: Float,
    lineHeightSp: Float,
    textColor: Color,
    isBold: Boolean = false,
    onCopyFullArticle: () -> Unit,
    modifier: Modifier = Modifier
) {
    val currentOnCopyFull by rememberUpdatedState(onCopyFullArticle)
    val resolvedTypeface = remember(isBold) {
        Typeface.create(Typeface.SERIF, if (isBold) Typeface.BOLD else Typeface.NORMAL)
    }
    val colorArgb = textColor.toArgb()

    AndroidView(
        factory = { ctx ->
            TextView(ctx).apply {
                layoutParams = ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                )
                includeFontPadding = false
                isVerticalScrollBarEnabled = false
                isHorizontalScrollBarEnabled = false
                typeface = resolvedTypeface
                setTextColor(colorArgb)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, fontSizeSp)
                applyArticleLineHeight(this, lineHeightSp)
                highlightColor = android.graphics.Color.argb(66, 137, 183, 220)
                setTextIsSelectable(true)
                customSelectionActionModeCallback = object : ActionMode.Callback {
                    override fun onCreateActionMode(mode: ActionMode, menu: Menu): Boolean = true

                    override fun onPrepareActionMode(mode: ActionMode, menu: Menu): Boolean {
                        menu.findItem(android.R.id.copy)?.title = "复制"
                        val selectAllItem = menu.findItem(android.R.id.selectAll)
                        if (selectAllItem != null) {
                            selectAllItem.title = "全选"
                        } else {
                            val curLen = this@apply.text?.length ?: 0
                            val selStart = minOf(this@apply.selectionStart, this@apply.selectionEnd)
                            val selEnd = maxOf(this@apply.selectionStart, this@apply.selectionEnd)
                            if (curLen > 0 && (selStart > 0 || selEnd < curLen)) {
                                menu.add(Menu.NONE, android.R.id.selectAll, 1, "全选")
                                    .setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS or MenuItem.SHOW_AS_ACTION_WITH_TEXT)
                            }
                        }
                        if (menu.findItem(MENU_ID_COPY_FULL_ARTICLE) == null) {
                            menu.add(Menu.NONE, MENU_ID_COPY_FULL_ARTICLE, Menu.CATEGORY_SECONDARY, "复制全文")
                                .setShowAsAction(MenuItem.SHOW_AS_ACTION_ALWAYS or MenuItem.SHOW_AS_ACTION_WITH_TEXT)
                        }
                        return true
                    }

                    override fun onActionItemClicked(mode: ActionMode, item: MenuItem): Boolean {
                        return when (item.itemId) {
                            android.R.id.copy -> {
                                val raw = this@apply.text?.toString().orEmpty()
                                val minSel = minOf(this@apply.selectionStart, this@apply.selectionEnd).coerceAtLeast(0)
                                val maxSel = maxOf(this@apply.selectionStart, this@apply.selectionEnd).coerceAtMost(raw.length)
                                val selected = if (maxSel > minSel) raw.substring(minSel, maxSel) else raw
                                if (selected.isNotBlank()) {
                                    copyArticleTextToClipboard(this@apply.context, selected, "已复制到剪贴板")
                                }
                                (this@apply.text as? Spannable)?.let { Selection.removeSelection(it) }
                                mode.finish()
                                true
                            }
                            android.R.id.selectAll -> {
                                val handled = this@apply.onTextContextMenuItem(android.R.id.selectAll)
                                if (!handled) {
                                    (this@apply.text as? Spannable)?.let { Selection.selectAll(it) }
                                }
                                true
                            }
                            MENU_ID_COPY_FULL_ARTICLE -> {
                                currentOnCopyFull()
                                (this@apply.text as? Spannable)?.let { Selection.removeSelection(it) }
                                mode.finish()
                                true
                            }
                            else -> false
                        }
                    }

                    override fun onDestroyActionMode(mode: ActionMode) = Unit
                }
                setText(text, TextView.BufferType.SPANNABLE)
            }
        },
        update = { view ->
            if (view.typeface != resolvedTypeface) {
                view.typeface = resolvedTypeface
            }
            if (view.currentTextColor != colorArgb) {
                view.setTextColor(colorArgb)
            }
            val expectedPx = TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_SP,
                fontSizeSp,
                view.resources.displayMetrics
            )
            if (kotlin.math.abs(view.textSize - expectedPx) > 0.5f) {
                view.setTextSize(TypedValue.COMPLEX_UNIT_SP, fontSizeSp)
                applyArticleLineHeight(view, lineHeightSp)
            }
            if (view.text?.toString() != text) {
                view.setText(text, TextView.BufferType.SPANNABLE)
            }
        },
        modifier = modifier.fillMaxWidth()
    )
}

@Composable
private fun WellnessArticleReaderPage(
    article: WellnessCatalogArticle,
    onBack: () -> Unit,
    onOpenAcupointMap: (String?) -> Unit
) {
    val context = LocalContext.current
    val categoryTint = articleCategoryTint(article.category)
    val sourceByline = remember(article.sourceOrigin, article.authorInfo) {
        listOf(article.sourceOrigin.trim(), article.authorInfo.trim())
            .filter { it.isNotEmpty() }
            .joinToString("  ·  ")
    }
    val fullArticleText = remember(article, sourceByline) {
        buildString {
            appendLine("【${article.category}】${article.title.trim()}")
            if (sourceByline.isNotEmpty()) {
                appendLine(sourceByline)
            }
            appendLine()
            if (article.summary.isNotBlank()) {
                appendLine("导读：${article.summary.trim()}")
                appendLine()
            }
            article.sections.forEach { sec ->
                appendLine("▌${sec.heading.trim()}")
                appendLine(sec.body.trim())
                appendLine()
            }
            if (article.quickTip.isNotBlank()) {
                appendLine("今日实操要点：${article.quickTip.trim()}")
            }
        }.trim()
    }
    val handleCopyFullArticle: () -> Unit = {
        copyArticleTextToClipboard(context, fullArticleText, "全文已复制到剪贴板")
    }

    PureWhiteFullScreenPage(
        title = "养生精读",
        onBack = onBack
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(start = 20.dp, end = 20.dp, top = 16.dp, bottom = 28.dp)
        ) {
            // 1. 顶部分类胶囊 + 视频标识 + 预计阅读时长
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(6.dp))
                        .background(categoryTint.surface)
                        .padding(horizontal = 8.5.dp, vertical = 3.dp)
                ) {
                    Text(
                        text = article.category,
                        fontSize = 11.5.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = categoryTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                }
                if (article.videoRawResId != null) {
                    Box(
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .background(SkyTint.surface)
                            .padding(horizontal = 8.dp, vertical = 3.dp)
                    ) {
                        Text(
                            text = "实操视频",
                            fontSize = 11.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = SkyTint.ink,
                            fontFamily = FontFamily.SansSerif,
                            maxLines = 1
                        )
                    }
                }
                Text(
                    text = "预计阅读 ${article.readDuration}",
                    fontSize = 12.sp,
                    color = InkSubColor,
                    fontFamily = FontFamily.SansSerif,
                    maxLines = 1
                )
            }

            Spacer(Modifier.height(10.dp))

            // 文章大标题（支持长按选择/全选/复制/复制全文）
            SelectableArticleText(
                text = article.title,
                fontSizeSp = 20.5f,
                lineHeightSp = 28.5f,
                textColor = InkTitleColor,
                isBold = true,
                onCopyFullArticle = handleCopyFullArticle
            )

            // 真实来源出处与作者栏
            if (sourceByline.isNotEmpty()) {
                Spacer(Modifier.height(10.dp))
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(10.dp))
                        .background(SkyTint.paleSurface)
                        .padding(horizontal = 11.dp, vertical = 7.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .size(5.dp)
                            .clip(CircleShape)
                            .background(SkyTint.ink)
                    )
                    Spacer(Modifier.width(8.dp))
                    Text(
                        text = sourceByline,
                        fontSize = 12.sp,
                        color = SkyTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        lineHeight = 17.5.sp
                    )
                }
            }

            Spacer(Modifier.height(14.dp))

            // 2. 题图位置：若有视频直接渲染原生可交互养生视频播放器，否则展示高清实拍题图
            val rawVideoId = article.videoRawResId
            if (rawVideoId != null) {
                WellnessNativeVideoPlayer(
                    rawResId = rawVideoId,
                    posterResId = article.thumbResId,
                    videoTitle = article.videoTitle,
                    durationHint = article.videoDurationText
                )
            } else {
                Image(
                    painter = painterResource(id = article.thumbResId),
                    contentDescription = article.title,
                    contentScale = ContentScale.Crop,
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(186.dp)
                        .clip(RoundedCornerShape(16.dp))
                )
            }

            Spacer(Modifier.height(16.dp))

            // 3. 导语引言框（干净杂志级排版，支持长按选择/全选/复制）
            if (article.summary.isNotBlank()) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(13.dp))
                        .background(Color(0xFFF6F8FA))
                        .padding(horizontal = 15.dp, vertical = 13.dp)
                ) {
                    SelectableArticleText(
                        text = article.summary,
                        fontSizeSp = 14f,
                        lineHeightSp = 22.5f,
                        textColor = Color(0xFF475569),
                        isBold = false,
                        onCopyFullArticle = handleCopyFullArticle
                    )
                }
                Spacer(Modifier.height(22.dp))
            }

            // 4. 几千字深度长文章节排版（15.5sp 字号 + 26.5sp 宽行高 + \n\n 分段间距 + 章节实拍插图 + 长按自由选词复制）
            article.sections.forEachIndexed { idx, section ->
                if (idx > 0) Spacer(Modifier.height(26.dp))

                SelectableArticleText(
                    text = section.heading,
                    fontSizeSp = 17f,
                    lineHeightSp = 24f,
                    textColor = InkTitleColor,
                    isBold = true,
                    onCopyFullArticle = handleCopyFullArticle
                )

                Spacer(Modifier.height(10.dp))

                val paragraphs = remember(section.body) {
                    section.body
                        .trim()
                        .split(Regex("\\r?\\n\\s*\\r?\\n"))
                        .map { it.trim() }
                        .filter { it.isNotEmpty() }
                }

                paragraphs.forEachIndexed { pIdx, paragraph ->
                    if (pIdx > 0) Spacer(Modifier.height(12.dp))
                    SelectableArticleText(
                        text = paragraph,
                        fontSizeSp = 15.5f,
                        lineHeightSp = 26.5f,
                        textColor = Color(0xFF2B3E49),
                        isBold = false,
                        onCopyFullArticle = handleCopyFullArticle
                    )
                }

                val inlineImgRes = section.sectionImageResId
                if (inlineImgRes != null) {
                    Spacer(Modifier.height(14.dp))
                    Image(
                        painter = painterResource(id = inlineImgRes),
                        contentDescription = section.sectionImageCaption ?: section.heading,
                        contentScale = ContentScale.Crop,
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(186.dp)
                            .clip(RoundedCornerShape(14.dp))
                    )
                    if (!section.sectionImageCaption.isNullOrBlank()) {
                        Spacer(Modifier.height(6.dp))
                        Text(
                            text = section.sectionImageCaption,
                            fontSize = 12.sp,
                            color = InkSubColor,
                            fontFamily = FontFamily.SansSerif,
                            lineHeight = 18.sp,
                            textAlign = TextAlign.Center,
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 8.dp)
                        )
                    }
                }
            }

            Spacer(Modifier.height(24.dp))

            // 5. 文末精炼实操卡片与关联穴位一键跳转小胶囊
            WhiteLightSurfaceCard {
                Text(
                    text = "今日实操要点",
                    fontSize = 14.sp,
                    fontWeight = FontWeight.Bold,
                    color = SkyTint.ink,
                    fontFamily = FontFamily.SansSerif,
                    maxLines = 1
                )
                Spacer(Modifier.height(6.dp))
                SelectableArticleText(
                    text = article.quickTip,
                    fontSizeSp = 14f,
                    lineHeightSp = 22f,
                    textColor = InkTitleColor,
                    isBold = false,
                    onCopyFullArticle = handleCopyFullArticle
                )
            }

            if (article.hasAcupointLink) {
                Spacer(Modifier.height(16.dp))
                Box(
                    modifier = Modifier
                        .align(Alignment.CenterHorizontally)
                        .height(36.dp)
                        .clip(RoundedCornerShape(999.dp))
                        .background(MintTint.surface)
                        .clickable { onOpenAcupointMap(article.defaultAcupointName) }
                        .padding(horizontal = 22.dp),
                    contentAlignment = Alignment.Center
                ) {
                    val targetHint = article.defaultAcupointName?.let { " · $it" } ?: ""
                    Text(
                        text = "查看穴位定位$targetHint",
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = SkyTint.ink,
                        fontFamily = FontFamily.SansSerif,
                        maxLines = 1
                    )
                }
            }
        }
    }
}

// ============================================================================
// 数据计算、动态推荐与纯文本清洗工具
// ============================================================================

private fun sanitizeUiText(raw: String?): String {
    if (raw.isNullOrBlank()) return ""
    return raw
        .replace(Regex("[（(][^）)]*[）)]"), "")
        .replace("（", "")
        .replace("）", "")
        .replace("(", "")
        .replace(")", "")
        .trim()
}

private fun parseIsoEpochMillis(iso: String?): Long? {
    if (iso.isNullOrBlank()) return null
    val clean = iso.take(19)
    return runCatching {
        SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss", Locale.CHINA).parse(clean)?.time
    }.getOrNull()
}

private fun filterStarsByPeriod(stars: List<StarDto>, periodKey: String): List<StarDto> {
    if (stars.isEmpty()) return emptyList()
    val timestamps = stars.mapNotNull { parseIsoEpochMillis(it.createdAt) }
    val anchorMs = timestamps.maxOrNull() ?: System.currentTimeMillis()
    val windowDays = when (periodKey) {
        "1d" -> 2L
        "7d" -> 7L
        "30d" -> 30L
        else -> 31L
    }
    val cutoff = anchorMs - windowDays * 24L * 3600_000L
    val matched = stars.filter { st ->
        val ts = parseIsoEpochMillis(st.createdAt)
        ts == null || ts >= cutoff
    }
    return when {
        matched.isNotEmpty() -> matched
        periodKey == "1d" -> stars.take(2)
        periodKey == "7d" -> stars.take(7)
        else -> stars
    }
}

private fun filterDiariesByPeriod(diaries: List<DiaryEntryDto>, periodKey: String): List<DiaryEntryDto> {
    if (diaries.isEmpty()) return emptyList()
    val timestamps = diaries.mapNotNull { parseIsoEpochMillis(it.createdAt) }
    val anchorMs = timestamps.maxOrNull() ?: System.currentTimeMillis()
    val windowDays = when (periodKey) {
        "1d" -> 2L
        "7d" -> 7L
        "30d" -> 30L
        else -> 31L
    }
    val cutoff = anchorMs - windowDays * 24L * 3600_000L
    val matched = diaries.filter { d ->
        val ts = parseIsoEpochMillis(d.createdAt)
        ts == null || ts >= cutoff
    }
    return if (matched.isNotEmpty()) matched else diaries.take(if (periodKey == "1d") 1 else diaries.size)
}

private fun moodTrendColor(key: String): Color = when (key) {
    "danzhu" -> Color(0xFFEC8F99)
    "hupo" -> Color(0xFFECC268)
    "cangdai" -> Color(0xFF62B9AE)
    "xuanming" -> Color(0xFF7EABDB)
    "shuangyue" -> Color(0xFFB1A0D9)
    else -> Color(0xFFA5D6BA)
}

private fun computeMoodDistribution(
    stars: List<StarDto>,
    diaries: List<DiaryEntryDto>,
    periodKey: String
): List<MoodSliceItem> {
    val counts = linkedMapOf(
        "wenyu" to 0,
        "danzhu" to 0,
        "hupo" to 0,
        "cangdai" to 0,
        "xuanming" to 0,
        "shuangyue" to 0
    )
    stars.forEach { st ->
        val k = st.color?.lowercase() ?: "wenyu"
        counts[k] = (counts[k] ?: 0) + 1
    }
    diaries.forEach { d ->
        val k = d.color.lowercase()
        counts[k] = (counts[k] ?: 0) + 1
    }
    if (counts.values.sum() == 0) {
        counts["wenyu"] = if (periodKey == "7d") 4 else 6
        counts["danzhu"] = 3
        counts["hupo"] = 2
        counts["xuanming"] = 1
    }
    val total = counts.values.sum().coerceAtLeast(1)
    val meta = mapOf(
        "wenyu" to ("平和" to moodTrendColor("wenyu")),
        "danzhu" to ("开心" to moodTrendColor("danzhu")),
        "hupo" to ("思虑" to moodTrendColor("hupo")),
        "cangdai" to ("郁闷" to moodTrendColor("cangdai")),
        "xuanming" to ("紧绷" to moodTrendColor("xuanming")),
        "shuangyue" to ("低落" to moodTrendColor("shuangyue"))
    )
    return counts.entries
        .map { (k, c) ->
            val (name, col) = meta[k] ?: ("平和" to moodTrendColor("wenyu"))
            MoodSliceItem(
                key = k,
                name = name,
                count = c,
                percentage = ((c * 100f) / total).roundToInt(),
                color = col
            )
        }
        .sortedByDescending { it.count }
}

private fun emotionScoreAndColor(colorKey: String?): Pair<Float, Color> = when (colorKey?.lowercase()) {
    "danzhu" -> 0.86f to moodTrendColor("danzhu")
    "wenyu" -> 0.80f to moodTrendColor("wenyu")
    "hupo" -> 0.62f to moodTrendColor("hupo")
    "shuangyue" -> 0.48f to moodTrendColor("shuangyue")
    "cangdai" -> 0.42f to moodTrendColor("cangdai")
    "xuanming" -> 0.36f to moodTrendColor("xuanming")
    else -> 0.74f to moodTrendColor("wenyu")
}

private fun computeMoodTrajectory(
    stars: List<StarDto>,
    diaries: List<DiaryEntryDto>,
    periodKey: String
): List<MoodCurvePoint> {
    val chronological = stars.sortedBy { it.createdAt }
    if (chronological.size >= 5) {
        val takeCount = when (periodKey) {
            "7d" -> 7
            "30d" -> 8
            else -> 8
        }
        val sampled = if (chronological.size <= takeCount) {
            chronological
        } else {
            List(takeCount) { idx ->
                val pos = (idx.toFloat() / (takeCount - 1) * chronological.lastIndex).roundToInt()
                chronological[pos]
            }
        }
        return sampled.mapIndexed { idx, st ->
            val (score, col) = emotionScoreAndColor(st.color)
            val bonus = if (diaries.any { it.starId == st.id }) 0.04f else 0f
            val dateText = st.createdAt.drop(5).take(5).replace('-', '/').ifBlank { "${idx + 1}" }
            MoodCurvePoint(
                label = if (idx == sampled.lastIndex) "今日" else dateText,
                value0To1 = (score + bonus).coerceIn(0.20f, 0.92f),
                dotColor = col
            )
        }
    }

    return listOf(
        MoodCurvePoint("11/25", 0.46f, moodTrendColor("xuanming")),
        MoodCurvePoint("11/26", 0.68f, moodTrendColor("wenyu")),
        MoodCurvePoint("11/27", 0.62f, moodTrendColor("hupo")),
        MoodCurvePoint("11/28", 0.79f, moodTrendColor("danzhu")),
        MoodCurvePoint("11/29", 0.84f, moodTrendColor("wenyu")),
        MoodCurvePoint("11/30", 0.76f, moodTrendColor("hupo")),
        MoodCurvePoint("今日", 0.87f, moodTrendColor("danzhu"))
    )
}

private fun computeEmotionStabilityScore(
    stars: List<StarDto>,
    diaries: List<DiaryEntryDto>,
    wearable: WearableHealthSnapshotDto,
    periodKey: String
): Int? {
    if (!wearable.isDemo || wearable.stressIndex == null) return null
    val total = (stars.size + diaries.size).coerceAtLeast(1)
    val calmJoy = stars.count { it.color in listOf("wenyu", "danzhu") } +
        diaries.count { it.color in listOf("wenyu", "danzhu") }
    val ratioBonus = ((calmJoy.toFloat() / total) * 22f).roundToInt()
    val stressPenalty = ((wearable.stressIndex - 45).coerceAtLeast(0) * 0.25f).roundToInt()
    val periodOffset = when (periodKey) {
        "7d" -> 2
        "30d" -> 0
        else -> 3
    }
    return (70 + ratioBonus - stressPenalty + periodOffset).coerceIn(58, 95)
}

private fun buildNineStateBars(
    stars: List<StarDto>,
    diaries: List<DiaryEntryDto>,
    wearable: WearableHealthSnapshotDto,
    tendencies: NineTendencyScoresDto,
    config: UserConfigDto,
    periodKey: String
): List<PsychDimensionBarItem> {
    if (!wearable.isDemo || wearable.sleepQualityScore == null || wearable.stressIndex == null || wearable.steps == null) return emptyList()
    val joyCount = stars.count { it.emotionType == "xi" } + diaries.count { it.emotionType == "xi" }
    val checklistDone = diaries.flatMap { it.checklist }.count { it.done }
    val sleepOk = (wearable.sleepHours?.let { it >= 6.5f } == true)
    val shift = if (periodKey == "30d") 2 else 0

    fun statusWord(score: Int): String = when {
        score >= 80 -> "良好"
        score >= 68 -> "平稳"
        else -> "待放松"
    }

    val focusScore = (81 + checklistDone + shift).coerceIn(66, 95)
    val sleepScore = if (sleepOk) (wearable.sleepQualityScore + shift).coerceIn(68, 93) else 61
    val vitalityScore = (tendencies.pinghe + 11 + shift).coerceIn(64, 91)
    val calmScore = (76 + stars.count { it.color == "wenyu" } * 2 + shift).coerceIn(62, 92)
    val socialScore = (77 + stars.count { it.fourSymbol == "zhuque" } * 3 + shift).coerceIn(65, 93)
    val acceptScore = (79 + shift).coerceIn(68, 92)
    val resilienceScore = (100 - wearable.stressIndex / 2 + shift).coerceIn(64, 92)
    val interestScore = (78 + joyCount * 2 + shift).coerceIn(64, 94)
    val bodyEaseScore = ((wearable.steps / 105) + config.ignoreFoods.size * 2).coerceIn(62, 90)

    return listOf(
        PsychDimensionBarItem("focus", "专注", "专注投入", focusScore, statusWord(focusScore), "阶段任务推进有条理，目标拆解清晰高效。"),
        PsychDimensionBarItem("sleep", "睡眠", "睡眠节律", sleepScore, statusWord(sleepScore), "近期日均睡眠 ${wearable.sleepHours ?: "—"} 小时，十一点前休息更易深睡。"),
        PsychDimensionBarItem("vitality", "精力", "日常活力", vitalityScore, statusWord(vitalityScore), "白昼精力整体充沛，午后起身活动可减少困倦。"),
        PsychDimensionBarItem("calm", "心绪", "心绪平稳", calmScore, statusWord(calmScore), "面对突发事务恢复较快，情绪波动处于舒适区间。"),
        PsychDimensionBarItem("social", "社交", "人际连接", socialScore, statusWord(socialScore), "与身边伙伴沟通顺畅，日常交流带来温暖支持。"),
        PsychDimensionBarItem("accept", "接纳", "自我接纳", acceptScore, statusWord(acceptScore), "能温和看待阶段压力，较少陷入过度苛责。"),
        PsychDimensionBarItem("resilience", "抗压", "抗压韧性", resilienceScore, statusWord(resilienceScore), "遇到复杂问题习惯分步处理，配合慢呼吸平复迅速。"),
        PsychDimensionBarItem("interest", "兴致", "生活兴致", interestScore, statusWord(interestScore), "对日常美食、散步与小目标保持积极期待。"),
        PsychDimensionBarItem("body", "躯体", "躯体轻松", bodyEaseScore, statusWord(bodyEaseScore), "久坐后偶有肩颈发紧，适合每两小时舒展双肩。")
    )
}

private fun buildTopicKeywords(
    stars: List<StarDto>,
    diaries: List<DiaryEntryDto>,
    allowFallbackDefaults: Boolean = true
): List<String> {
    val freq = linkedMapOf<String, Int>()
    stars.flatMap { it.tags.orEmpty() }
        .map(::sanitizeUiText)
        .filter { it.length in 2..8 && !it.endsWith("宿") && it != "伴聊凝星" && it != "生活手札" }
        .forEach { t -> freq[t] = (freq[t] ?: 0) + 1 }
    diaries.flatMap { it.tags }
        .map(::sanitizeUiText)
        .filter { it.length in 2..8 }
        .forEach { t -> freq[t] = (freq[t] ?: 0) + 1 }

    val defaults = listOf("软创赛冲刺", "深夜晚睡", "算法打卡", "接口契约对齐", "温饮护脾", "肩颈久坐", "早睡")
    if (freq.isEmpty()) return if (allowFallbackDefaults) defaults else emptyList()

    val list = freq.entries.sortedByDescending { it.value }.map { it.key }.take(7).toMutableList()
    if (allowFallbackDefaults) {
        defaults.forEach { d ->
            if (list.size < 6 && d !in list) list.add(d)
        }
    }
    return list
}

private fun buildRecommendedFoods(tendencies: NineTendencyScoresDto): List<String> {
    val result = mutableListOf<String>()
    if (tendencies.qiyu >= 55) {
        result.add("陈皮玫瑰温茶")
        result.add("佛手柑花茶")
    }
    if (tendencies.qixu >= 55 || tendencies.yangxu >= 45) {
        result.add("山药小米粥")
        result.add("红枣桂圆饮")
    }
    if (tendencies.yinxu >= 50) {
        result.add("莲子百合羹")
        result.add("银耳温润汤")
    }
    result.addAll(listOf("蒸南瓜", "温热白开水", "黑芝麻糊"))
    return result.distinct().take(6)
}

private fun rankWellnessArticles(
    wearable: WearableHealthSnapshotDto,
    tendencies: NineTendencyScoresDto,
    solarTerm: String
): List<WellnessArticleItem> {
    val pool = listOf(
        WellnessArticleItem(
            id = "art-sleep-acupoint",
            category = "助眠",
            title = "睡前两分钟揉按神门与涌泉助眠法",
            readDuration = "3 分钟",
            quickTip = "今晚躺下前先放下手机，左右手腕神门穴各轻揉三十圈，再搓热足心即可。",
            hasAcupointLink = true,
            sections = listOf(
                WellnessArticleSection(
                    "为什么越想快点睡着越清醒",
                    "白天高强度用脑后，思绪往往还在惯性运转。与其强迫自己立刻闭眼，不如通过手腕与足底的温和触觉刺激，把注意力从脑海拉回身体。"
                ),
                WellnessArticleSection(
                    "手腕神门穴的轻柔点按",
                    "神门穴位于手腕内侧横纹小指侧的凹陷处。用对侧大拇指指腹轻轻画圈按揉，力道以微微酸胀而不痛为宜，配合缓慢深长的呼气持续一分钟。"
                ),
                WellnessArticleSection(
                    "足心涌泉穴的温热擦法",
                    "坐在床沿，用温热的手掌心快速来回擦热前脚掌凹陷处的涌泉穴，直到脚心微微发热，有助于温暖双足、减少夜间多梦易醒。"
                )
            )
        ),
        WellnessArticleItem(
            id = "art-neck-acupoint",
            category = "穴位",
            title = "久坐肩颈僵硬必学的三个放松穴位",
            readDuration = "3 分钟",
            quickTip = "连续看屏幕满两小时，起身用双拇指顶按后颈风池穴一分钟，头眼立刻清爽。",
            hasAcupointLink = true,
            sections = listOf(
                WellnessArticleSection(
                    "低头久坐带来的肩颈紧绷",
                    "长时间盯着电脑或手机屏幕时，后颈斜方肌长期处于拉伸紧绷状态，容易引发头昏沉重、肩膀发硬与午后注意力下降。"
                ),
                WellnessArticleSection(
                    "风池穴与肩井穴的组合松解",
                    "双手十指自然扶头，双拇指落在脑后枕骨下两侧凹陷的风池穴，微向鼻尖方向顶按二十下；再用对侧四指提拿肩膀高处的肩井穴，酸胀感散开后双肩会明显下沉。"
                ),
                WellnessArticleSection(
                    "虎口合谷穴提神明目",
                    "午后困倦或眼眶发酸时，用拇指朝小指方向点按手背虎口肌肉最高处的合谷穴，每侧一分钟，既能舒缓额头紧绷，也能帮助恢复清爽状态。"
                )
            )
        ),
        WellnessArticleItem(
            id = "art-chenpi-tea",
            category = "中药",
            title = "陈皮玫瑰温饮的日常冲泡与搭配指南",
            readDuration = "3 分钟",
            quickTip = "午后三点取一小瓣陈皮加三朵干玫瑰，沸水焖泡五分钟趁温慢饮。",
            hasAcupointLink = false,
            sections = listOf(
                WellnessArticleSection(
                    "适合忙碌日常的温和花果茶",
                    "陈皮气味清香温和，擅长理气健脾、化解餐后微胀；搭配玫瑰花的柔和芬芳，非常适合伏案忙碌、偶尔胸口发闷或思虑较多的人群日常饮用。"
                ),
                WellnessArticleSection(
                    "冲泡水温与简易配比",
                    "日常饮用无需复杂称重，取干陈皮一小片、干玫瑰三至四朵、去核红枣两枚，先用热水快速润洗一遍，再注入沸水加盖焖泡五分钟即可闻香慢饮。"
                ),
                WellnessArticleSection(
                    "饮用时段与贴心细节",
                    "上午十点或午后三四点饮用最佳，既能补充水分又能替代高糖冰饮。夜间睡前一小时尽量少喝浓茶水，以免频繁起夜影响深睡。"
                )
            )
        ),
        WellnessArticleItem(
            id = "art-moxibustion-warm",
            category = "艾灸",
            title = "手脚冰凉与脾胃偏弱的温和艾灸入门",
            readDuration = "4 分钟",
            quickTip = "居家温和灸保持三至四厘米距离，以皮肤温热红润而不灼痛为准，灸后喝杯温水。",
            hasAcupointLink = true,
            sections = listOf(
                WellnessArticleSection(
                    "居家温和灸的舒适原则",
                    "温和灸重在温通而不重猛烈热度。选择通风柔和的室内环境，将点燃的艾条悬于穴位上方约三厘米处，感受热量缓缓渗透肌理，每处十至十五分钟即可。"
                ),
                WellnessArticleSection(
                    "足三里与气海穴的暖养搭配",
                    "小腿外侧膝眼下四横指的足三里是日常健脾和胃的首选部位；肚脐下方一寸半的气海穴则擅长温暖小腹、改善秋冬手脚微凉与体倦乏力。"
                ),
                WellnessArticleSection(
                    "艾灸前后的起居呵护",
                    "过饥、过饱或刚剧烈运动后不宜立刻施灸。艾灸结束后注意穿好袜子与外套保暖，小口喝一杯温白开水，半小时内不碰冷水。"
                )
            )
        ),
        WellnessArticleItem(
            id = "art-solar-term",
            category = "节气",
            title = "顺应${solarTerm}时节的护阳起居要诀",
            readDuration = "3 分钟",
            quickTip = "早晚温差变化时优先护住后颈大椎与脚踝，晚饭后慢走二十分钟。",
            hasAcupointLink = false,
            sections = listOf(
                WellnessArticleSection(
                    "顺时微调日常作息",
                    "当前正值${solarTerm}时节，自然界气机随气温与日照节律悄然流转。顺应昼夜变化微调入睡与晨起时间，能让身体用更少的消耗保持充沛精力。"
                ),
                WellnessArticleSection(
                    "护住颈背与双足暖意",
                    "人体后颈大椎、肚脐与脚踝最易受凉风侵袭。日常在空调房或早晚外出时搭一件薄外套、穿好护踝棉袜，能显著减少肩背发紧与受凉疲倦。"
                ),
                WellnessArticleSection(
                    "微汗散步激活气血循环",
                    "不必强求高强度夜跑，每天傍晚散步二十至三十分钟，让后背微微发热、呼吸自然加深，就是最温和持久的节气调养方式。"
                )
            )
        ),
        WellnessArticleItem(
            id = "art-soothe-mood",
            category = "穴位",
            title = "胸闷叹气与情绪急躁时的疏肝按揉法",
            readDuration = "3 分钟",
            quickTip = "心里堵闷时坐下来，由脚背向脚趾方向缓慢推按太冲穴两分钟。",
            hasAcupointLink = true,
            sections = listOf(
                WellnessArticleSection(
                    "读懂身体发出的紧绷信号",
                    "当遇到赶工压力或沟通不畅时，人常常不自觉地屏住呼吸、眉头锁紧、胸口发闷。及时给身体一个温和的疏解出口，情绪就能更快平稳落地。"
                ),
                WellnessArticleSection(
                    "足背太冲穴向前推按",
                    "在足背第一与第二跖骨结合部前方的凹陷处找到太冲穴，用拇指指腹由踝侧向脚趾方向缓慢推按，左右脚各两分钟，酸胀散开后胸口会轻松许多。"
                ),
                WellnessArticleSection(
                    "配合前臂内关穴宽胸宁心",
                    "再用拇指轻按手腕横纹向上三横指两筋之间的内关穴，边按边把呼气拉长，帮助加快的心跳平稳回落。"
                )
            )
        ),
        WellnessArticleItem(
            id = "art-yam-porridge",
            category = "中药",
            title = "山药莲子小米粥的健脾养胃食养方",
            readDuration = "3 分钟",
            quickTip = "晚餐熬一碗软糯山药小米粥吃七分饱，肠胃轻盈，夜间睡眠也更踏实。",
            hasAcupointLink = false,
            sections = listOf(
                WellnessArticleSection(
                    "脾胃偏爱温暖软熟的食物",
                    "经常伏案用脑、三餐时间不固定或贪凉饮冷时，肠胃容易出现餐后饱胀与食欲起伏。山药、莲子与黄小米同属温和的日常食材，搭配熬粥清甜顺口。"
                ),
                WellnessArticleSection(
                    "食材处理与慢熬技巧",
                    "挑选粉糯铁棍山药去皮切小段，去芯白莲子提前温水浸泡半小时，与淘净的黄小米一同冷水下锅，大火煮沸后转小火慢熬二十五分钟至米油浮起。"
                ),
                WellnessArticleSection(
                    "晚餐七分饱养护睡眠",
                    "胃和则卧安。晚间饮食尽量清淡温热、吃到七分饱即可，减少深夜烧烤与油腻宵夜给消化带来的额外负担。"
                )
            )
        ),
        WellnessArticleItem(
            id = "art-breathing-sleep",
            category = "助眠",
            title = "用四七八慢呼吸让紧绷神经平稳落地",
            readDuration = "2 分钟",
            quickTip = "鼻子吸气四秒、轻屏呼吸七秒、嘴唇微拢慢呼八秒，连续四轮即可放松。",
            hasAcupointLink = false,
            sections = listOf(
                WellnessArticleSection(
                    "延长呼气为什么能快速放松",
                    "紧张焦虑时呼吸往往短浅急促。主动放慢并拉长呼气时间，能温和激活身体的放松节律，让偏快的心率与紧绷的肩膀在两分钟内慢慢松弛下来。"
                ),
                WellnessArticleSection(
                    "四七八呼吸的标准节奏",
                    "找一个舒适的坐姿或仰卧姿势，双肩自然下垂：用鼻子安静吸气默数四拍，自然屏息默数七拍，再微拢嘴唇均匀缓慢地呼气默数八拍。"
                ),
                WellnessArticleSection(
                    "适合练习的三个日常时刻",
                    "无论是重要汇报上场前、午间闭目小憩时，还是夜里躺下脑海翻涌时，只需安静完成四到六轮循环，就能找回安稳从容的节奏。"
                )
            )
        )
    )

    return pool.sortedByDescending { art ->
        var score = 10
        if ((wearable.sleepHours?.let { it < 7.0f } == true)) {
            if (art.id == "art-sleep-acupoint") score += 38
            if (art.id == "art-breathing-sleep") score += 26
        }
        if ((wearable.stressIndex?.let { it > 50 } == true)) {
            if (art.id == "art-soothe-mood") score += 34
            if (art.id == "art-chenpi-tea") score += 30
            if (art.id == "art-neck-acupoint") score += 24
        }
        if ((wearable.steps?.let { it < 7500 } == true) && art.id == "art-neck-acupoint") {
            score += 22
        }
        if (tendencies.qiyu >= 60 && (art.id == "art-chenpi-tea" || art.id == "art-soothe-mood")) {
            score += 22
        }
        if ((tendencies.qixu >= 55 || tendencies.yangxu >= 45) && (art.id == "art-moxibustion-warm" || art.id == "art-yam-porridge")) {
            score += 25
        }
        if (art.category == "节气") {
            score += 18
        }
        score
    }
}
