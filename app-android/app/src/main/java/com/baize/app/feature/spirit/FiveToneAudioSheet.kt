@file:OptIn(ExperimentalFoundationApi::class)
package com.baize.app.feature.spirit

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.snapping.rememberSnapFlingBehavior
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.Icon
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.baize.app.core.util.FiveToneAudioEngine
import com.baize.app.ui.components.BaizeToastWindowHost
import com.baize.app.ui.components.GlassStyle
import com.baize.app.ui.components.GuofengPillChip
import com.baize.app.ui.components.baizeGlass
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.launch
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * 真实五音伴眠播放器面板（供灵境桌搭遥控与对话舱复用）。
 */
@Composable
internal fun FiveToneAudioSheet(onDismiss: () -> Unit) {
    val context = LocalContext.current
    val playback by FiveToneAudioEngine.state.collectAsState()

    val isDeviceChannel = playback.targetChannel == "device"
    var showCustomGearWheel by remember {
        mutableStateOf(playback.timerMinutes > 0 && playback.timerMinutes != 15 && playback.timerMinutes != 30)
    }

    var draggingFraction by remember { mutableStateOf<Float?>(null) }

    val totalMs = playback.durationMs.coerceAtLeast(1000)
    val liveFraction = (playback.currentPositionMs.toFloat() / totalMs.toFloat()).coerceIn(0f, 1f)
    val displayFraction = draggingFraction ?: liveFraction
    val displayPosMs = (displayFraction * totalMs).roundToInt()

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .fillMaxSize()
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = onDismiss
                )
        ) {
            Column(
                modifier = Modifier
                    .padding(horizontal = 20.dp)
                    .fillMaxWidth()
                    .baizeGlass(style = GlassStyle.Strong, cornerRadius = 24.dp)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .padding(horizontal = 20.dp, vertical = 18.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "《黄帝内经》五音伴眠",
                        fontFamily = FontFamily.Serif,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 17.5.sp,
                        color = BaizeColors.InkPrimary
                    )
                    Box(
                        modifier = Modifier
                            .size(28.dp)
                            .clip(CircleShape)
                            .background(Color(0x55FFFFFF))
                            .clickable(onClick = onDismiss),
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            imageVector = Icons.Default.Close,
                            contentDescription = "关闭",
                            tint = BaizeColors.InkSecondary,
                            modifier = Modifier.size(17.dp)
                        )
                    }
                }

                Spacer(Modifier.height(12.dp))

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp)
                ) {
                    GuofengPillChip(
                        text = "手机本机播放",
                        style = if (!isDeviceChannel) GlassStyle.Teal else GlassStyle.Default,
                        textColor = if (!isDeviceChannel) BaizeColors.AccentText else BaizeColors.InkMuted,
                        modifier = Modifier.weight(1f)
                    ) {
                        FiveToneAudioEngine.setTargetChannel("phone", context)
                    }
                    GuofengPillChip(
                        text = "桌面白泽播放",
                        style = if (isDeviceChannel) GlassStyle.Teal else GlassStyle.Default,
                        textColor = if (isDeviceChannel) BaizeColors.AccentText else BaizeColors.InkMuted,
                        modifier = Modifier.weight(1f)
                    ) {
                        FiveToneAudioEngine.setTargetChannel("device", context)
                    }
                }

                Spacer(Modifier.height(16.dp))

                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(18.dp))
                        .background(Color(0x52FFFFFF))
                        .border(1.dp, Color(0xAAFFFFFF), RoundedCornerShape(18.dp))
                        .padding(horizontal = 16.dp, vertical = 14.dp)
                ) {
                    AudioWaveformVisualizer(isPlaying = playback.isPlaying)

                    Spacer(Modifier.height(8.dp))

                    Slider(
                        value = displayFraction,
                        onValueChange = { frac -> draggingFraction = frac.coerceIn(0f, 1f) },
                        onValueChangeFinished = {
                            draggingFraction?.let { frac ->
                                FiveToneAudioEngine.seekToMs((frac * totalMs).roundToInt(), context)
                            }
                            draggingFraction = null
                        },
                        colors = SliderDefaults.colors(
                            thumbColor = BaizeColors.TealAction,
                            activeTrackColor = BaizeColors.TealAction,
                            inactiveTrackColor = BaizeColors.BiQing.copy(alpha = 0.28f)
                        ),
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(26.dp)
                    )

                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 4.dp),
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text(
                            text = formatAudioTimeMs(displayPosMs),
                            fontSize = 11.sp,
                            color = BaizeColors.InkSecondary
                        )
                        Text(
                            text = formatAudioTimeMs(totalMs),
                            fontSize = 11.sp,
                            color = BaizeColors.InkMuted
                        )
                    }

                    Spacer(Modifier.height(8.dp))

                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(28.dp)
                    ) {
                        Seek15IconButton(isForward = false) {
                            FiveToneAudioEngine.seekBySeconds(-15, context)
                        }

                        Box(
                            modifier = Modifier
                                .size(56.dp)
                                .clip(CircleShape)
                                .background(
                                    Brush.linearGradient(
                                        listOf(BaizeColors.BiQing, BaizeColors.TealAction)
                                    )
                                )
                                .border(1.5.dp, Color.White.copy(alpha = 0.8f), CircleShape)
                                .clickable { FiveToneAudioEngine.togglePlayPause(context) },
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(
                                imageVector = if (playback.isPlaying) Icons.Default.Pause else Icons.Default.PlayArrow,
                                contentDescription = if (playback.isPlaying) "暂停" else "开始播放",
                                tint = Color.White,
                                modifier = Modifier.size(30.dp)
                            )
                        }

                        Seek15IconButton(isForward = true) {
                            FiveToneAudioEngine.seekBySeconds(15, context)
                        }
                    }
                }

                Spacer(Modifier.height(12.dp))

                SeamlessFiveToneMarquee(
                    text = "宫音健脾和胃   ·   商音润肺舒忧   ·   角音疏肝解郁   ·   徵音养心振奋   ·   羽音润肾安眠   ·   "
                )

                Spacer(Modifier.height(14.dp))

                val customSelected = showCustomGearWheel ||
                    (playback.timerMinutes > 0 && playback.timerMinutes != 15 && playback.timerMinutes != 30)
                val customLabel = if (playback.timerMinutes > 0 && playback.timerMinutes != 15 && playback.timerMinutes != 30) {
                    "${playback.timerMinutes}分钟"
                } else {
                    "自定义"
                }

                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    modifier = Modifier.fillMaxWidth()
                ) {
                    Text(
                        text = "定时：",
                        fontSize = 12.5.sp,
                        fontFamily = FontFamily.Serif,
                        color = BaizeColors.InkSecondary
                    )
                    GuofengPillChip(
                        text = "15分钟",
                        style = if (playback.timerMinutes == 15 && !showCustomGearWheel) GlassStyle.Jade else GlassStyle.Default,
                        textColor = if (playback.timerMinutes == 15 && !showCustomGearWheel) BaizeColors.AccentText else BaizeColors.InkMuted,
                        modifier = Modifier.weight(1f)
                    ) {
                        showCustomGearWheel = false
                        val next = if (playback.timerMinutes == 15) 0 else 15
                        FiveToneAudioEngine.setTimerMinutes(next)
                    }
                    GuofengPillChip(
                        text = "30分钟",
                        style = if (playback.timerMinutes == 30 && !showCustomGearWheel) GlassStyle.Jade else GlassStyle.Default,
                        textColor = if (playback.timerMinutes == 30 && !showCustomGearWheel) BaizeColors.AccentText else BaizeColors.InkMuted,
                        modifier = Modifier.weight(1f)
                    ) {
                        showCustomGearWheel = false
                        val next = if (playback.timerMinutes == 30) 0 else 30
                        FiveToneAudioEngine.setTimerMinutes(next)
                    }
                    GuofengPillChip(
                        text = customLabel,
                        style = if (customSelected) GlassStyle.Jade else GlassStyle.Default,
                        textColor = if (customSelected) BaizeColors.AccentText else BaizeColors.InkMuted,
                        modifier = Modifier.weight(1.1f)
                    ) {
                        showCustomGearWheel = !showCustomGearWheel
                    }
                }

                Spacer(Modifier.height(6.dp))
                Text(
                    text = when {
                        playback.timerMinutes <= 0 -> "默认循环播放"
                        playback.isPlaying && playback.remainingSeconds > 0 -> {
                            val rm = playback.remainingSeconds / 60
                            val rs = playback.remainingSeconds % 60
                            String.format(Locale.CHINA, "剩余 %02d:%02d", rm, rs)
                        }
                        else -> "定时 ${playback.timerMinutes} 分钟"
                    },
                    fontSize = 11.sp,
                    fontFamily = FontFamily.Serif,
                    color = if (playback.timerMinutes > 0) BaizeColors.AccentText else BaizeColors.InkMuted,
                    modifier = Modifier.padding(start = 2.dp)
                )

                AnimatedVisibility(visible = showCustomGearWheel) {
                    Column(modifier = Modifier.padding(top = 10.dp)) {
                        GearMinuteWheelPicker(
                            initialMinute = playback.timerMinutes.coerceIn(0, 55),
                            onMinuteSelected = { minute ->
                                FiveToneAudioEngine.setTimerMinutes(minute)
                            }
                        )
                    }
                }
            }
            BaizeToastWindowHost(bottomOffset = 32.dp)
        }
    }
}

