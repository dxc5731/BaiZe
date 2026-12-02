package com.baize.app.feature.profile

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.content.pm.ActivityInfo
import android.graphics.SurfaceTexture
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.net.Uri
import android.os.Build
import android.view.Surface
import android.view.TextureView
import android.view.ViewGroup
import android.view.WindowManager
import androidx.activity.ComponentDialog
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Fullscreen
import androidx.compose.material.icons.filled.FullscreenExit
import androidx.compose.material.icons.filled.Pause
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material.icons.filled.VolumeOff
import androidx.compose.material.icons.filled.VolumeUp
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import java.util.Locale
import kotlinx.coroutines.delay

private val InlinePanel = Color(0xFFEDF5FE)
private val InlineInk = Color(0xFF2B547B)
private val VideoOverlay = Color(0xD9253040)
private val PlayerAccent = Color(0xFF9FC7E9)

@Composable
internal fun WellnessNativeVideoPlayer(rawResId: Int, posterResId: Int, videoTitle: String?, durationHint: String?) {
    val context = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    val player = remember(rawResId) { ArticlePlayback() }
    var started by remember(rawResId) { mutableStateOf(false) }
    var fullScreen by remember(rawResId) { mutableStateOf(false) }
    var attempt by remember(rawResId) { mutableIntStateOf(0) }
    val title = videoTitle?.takeIf { it.isNotBlank() } ?: "实操视频"

    if (started) {
        DisposableEffect(player, attempt, lifecycle) {
            player.load(context, rawResId)
            val observer = LifecycleEventObserver { _, event ->
                if (event == Lifecycle.Event.ON_PAUSE) player.pause()
            }
            lifecycle.addObserver(observer)
            onDispose {
                lifecycle.removeObserver(observer)
                player.release()
            }
        }
        LaunchedEffect(player, player.playing) {
            while (player.playing) {
                player.updatePosition()
                delay(200)
            }
        }
    }

    val inline = Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp))
    if (!started) {
        Box(inline.aspectRatio(16f / 9f).clickable(onClickLabel = "播放视频") { started = true }) {
            Image(painterResource(posterResId), title, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
            Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.16f)))
            Box(
                modifier = Modifier.align(Alignment.Center).size(52.dp).clip(CircleShape).background(VideoOverlay),
                contentAlignment = Alignment.Center
            ) {
                Icon(Icons.Default.PlayArrow, contentDescription = null, tint = Color.White, modifier = Modifier.size(27.dp))
            }
            Text(
                text = listOfNotNull(title, durationHint).joinToString(" · "), color = Color.White, fontSize = 12.sp,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.align(Alignment.BottomStart).padding(8.dp).clip(RoundedCornerShape(8.dp))
                    .background(VideoOverlay).padding(horizontal = 9.dp, vertical = 4.dp)
            )
            IconButton(
                onClick = { started = true; fullScreen = true },
                modifier = Modifier.align(Alignment.TopEnd).padding(5.dp).clip(CircleShape).background(VideoOverlay)
            ) {
                Icon(Icons.Default.Fullscreen, "全屏播放", tint = Color.White)
            }
        }
    } else if (fullScreen) {
        Spacer(Modifier.fillMaxWidth().aspectRatio(16f / 9f))
        FullscreenVideoWindow(onDismiss = { fullScreen = false }) {
            var controlsVisible by remember { mutableStateOf(false) }
            Box(Modifier.fillMaxSize().background(Color.Black)) {
                PlaybackPicture(
                    player,
                    modifier = Modifier.fillMaxSize().clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClickLabel = if (controlsVisible) "隐藏播放控制" else "显示播放控制"
                    ) { controlsVisible = !controlsVisible },
                    onRetry = { attempt++ }
                )
                if (controlsVisible) {
                    PlaybackControls(
                        player, durationHint, expanded = true,
                        onToggle = { fullScreen = false },
                        modifier = Modifier.align(Alignment.BottomCenter)
                    )
                }
            }
        }
    } else {
        Column(inline.background(InlinePanel)) {
            PlaybackPicture(player, Modifier.fillMaxWidth().aspectRatio(16f / 9f), onRetry = { attempt++ })
            PlaybackControls(player, durationHint, expanded = false, onToggle = { fullScreen = true })
        }
    }
}

