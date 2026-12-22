package com.baize.app.core.audio

import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.media.PlaybackParams
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import androidx.annotation.RawRes
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.VolumeUp
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.baize.app.R
import com.baize.app.core.auth.TokenManager
import com.baize.app.ui.components.BaizeToast
import com.baize.app.ui.components.BaizeToastWindowHost
import com.baize.app.ui.theme.BaizeColors
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.URLEncoder
import java.security.MessageDigest
import java.util.Locale
import java.util.UUID
import java.util.concurrent.TimeUnit
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

data class BaizeVoiceOption(
    val id: String,
    val title: String,
    val badge: String,
    val subtitle: String,
    val edgeVoice: String,
    val edgePitch: String,
    val edgeRate: String,
    val sogouSpeaker: Int,
    val mediaPitch: Float,
    val ttsPitch: Float,
    val ttsRate: Float,
    @RawRes val auditionRawRes: Int
)

val BAIZE_VOICE_OPTIONS: List<BaizeVoiceOption> = listOf(
    BaizeVoiceOption(
        id = "loli",
        title = "灵动萝莉 · 小苓",
        badge = "萝莉音",
        subtitle = "清脆甜美少女萝莉音，灵巧鲜活",
        edgeVoice = "zh-CN-XiaoyiNeural",
        edgePitch = "+8Hz",
        edgeRate = "+3%",
        sogouSpeaker = 6,
        mediaPitch = 1.13f,
        ttsPitch = 1.38f,
        ttsRate = 1.03f,
        auditionRawRes = R.raw.baize_voice_loli
    ),
    BaizeVoiceOption(
        id = "soft_loli",
        title = "软萌幼兽 · 奶糖",
        badge = "萝莉音",
        subtitle = "软糯呆萌小奶音，温软治愈",
        edgeVoice = "zh-CN-XiaoyiNeural",
        edgePitch = "+18Hz",
        edgeRate = "-4%",
        sogouSpeaker = 6,
        mediaPitch = 1.22f,
        ttsPitch = 1.52f,
        ttsRate = 0.96f,
        auditionRawRes = R.raw.baize_voice_soft_loli
    ),
    BaizeVoiceOption(
        id = "shota",
        title = "元气正太 · 小白泽",
        badge = "正太音",
        subtitle = "清朗活泼少年正太音，朝气陪伴",
        edgeVoice = "zh-CN-YunxiaNeural",
        edgePitch = "+4Hz",
        edgeRate = "+2%",
        sogouSpeaker = 3,
        mediaPitch = 1.09f,
        ttsPitch = 1.20f,
        ttsRate = 1.04f,
        auditionRawRes = R.raw.baize_voice_shota
    ),
    BaizeVoiceOption(
        id = "warm_shota",
        title = "清风正太 · 少年郎",
        badge = "正太音",
        subtitle = "干净柔和书卷少年音，安神沉静",
        edgeVoice = "zh-CN-YunxiNeural",
        edgePitch = "+14Hz",
        edgeRate = "+2%",
        sogouSpeaker = 3,
        mediaPitch = 1.04f,
        ttsPitch = 1.10f,
        ttsRate = 0.98f,
        auditionRawRes = R.raw.baize_voice_warm_shota
    ),
    BaizeVoiceOption(
        id = "cub",
        title = "少年瑞兽 · 小白泽",
        badge = "瑞兽音",
        subtitle = "灵动清亮桌搭原生瑞兽幼崽音（与硬件端默认声线一致）",
        edgeVoice = "zh-CN-YunxiaNeural",
        edgePitch = "+0Hz",
        edgeRate = "+4%",
        sogouSpeaker = 3,
        mediaPitch = 1.06f,
        ttsPitch = 1.16f,
        ttsRate = 1.04f,
        auditionRawRes = R.raw.baize_voice_shota
    ),
    BaizeVoiceOption(
        id = "gentle",
        title = "温润知音 · 青鸾",
        badge = "温润音",
        subtitle = "柔和温婉治愈声线，舒缓伴读",
        edgeVoice = "zh-CN-XiaoyiNeural",
        edgePitch = "+4Hz",
        edgeRate = "-2%",
        sogouSpeaker = 6,
        mediaPitch = 1.08f,
        ttsPitch = 1.18f,
        ttsRate = 0.98f,
        auditionRawRes = R.raw.baize_voice_soft_loli
    ),
    BaizeVoiceOption(
        id = "youth",
        title = "朗月清风 · 云泽",
        badge = "青年音",
        subtitle = "沉稳清澈青年声线，夜间安神",
        edgeVoice = "zh-CN-YunxiNeural",
        edgePitch = "+0Hz",
        edgeRate = "+0%",
        sogouSpeaker = 3,
        mediaPitch = 1.0f,
        ttsPitch = 1.04f,
        ttsRate = 0.98f,
        auditionRawRes = R.raw.baize_voice_warm_shota
    )
)

fun resolveVoiceOption(voiceId: String?): BaizeVoiceOption {
    val norm = TokenManager.normalizeVoiceId(voiceId)
    return BAIZE_VOICE_OPTIONS.firstOrNull { it.id == norm } ?: BAIZE_VOICE_OPTIONS.first()
}

/**
 * 白泽多音色语音播报中枢（支持真神经网络萝莉音 / 正太音 + 国内直连兜底 + 离线系统引擎三级容灾）。
 */
object BaizeTtsManager {
    private const val EDGE_TOKEN = "6A5AA1D4EAFF4E9FB37E23D68491D6F4"
    private const val WIN_EPOCH = 11644473600L