@Composable
private fun AudioWaveformVisualizer(isPlaying: Boolean) {
    val infiniteTransition = rememberInfiniteTransition(label = "audio_wave")
    val phase by infiniteTransition.animateFloat(
        initialValue = 0f,
        targetValue = 6.283f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 1600, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "wave_phase"
    )
    val baseHeights = remember {
        floatArrayOf(
            0.24f, 0.38f, 0.54f, 0.34f, 0.72f, 0.50f, 0.88f, 0.62f, 0.96f,
            0.74f, 0.96f, 0.62f, 0.88f, 0.50f, 0.72f, 0.34f, 0.54f, 0.38f, 0.24f
        )
    }

    Canvas(
        modifier = Modifier
            .fillMaxWidth(0.76f)
            .height(34.dp)
    ) {
        val count = baseHeights.size
        val barWidth = 3.2.dp.toPx()
        val gap = ((size.width - barWidth * count) / (count - 1).coerceAtLeast(1)).coerceAtLeast(2f)
        val centerY = size.height * 0.5f

        for (i in 0 until count) {
            val animFactor = if (isPlaying) {
                0.55f + 0.45f * kotlin.math.sin(phase + i * 0.62f).let { (it + 1f) * 0.5f }
            } else {
                0.42f
            }
            val barH = (size.height * baseHeights[i] * animFactor).coerceAtLeast(4.dp.toPx())
            val x = i * (barWidth + gap)
            drawRoundRect(
                color = if (i % 2 == 0) BaizeColors.TealAction.copy(alpha = 0.82f)
                else BaizeColors.BiQing.copy(alpha = 0.72f),
                topLeft = Offset(x, centerY - barH * 0.5f),
                size = Size(barWidth, barH),
                cornerRadius = CornerRadius(barWidth * 0.5f, barWidth * 0.5f)
            )
        }
    }
}

