package com.baize.app.ui.components

import android.graphics.drawable.ColorDrawable
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.ErrorOutline
import androidx.compose.material.icons.filled.NotificationsNone
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.compose.ui.zIndex
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import java.util.UUID

enum class BaizeToastTone {
    Success,
    Info,
    Warning
}

data class BaizeToastItem(
    val id: String = UUID.randomUUID().toString(),
    val message: String,
    val tone: BaizeToastTone,
    val durationMs: Long
)

/**
 * 全局国风玉白毛玻璃轻提示中枢：
 * 彻底替代原生灰底 Android Toast.makeText，支持任意线程安全调用，
 * 并通过窗口栈自动在最顶层 Activity 或全屏 Dialog 窗口内渲染，绝不被遮挡或重复显示。
 */
object BaizeToast {
    private val mainScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val _currentToast = MutableStateFlow<BaizeToastItem?>(null)
    val currentToast: StateFlow<BaizeToastItem?> = _currentToast

    internal val activeWindowIds = mutableStateListOf<String>()
    private var dismissJob: Job? = null

    fun show(
        message: String,
        isLong: Boolean = false,
        tone: BaizeToastTone? = null
    ) {
        val clean = message.trim().removePrefix("✓").trim()
        if (clean.isEmpty()) return
        val resolvedTone = tone ?: inferTone(message)
        val duration = if (isLong || clean.length > 20) 3400L else 2200L
        mainScope.launch {
            dismissJob?.cancel()
            val item = BaizeToastItem(
                message = clean,
                tone = resolvedTone,
                durationMs = duration
            )
            _currentToast.value = item
            dismissJob = launch {
                delay(duration)
                if (_currentToast.value?.id == item.id) {
                    _currentToast.value = null
                }
            }
        }
    }

    fun dismiss() {
        mainScope.launch {
            dismissJob?.cancel()
            _currentToast.value = null
        }
    }

    private fun inferTone(raw: String): BaizeToastTone {
        val warningKeywords = listOf(
            "失败", "无法", "不可用", "未授予", "需要", "请先", "请输入", "过期",
            "未连接", "未识别", "暂不支持", "最多", "离线", "错误"
        )
        if (warningKeywords.any { raw.contains(it) }) {
            return BaizeToastTone.Warning
        }
        val successKeywords = listOf(
            "✓", "已", "成功", "完成", "开启", "同步"
        )
        if (successKeywords.any { raw.contains(it) }) {
            return BaizeToastTone.Success
        }
        return BaizeToastTone.Info
    }
}

/**
 * 挂载于根窗口及全屏 Dialog 容器顶层；仅栈顶活跃窗口实际渲染灵犀轻提示胶囊。
 */
@Composable
fun BaizeToastWindowHost(
    modifier: Modifier = Modifier,
    bottomOffset: Dp = 94.dp
) {
    val windowId = remember { UUID.randomUUID().toString() }
    DisposableEffect(windowId) {
        BaizeToast.activeWindowIds.add(windowId)
        onDispose {
            BaizeToast.activeWindowIds.remove(windowId)
        }
    }

    val isTopmostWindow = BaizeToast.activeWindowIds.lastOrNull() == windowId
    val toast by BaizeToast.currentToast.collectAsState()

    if (!isTopmostWindow) return

    Box(
        modifier = modifier
            .fillMaxSize()
            .zIndex(999f)
            .statusBarsPadding()
            .navigationBarsPadding()
            .imePadding(),
        contentAlignment = Alignment.BottomCenter
    ) {
        AnimatedVisibility(
            visible = toast != null,
            enter = fadeIn(tween(180)) +
                slideInVertically(
                    animationSpec = spring(
                        dampingRatio = Spring.DampingRatioMediumBouncy,
                        stiffness = Spring.StiffnessMediumLow
                    ),
                    initialOffsetY = { it / 2 + 24 }
                ) +
                scaleIn(initialScale = 0.92f, animationSpec = tween(200)),
            exit = fadeOut(tween(150)) +
                slideOutVertically(targetOffsetY = { it / 3 }, animationSpec = tween(160)) +
                scaleOut(targetScale = 0.95f, animationSpec = tween(150)),
            modifier = Modifier
                .padding(horizontal = 24.dp)
                .padding(bottom = bottomOffset)
        ) {
            val active = toast
            if (active != null) {
                BaizeFloatingToastCapsule(
                    item = active,
                    onDismiss = { BaizeToast.dismiss() }
                )
            }
        }
    }
}