    private val mainScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val httpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(6, TimeUnit.SECONDS)
            .readTimeout(10, TimeUnit.SECONDS)
            .writeTimeout(6, TimeUnit.SECONDS)
            .build()
    }

    private val _isSpeaking = MutableStateFlow(false)
    val isSpeaking: StateFlow<Boolean> = _isSpeaking

    private val _speakingMessageId = MutableStateFlow<String?>(null)
    val speakingMessageId: StateFlow<String?> = _speakingMessageId

    private var appContext: Context? = null
    private var mediaPlayer: MediaPlayer? = null
    private var activeJob: Job? = null
    private var activeWs: WebSocket? = null
    private var systemTts: TextToSpeech? = null
    private var systemTtsReady = false
    private var audioFocusRequest: AudioFocusRequest? = null
    private val playbackToken = java.util.concurrent.atomic.AtomicLong(0L)
    private var streamChannel: Channel<String>? = null
    private var streamExpression: String = "calm"
    private var streamActiveUtterance: CompletableDeferred<Unit>? = null
    private var streamActiveUtteranceId: String? = null

    private data class ResolvedProsody(
        val edgePitch: String,
        val edgeRate: String,
        val mediaPitch: Float,
        val ttsPitch: Float,
        val ttsRate: Float
    )

    private fun resolveProsody(opt: BaizeVoiceOption, expression: String): ResolvedProsody {
        val basePitchHz = opt.edgePitch.removeSuffix("Hz").toIntOrNull() ?: 0
        val baseRatePct = opt.edgeRate.removeSuffix("%").toIntOrNull() ?: 0
        val (dHz, dRate, dMedia, dTtsPitch, dTtsRate) = when (expression) {
            "happy", "proud", "encourage" -> arrayOf(4f, 6f, 0.03f, 0.06f, 0.06f)
            "sad", "empathetic" -> arrayOf(-4f, -9f, -0.03f, -0.06f, -0.09f)
            "sleepy" -> arrayOf(-5f, -12f, -0.04f, -0.07f, -0.12f)
            else -> arrayOf(0f, 0f, 0f, 0f, 0f)
        }
        val finalHz = basePitchHz + dHz.toInt()
        val finalPct = baseRatePct + dRate.toInt()
        return ResolvedProsody(
            edgePitch = if (finalHz >= 0) "+${finalHz}Hz" else "${finalHz}Hz",
            edgeRate = if (finalPct >= 0) "+${finalPct}%" else "${finalPct}%",
            mediaPitch = (opt.mediaPitch + dMedia).coerceIn(0.85f, 1.35f),
            ttsPitch = (opt.ttsPitch + dTtsPitch).coerceIn(0.85f, 1.65f),
            ttsRate = (opt.ttsRate + dTtsRate).coerceIn(0.80f, 1.20f)
        )
    }

    fun init(context: Context) {
        val app = context.applicationContext
        appContext = app
        if (systemTts == null) {
            runCatching {
                systemTts = TextToSpeech(app) { status ->
                    if (status == TextToSpeech.SUCCESS) {
                        val tts = systemTts ?: return@TextToSpeech
                        val langRes = tts.setLanguage(Locale.SIMPLIFIED_CHINESE)
                        // 优先挑选无需外网连接的中文本地发音人，规避模拟器/国行 GoogleTTS 命中被阻断的 *-server 云端音色
                        runCatching {
                            val localZhVoice = tts.voices?.firstOrNull { v ->
                                val loc = v.locale?.language?.lowercase(Locale.ROOT).orEmpty()
                                val isZh = loc.startsWith("zh") || loc.startsWith("cmn")
                                isZh && !v.isNetworkConnectionRequired && !v.name.contains("server", ignoreCase = true)
                            }
                            if (localZhVoice != null) {
                                tts.voice = localZhVoice
                            }
                        }
                        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                            private fun matchesCurrentToken(utteranceId: String?): Boolean {
                                val expected = "baize_utt_${playbackToken.get()}"
                                return utteranceId == expected
                            }
                            override fun onStart(utteranceId: String?) {
                                if (matchesCurrentToken(utteranceId)) {
                                    _isSpeaking.value = true
                                }
                            }
                            override fun onDone(utteranceId: String?) {
                                if (utteranceId != null && utteranceId == streamActiveUtteranceId) {
                                    streamActiveUtterance?.complete(Unit)
                                    return
                                }
                                if (matchesCurrentToken(utteranceId)) {
                                    mainScope.launch { finishPlaybackState() }
                                }
                            }
                            @Deprecated("Deprecated in Java")
                            override fun onError(utteranceId: String?) {
                                if (utteranceId != null && utteranceId == streamActiveUtteranceId) {
                                    streamActiveUtterance?.complete(Unit)
                                    return
                                }
                                if (matchesCurrentToken(utteranceId)) {
                                    mainScope.launch { finishPlaybackState() }
                                }
                            }
                            override fun onError(utteranceId: String?, errorCode: Int) {
                                if (utteranceId != null && utteranceId == streamActiveUtteranceId) {
                                    streamActiveUtterance?.complete(Unit)
                                    return
                                }
                                if (matchesCurrentToken(utteranceId)) {
                                    mainScope.launch { finishPlaybackState() }
                                }
                            }
                        })
                        systemTtsReady = langRes != TextToSpeech.LANG_MISSING_DATA &&
                            langRes != TextToSpeech.LANG_NOT_SUPPORTED
                    }
                }
            }
        }
    }

    fun stop() {
        playbackToken.incrementAndGet()
        runCatching { streamChannel?.close() }
        streamChannel = null
        streamActiveUtteranceId = null
        streamActiveUtterance?.complete(Unit)
        streamActiveUtterance = null
        activeJob?.cancel()
        activeJob = null
        runCatching { activeWs?.cancel() }
        activeWs = null
        runCatching {
            mediaPlayer?.let { mp ->
                if (mp.isPlaying) mp.stop()
                mp.release()
            }
        }
        mediaPlayer = null
        runCatching { systemTts?.stop() }
        finishPlaybackState()
    }

    private fun finishPlaybackState() {
        _isSpeaking.value = false
        _speakingMessageId.value = null
        abandonFocus()
    }

    private fun requestFocus(context: Context) {
        val am = context.getSystemService(Context.AUDIO_SERVICE) as? AudioManager ?: return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val req = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
                .setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build()
                )
                .build()
            audioFocusRequest = req
            runCatching { am.requestAudioFocus(req) }
        } else {
            @Suppress("DEPRECATION")
            runCatching {
                am.requestAudioFocus(null, AudioManager.STREAM_MUSIC, AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
            }
        }
    }

    private fun abandonFocus() {
        val ctx = appContext ?: return
        val am = ctx.getSystemService(Context.AUDIO_SERVICE) as? AudioManager ?: return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            audioFocusRequest?.let { runCatching { am.abandonAudioFocusRequest(it) } }
            audioFocusRequest = null
        } else {
            @Suppress("DEPRECATION")
            runCatching { am.abandonAudioFocus(null) }
        }
    }

    /** 零延迟试听内置高保真萝莉/正太音色样音 */
    fun audition(context: Context, voiceId: String) {
        init(context)
        stop()
        val token = playbackToken.incrementAndGet()
        val opt = resolveVoiceOption(voiceId)
        _isSpeaking.value = true
        _speakingMessageId.value = "audition_${opt.id}"
        requestFocus(context)
        runCatching {
            val mp = MediaPlayer()
            mediaPlayer = mp
            mp.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            mp.setDataSource(context, Uri.parse("android.resource://${context.packageName}/${opt.auditionRawRes}"))
            mp.setOnCompletionListener {
                if (playbackToken.get() == token) finishPlaybackState()
            }
            mp.setOnErrorListener { _, _, _ ->
                if (playbackToken.get() == token) finishPlaybackState()
                true
            }
            mp.prepareAsync()
            mp.setOnPreparedListener {
                if (playbackToken.get() == token) it.start()
            }
        }.onFailure {
            if (playbackToken.get() == token) finishPlaybackState()
        }
    }

    /** 朗读任意回复文本（点击同一条正在朗读的气泡可一键停止） */
    fun speak(
        context: Context,
        rawText: String,
        messageId: String? = null,
        forceSpeak: Boolean = false,
        expression: String = "calm"
    ) {
        init(context)
        if (!forceSpeak && !TokenManager.isTtsEnabled()) return
        if (messageId != null && _isSpeaking.value && _speakingMessageId.value == messageId) {
            stop()
            return
        }
        val clean = sanitizeSpeechText(rawText)
        if (clean.isBlank()) return

        stop()
        val token = playbackToken.incrementAndGet()
        val opt = resolveVoiceOption(TokenManager.voiceId())
        val prosody = resolveProsody(opt, expression)
        _isSpeaking.value = true
        _speakingMessageId.value = messageId ?: "live_tts"
        requestFocus(context)

        activeJob = mainScope.launch {
            val cacheDir = File(context.cacheDir, "baize_tts_cache").apply { mkdirs() }
            val cacheKey = sha256Hex("${opt.id}|$expression|v3|$clean").take(28)
            val edgeFile = File(cacheDir, "edge_$cacheKey.mp3")
            val sogouFile = File(cacheDir, "sg_$cacheKey.mp3")

            // 1. 优先使用已缓存或实时合成的神经网络萝莉/正太音色 (Edge Neural WS)
            val neuralFile = withContext(Dispatchers.IO) {
                if (edgeFile.exists() && edgeFile.length() > 1200L) {
                    return@withContext edgeFile
                }
                val bytes = synthesizeEdgeNeuralMp3(clean, opt, prosody.edgePitch, prosody.edgeRate)
                if (bytes != null && bytes.size > 1200) {
                    runCatching { edgeFile.writeBytes(bytes) }
                    return@withContext edgeFile
                }
                null
            }

            if (playbackToken.get() != token) return@launch
            if (neuralFile != null && playAudioFile(neuralFile, pitch = 1.0f, token = token)) {
                return@launch
            }

            // 2. 次级兜底：国内直连 HTTP 语音合成 + 硬件变调匹配萝莉/正太声线
            val fallbackHttpFile = withContext(Dispatchers.IO) {
                if (sogouFile.exists() && sogouFile.length() > 800L) {
                    return@withContext sogouFile
                }
                val bytes = fetchSogouMp3(clean, opt.sogouSpeaker)
                if (bytes != null && bytes.size > 800) {
                    runCatching { sogouFile.writeBytes(bytes) }
                    return@withContext sogouFile
                }
                null
            }

            if (playbackToken.get() != token) return@launch
            if (fallbackHttpFile != null && playAudioFile(fallbackHttpFile, pitch = prosody.mediaPitch, token = token)) {
                return@launch
            }

            // 3. 离线兜底：本地系统 TTS + 萝莉/正太音高语速调校
            val tts = systemTts
            if (systemTtsReady && tts != null && playbackToken.get() == token) {
                val res = runCatching {
                    tts.setPitch(prosody.ttsPitch)
                    tts.setSpeechRate(prosody.ttsRate)
                    tts.speak(clean.take(280), TextToSpeech.QUEUE_FLUSH, null, "baize_utt_$token")
                }.getOrDefault(TextToSpeech.ERROR)
                if (res == TextToSpeech.SUCCESS) {
                    return@launch
                }
            }

            // 4. 极端无网且无离线 TTS 包时，播放内置灵音问候短语音确保发声反馈不落空
            if (playbackToken.get() == token) {
                audition(context, opt.id)
            }
        }
    }

    /**
     * 句级流式播报入口：SSE 每收到完整短句立即入队合成播放，显著压缩首字发声延迟。
     */
    fun beginVoiceStream(
        context: Context,
        messageId: String,
        expression: String = "calm"
    ) {
        init(context)
        if (!TokenManager.isTtsEnabled()) return
        stop()
        val token = playbackToken.incrementAndGet()
        streamExpression = expression
        val channel = Channel<String>(Channel.UNLIMITED)
        streamChannel = channel
        val opt = resolveVoiceOption(TokenManager.voiceId())
        _isSpeaking.value = true
        _speakingMessageId.value = messageId
        requestFocus(context)

        activeJob = mainScope.launch {
            try {
                var segIdx = 0
                for (rawSentence in channel) {
                    if (playbackToken.get() != token) break
                    val clean = sanitizeSpeechText(rawSentence)
                    if (clean.isBlank()) continue
                    val prosody = resolveProsody(opt, streamExpression)
                    speakSingleSegmentSuspend(context, clean, opt, prosody, token, segIdx++)
                }
            } finally {
                if (playbackToken.get() == token) {
                    if (streamChannel === channel) streamChannel = null
                    finishPlaybackState()
                }
            }
        }
    }

    fun updateStreamExpression(expression: String) {
        if (expression.isNotBlank()) {
            streamExpression = expression
        }
    }

    fun enqueueStreamSentence(sentence: String) {
        val clean = sanitizeSpeechText(sentence)
        if (clean.isNotBlank()) {
            streamChannel?.trySend(clean)
        }
    }

    fun finishVoiceStream() {
        streamChannel?.close()
    }

    private suspend fun speakSingleSegmentSuspend(
        context: Context,
        clean: String,
        opt: BaizeVoiceOption,
        prosody: ResolvedProsody,
        token: Long,
        segIndex: Int
    ): Boolean {
        val cacheDir = File(context.cacheDir, "baize_tts_cache").apply { mkdirs() }
        val cacheKey = sha256Hex("${opt.id}|$streamExpression|v3|$clean").take(28)
        val edgeFile = File(cacheDir, "edge_$cacheKey.mp3")
        val sogouFile = File(cacheDir, "sg_$cacheKey.mp3")

        val neuralFile = withContext(Dispatchers.IO) {
            if (edgeFile.exists() && edgeFile.length() > 1200L) return@withContext edgeFile
            val bytes = synthesizeEdgeNeuralMp3(clean, opt, prosody.edgePitch, prosody.edgeRate)
            if (bytes != null && bytes.size > 1200) {
                runCatching { edgeFile.writeBytes(bytes) }
                return@withContext edgeFile
            }
            null
        }
        if (playbackToken.get() != token) return false
        if (neuralFile != null && playAudioFileSuspend(neuralFile, pitch = 1.0f, token = token)) {
            return true
        }

        val fallbackHttpFile = withContext(Dispatchers.IO) {
            if (sogouFile.exists() && sogouFile.length() > 800L) return@withContext sogouFile
            val bytes = fetchSogouMp3(clean, opt.sogouSpeaker)
            if (bytes != null && bytes.size > 800) {
                runCatching { sogouFile.writeBytes(bytes) }
                return@withContext sogouFile
            }
            null
        }
        if (playbackToken.get() != token) return false
        if (fallbackHttpFile != null && playAudioFileSuspend(fallbackHttpFile, pitch = prosody.mediaPitch, token = token)) {
            return true
        }

        val tts = systemTts
        if (systemTtsReady && tts != null && playbackToken.get() == token) {
            val done = CompletableDeferred<Unit>()
            val uttId = "baize_seg_${token}_$segIndex"
            streamActiveUtteranceId = uttId
            streamActiveUtterance = done
            val res = runCatching {
                tts.setPitch(prosody.ttsPitch)
                tts.setSpeechRate(prosody.ttsRate)
                tts.speak(clean.take(280), TextToSpeech.QUEUE_FLUSH, null, uttId)
            }.getOrDefault(TextToSpeech.ERROR)
            if (res == TextToSpeech.SUCCESS) {
                withTimeoutOrNull(18_000L) { done.await() }
                if (streamActiveUtteranceId == uttId) {
                    streamActiveUtteranceId = null
                    streamActiveUtterance = null
                }
                return true
            }
            streamActiveUtteranceId = null
            streamActiveUtterance = null
        }
        return false
    }

    private suspend fun playAudioFileSuspend(file: File, pitch: Float, token: Long): Boolean {
        val done = CompletableDeferred<Unit>()
        val started = runCatching {
            runCatching {
                mediaPlayer?.let { prev ->
                    if (prev.isPlaying) prev.stop()
                    prev.release()
                }
            }
            val mp = MediaPlayer()
            mediaPlayer = mp
            mp.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            mp.setDataSource(file.absolutePath)
            mp.setOnCompletionListener {
                done.complete(Unit)
            }
            mp.setOnErrorListener { _, _, _ ->
                done.complete(Unit)
                true
            }
            mp.prepare()
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && abs(pitch - 1.0f) > 0.02f) {
                runCatching {
                    mp.playbackParams = PlaybackParams().setPitch(pitch).setSpeed(1.0f)
                }
            }
            if (playbackToken.get() != token) {
                mp.release()
                return false
            }
            mp.start()
            true
        }.getOrDefault(false)
        if (!started) return false
        withTimeoutOrNull(25_000L) { done.await() }
        return true
    }

    private fun playAudioFile(file: File, pitch: Float, token: Long): Boolean {
        return runCatching {
            val mp = MediaPlayer()
            mediaPlayer = mp
            mp.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            mp.setDataSource(file.absolutePath)
            mp.setOnCompletionListener {
                if (playbackToken.get() == token) finishPlaybackState()
            }
            mp.setOnErrorListener { _, _, _ ->
                if (playbackToken.get() == token) finishPlaybackState()
                true
            }
            mp.prepare()
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && abs(pitch - 1.0f) > 0.02f) {
                runCatching {
                    mp.playbackParams = PlaybackParams().setPitch(pitch).setSpeed(1.0f)
                }
            }
            mp.start()
            true
        }.getOrDefault(false)
    }

    private suspend fun synthesizeEdgeNeuralMp3(
        text: String,
        opt: BaizeVoiceOption,
        pitch: String = opt.edgePitch,
        rate: String = opt.edgeRate
    ): ByteArray? {
        val safeXmlText = text
            .take(360)
            .replace("&", "和")
            .replace("<", "，")
            .replace(">", "，")
            .replace("\"", "")
            .replace("'", "")
        val nowSec = System.currentTimeMillis() / 1000L
        var ticks = nowSec + WIN_EPOCH
        ticks -= (ticks % 300L)
        ticks *= 10_000_000L
        val secMsGec = sha256Hex("$ticks$EDGE_TOKEN").uppercase(Locale.ROOT)
        val connId = UUID.randomUUID().toString().replace("-", "")
        val muid = UUID.randomUUID().toString().replace("-", "").uppercase(Locale.ROOT)

        val wsUrl = "wss://api.msedgeservices.com/tts/cognitiveservices/websocket/v1" +
            "?Ocp-Apim-Subscription-Key=$EDGE_TOKEN" +
            "&Sec-MS-GEC=$secMsGec" +
            "&Sec-MS-GEC-Version=1-143.0.3650.75" +
            "&ConnectionId=$connId"

        val req = Request.Builder()
            .url(wsUrl)
            .header("Pragma", "no-cache")
            .header("Cache-Control", "no-cache")
            .header("Origin", "https://edgeservices.bing.com")
            .header(
                "User-Agent",
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0"
            )
            .header("Cookie", "muid=$muid;")
            .build()

        val deferred = CompletableDeferred<ByteArray?>()
        val buffer = ByteArrayOutputStream()
        val marker = "Path:audio\r\n".toByteArray(Charsets.US_ASCII)

        val ws = httpClient.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                val reqId = UUID.randomUUID().toString().replace("-", "")
                val cfgMsg = "X-Timestamp:Thu Jan 01 1970 00:00:00 GMT+0000 (Coordinated Universal Time)\r\n" +
                    "Content-Type:application/json; charset=utf-8\r\n" +
                    "Path:speech.config\r\n\r\n" +
                    "{\"context\":{\"synthesis\":{\"audio\":{\"metadataoptions\":{\"sentenceBoundaryEnabled\":\"false\",\"wordBoundaryEnabled\":\"false\"},\"outputFormat\":\"audio-24khz-48kbitrate-mono-mp3\"}}}}"
                val ssmlMsg = "X-RequestId:$reqId\r\n" +
                    "Content-Type:application/ssml+xml\r\n" +
                    "X-Timestamp:Thu Jan 01 1970 00:00:00 GMT+0000Z\r\n" +
                    "Path:ssml\r\n\r\n" +
                    "<speak version=\"1.0\" xmlns=\"http://www.w3.org/2001/10/synthesis\" xml:lang=\"zh-CN\">" +
                    "<voice name=\"${opt.edgeVoice}\">" +
                    "<prosody pitch=\"$pitch\" rate=\"$rate\">$safeXmlText</prosody>" +
                    "</voice></speak>"
                webSocket.send(cfgMsg)
                webSocket.send(ssmlMsg)
            }

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                val arr = bytes.toByteArray()
                val idx = indexOfBytes(arr, marker)
                if (idx >= 0) {
                    val start = idx + marker.size
                    if (start < arr.size) {
                        synchronized(buffer) {
                            buffer.write(arr, start, arr.size - start)
                        }
                    }
                }
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                if (text.contains("Path:turn.end")) {
                    val out = synchronized(buffer) { buffer.toByteArray() }
                    deferred.complete(out.takeIf { it.isNotEmpty() })
                    webSocket.close(1000, "done")
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                val partial = synchronized(buffer) { buffer.toByteArray() }
                deferred.complete(partial.takeIf { it.size > 1200 })
            }
        })
        activeWs = ws
        return withTimeoutOrNull(7500L) {
            deferred.await()
        }.also {
            if (it == null) runCatching { ws.cancel() }
        }
    }

    private fun fetchSogouMp3(text: String, speaker: Int): ByteArray? {
        return runCatching {
            val encoded = URLEncoder.encode(text.take(220), "UTF-8")
            val url = "https://fanyi.sogou.com/reventondc/synthesis?text=$encoded&speed=1&lang=zh-CHS&from=translateweb&speaker=$speaker"
            val req = Request.Builder()
                .url(url)
                .header("User-Agent", "Mozilla/5.0")
                .build()
            httpClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return null
                resp.body?.bytes()
            }
        }.getOrNull()
    }

    private fun sanitizeSpeechText(raw: String): String {
        return raw
            .replace(Regex("```[\\s\\S]*?```"), "")
            .replace(Regex("[#*`_~>\\[\\]]"), "")
            .replace(Regex("\\s+"), " ")
            .trim()
    }

    private fun indexOfBytes(source: ByteArray, target: ByteArray): Int {
        if (target.isEmpty() || source.size < target.size) return -1
        outer@ for (i in 0..(source.size - target.size)) {
            for (j in target.indices) {
                if (source[i + j] != target[j]) continue@outer
            }
            return i
        }
        return -1
    }

    private fun sha256Hex(input: String): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(input.toByteArray(Charsets.UTF_8))
        return digest.joinToString("") { "%02x".format(it) }
    }
}