@Composable
private fun FullscreenVideoWindow(onDismiss: () -> Unit, content: @Composable () -> Unit) {
    val context = LocalContext.current
    val activity = remember(context) { context.activity() }
    val parentComposition = rememberCompositionContext()
    val currentContent by rememberUpdatedState(content)
    val currentOnDismiss by rememberUpdatedState(onDismiss)

    DisposableEffect(activity, parentComposition) {
        val previousOrientation = activity?.requestedOrientation
        // A non-floating window covers the article dialog and its margins.
        val dialog = ComponentDialog(activity ?: context, android.R.style.Theme_Material_NoActionBar_Fullscreen)
        val window = requireNotNull(dialog.window)
        val view = ComposeView(dialog.context).apply {
            setParentCompositionContext(parentComposition)
            setContent { currentContent() }
        }
        dialog.setContentView(view, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
        ))
        dialog.setOnDismissListener { currentOnDismiss() }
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
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
        activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        onDispose {
            dialog.setOnDismissListener(null)
            dialog.dismiss()
            if (activity != null && previousOrientation != null) activity.requestedOrientation = previousOrientation
        }
    }
}

@Composable
private fun PlaybackPicture(player: ArticlePlayback, modifier: Modifier, onRetry: () -> Unit) {
    BoxWithConstraints(modifier.background(Color.Black), contentAlignment = Alignment.Center) {
        val frameWidth = minOf(maxWidth, maxHeight * player.aspectRatio)
        AndroidView(
            factory = { PlaybackTextureView(it, player) },
            onRelease = { it.releaseSurface() },
            modifier = Modifier.width(frameWidth).height(frameWidth / player.aspectRatio)
        )
        if (player.failed) {
            TextButton(onClick = onRetry) { Text("视频加载失败，点击重试", color = Color.White) }
        } else if (!player.ready) {
            CircularProgressIndicator(color = PlayerAccent, modifier = Modifier.size(26.dp))
        }
    }
}

@Composable
private fun PlaybackControls(
    player: ArticlePlayback,
    durationHint: String?,
    expanded: Boolean,
    onToggle: () -> Unit,
    modifier: Modifier = Modifier
) {
    var scrub by remember(player) { mutableStateOf<Float?>(null) }
    val duration = player.duration
    val progress = scrub ?: if (duration > 0) player.position.toFloat() / duration else 0f
    val elapsed = formatVideoTime((progress * duration).toInt())
    val total = if (duration > 0) formatVideoTime(duration) else durationHint ?: "00:00"
    val ink = if (expanded) Color.White else InlineInk
    val panel = if (expanded) VideoOverlay else InlinePanel
    val insets = if (expanded) Modifier.displayCutoutPadding() else Modifier
    Row(
        modifier.fillMaxWidth().background(panel).then(insets).padding(horizontal = 2.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        PlayerButton(
            if (player.playing) Icons.Default.Pause else Icons.Default.PlayArrow,
            if (player.playing) "暂停" else "播放", ink, enabled = player.ready, onClick = player::togglePlayback
        )
        Text("$elapsed / $total", color = ink, fontSize = 11.sp, maxLines = 1)
        Slider(
            value = progress.coerceIn(0f, 1f), onValueChange = { scrub = it },
            onValueChangeFinished = {
                scrub?.let { player.seekTo((it * duration).toInt()) }
                scrub = null
            },
            enabled = player.ready,
            colors = SliderDefaults.colors(
                thumbColor = ink,
                activeTrackColor = if (expanded) PlayerAccent else InlineInk,
                inactiveTrackColor = ink.copy(alpha = 0.23f)
            ),
            modifier = Modifier.weight(1f).padding(horizontal = 6.dp)
        )
        PlayerButton(
            if (player.muted) Icons.Default.VolumeOff else Icons.Default.VolumeUp,
            if (player.muted) "开启声音" else "静音", tint = ink, onClick = player::toggleMute
        )
        PlayerButton(
            if (expanded) Icons.Default.FullscreenExit else Icons.Default.Fullscreen,
            if (expanded) "退出全屏" else "全屏播放", tint = ink, onClick = onToggle
        )
    }
}

@Composable
private fun PlayerButton(icon: ImageVector, label: String, tint: Color, enabled: Boolean = true, onClick: () -> Unit) {
    IconButton(onClick = onClick, enabled = enabled, modifier = Modifier.size(44.dp)) {
        Icon(icon, label, tint = tint.copy(alpha = if (enabled) 1f else 0.5f), modifier = Modifier.size(21.dp))
    }
}

private fun formatVideoTime(ms: Int): String {
    val seconds = ms.coerceAtLeast(0) / 1000
    return String.format(Locale.ROOT, "%02d:%02d", seconds / 60, seconds % 60)
}

private tailrec fun Context.activity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.activity()
    else -> null
}