@Composable
private fun Seek15IconButton(
    isForward: Boolean,
    onClick: () -> Unit
) {
    Box(
        modifier = Modifier
            .size(40.dp)
            .clip(CircleShape)
            .background(Color(0x66FFFFFF))
            .clickable(onClick = onClick),
        contentAlignment = Alignment.Center
    ) {
        Canvas(modifier = Modifier.size(26.dp)) {
            val strokeW = 1.6.dp.toPx()
            val c = BaizeColors.InkPrimary
            val pad = 3.dp.toPx()
            val arcSize = Size(size.width - pad * 2, size.height - pad * 2)
            if (isForward) {
                drawArc(
                    color = c,
                    startAngle = -65f,
                    sweepAngle = 290f,
                    useCenter = false,
                    topLeft = Offset(pad, pad),
                    size = arcSize,
                    style = Stroke(width = strokeW, cap = StrokeCap.Round)
                )
                val tipX = size.width * 0.68f
                val tipY = size.height * 0.16f
                drawLine(c, Offset(tipX - 4.dp.toPx(), tipY - 1.dp.toPx()), Offset(tipX + 1.dp.toPx(), tipY + 2.dp.toPx()), strokeW, StrokeCap.Round)
                drawLine(c, Offset(tipX + 1.dp.toPx(), tipY + 2.dp.toPx()), Offset(tipX - 2.dp.toPx(), tipY + 5.dp.toPx()), strokeW, StrokeCap.Round)
            } else {
                drawArc(
                    color = c,
                    startAngle = -115f,
                    sweepAngle = -290f,
                    useCenter = false,
                    topLeft = Offset(pad, pad),
                    size = arcSize,
                    style = Stroke(width = strokeW, cap = StrokeCap.Round)
                )
                val tipX = size.width * 0.32f
                val tipY = size.height * 0.16f
                drawLine(c, Offset(tipX + 4.dp.toPx(), tipY - 1.dp.toPx()), Offset(tipX - 1.dp.toPx(), tipY + 2.dp.toPx()), strokeW, StrokeCap.Round)
                drawLine(c, Offset(tipX - 1.dp.toPx(), tipY + 2.dp.toPx()), Offset(tipX + 2.dp.toPx(), tipY + 5.dp.toPx()), strokeW, StrokeCap.Round)
            }
        }
        Text(
            text = "15",
            fontSize = 8.5.sp,
            fontWeight = FontWeight.SemiBold,
            color = BaizeColors.InkPrimary,
            modifier = Modifier.padding(top = 2.dp)
        )
    }
}