/**
 * 白泽灵音工坊：音色选择（萝莉 / 正太）与自动播报控制面板。
 */
@Composable
fun BaizeVoiceTimbreSheet(
    onDismiss: () -> Unit,
    onVoiceSynced: ((String) -> Unit)? = null
) {
    val context = LocalContext.current
    val ttsEnabled by TokenManager.ttsEnabledFlow.collectAsState()
    val currentVoiceId by TokenManager.voiceIdFlow.collectAsState()
    val speakingId by BaizeTtsManager.speakingMessageId.collectAsState()
    val isSpeaking by BaizeTtsManager.isSpeaking.collectAsState()

    Dialog(
        onDismissRequest = {
            BaizeTtsManager.stop()
            onDismiss()
        },
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(
            contentAlignment = Alignment.BottomCenter,
            modifier = Modifier
                .fillMaxSize()
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = {
                        BaizeTtsManager.stop()
                        onDismiss()
                    }
                )
        ) {
            val sheetShape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp)
            Surface(
                shape = sheetShape,
                color = Color.Transparent,
                modifier = Modifier
                    .fillMaxWidth()
                    .shadow(24.dp, sheetShape, ambientColor = Color(0x33284055), spotColor = Color(0x40284055))
                    .clip(sheetShape)
                    .background(
                        Brush.verticalGradient(
                            listOf(Color(0xFAFCFEFD), Color(0xF5EFF6F3))
                        )
                    )
                    .border(1.dp, Color(0xCCFFFFFF), sheetShape)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .navigationBarsPadding()
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 20.dp, vertical = 18.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .align(Alignment.CenterHorizontally)
                            .width(38.dp)
                            .height(4.dp)
                            .clip(CircleShape)
                            .background(Color(0x384A657D))
                    )
                    Spacer(Modifier.height(14.dp))
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Image(
                            painter = painterResource(id = R.drawable.baize_head_avatar),
                            contentDescription = null,
                            modifier = Modifier
                                .size(38.dp)
                                .clip(CircleShape)
                                .background(Color(0xFFDDF3E6))
                                .padding(3.dp)
                        )
                        Spacer(Modifier.width(10.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "白泽灵音 · 音色选择",
                                color = BaizeColors.InkPrimary,
                                fontFamily = FontFamily.Serif,
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 16.5.sp
                            )
                            Text(
                                text = "挑选你喜欢的萝莉或正太陪伴声线",
                                color = BaizeColors.InkMuted,
                                fontFamily = FontFamily.Serif,
                                fontSize = 12.sp
                            )
                        }
                        IconButton(
                            onClick = {
                                BaizeTtsManager.stop()
                                onDismiss()
                            },
                            modifier = Modifier.size(32.dp)
                        ) {
                            Icon(Icons.Default.Close, contentDescription = "关闭", tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
                        }
                    }

                    Spacer(Modifier.height(14.dp))

                    // 自动语音播报开关行
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(16.dp))
                            .background(Color(0xB8FFFFFF))
                            .border(1.dp, Color(0x66B8D4CA), RoundedCornerShape(16.dp))
                            .padding(horizontal = 14.dp, vertical = 10.dp)
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "回复自动开口朗读",
                                color = BaizeColors.InkPrimary,
                                fontFamily = FontFamily.Serif,
                                fontWeight = FontWeight.Medium,
                                fontSize = 14.sp
                            )
                            Text(
                                text = if (ttsEnabled) "已开启 · 白泽每次回应都会轻声说给你听" else "已静音 · 仍可点击任意回复气泡旁喇叭单条朗读",
                                color = BaizeColors.InkMuted,
                                fontFamily = FontFamily.Serif,
                                fontSize = 11.5.sp
                            )
                        }
                        Switch(
                            checked = ttsEnabled,
                            onCheckedChange = { enabled ->
                                TokenManager.setTtsEnabled(enabled)
                                if (!enabled) BaizeTtsManager.stop()
                                BaizeToast.show(if (enabled) "已开启白泽语音朗读" else "已切换为静音陪伴")
                            },
                            colors = SwitchDefaults.colors(
                                checkedThumbColor = Color.White,
                                checkedTrackColor = Color(0xFF56A88A),
                                uncheckedThumbColor = Color.White,
                                uncheckedTrackColor = Color(0xFFCBD5DC)
                            )
                        )
                    }

                    Spacer(Modifier.height(12.dp))

                    // 四款音色卡片
                    Column(verticalArrangement = Arrangement.spacedBy(9.dp)) {
                        BAIZE_VOICE_OPTIONS.forEach { opt ->
                            val selected = opt.id == currentVoiceId
                            val isAuditioning = isSpeaking && speakingId == "audition_${opt.id}"
                            val badgeColor = if (opt.badge.startsWith("萝莉")) Color(0xFFEFA4B2) else Color(0xFF6BA8C9)

                            Row(
                                verticalAlignment = Alignment.CenterVertically,
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clip(RoundedCornerShape(16.dp))
                                    .background(if (selected) Color(0xFFE6F5EE) else Color(0xB0FFFFFF))
                                    .border(
                                        width = if (selected) 1.4.dp else 1.dp,
                                        color = if (selected) Color(0xFF58AE8E) else Color(0x55B8C8D2),
                                        shape = RoundedCornerShape(16.dp)
                                    )
                                    .clickable {
                                        TokenManager.setVoiceId(opt.id)
                                        TokenManager.setTtsEnabled(true)
                                        onVoiceSynced?.invoke(opt.id)
                                        BaizeTtsManager.audition(context, opt.id)
                                        BaizeToast.show("已切换为「${opt.title}」")
                                    }
                                    .padding(horizontal = 14.dp, vertical = 11.dp)
                            ) {
                                Box(
                                    contentAlignment = Alignment.Center,
                                    modifier = Modifier
                                        .size(22.dp)
                                        .clip(CircleShape)
                                        .background(if (selected) Color(0xFF58AE8E) else Color(0x224A657D))
                                ) {
                                    if (selected) {
                                        Icon(Icons.Default.Check, contentDescription = null, tint = Color.White, modifier = Modifier.size(13.dp))
                                    }
                                }
                                Spacer(Modifier.width(11.dp))
                                Column(modifier = Modifier.weight(1f)) {
                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                        Text(
                                            text = opt.title,
                                            color = BaizeColors.InkPrimary,
                                            fontFamily = FontFamily.Serif,
                                            fontWeight = FontWeight.SemiBold,
                                            fontSize = 14.sp
                                        )
                                        Spacer(Modifier.width(7.dp))
                                        Box(
                                            modifier = Modifier
                                                .clip(RoundedCornerShape(999.dp))
                                                .background(badgeColor.copy(alpha = 0.20f))
                                                .padding(horizontal = 7.dp, vertical = 1.5.dp)
                                        ) {
                                            Text(
                                                text = opt.badge,
                                                color = if (opt.badge.startsWith("萝莉")) Color(0xFF9C5464) else Color(0xFF3A6C88),
                                                fontFamily = FontFamily.Serif,
                                                fontSize = 10.5.sp
                                            )
                                        }
                                    }
                                    Spacer(Modifier.height(2.dp))
                                    Text(
                                        text = opt.subtitle,
                                        color = BaizeColors.InkMuted,
                                        fontFamily = FontFamily.Serif,
                                        fontSize = 11.5.sp
                                    )
                                }
                                Spacer(Modifier.width(8.dp))
                                Box(
                                    contentAlignment = Alignment.Center,
                                    modifier = Modifier
                                        .clip(RoundedCornerShape(999.dp))
                                        .background(if (isAuditioning) Color(0xFF4A657D) else Color(0x204A657D))
                                        .clickable {
                                            if (isAuditioning) {
                                                BaizeTtsManager.stop()
                                            } else {
                                                BaizeTtsManager.audition(context, opt.id)
                                            }
                                        }
                                        .padding(horizontal = 11.dp, vertical = 6.dp)
                                ) {
                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                        Icon(
                                            imageVector = if (isAuditioning) Icons.Default.Stop else Icons.Default.VolumeUp,
                                            contentDescription = "试听",
                                            tint = if (isAuditioning) Color.White else BaizeColors.TealAction,
                                            modifier = Modifier.size(14.dp)
                                        )
                                        Spacer(Modifier.width(4.dp))
                                        Text(
                                            text = if (isAuditioning) "停止" else "试听",
                                            color = if (isAuditioning) Color.White else BaizeColors.TealAction,
                                            fontFamily = FontFamily.Serif,
                                            fontSize = 11.5.sp
                                        )
                                    }
                                }
                            }
                        }
                    }
                    Spacer(Modifier.height(8.dp))
                }
            }
            BaizeToastWindowHost(bottomOffset = 28.dp)
        }
    }
}