@Composable
private fun BaizeFloatingToastCapsule(
    item: BaizeToastItem,
    onDismiss: () -> Unit
) {
    val (badgeBg, badgeTint, borderTint) = when (item.tone) {
        BaizeToastTone.Success -> Triple(
            Color(0x2856B895),
            Color(0xFF3A8E71),
            Color(0x6692D5BC)
        )
        BaizeToastTone.Warning -> Triple(
            Color(0x26B97A82),
            Color(0xFF945862),
            Color(0x66DFB5BC)
        )
        BaizeToastTone.Info -> Triple(
            Color(0x245C8EAE),
            Color(0xFF456D87),
            Color(0x66A9CADF)
        )
    }
    val icon = when (item.tone) {
        BaizeToastTone.Success -> Icons.Default.Check
        BaizeToastTone.Warning -> Icons.Default.ErrorOutline
        BaizeToastTone.Info -> Icons.Default.NotificationsNone
    }
    val shape = RoundedCornerShape(24.dp)

    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.Center,
        modifier = Modifier
            .widthIn(min = 148.dp, max = 340.dp)
            .shadow(
                elevation = 14.dp,
                shape = shape,
                ambientColor = Color(0x33365068),
                spotColor = Color(0x38365068)
            )
            .clip(shape)
            .background(
                Brush.verticalGradient(
                    colors = listOf(
                        Color(0xF5FCFEFD),
                        Color(0xEDF3F8F6)
                    )
                )
            )
            .border(1.dp, borderTint, shape)
            .clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = onDismiss
            )
            .padding(horizontal = 16.dp, vertical = 10.5.dp)
    ) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .size(22.dp)
                .clip(CircleShape)
                .background(badgeBg)
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = badgeTint,
                modifier = Modifier.size(13.5.dp)
            )
        }
        Spacer(Modifier.width(9.dp))
        Text(
            text = item.message,
            color = BaizeColors.InkPrimary,
            fontFamily = FontFamily.Serif,
            fontWeight = FontWeight.Medium,
            fontSize = 13.5.sp,
            lineHeight = 19.sp,
            maxLines = 3,
            overflow = TextOverflow.Ellipsis
        )
    }
}

@Composable
internal fun BaizeModal(onDismissRequest: () -> Unit, content: @Composable () -> Unit) {
    val host = LocalView.current.rootView
    DisposableEffect(host) {
        // The platform dialog can be shorter than the app window on cutout displays.
        val scrim = ColorDrawable(0x6612232B)
        val resize = android.view.View.OnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
            scrim.setBounds(0, 0, host.width, host.height)
        }
        scrim.setBounds(0, 0, host.width, host.height)
        host.addOnLayoutChangeListener(resize)
        host.overlay.add(scrim)
        onDispose {
            host.overlay.remove(scrim)
            host.removeOnLayoutChangeListener(resize)
        }
    }
    Dialog(
        onDismissRequest = onDismissRequest,
        properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)
    ) {
        val window = (LocalView.current.parent as? DialogWindowProvider)?.window
        DisposableEffect(window) {
            val dim = window?.attributes?.dimAmount
            window?.setDimAmount(0f)
            onDispose { if (dim != null) window.setDimAmount(dim) }
        }
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            Box(Modifier.matchParentSize().clickable(
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClickLabel = "关闭弹窗",
                onClick = onDismissRequest
            ))
            Box(Modifier.systemBarsPadding().imePadding().padding(24.dp).widthIn(max = 380.dp)) {
                Surface(color = Color.Transparent, content = content)
            }
            BaizeToastWindowHost(bottomOffset = 28.dp)
        }
    }
}

/**
 * 统一国风玉白毛玻璃弹窗：替代粗糙的 Material 默认 AlertDialog。
 */
