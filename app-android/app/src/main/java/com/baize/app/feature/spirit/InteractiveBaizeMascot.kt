package com.baize.app.feature.spirit

import androidx.compose.animation.core.*
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import com.baize.app.R
import com.baize.app.ui.components.BaizeStageAura
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.sin
import kotlin.random.Random

private enum class ParticleKind { STAR, SPIRIT_ORB, PETAL, NOTE, RIPPLE }

private data class TouchParticle(
    val id: Long,
    val kind: ParticleKind,
    val startX: Float,
    val startY: Float,
    val vx: Float,
    val vy: Float,
    val sizePx: Float,
    val color: Color,
    val bornMs: Long,
    val lifeMs: Long = 1100L,
    val phase: Float = Random.nextFloat() * 6.28f
)

/**
 * 灵兽白泽双图层骨骼分离舞台组件（严格遵循最新设计要求）：
 * - 身体层 (baize_body) 全程 100% 端坐静止不动；
 * - 头部层 (baize_head) 常态端正 0° 不歪，仅在点击或滑动抚摸时围绕颈部支点灵动歪脑袋；
 * - 取消一切其余造型切换，全程保持唯一清透嫩粉大眼与纯净无嘴造型。
 */
@Composable
fun InteractiveBaizeMascot(
    externalExpression: String,
    autoStrokeSeq: Int,
    onTouchFeedback: (zoneTag: String, bubbleText: String, newExpr: String) -> Unit,
    modifier: Modifier = Modifier,
    neckPivotX: Float = 0.500f,
    neckPivotY: Float = 0.579f
) {
    val scope = rememberCoroutineScope()
    var boxSize by remember { mutableStateOf(IntSize(600, 600)) }
    var lastTapTimeMs by remember { mutableLongStateOf(0L) }
    var nextCenterDir by remember { mutableFloatStateOf(1f) }

    // 仅控制头部旋转角（常态严格 0f 不歪，身体层完全不参与任何位移或旋转）
    val headTiltDeg = remember { Animatable(0f) }

    val particles = remember { mutableStateListOf<TouchParticle>() }
    var frameClockMs by remember { mutableLongStateOf(0L) }

    // 外部神态变更时驱动头部做轻柔灵动微倾回正，消除未使用参数同时增强生命感
    LaunchedEffect(externalExpression) {
        if (externalExpression != "calm") {
            val deg = if (externalExpression == "happy" || externalExpression == "proud") 5.5f else -4.5f
            headTiltDeg.animateTo(deg, tween(180))
            headTiltDeg.animateTo(0f, tween(340))
        }
    }

    LaunchedEffect(particles.size > 0) {
        if (particles.isEmpty()) return@LaunchedEffect
        while (particles.isNotEmpty()) {
            withInfiniteAnimationFrameMillis { now ->
                frameClockMs = now
                particles.removeAll { now - it.bornMs > it.lifeMs }
            }
        }
    }

    fun nowMs(): Long = System.nanoTime() / 1_000_000L

    fun spawnParticles(
        x: Float,
        y: Float,
        count: Int,
        kinds: List<ParticleKind>,
        addRipple: Boolean = true
    ) {
        val t = nowMs()
        frameClockMs = t
        if (addRipple) {
            particles.add(
                TouchParticle(
                    id = Random.nextLong(),
                    kind = ParticleKind.RIPPLE,
                    startX = x,
                    startY = y,
                    vx = 0f,
                    vy = 0f,
                    sizePx = 54f,
                    color = Color(0xFFFFB8CC),
                    bornMs = t,
                    lifeMs = 680L
                )
            )
        }
        val palette = listOf(
            Color(0xFFFFB8CC),       // 嫩樱花粉
            BaizeColors.ShiYangJin,  // 十样锦柔粉
            BaizeColors.BiQing,      // 碧青灵光
            BaizeColors.ShiQing,     // 石青莹光
            Color(0xFFFFFFFF)        // 冰晶银白
        )
        repeat(count) { i ->
            val angle = (-PI * 0.88) + (PI * 0.76) * (i.toFloat() / count.coerceAtLeast(1)) + (Random.nextFloat() - 0.5f) * 0.42
            val speed = 48f + Random.nextFloat() * 68f
            particles.add(
                TouchParticle(
                    id = Random.nextLong(),
                    kind = kinds[i % kinds.size],
                    startX = x + (Random.nextFloat() - 0.5f) * 24f,
                    startY = y + (Random.nextFloat() - 0.5f) * 16f,
                    vx = (cos(angle) * speed).toFloat(),
                    vy = (sin(angle) * speed - 40f).toFloat(),
                    sizePx = 13f + Random.nextFloat() * 7f,
                    color = palette.random(),
                    bornMs = t,
                    lifeMs = 980L + Random.nextLong(340L)
                )
            )
        }
    }

    // 底部「抚摸顺毛」按钮：仅头部左右轻柔歪动，身子稳稳不动
    LaunchedEffect(autoStrokeSeq) {
        if (autoStrokeSeq <= 0) return@LaunchedEffect
        onTouchFeedback("轻抚顺毛", "……手法倒还温润。本瑞兽便许你多抚片刻。", "calm")
        val cx = boxSize.width * 0.5f
        val cy = boxSize.height * 0.28f
        repeat(3) { step ->
            val dir = if (step % 2 == 0) 1f else -1f
            spawnParticles(cx + dir * 36f, cy, 3, listOf(ParticleKind.STAR, ParticleKind.SPIRIT_ORB, ParticleKind.PETAL), addRipple = step == 0)
            headTiltDeg.animateTo(dir * 10.5f, tween(340, easing = FastOutSlowInEasing))
        }
        headTiltDeg.animateTo(0f, spring(Spring.DampingRatioNoBouncy, Spring.StiffnessLow))
    }

    BaizeStageAura(modifier = modifier) {
        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .size(222.dp)
                .onSizeChanged { if (it.width > 0 && it.height > 0) boxSize = it }
                .pointerInput(Unit) {
                    awaitEachGesture {
                        val down = awaitFirstDown(requireUnconsumed = false)
                        val startPos = down.position
                        var lastPos = startPos
                        var totalDrag = 0f
                        var isDraggingRub = false
                        var lastParticleEmitMs = 0L

                        while (true) {
                            val event = awaitPointerEvent()
                            val change = event.changes.firstOrNull { it.id == down.id } ?: break
                            if (!change.pressed) break

                            val delta = change.position - lastPos
                            lastPos = change.position
                            totalDrag += hypot(delta.x, delta.y)

                            if (totalDrag > 18f) {
                                if (!isDraggingRub) {
                                    isDraggingRub = true
                                    onTouchFeedback(
                                        "轻抚顺毛",
                                        "……手法倒还轻柔，桌边灵犀也正静静听着呢。",
                                        "calm"
                                    )
                                }
                                change.consume()
                                val relX = ((change.position.x / size.width.coerceAtLeast(1)) - 0.5f) * 2f
                                scope.launch {
                                    headTiltDeg.snapTo((relX * 12.5f).coerceIn(-13.5f, 13.5f))
                                }
                                val now = nowMs()
                                if (now - lastParticleEmitMs > 115L) {
                                    lastParticleEmitMs = now
                                    spawnParticles(
                                        change.position.x,
                                        change.position.y,
                                        2,
                                        listOf(ParticleKind.STAR, ParticleKind.SPIRIT_ORB, ParticleKind.PETAL),
                                        addRipple = false
                                    )
                                }
                            }
                        }

                        if (isDraggingRub) {
                            scope.launch {
                                headTiltDeg.animateTo(0f, spring(Spring.DampingRatioNoBouncy, Spring.StiffnessLow))
                            }
                        } else {
                            val tapTime = nowMs()
                            val isDoubleTap = (tapTime - lastTapTimeMs) < 320L
                            lastTapTimeMs = tapTime

                            val nx = (startPos.x / size.width.coerceAtLeast(1)).coerceIn(0f, 1f)
                            val ny = (startPos.y / size.height.coerceAtLeast(1)).coerceIn(0f, 1f)

                            if (isDoubleTap) {
                                // 双击：仅头部左右灵动双歪头，身体不动
                                onTouchFeedback(
                                    "灵犀共鸣",
                                    "灵犀既通，四时皆安——无论何时，白泽都在你身侧。",
                                    "calm"
                                )
                                spawnParticles(
                                    size.width * 0.5f,
                                    size.height * 0.36f,
                                    9,
                                    listOf(ParticleKind.STAR, ParticleKind.SPIRIT_ORB, ParticleKind.PETAL)
                                )
                                scope.launch {
                                    headTiltDeg.animateTo(-11.5f, tween(210, easing = FastOutSlowInEasing))
                                    headTiltDeg.animateTo(11.5f, tween(260, easing = FastOutSlowInEasing))
                                    delay(500)
                                    headTiltDeg.animateTo(0f, spring(Spring.DampingRatioNoBouncy, Spring.StiffnessLow))
                                }
                            } else {
                                // 单击：按点击方位决定歪脑袋方向，身子纹丝不动
                                val tiltTarget = when {
                                    nx < 0.42f -> -11.5f
                                    nx > 0.58f -> 11.5f
                                    else -> {
                                        val d = nextCenterDir
                                        nextCenterDir = -nextCenterDir
                                        d * 11.5f
                                    }
                                }
                                val (tag, msg, pKinds) = when {
                                    ny < 0.30f -> Triple(
                                        "轻触灵角",
                                        "灵角通晓星象，莫要随手轻叩……不过若是你，倒也无妨。",
                                        listOf(ParticleKind.STAR, ParticleKind.SPIRIT_ORB)
                                    )
                                    ny in 0.24f..0.54f && (nx < 0.28f || nx > 0.72f) -> Triple(
                                        "轻触长耳",
                                        "风声与你的心事，我都一字不落地听着呢。",
                                        listOf(ParticleKind.NOTE, ParticleKind.STAR)
                                    )
                                    ny in 0.30f..0.60f -> Triple(
                                        "轻点花钿",
                                        "眉心花钿映着你的气色呢——今日神思可还清明？",
                                        listOf(ParticleKind.SPIRIT_ORB, ParticleKind.STAR)
                                    )
                                    else -> Triple(
                                        "轻触白泽",
                                        "流云生辉，愿今日烦忧皆随清风散去。",
                                        listOf(ParticleKind.PETAL, ParticleKind.SPIRIT_ORB)
                                    )
                                }
                                onTouchFeedback(tag, msg, "calm")
                                spawnParticles(startPos.x, startPos.y, 5, pKinds)
                                scope.launch {
                                    headTiltDeg.animateTo(tiltTarget, tween(220, easing = FastOutSlowInEasing))
                                    delay(950)
                                    headTiltDeg.animateTo(0f, spring(Spring.DampingRatioNoBouncy, Spring.StiffnessLow))
                                }
                            }
                        }
                    }
                }
        ) {
            // 底层：身体、前爪、粉脚垫与云尾 —— 100% 静止端坐不动
            Image(
                painter = painterResource(id = R.drawable.baize_body),
                contentDescription = null,
                contentScale = ContentScale.Fit,
                modifier = Modifier.size(214.dp)
            )

            // 顶层：仅头部围绕颈部支点平滑歪脑袋，眼睛与无嘴造型全程恒定不变
            Image(
                painter = painterResource(id = R.drawable.baize_head),
                contentDescription = "灵兽白泽",
                contentScale = ContentScale.Fit,
                modifier = Modifier
                    .size(214.dp)
                    .graphicsLayer {
                        transformOrigin = TransformOrigin(neckPivotX, neckPivotY)
                        rotationZ = headTiltDeg.value
                    }
            )

            // 60fps 嫩粉与碧青灵光粒子层
            Canvas(modifier = Modifier.fillMaxSize()) {
                val now = frameClockMs
                particles.forEach { p ->
                    val elapsed = (now - p.bornMs).coerceAtLeast(0L)
                    val progress = (elapsed.toFloat() / p.lifeMs.toFloat()).coerceIn(0f, 1f)
                    val alpha = (1f - progress * progress).coerceIn(0f, 1f)
                    val tSec = elapsed / 1000f

                    if (p.kind == ParticleKind.RIPPLE) {
                        val r = 12f + progress * p.sizePx
                        drawCircle(
                            color = p.color.copy(alpha = alpha * 0.52f),
                            radius = r,
                            center = Offset(p.startX, p.startY),
                            style = Stroke(width = 1.6.dp.toPx() * (1f - progress * 0.5f))
                        )
                    } else {
                        val sway = sin(tSec * 4.8f + p.phase) * 8f
                        val px = p.startX + p.vx * tSec + sway
                        val py = p.startY + p.vy * tSec
                        val curSize = p.sizePx * (0.75f + 0.30f * sin(progress * PI).toFloat())

                        when (p.kind) {
                            ParticleKind.STAR -> drawFourPointStar(Offset(px, py), curSize * 0.68f, p.color.copy(alpha = alpha))
                            ParticleKind.SPIRIT_ORB -> {
                                drawCircle(p.color.copy(alpha = alpha * 0.35f), radius = curSize * 0.58f, center = Offset(px, py))
                                drawCircle(Color.White.copy(alpha = alpha * 0.90f), radius = curSize * 0.24f, center = Offset(px, py))
                            }
                            ParticleKind.PETAL -> {
                                rotate(degrees = progress * 140f + p.phase * 40f, pivot = Offset(px, py)) {
                                    drawOval(
                                        color = p.color.copy(alpha = alpha * 0.85f),
                                        topLeft = Offset(px - curSize * 0.48f, py - curSize * 0.25f),
                                        size = Size(curSize * 0.96f, curSize * 0.50f)
                                    )
                                }
                            }
                            ParticleKind.NOTE -> {
                                val c = p.color.copy(alpha = alpha)
                                drawCircle(c, radius = curSize * 0.22f, center = Offset(px - 2f, py + 4f))
                                drawLine(c, Offset(px + curSize * 0.16f, py + 4f), Offset(px + curSize * 0.16f, py - curSize * 0.52f), strokeWidth = 2.0f)
                                drawLine(c, Offset(px + curSize * 0.16f, py - curSize * 0.52f), Offset(px + curSize * 0.50f, py - curSize * 0.36f), strokeWidth = 2.2f)
                            }
                            else -> {}
                        }
                    }
                }
            }
        }
    }
}

private fun DrawScope.drawFourPointStar(center: Offset, r: Float, color: Color) {
    val inner = r * 0.24f
    val x = center.x
    val y = center.y
    val path = Path().apply {
        moveTo(x, y - r)
        quadraticBezierTo(x + inner, y - inner, x + r, y)
        quadraticBezierTo(x + inner, y + inner, x, y + r)
        quadraticBezierTo(x - inner, y + inner, x - r, y)
        quadraticBezierTo(x - inner, y - inner, x, y - r)
        close()
    }
    drawPath(path, color = color)
}
