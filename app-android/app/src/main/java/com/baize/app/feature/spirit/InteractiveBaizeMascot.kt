package com.baize.app.feature.spirit

import android.content.Context
import android.graphics.Bitmap
import android.graphics.SurfaceTexture
import android.media.MediaMetadataRetriever
import android.media.MediaPlayer
import android.net.Uri
import android.view.Surface
import android.view.TextureView
import androidx.annotation.RawRes
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.animation.core.withInfiniteAnimationFrameMillis
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.baize.app.R
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.min
import kotlin.math.sin
import kotlin.random.Random

/**
 * 白泽五组实拍/精绘动作视频状态（全静默无音轨、720x1280、首尾坐姿高度一致）。
 */
enum class BaizeMotionState(
    @RawRes val rawResId: Int,
    val isLooping: Boolean
) {
    IDLE(R.raw.baize_anim_idle, isLooping = true),
    LISTEN(R.raw.baize_anim_listen, isLooping = true),
    HAPPY(R.raw.baize_anim_happy, isLooping = false),
    SAD(R.raw.baize_anim_sad, isLooping = false),
    ENCOURAGE(R.raw.baize_anim_encourage, isLooping = false)
}

fun resolveBaizeMotion(
    expression: String?,
    isListening: Boolean = false,
    isThinking: Boolean = false
): BaizeMotionState {
    return when (expression?.lowercase()) {
        "happy", "giggle", "surprised" -> BaizeMotionState.HAPPY
        "sad", "empathetic" -> BaizeMotionState.SAD
        "encourage", "proud" -> BaizeMotionState.ENCOURAGE
        "thinking" -> BaizeMotionState.LISTEN
        else -> if (isListening || isThinking) BaizeMotionState.LISTEN else BaizeMotionState.IDLE
    }
}

private data class BaizePosterAssets(
    val bitmap: ImageBitmap,
    val topEdgeColor: Color,
    val bottomEdgeColor: Color
)

private object BaizeVideoPosterCache {
    @Volatile
    private var cached: BaizePosterAssets? = null

    suspend fun getOrLoad(context: Context): BaizePosterAssets? {
        cached?.let { return it }
        return withContext(Dispatchers.IO) {
            cached?.let { return@withContext it }
            val mmr = MediaMetadataRetriever()
            try {
                val uri = Uri.parse("android.resource://${context.packageName}/${R.raw.baize_anim_idle}")
                mmr.setDataSource(context, uri)
                val bmp: Bitmap? = mmr.getFrameAtTime(0L, MediaMetadataRetriever.OPTION_CLOSEST_SYNC)
                if (bmp != null) {
                    val w = bmp.width.coerceAtLeast(1)
                    val h = bmp.height.coerceAtLeast(1)
                    val topPixel = bmp.getPixel(w / 2, (h * 0.02f).toInt().coerceIn(0, h - 1))
                    val bottomPixel = bmp.getPixel(w / 2, (h * 0.98f).toInt().coerceIn(0, h - 1))
                    BaizePosterAssets(
                        bitmap = bmp.asImageBitmap(),
                        topEdgeColor = Color(topPixel),
                        bottomEdgeColor = Color(bottomPixel)
                    ).also { cached = it }
                } else {
                    null
                }
            } catch (_: Throwable) {
                null
            } finally {
                runCatching { mmr.release() }
            }
        }
    }
}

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
    val lifeMs: Long = 1050L,
    val phase: Float = Random.nextFloat() * 6.28f
)

/**
 * 白泽双槽位无缝交叉淡切视频舞台（零黑闪 / 零音轨干扰 / 20:9 不裁耳 + 上下边缘无痕融合）：
 * - 底层静态首帧海报：启动 0ms 即显，彻底杜绝首帧黑屏；
 * - 槽 A（常驻层）：循环播放 baize_anim_idle（呼吸+眨眼+摇尾），不申请 AudioFocus，零音量；
 * - 槽 B（动作层）：收到情绪/倾听/互动状态后后台 prepareAsync，首帧出画后 180ms 淡入覆盖槽 A；
 *   单次动作（开心/难过/鼓励）播完 4s 回归基准坐姿后 220ms 淡回槽 A 并立即 release 释放解码器；
 * - 顶层手势与 60fps 灵光粒子层：支持滑动顺毛、双击鼓励、轻触灵角/长耳/脚垫触发真实动作与震动反馈。
 */