@Composable
private fun SeamlessFiveToneMarquee(text: String) {
    var singleWidthPx by remember { mutableIntStateOf(0) }
    val transition = rememberInfiniteTransition(label = "five_tone_marquee")
    val progress by transition.animateFloat(
        initialValue = 0f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 16000, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "marquee_offset"
    )

    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier
            .fillMaxWidth()
            .height(30.dp)
            .clip(RoundedCornerShape(999.dp))
            .background(Color(0x3DFFFFFF))
            .padding(horizontal = 10.dp)
    ) {
        Text(
            text = "♪",
            fontSize = 12.sp,
            color = BaizeColors.TealAction,
            fontWeight = FontWeight.Bold
        )
        Spacer(Modifier.width(6.dp))
        Box(
            contentAlignment = Alignment.CenterStart,
            modifier = Modifier
                .weight(1f)
                .fillMaxHeight()
                .clipToBounds()
                .graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }
                .drawWithContent {
                    drawContent()
                    drawRect(
                        brush = Brush.horizontalGradient(
                            0.0f to Color.Transparent,
                            0.08f to Color.Black,
                            0.92f to Color.Black,
                            1.0f to Color.Transparent
                        ),
                        blendMode = BlendMode.DstIn
                    )
                }
        ) {
            val shiftPx = if (singleWidthPx > 0) -(progress * singleWidthPx).roundToInt() else 0
            Row(
                verticalAlignment = Alignment.CenterVertically,
                modifier = Modifier
                    .wrapContentWidth(unbounded = true, align = Alignment.Start)
                    .offset { IntOffset(shiftPx, 0) }
            ) {
                Text(
                    text = text,
                    fontFamily = FontFamily.Serif,
                    fontSize = 12.5.sp,
                    color = BaizeColors.InkSecondary,
                    maxLines = 1,
                    softWrap = false,
                    modifier = Modifier.onSizeChanged { singleWidthPx = it.width }
                )
                Text(
                    text = text,
                    fontFamily = FontFamily.Serif,
                    fontSize = 12.5.sp,
                    color = BaizeColors.InkSecondary,
                    maxLines = 1,
                    softWrap = false
                )
            }
        }
    }
}