/**
 * 国风玉白毛玻璃实时语音转文字面板：
 * 彻底替代旧版原生 Android RecognizerIntent 灰白方框弹窗，内置灵动声波律动与流式文字预览。
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun BaizeVoiceInputSheet(
    onDismiss: () -> Unit,
    onConfirmText: (text: String, sendImmediately: Boolean) -> Unit
) {
    val context = LocalContext.current
    var transcript by remember { mutableStateOf("") }
    var isListening by remember { mutableStateOf(false) }
    var statusLabel by remember { mutableStateOf("白泽正竖起耳朵倾听…") }
    var rmsLevel by remember { mutableFloatStateOf(0.18f) }
    var engineUnavailable by remember { mutableStateOf(false) }
    var restartTrigger by remember { mutableStateOf(0) }

    DisposableEffect(restartTrigger) {
        BaizeTtsManager.stop()
        var recognizer: SpeechRecognizer? = null
        val available = runCatching { SpeechRecognizer.isRecognitionAvailable(context) }.getOrDefault(false)
        if (!available) {
            engineUnavailable = true
            isListening = false
            statusLabel = "当前设备语音服务未就绪，可直接点选下方灵犀短句或输入"
        } else {
            runCatching {
                val sr = SpeechRecognizer.createSpeechRecognizer(context)
                recognizer = sr
                sr.setRecognitionListener(object : RecognitionListener {
                    override fun onReadyForSpeech(params: Bundle?) {
                        engineUnavailable = false
                        isListening = true
                        statusLabel = "正在倾听，请轻声说出心里话…"
                    }

                    override fun onBeginningOfSpeech() {
                        isListening = true
                        statusLabel = "正在实时识别你的话语…"
                    }

                    override fun onRmsChanged(rmsdB: Float) {
                        val normalized = ((rmsdB + 2f) / 12f).coerceIn(0.08f, 1.0f)
                        rmsLevel = normalized
                    }

                    override fun onBufferReceived(buffer: ByteArray?) = Unit

                    override fun onEndOfSpeech() {
                        isListening = false
                        rmsLevel = 0.10f
                        statusLabel = if (transcript.isNotBlank()) "已听清，可核对或直接发送" else "倾听结束，轻点「重说」可继续语音输入"
                    }

                    override fun onError(error: Int) {
                        isListening = false
                        rmsLevel = 0.10f
                        statusLabel = when (error) {
                            SpeechRecognizer.ERROR_NO_MATCH,
                            SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "未听清声音，轻点下方「重说」再试一次"
                            SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "需要授予麦克风权限才能倾听语音"
                            else -> {
                                engineUnavailable = true
                                "系统离线语音服务受限，可编辑下方文字或点选快捷心语"
                            }
                        }
                    }

                    override fun onResults(results: Bundle?) {
                        isListening = false
                        val matches = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        val best = matches?.firstOrNull()?.trim().orEmpty()
                        if (best.isNotEmpty()) {
                            transcript = best
                            statusLabel = "识别完成，可微调文字或直接发送"
                        }
                    }

                    override fun onPartialResults(partialResults: Bundle?) {
                        val partial = partialResults
                            ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                            ?.firstOrNull()
                            ?.trim()
                            .orEmpty()
                        if (partial.isNotEmpty()) {
                            transcript = partial
                        }
                    }

                    override fun onEvent(eventType: Int, params: Bundle?) = Unit
                })
                val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE, "zh-CN")
                    putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                    putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
                }
                sr.startListening(intent)
            }.onFailure {
                engineUnavailable = true
                isListening = false
                statusLabel = "当前环境暂无法唤醒语音识别，可点选下方短句"
            }
        }
        onDispose {
            runCatching {
                recognizer?.stopListening()
                recognizer?.cancel()
                recognizer?.destroy()
            }
        }
    }

    val infinite = rememberInfiniteTransition(label = "baize_asr_wave")
    val phase by infinite.animateFloat(
        initialValue = 0f,
        targetValue = (2f * PI).toFloat(),
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 1250, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "wave_phase"
    )
    val pulse by infinite.animateFloat(
        initialValue = 0.92f,
        targetValue = 1.08f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 900, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Reverse
        ),
        label = "aura_pulse"
    )

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false)
    ) {
        Box(
            contentAlignment = Alignment.BottomCenter,
            modifier = Modifier
                .fillMaxSize()
                .imePadding()
                .clickable(
                    interactionSource = remember { MutableInteractionSource() },
                    indication = null,
                    onClick = onDismiss
                )
        ) {
            val sheetShape = RoundedCornerShape(topStart = 28.dp, topEnd = 28.dp)
            Surface(
                shape = sheetShape,
                color = Color.Transparent,
                modifier = Modifier
                    .fillMaxWidth()
                    .shadow(26.dp, sheetShape, ambientColor = Color(0x38284055), spotColor = Color(0x45284055))
                    .clip(sheetShape)
                    .background(
                        Brush.verticalGradient(
                            colors = listOf(
                                Color(0xFCFBFEFD),
                                Color(0xF6ECF5F1)
                            )
                        )
                    )
                    .border(1.dp, Color(0xCCFFFFFF), sheetShape)
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null,
                        onClick = {}
                    )
                    .navigationBarsPadding()
            ) {
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 22.dp, vertical = 18.dp)
                ) {
                    Box(
                        modifier = Modifier
                            .width(38.dp)
                            .height(4.dp)
                            .clip(CircleShape)
                            .background(Color(0x384A657D))
                    )
                    Spacer(Modifier.height(12.dp))

                    // 顶部标题与关闭
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .size(38.dp)
                                .clip(CircleShape)
                                .background(
                                    if (isListening) Color(0x387BCFA6) else Color(0x225CB5CE)
                                )
                        ) {
                            Image(
                                painter = painterResource(id = R.drawable.baize_head_avatar),
                                contentDescription = null,
                                modifier = Modifier.size((30f * if (isListening) pulse else 1f).dp)
                            )
                        }
                        Spacer(Modifier.width(10.dp))
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = if (isListening) "灵犀倾听中" else "语音转文字",
                                color = BaizeColors.InkPrimary,
                                fontFamily = FontFamily.Serif,
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 16.sp,
                                letterSpacing = 0.05.em
                            )
                            Text(
                                text = statusLabel,
                                color = BaizeColors.InkMuted,
                                fontFamily = FontFamily.Serif,
                                fontSize = 12.sp,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis
                            )
                        }
                        IconButton(onClick = onDismiss, modifier = Modifier.size(32.dp)) {
                            Icon(Icons.Default.Close, contentDescription = "关闭", tint = BaizeColors.InkMuted, modifier = Modifier.size(18.dp))
                        }
                    }

                    Spacer(Modifier.height(14.dp))

                    // 水彩石青碧青声波律动条
                    Box(
                        contentAlignment = Alignment.Center,
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(64.dp)
                            .clip(RoundedCornerShape(18.dp))
                            .background(
                                Brush.horizontalGradient(
                                    listOf(
                                        Color(0x1E5CB5CE),
                                        Color(0x267BCFA6),
                                        Color(0x1EF4ACAC)
                                    )
                                )
                            )
                            .border(1.dp, Color(0x66BBE2D4), RoundedCornerShape(18.dp))
                            .clickable {
                                if (!isListening) {
                                    restartTrigger += 1
                                }
                            }
                            .padding(horizontal = 20.dp)
                    ) {
                        Canvas(modifier = Modifier.fillMaxSize()) {
                            val barCount = 24
                            val totalW = size.width
                            val centerH = size.height / 2f
                            val gap = totalW / (barCount * 1.85f)
                            val barW = gap * 0.85f
                            val startX = (totalW - (barCount * barW + (barCount - 1) * gap)) / 2f
                            val activeAmp = if (isListening) rmsLevel.coerceAtLeast(0.22f) else 0.12f

                            for (i in 0 until barCount) {
                                val distCenter = 1f - abs(i - (barCount - 1) / 2f) / ((barCount - 1) / 2f)
                                val wave = (sin(phase + i * 0.48f) * 0.5f + 0.5f)
                                val ratio = (0.16f + distCenter * wave * activeAmp * 0.84f).coerceIn(0.14f, 0.94f)
                                val barH = size.height * ratio
                                val x = startX + i * (barW + gap)
                                val barColor = if (i % 2 == 0) Color(0xFF56B39A) else Color(0xFF5CB5CE)
                                drawRoundRect(
                                    color = barColor.copy(alpha = if (isListening) 0.88f else 0.45f),
                                    topLeft = Offset(x, centerH - barH / 2f),
                                    size = Size(barW, barH),
                                    cornerRadius = CornerRadius(barW / 2f, barW / 2f)
                                )
                            }
                        }
                    }

                    Spacer(Modifier.height(12.dp))

                    // 实时转写与可编辑文本框
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 74.dp, max = 132.dp)
                            .clip(RoundedCornerShape(16.dp))
                            .background(Color(0xD8FFFFFF))
                            .border(1.dp, Color(0x88BFD6CE), RoundedCornerShape(16.dp))
                            .padding(horizontal = 14.dp, vertical = 12.dp)
                    ) {
                        BasicTextField(
                            value = transcript,
                            onValueChange = { transcript = it },
                            textStyle = TextStyle(
                                color = BaizeColors.InkPrimary,
                                fontFamily = FontFamily.Serif,
                                fontSize = 14.5.sp,
                                lineHeight = 22.sp
                            ),
                            cursorBrush = SolidColor(BaizeColors.TealAction),
                            modifier = Modifier.fillMaxWidth(),
                            decorationBox = { inner ->
                                if (transcript.isEmpty()) {
                                    Text(
                                        text = if (isListening) "正在听你说话，识别出的文字会实时浮现在这里…" else "识别文字将显示在此处，也可直接手动补充…",
                                        color = BaizeColors.InkMuted.copy(alpha = 0.72f),
                                        fontFamily = FontFamily.Serif,
                                        fontSize = 13.5.sp,
                                        lineHeight = 20.sp
                                    )
                                }
                                inner()
                            }
                        )
                    }

                    if (engineUnavailable || transcript.isBlank()) {
                        Spacer(Modifier.height(10.dp))
                        FlowRow(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalArrangement = Arrangement.spacedBy(7.dp),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            listOf(
                                "今天有点疲惫，想和你聊聊",
                                "睡前脑子停不下来怎么办",
                                "和你分享一件今天开心的小事"
                            ).forEach { quick ->
                                Box(
                                    modifier = Modifier
                                        .clip(RoundedCornerShape(999.dp))
                                        .background(Color(0x205CB5CE))
                                        .border(1.dp, Color(0x455CB5CE), RoundedCornerShape(999.dp))
                                        .clickable { transcript = quick }
                                        .padding(horizontal = 11.dp, vertical = 5.5.dp)
                                ) {
                                    Text(
                                        text = quick,
                                        color = BaizeColors.AccentText,
                                        fontFamily = FontFamily.Serif,
                                        fontSize = 11.5.sp
                                    )
                                }
                            }
                        }
                    }

                    Spacer(Modifier.height(16.dp))

                    // 底部操作按钮：重说 / 填入输入框 / 说完了·发送
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Box(
                            contentAlignment = Alignment.Center,
                            modifier = Modifier
                                .height(44.dp)
                                .clip(RoundedCornerShape(22.dp))
                                .background(Color(0xFFE8F0F2))
                                .border(1.dp, Color(0x66B8C8D2), RoundedCornerShape(22.dp))
                                .clickable {
                                    transcript = ""
                                    restartTrigger += 1
                                }
                                .padding(horizontal = 15.dp)
                        ) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Icon(
                                    imageVector = if (isListening) Icons.Default.Mic else Icons.Default.Refresh,
                                    contentDescription = "重说",
                                    tint = BaizeColors.InkSecondary,
                                    modifier = Modifier.size(15.dp)
                                )
                                Spacer(Modifier.width(4.dp))
                                Text(
                                    text = "重说",
                                    color = BaizeColors.InkSecondary,
                                    fontFamily = FontFamily.Serif,
                                    fontSize = 13.sp
                                )
                            }
                        }

                        if (transcript.isNotBlank()) {
                            Box(
                                contentAlignment = Alignment.Center,
                                modifier = Modifier
                                    .height(44.dp)
                                    .clip(RoundedCornerShape(22.dp))
                                    .background(Color(0x204A657D))
                                    .border(1.dp, Color(0x444A657D), RoundedCornerShape(22.dp))
                                    .clickable {
                                        onConfirmText(transcript.trim(), false)
                                    }
                                    .padding(horizontal = 14.dp)
                            ) {
                                Text(
                                    text = "填入文框",
                                    color = BaizeColors.InkPrimary,
                                    fontFamily = FontFamily.Serif,
                                    fontSize = 13.sp
                                )
                            }
                        }

                        Button(
                            onClick = {
                                val finalStr = transcript.trim()
                                if (finalStr.isNotEmpty()) {
                                    onConfirmText(finalStr, true)
                                } else {
                                    BaizeToast.show("请先说一句话或点选上方短句")
                                }
                            },
                            enabled = transcript.isNotBlank(),
                            shape = RoundedCornerShape(22.dp),
                            colors = ButtonDefaults.buttonColors(
                                containerColor = BaizeColors.TealAction,
                                contentColor = Color.White,
                                disabledContainerColor = BaizeColors.TealAction.copy(alpha = 0.40f),
                                disabledContentColor = Color.White.copy(alpha = 0.8f)
                            ),
                            contentPadding = PaddingValues(horizontal = 18.dp, vertical = 0.dp),
                            modifier = Modifier
                                .weight(1f)
                                .height(44.dp)
                        ) {
                            Text(
                                text = "说完了 · 发送",
                                fontFamily = FontFamily.Serif,
                                fontWeight = FontWeight.SemiBold,
                                fontSize = 13.5.sp
                            )
                        }
                    }
                }
            }
            BaizeToastWindowHost(bottomOffset = 28.dp)
        }
    }
}