private class PlaybackTextureView(context: Context, private val playback: ArticlePlayback) : TextureView(context),
    TextureView.SurfaceTextureListener {
    private var surface: Surface? = null

    init { surfaceTextureListener = this }

    override fun onSurfaceTextureAvailable(texture: SurfaceTexture, width: Int, height: Int) {
        surface = Surface(texture).also(playback::attach)
    }
    override fun onSurfaceTextureSizeChanged(texture: SurfaceTexture, width: Int, height: Int) = Unit
    override fun onSurfaceTextureUpdated(texture: SurfaceTexture) = Unit
    override fun onSurfaceTextureDestroyed(texture: SurfaceTexture): Boolean {
        releaseSurface()
        return true
    }

    fun releaseSurface() {
        surface?.let { old ->
            playback.detach(old)
            old.release()
        }
        surface = null
    }
}

private class ArticlePlayback {
    var playing by mutableStateOf(false)
        private set
    var muted by mutableStateOf(false)
        private set
    var ready by mutableStateOf(false)
        private set
    var failed by mutableStateOf(false)
        private set
    var duration by mutableIntStateOf(0)
        private set
    var position by mutableIntStateOf(0)
        private set
    var aspectRatio by mutableFloatStateOf(16f / 9f)
        private set

    private var mediaPlayer: MediaPlayer? = null
    private var surface: Surface? = null
    private var startOnPrepared = true
    private var seeking = false

    fun load(context: Context, rawResId: Int) {
        val media = MediaPlayer()
        mediaPlayer = media
        failed = false
        startOnPrepared = true
        runCatching {
            media.setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA)
                .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE).build())
            media.setOnPreparedListener {
                duration = it.duration.coerceAtLeast(0)
                ready = true
                applyVolume()
                if (startOnPrepared) {
                    it.start()
                    playing = true
                }
            }
            media.setOnVideoSizeChangedListener { _, width, height ->
                if (width > 0 && height > 0) aspectRatio = width.toFloat() / height
            }
            media.setOnCompletionListener {
                playing = false
                position = duration
            }
            media.setOnErrorListener { _, _, _ ->
                failed = true
                ready = false
                playing = false
                true
            }
            media.setOnSeekCompleteListener { seeking = false; updatePosition() }
            media.setDataSource(context, Uri.parse("android.resource://" + context.packageName + "/" + rawResId))
            media.setSurface(surface)
            media.prepareAsync()
        }.onFailure { failed = true }
    }

    fun attach(next: Surface) {
        surface = next
        if (!failed) mediaPlayer?.setSurface(next)
    }

    fun detach(old: Surface) {
        if (surface !== old) return
        surface = null
        if (!failed) mediaPlayer?.setSurface(null)
    }

    fun updatePosition() {
        if (ready && !seeking) position = mediaPlayer?.currentPosition ?: position
    }

    fun seekTo(time: Int) {
        val media = mediaPlayer?.takeIf { ready } ?: return
        position = time.coerceIn(0, duration)
        seeking = true
        if (Build.VERSION.SDK_INT >= 26) media.seekTo(position.toLong(), MediaPlayer.SEEK_CLOSEST)
        else media.seekTo(position)
    }

    fun togglePlayback() {
        if (playing) pause()
        else if (ready) {
            if (position >= duration) seekTo(0)
            mediaPlayer?.start()
            playing = true
        }
    }

    fun pause() {
        startOnPrepared = false
        if (ready && playing) mediaPlayer?.pause()
        playing = false
    }

    fun toggleMute() {
        muted = !muted
        if (ready) applyVolume()
    }

    private fun applyVolume() {
        val volume = if (muted) 0f else 1f
        mediaPlayer?.setVolume(volume, volume)
    }

    fun release() {
        mediaPlayer?.release()
        mediaPlayer = null
        ready = false
        playing = false
        seeking = false
        duration = 0
        position = 0
    }
}