@Composable
fun BaizeGlassAlertDialog(
    onDismissRequest: () -> Unit,
    title: String,
    subtitle: String? = null,
    confirmText: String = "确定",
    dismissText: String? = "取消",
    isDestructive: Boolean = false,
    confirmEnabled: Boolean = true,
    onConfirm: () -> Unit,
    content: (@Composable ColumnScope.() -> Unit)? = null
) {
    BaizeModal(onDismissRequest) {
        Box(contentAlignment = Alignment.Center) {
            val cardShape = RoundedCornerShape(24.dp)
            Surface(
                shape = cardShape,
                color = Color.Transparent,
                modifier = Modifier
                    .fillMaxWidth()
                    .shadow(
                        elevation = 22.dp,
                        shape = cardShape,
                        ambientColor = Color(0x38284055),
                        spotColor = Color(0x42284055)
                    )
                    .clip(cardShape)
                    .background(
                        Brush.verticalGradient(
                            colors = listOf(
                                Color(0xF8FDFEFE),
                                Color(0xF2F3F8F6)
                            )
                        )
                    )
                    .border(1.dp, Color(0xB3FFFFFF), cardShape)
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 22.dp, vertical = 20.dp)
                ) {
                    // 顶部温润石青微光横饰
                    Box(
                        modifier = Modifier
                            .align(Alignment.CenterHorizontally)
                            .width(34.dp)
                            .height(3.5.dp)
                            .clip(CircleShape)
                            .background(
                                Brush.horizontalGradient(
                                    listOf(
                                        Color(0xFF7BCFA6).copy(alpha = 0.65f),
                                        Color(0xFF5CB5CE).copy(alpha = 0.65f)
                                    )
                                )
                            )
                    )
                    Spacer(Modifier.height(14.dp))
                    Text(
                        text = title,
                        color = BaizeColors.InkPrimary,
                        fontFamily = FontFamily.Serif,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 17.sp,
                        letterSpacing = 0.06.em,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.fillMaxWidth()
                    )
                    if (!subtitle.isNullOrBlank()) {
                        Spacer(Modifier.height(8.dp))
                        Text(
                            text = subtitle,
                            color = BaizeColors.InkSecondary,
                            fontFamily = FontFamily.Serif,
                            fontSize = 13.5.sp,
                            lineHeight = 20.sp,
                            textAlign = TextAlign.Center,
                            modifier = Modifier.fillMaxWidth()
                        )
                    }
                    if (content != null) {
                        Spacer(Modifier.height(14.dp))
                        content()
                    }
                    Spacer(Modifier.height(18.dp))
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        if (dismissText != null) {
                            Box(
                                contentAlignment = Alignment.Center,
                                modifier = Modifier
                                    .weight(1f)
                                    .height(42.dp)
                                    .clip(RoundedCornerShape(21.dp))
                                    .background(Color(0xFFEAF0F2))
                                    .border(1.dp, Color(0x66B8C8D2), RoundedCornerShape(21.dp))
                                    .clickable(onClick = onDismissRequest)
                            ) {
                                Text(
                                    text = dismissText,
                                    color = BaizeColors.InkSecondary,
                                    fontFamily = FontFamily.Serif,
                                    fontSize = 13.5.sp
                                )
                            }
                        }
                        val confirmColor = if (isDestructive) Color(0xFF9C5B65) else BaizeColors.TealAction
                        Button(
                            onClick = onConfirm,
                            enabled = confirmEnabled,
                            shape = RoundedCornerShape(21.dp),
                            colors = ButtonDefaults.buttonColors(
                                containerColor = confirmColor,
                                contentColor = Color.White,
                                disabledContainerColor = confirmColor.copy(alpha = 0.42f),
                                disabledContentColor = Color.White.copy(alpha = 0.8f)
                            ),
                            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 0.dp),
                            modifier = Modifier
                                .weight(1f)
                                .height(42.dp)
                        ) {
                            Text(
                                text = confirmText,
                                fontFamily = FontFamily.Serif,
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 13.5.sp
                            )
                        }
                    }
                }
            }
        }
    }
}