@Composable
private fun GearMinuteWheelPicker(
    initialMinute: Int,
    onMinuteSelected: (Int) -> Unit
) {
    val haptic = LocalHapticFeedback.current
    val scope = rememberCoroutineScope()
    val itemHeight = 32.dp
    val visibleCount = 5
    val wheelHeight = itemHeight * visibleCount
    val verticalPad = itemHeight * (visibleCount / 2)
    val itemHeightPx = with(LocalDensity.current) { itemHeight.toPx() }

    val listState = rememberLazyListState(initialFirstVisibleItemIndex = initialMinute.coerceIn(0, 55))
    val flingBehavior = rememberSnapFlingBehavior(lazyListState = listState)

    val centerMinute by remember {
        derivedStateOf {
            val layout = listState.layoutInfo
            if (layout.visibleItemsInfo.isEmpty()) {
                initialMinute.coerceIn(0, 55)
            } else {
                val viewportCenter = (layout.viewportStartOffset + layout.viewportEndOffset) / 2
                layout.visibleItemsInfo
                    .minByOrNull { abs((it.offset + it.size / 2) - viewportCenter) }
                    ?.index
                    ?.coerceIn(0, 55) ?: 0
            }
        }
    }

    var initialized by remember { mutableStateOf(false) }
    LaunchedEffect(centerMinute) {
        if (initialized) {
            runCatching { haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove) }
            onMinuteSelected(centerMinute)
        } else {
            initialized = true
        }
    }

    Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(Color(0x52FFFFFF))
            .border(1.dp, Color(0xAAFFFFFF), RoundedCornerShape(16.dp))
            .padding(horizontal = 14.dp, vertical = 8.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(
                text = "上翻至 0 · 下翻至 55 分钟",
                fontSize = 10.5.sp,
                fontFamily = FontFamily.Serif,
                color = BaizeColors.InkMuted
            )
            Text(
                text = if (centerMinute == 0) "循环播放" else "${centerMinute} 分钟",
                fontSize = 11.5.sp,
                fontFamily = FontFamily.Serif,
                fontWeight = FontWeight.SemiBold,
                color = BaizeColors.AccentText
            )
        }

        Spacer(Modifier.height(4.dp))

        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .fillMaxWidth()
                .height(wheelHeight)
        ) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(itemHeight)
                    .clip(RoundedCornerShape(10.dp))
                    .background(Color(0x385CB5CE))
                    .border(1.dp, BaizeColors.BiQing.copy(alpha = 0.55f), RoundedCornerShape(10.dp))
            )

            Canvas(modifier = Modifier.fillMaxSize()) {
                val tickCount = 9
                val stepY = size.height / (tickCount + 1)
                for (i in 1..tickCount) {
                    val y = stepY * i
                    val isCenter = i == (tickCount + 1) / 2
                    val tickLen = if (isCenter) 14.dp.toPx() else 7.dp.toPx()
                    val alpha = if (isCenter) 0.85f else 0.30f
                    val color = BaizeColors.TealAction.copy(alpha = alpha)
                    val sw = if (isCenter) 1.8.dp.toPx() else 1.1.dp.toPx()
                    drawLine(color, Offset(6.dp.toPx(), y), Offset(6.dp.toPx() + tickLen, y), sw, StrokeCap.Round)
                    drawLine(color, Offset(size.width - 6.dp.toPx() - tickLen, y), Offset(size.width - 6.dp.toPx(), y), sw, StrokeCap.Round)
                }
            }

            LazyColumn(
                state = listState,
                flingBehavior = flingBehavior,
                contentPadding = PaddingValues(vertical = verticalPad),
                horizontalAlignment = Alignment.CenterHorizontally,
                modifier = Modifier.fillMaxSize()
            ) {
                items(count = 56, key = { it }) { minute ->
                    val itemOffsetRatio by remember(minute) {
                        derivedStateOf {
                            val layout = listState.layoutInfo
                            val itemInfo = layout.visibleItemsInfo.firstOrNull { it.index == minute }
                            if (itemInfo == null || itemHeightPx <= 0f) {
                                2f
                            } else {
                                val vpCenter = (layout.viewportStartOffset + layout.viewportEndOffset) * 0.5f
                                val itemCenter = itemInfo.offset + itemInfo.size * 0.5f
                                ((itemCenter - vpCenter) / (itemHeightPx * 2.2f)).coerceIn(-1.2f, 1.2f)
                            }
                        }
                    }
                    val absRatio = abs(itemOffsetRatio).coerceIn(0f, 1f)
                    val isSelected = minute == centerMinute

                    Box(
                        contentAlignment = Alignment.Center,
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(itemHeight)
                            .graphicsLayer {
                                rotationX = -itemOffsetRatio * 38f
                                val sc = 1.06f - absRatio * 0.24f
                                scaleX = sc
                                scaleY = sc
                                alpha = (1f - absRatio * 0.72f).coerceIn(0.22f, 1f)
                            }
                            .clickable {
                                scope.launch { listState.animateScrollToItem(minute) }
                                onMinuteSelected(minute)
                            }
                    ) {
                        Text(
                            text = if (minute == 0) "0 分钟 · 循环" else "${minute} 分钟",
                            fontFamily = FontFamily.Serif,
                            fontWeight = if (isSelected) FontWeight.SemiBold else FontWeight.Normal,
                            fontSize = if (isSelected) 15.sp else 13.5.sp,
                            color = if (isSelected) BaizeColors.InkPrimary else BaizeColors.InkSecondary
                        )
                    }
                }
            }
        }
    }
}

private fun formatAudioTimeMs(ms: Int): String {
    val totalSec = (ms / 1000).coerceAtLeast(0)
    val min = totalSec / 60
    val sec = totalSec % 60
    return String.format(Locale.CHINA, "%02d:%02d", min, sec)
}