@Composable
fun BaizeVideoStage(
    motionState: BaizeMotionState,
    motionTriggerSeq: Int,
    onMotionCompleted: (BaizeMotionState) -> Unit,
    onTouchFeedback: (zoneTag: String, bubbleText: String, targetMotion: BaizeMotionState) -> Unit,
    modifier: Modifier = Modifier
) {
    val context = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val haptic = LocalHapticFeedback.current
    val scope = rememberCoroutineScope()

    var poster by remember { mutableStateOf<BaizePosterAssets?>(null) }
    LaunchedEffect(Unit) {
        poster = BaizeVideoPosterCache.getOrLoad(context)
    }

    // 槽 A：常驻 Idle 播放器状态
    var idleSurface by remember { mutableStateOf<Surface?>(null) }
    var idlePlayer by remember { mutableStateOf<MediaPlayer?>(null) }
    var idleReady by remember { mutableStateOf(false) }

    // 槽 B：情绪/倾听覆盖层播放器状态
    var actionSurface by remember { mutableStateOf<Surface?>(null) }
    var actionPlayer by remember { mutableStateOf<MediaPlayer?>(null) }
    var actionReady by remember { mutableStateOf(false) }
    var actionVisibleTarget by remember { mutableStateOf(false) }

    val actionAlpha by animateFloatAsState(
        targetValue = if (actionReady && actionVisibleTarget) 1f else 0f,
        animationSpec = tween(durationMillis = if (actionVisibleTarget) 180 else 220),
        label = "baize_action_crossfade"
    )

    val idleAlpha by animateFloatAsState(
        targetValue = if (idleReady) 1f else 0f,
        animationSpec = tween(durationMillis = 180),
        label = "baize_idle_fadein"
    )

    var stageSize by remember { mutableStateOf(IntSize(720, 1280)) }
    var lastTapTimeMs by remember { mutableLongStateOf(0L) }
    val particles = remember { mutableStateListOf<TouchParticle>() }
    var frameClockMs by remember { mutableLongStateOf(0L) }

    fun releaseActionPlayer() {
        val old = actionPlayer
        actionPlayer = null
        if (old != null) {
            runCatching {
                if (old.isPlaying) old.stop()
                old.reset()
                old.release()
            }
        }
    }

    // 槽 A 初始化：Surface 就绪后启动常驻 Idle 循环
    DisposableEffect(idleSurface) {
        val surf = idleSurface
        if (surf == null) {
            onDispose {}
        } else {
            val mp = MediaPlayer()
            idlePlayer = mp
            runCatching {
                val uri = Uri.parse("android.resource://${context.packageName}/${BaizeMotionState.IDLE.rawResId}")
                mp.setDataSource(context, uri)
                mp.setSurface(surf)
                mp.isLooping = true
                mp.setVolume(0f, 0f)
                mp.setVideoScalingMode(MediaPlayer.VIDEO_SCALING_MODE_SCALE_TO_FIT)
                mp.setOnInfoListener { _, what, _ ->
                    if (what == MediaPlayer.MEDIA_INFO_VIDEO_RENDERING_START) {
                        idleReady = true
                    }
                    false
                }
                mp.setOnPreparedListener { player ->
                    player.setVolume(0f, 0f)
                    player.start()
                    scope.launch {
                        delay(80)
                        idleReady = true
                    }
                }
                mp.prepareAsync()
            }
            onDispose {
                idleReady = false
                if (idlePlayer === mp) idlePlayer = null
                runCatching {
                    if (mp.isPlaying) mp.stop()
                    mp.release()
                }
            }
        }
    }

    // 槽 B 驱动：状态切换到非 IDLE 或重复触发同一情绪时，预加载并在首帧出画后交叉淡切
    LaunchedEffect(motionState, motionTriggerSeq, actionSurface) {
        val surf = actionSurface
        if (motionState == BaizeMotionState.IDLE || surf == null) {
            actionVisibleTarget = false
            delay(230)
            actionReady = false
            releaseActionPlayer()
            return@LaunchedEffect
        }

        // 先收起上一动作避免闪帧，再准备新动作
        actionVisibleTarget = false
        actionReady = false
        releaseActionPlayer()

        val mp = MediaPlayer()
        actionPlayer = mp
        var revealed = false

        fun revealOverlay() {
            if (!revealed && actionPlayer === mp) {
                revealed = true
                actionReady = true
                actionVisibleTarget = true
            }
        }

        runCatching {
            val uri = Uri.parse("android.resource://${context.packageName}/${motionState.rawResId}")
            mp.setDataSource(context, uri)
            mp.setSurface(surf)
            mp.isLooping = motionState.isLooping
            mp.setVolume(0f, 0f)
            mp.setVideoScalingMode(MediaPlayer.VIDEO_SCALING_MODE_SCALE_TO_FIT)
            mp.setOnInfoListener { _, what, _ ->
                if (what == MediaPlayer.MEDIA_INFO_VIDEO_RENDERING_START) {
                    revealOverlay()
                }
                false
            }
            mp.setOnPreparedListener { player ->
                if (actionPlayer !== mp) {
                    runCatching { player.release() }
                    return@setOnPreparedListener
                }
                player.setVolume(0f, 0f)
                player.start()
                scope.launch {
                    delay(95)
                    revealOverlay()
                }
            }
            if (!motionState.isLooping) {
                mp.setOnCompletionListener {
                    if (actionPlayer === mp) {
                        scope.launch {
                            actionVisibleTarget = false
                            delay(230)
                            if (actionPlayer === mp) {
                                actionReady = false
                                releaseActionPlayer()
                                onMotionCompleted(motionState)
                            }
                        }
                    }
                }
            }
            mp.setOnErrorListener { _, _, _ ->
                if (actionPlayer === mp) {
                    actionVisibleTarget = false
                    actionReady = false
                    releaseActionPlayer()
                    onMotionCompleted(motionState)
                }
                true
            }
            mp.prepareAsync()
        }.onFailure {
            releaseActionPlayer()
            onMotionCompleted(motionState)
        }
    }

    // 生命周期联动：退后台暂停渲染省电，回前台自动恢复
    DisposableEffect(lifecycle) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_PAUSE -> {
                    runCatching { if (idlePlayer?.isPlaying == true) idlePlayer?.pause() }
                    runCatching { if (actionPlayer?.isPlaying == true) actionPlayer?.pause() }
                }
                Lifecycle.Event.ON_RESUME -> {
                    runCatching { if (idleReady && idlePlayer?.isPlaying == false) idlePlayer?.start() }
                    runCatching { if (actionReady && actionVisibleTarget && actionPlayer?.isPlaying == false) actionPlayer?.start() }
                }
                else -> Unit
            }
        }
        lifecycle.addObserver(observer)
        onDispose {
            lifecycle.removeObserver(observer)
            releaseActionPlayer()
            runCatching { idleSurface?.release() }
            runCatching { actionSurface?.release() }
            idleSurface = null
            actionSurface = null
        }
    }

    // 60fps 触控粒子驱动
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
                    sizePx = 58f,
                    color = Color(0xFFFFB8CC),
                    bornMs = t,
                    lifeMs = 660L
                )
            )
        }
        val palette = listOf(
            Color(0xFFFFB8CC),
            BaizeColors.ShiYangJin,
            BaizeColors.BiQing,
            Color(0xFFFFDF8E),
            Color(0xFFFFFFFF)
        )
        repeat(count) { i ->
            val angle = (-PI * 0.88) + (PI * 0.76) * (i.toFloat() / count.coerceAtLeast(1)) + (Random.nextFloat() - 0.5f) * 0.42
            val speed = 52f + Random.nextFloat() * 72f
            particles.add(
                TouchParticle(
                    id = Random.nextLong(),
                    kind = kinds[i % kinds.size],
                    startX = x + (Random.nextFloat() - 0.5f) * 26f,
                    startY = y + (Random.nextFloat() - 0.5f) * 18f,
                    vx = (cos(angle) * speed).toFloat(),
                    vy = (sin(angle) * speed - 44f).toFloat(),
                    sizePx = 14f + Random.nextFloat() * 8f,
                    color = palette.random(),
                    bornMs = t,
                    lifeMs = 960L + Random.nextLong(320L)
                )
            )
        }
    }

    BoxWithConstraints(
        contentAlignment = Alignment.Center,
        modifier = modifier.fillMaxSize()
    ) {
        // 保持 9:16 完整宽度居中（超长 20:9 全面屏绝不裁切白泽双耳；超宽平板自动按高度自适应）
        val targetWidth = min(maxWidth.value, maxHeight.value * 9f / 16f).dp
        val targetHeight = (targetWidth.value * 16f / 9f).dp

        Box(
            contentAlignment = Alignment.Center,
            modifier = Modifier
                .width(targetWidth)
                .height(targetHeight)
                .onSizeChanged { if (it.width > 0 && it.height > 0) stageSize = it }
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

                            if (totalDrag > 22f) {
                                if (!isDraggingRub) {
                                    isDraggingRub = true
                                    runCatching { haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove) }
                                    onTouchFeedback(
                                        "轻抚顺毛",
                                        "绒毛被你顺得好舒服呀，白泽开心得直晃尾巴～",
                                        BaizeMotionState.HAPPY
                                    )
                                }
                                change.consume()
                                val now = nowMs()
                                if (now - lastParticleEmitMs > 110L) {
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

                        if (!isDraggingRub) {
                            val nx = (startPos.x / stageSize.width.coerceAtLeast(1)).coerceIn(0f, 1f)
                            val ny = (startPos.y / stageSize.height.coerceAtLeast(1)).coerceIn(0f, 1f)
                            // 仅在白泽身体所在核心热区响应触控，避免空白处误触
                            if (ny in 0.25f..0.76f && nx in 0.10f..0.90f) {
                                val tapTime = nowMs()
                                val isDoubleTap = (tapTime - lastTapTimeMs) < 340L
                                lastTapTimeMs = tapTime
                                runCatching { haptic.performHapticFeedback(HapticFeedbackType.LongPress) }

                                if (isDoubleTap) {
                                    spawnParticles(
                                        stageSize.width * 0.5f,
                                        stageSize.height * 0.45f,
                                        10,
                                        listOf(ParticleKind.STAR, ParticleKind.SPIRIT_ORB, ParticleKind.PETAL)
                                    )
                                    onTouchFeedback(
                                        "灵犀打气",
                                        "灵犀相通啦！白泽给你竖起大拇指，今天一定顺顺利利～",
                                        BaizeMotionState.ENCOURAGE
                                    )
                                } else {
                                    val (tag, msg, motion, kinds) = when {
                                        ny < 0.38f -> Quad(
                                            "轻触灵角",
                                            "灵角闪闪发光啦！想聊什么都可以直接说给我听～",
                                            BaizeMotionState.ENCOURAGE,
                                            listOf(ParticleKind.STAR, ParticleKind.SPIRIT_ORB)
                                        )
                                        ny in 0.38f..0.54f && (nx < 0.30f || nx > 0.70f) -> Quad(
                                            "轻触长耳",
                                            "耳朵竖起来啦，风声和你的心事我都一字不落地听着呢。",
                                            BaizeMotionState.LISTEN,
                                            listOf(ParticleKind.NOTE, ParticleKind.STAR)
                                        )
                                        ny > 0.60f -> Quad(
                                            "轻戳脚垫",
                                            "嘿嘿，粉粉的脚垫好痒呀，被你逗笑啦！",
                                            BaizeMotionState.HAPPY,
                                            listOf(ParticleKind.PETAL, ParticleKind.STAR)
                                        )
                                        else -> Quad(
                                            "轻触白泽",
                                            "我在呢～随时开口和我说说今天的事吧。",
                                            BaizeMotionState.HAPPY,
                                            listOf(ParticleKind.SPIRIT_ORB, ParticleKind.PETAL)
                                        )
                                    }
                                    spawnParticles(startPos.x, startPos.y, 6, kinds)
                                    onTouchFeedback(tag, msg, motion)
                                }
                            }
                        }
                    }
                }
        ) {
            // 0. 底层首帧静态海报兜底（零黑屏闪烁）
            poster?.let { p ->
                Image(
                    bitmap = p.bitmap,
                    contentDescription = "灵兽白泽",
                    contentScale = ContentScale.Fit,
                    modifier = Modifier.fillMaxSize()
                )
            }

            // 1. 槽 A：常驻呼吸眨眼视频层
            AndroidView(
                factory = { ctx ->
                    TextureView(ctx).apply {
                        isOpaque = false
                        surfaceTextureListener = object : TextureView.SurfaceTextureListener {
                            override fun onSurfaceTextureAvailable(st: SurfaceTexture, w: Int, h: Int) {
                                idleSurface = Surface(st)
                            }
                            override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, w: Int, h: Int) = Unit
                            override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean {
                                idleSurface?.release()
                                idleSurface = null
                                return true
                            }
                            override fun onSurfaceTextureUpdated(st: SurfaceTexture) = Unit
                        }
                    }
                },
                modifier = Modifier
                    .fillMaxSize()
                    .graphicsLayer { alpha = idleAlpha }
            )

            // 2. 槽 B：情绪/倾听覆盖视频层（首帧就绪后 180ms 淡入）
            AndroidView(
                factory = { ctx ->
                    TextureView(ctx).apply {
                        isOpaque = false
                        surfaceTextureListener = object : TextureView.SurfaceTextureListener {
                            override fun onSurfaceTextureAvailable(st: SurfaceTexture, w: Int, h: Int) {
                                actionSurface = Surface(st)
                            }
                            override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, w: Int, h: Int) = Unit
                            override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean {
                                actionSurface?.release()
                                actionSurface = null
                                return true
                            }
                            override fun onSurfaceTextureUpdated(st: SurfaceTexture) = Unit
                        }
                    }
                },
                modifier = Modifier
                    .fillMaxSize()
                    .graphicsLayer { alpha = actionAlpha }
            )

            // 3. 60fps 触控星芒与花瓣灵光粒子层
            Canvas(modifier = Modifier.fillMaxSize()) {
                val now = frameClockMs
                particles.forEach { p ->
                    val elapsed = (now - p.bornMs).coerceAtLeast(0L)
                    val progress = (elapsed.toFloat() / p.lifeMs.toFloat()).coerceIn(0f, 1f)
                    val alpha = (1f - progress * progress).coerceIn(0f, 1f)
                    val tSec = elapsed / 1000f

                    if (p.kind == ParticleKind.RIPPLE) {
                        val r = 14f + progress * p.sizePx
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
                            else -> Unit
                        }
                    }
                }
            }
        }

        // 4. 上下柔和羽化回融原版 bg_lingjing 水彩底图，使顶部与底部苹果式毛玻璃导航栏 100% 透出原版水彩底色、零色差断层
        Image(
            painter = painterResource(id = R.drawable.bg_lingjing),
            contentDescription = null,
            contentScale = ContentScale.Crop,
            modifier = Modifier
                .fillMaxSize()
                .graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }
                .drawWithContent {
                    drawContent()
                    drawRect(
                        brush = Brush.verticalGradient(
                            0.00f to Color.Black,
                            0.13f to Color.Black,
                            0.25f to Color.Transparent,
                            0.73f to Color.Transparent,
                            0.86f to Color.Black,
                            1.00f to Color.Black
                        ),
                        blendMode = BlendMode.DstIn
                    )
                }
        )
    }
}

private data class Quad<A, B, C, D>(val first: A, val second: B, val third: C, val fourth: D)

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
